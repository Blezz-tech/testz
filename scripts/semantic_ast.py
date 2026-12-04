#!/usr/bin/env python3
"""Build and validate a conservative, wiki-linked intermediate representation.

The lexical pass is deterministic: it marks only exact Chinese strings in the
wiki index. It does not guess homonyms, pronouns, or omitted subjects. All
artifacts for a chapter are written under chapters/ast/<chapter>/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INDEX = ROOT / "wiki" / "_index.json"
DEFAULT_AST_DIR = ROOT / "chapters" / "ast"


def chapter_number(path: Path) -> int | None:
    match = re.match(r"^(\d+)", path.stem)
    return int(match.group(1)) if match else None


def canonical_entity_id(entity_id: str, entities: dict[str, dict[str, Any]]) -> str:
    """Collapse a subpage mention onto its root wiki card when available."""
    seen: set[str] = set()
    current = entity_id
    while current in entities and entities[current].get("parent"):
        if current in seen:
            break
        seen.add(current)
        parent = str(entities[current]["parent"])
        if parent not in entities:
            break
        current = parent
    return current


def collect_matches(text: str, lookup: dict[str, list[str]], entities: dict[str, dict[str, Any]],
                    max_chapter: int | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect eligible exact mentions; resolve overlaps longest-first.

    Ambiguous homonyms are deliberately not tagged. A same-surface parent and
    subpage are treated as one wiki entity when the parent is eligible.
    """
    found: dict[tuple[int, int], set[str]] = {}
    terms_at: dict[tuple[int, int], set[str]] = {}
    for term, ids in lookup.items():
        if not term:
            continue
        start = 0
        while True:
            start = text.find(term, start)
            if start < 0:
                break
            end = start + len(term)
            key = (start, end)
            eligible_ids: set[str] = set()
            for entity_id in ids:
                ent = entities.get(entity_id)
                if not ent or ent.get("scan_skip"):
                    continue
                if max_chapter is not None and int(ent.get("first_chapter", 0)) > max_chapter:
                    continue
                canonical_id = canonical_entity_id(entity_id, entities)
                canonical = entities.get(canonical_id, ent)
                if canonical.get("scan_skip"):
                    continue
                if max_chapter is not None and int(canonical.get("first_chapter", 0)) > max_chapter:
                    continue
                eligible_ids.add(canonical_id)
            if eligible_ids:
                found.setdefault(key, set()).update(eligible_ids)
                terms_at.setdefault(key, set()).add(term)
            start += 1

    candidates = [
        {"start": a, "end": b, "ids": sorted(ids), "terms": sorted(terms_at[(a, b)])}
        for (a, b), ids in found.items()
    ]
    # Resolve aliases to canonical parent where appropriate; retain genuine
    # ambiguity as review data instead of silently choosing an arbitrary card.
    ambiguous: list[dict[str, Any]] = []
    eligible: list[dict[str, Any]] = []
    for item in candidates:
        if len(item["ids"]) > 1:
            ambiguous.append({**item, "surface": text[item["start"]:item["end"]], "reason": "multiple_wiki_targets"})
        else:
            eligible.append(item)

    selected: list[dict[str, Any]] = []
    ambiguous_ranges = [(item["start"], item["end"]) for item in ambiguous]
    for item in sorted(eligible, key=lambda x: (-(x["end"] - x["start"]), x["start"], x["ids"])):
        overlaps_ambiguous = any(item["start"] < end and item["end"] > start for start, end in ambiguous_ranges)
        if not overlaps_ambiguous and all(item["end"] <= chosen["start"] or item["start"] >= chosen["end"] for chosen in selected):
            selected.append(item)
    selected.sort(key=lambda x: x["start"])

    # Surface overlaps discarded in favor of a longer match or an ambiguous
    # span as review hints (never silently tag a substring of a homonym).
    for item in eligible:
        if item in selected:
            continue
        blockers = [chosen for chosen in selected if item["start"] < chosen["end"] and item["end"] > chosen["start"]]
        blockers = [chosen for chosen in blockers if chosen["ids"][0] != item["ids"][0]]
        ambiguous_blockers = [other for other in ambiguous if item["start"] < other["end"] and item["end"] > other["start"]]
        if blockers:
            ambiguous.append({**item, "surface": text[item["start"]:item["end"]],
                              "reason": "overlap_suppressed", "preferred": blockers[0]["ids"][0]})
        elif ambiguous_blockers and not any(item["ids"][0] in other.get("ids", []) for other in ambiguous_blockers):
            ambiguous.append({**item, "surface": text[item["start"]:item["end"]],
                              "reason": "overlaps_ambiguous_span"})
    return selected, sorted(ambiguous, key=lambda x: (x["start"], x["end"]))


def make_segments(text: str, matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    cursor = 0
    for match in matches:
        start, end = match["start"], match["end"]
        if cursor < start:
            segments.append({"kind": "text", "text": text[cursor:start], "start": cursor, "end": start})
        segments.append({"kind": "entity", "id": match["ids"][0], "surface": text[start:end],
                         "start": start, "end": end, "match": "exact_lexicon"})
        cursor = end
    if cursor < len(text):
        segments.append({"kind": "text", "text": text[cursor:], "start": cursor, "end": len(text)})
    if not segments:
        segments.append({"kind": "text", "text": "", "start": 0, "end": 0})
    return segments


def render_annotated(segments: list[dict[str, Any]]) -> str:
    out: list[str] = []
    for seg in segments:
        if seg["kind"] == "entity":
            # Reversible editorial notation; raw offsets and surfaces live in JSON.
            surface = seg["surface"].replace("|", "\\|").replace("}", "\\}")
            out.append("{{" + seg["id"] + "|" + surface + "}}")
        else:
            out.append(seg["text"])
    return "".join(out)


def create_context(ids: set[str], entities: dict[str, dict[str, Any]], chapter: int | None) -> dict[str, Any]:
    nodes = []
    for entity_id in sorted(ids):
        entity = entities[entity_id]
        related = [rid for rid in entity.get("links_to", []) if rid in ids and rid in entities]
        nodes.append({
            "id": entity_id,
            "type": entity.get("type"),
            "zh": entity.get("zh"),
            "zh_aliases": entity.get("zh_aliases", []),
            "ru": entity.get("ru"),
            "ru_aliases": entity.get("ru_aliases", []),
            "pinyin": entity.get("pinyin"),
            "palladius": entity.get("palladius"),
            "gender": entity.get("gender"),
            "first_chapter": entity.get("first_chapter"),
            "needs_endnote": entity.get("needs_endnote"),
            "translation_hints": entity.get("scan_hints", []),
            "wiki_path": entity.get("path"),
            "linked_entities_in_this_chapter": related,
        })
    return {"schema": "wiki-subgraph/v1", "chapter": chapter, "nodes": nodes,
            "edges": [{"source": node["id"], "target": target, "type": "wiki_link"}
                      for node in nodes for target in node["linked_entities_in_this_chapter"]]}


def build(chapter_file: Path, index_file: Path, out_root: Path, max_chapter: int | None = None,
          index_data: dict[str, Any] | None = None) -> Path:
    chapter_file = chapter_file.resolve()
    if not chapter_file.is_file():
        raise FileNotFoundError(f"Не найден исходник главы: {chapter_file}")
    if index_data is None:
        if not index_file.is_file():
            raise FileNotFoundError(f"Не найден индекс вики: {index_file}; выполните wiki_tool.py build")
        index_data = json.loads(index_file.read_text(encoding="utf-8"))
    data = index_data
    entities: dict[str, dict[str, Any]] = data["entities"]
    text = chapter_file.read_text(encoding="utf-8")
    chapter = max_chapter if max_chapter is not None else chapter_number(chapter_file)
    matches, review = collect_matches(text, data["zh_lookup"], entities, chapter)
    segments = make_segments(text, matches)
    used_ids = {seg["id"] for seg in segments if seg["kind"] == "entity"}
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    output_dir = out_root / chapter_file.stem
    output_dir.mkdir(parents=True, exist_ok=True)

    annotated = render_annotated(segments)
    (output_dir / "01-annotated.md").write_text(annotated, encoding="utf-8")
    ast_doc = {
        "schema": "wiki-linked-text-ast/v1",
        "source": str(chapter_file.relative_to(ROOT)) if chapter_file.is_relative_to(ROOT) else str(chapter_file),
        "source_sha256": digest,
        "chapter": chapter,
        "wiki_index_schema": data.get("schema_version"),
        "policy": "exact lexical matches only; no coreference or semantic disambiguation",
        "segments": segments,
        "entity_ids": sorted(used_ids),
        "review_items": review,
    }
    (output_dir / "02-ast.json").write_text(json.dumps(ast_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    context = create_context(used_ids, entities, chapter)
    (output_dir / "03-wiki-subgraph.json").write_text(json.dumps(context, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = {
        "chapter": chapter,
        "source": ast_doc["source"],
        "source_sha256": digest,
        "annotated_mentions": len(matches),
        "distinct_entities": len(used_ids),
        "review_items": review,
        "outputs": ["01-annotated.md", "02-ast.json", "03-wiki-subgraph.json"],
        "warning": "Lexical marking is a candidate layer, not a verified semantic parse. Review every ambiguous match.",
    }
    (output_dir / "04-review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output_dir


def validate_translation(ast_file: Path, translation_file: Path, index_file: Path, strict: bool) -> int:
    ast_doc = json.loads(ast_file.read_text(encoding="utf-8"))
    translation = translation_file.read_text(encoding="utf-8")
    entities = json.loads(index_file.read_text(encoding="utf-8"))["entities"]
    missing: list[tuple[str, str]] = []
    for entity_id in ast_doc.get("entity_ids", []):
        entity = entities.get(entity_id)
        if not entity:
            missing.append((entity_id, "ID отсутствует в текущем wiki-индексе"))
            continue
        spellings = [entity.get("ru", ""), *(entity.get("ru_aliases") or [])]
        spellings = [s for s in spellings if s]
        if not any(spelling.casefold() in translation.casefold() for spelling in spellings):
            missing.append((entity_id, "не найдено каноническое имя или ru_alias"))
    if missing:
        print("Не прошла проверка упоминаний (проверьте вручную; это не доказывает ошибку перевода):")
        for entity_id, why in missing:
            print(f"  - {entity_id}: {why}")
        return 1 if strict else 0
    print(f"Проверка упоминаний пройдена: {len(ast_doc.get('entity_ids', []))} сущностей; файл перевода: {translation_file}")
    print("Проверяются только буквальные формы ru/ru_aliases; склонение и замена местоимением могут дать ложное предупреждение.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Лексический AST и связка главы с Лор-Вики (без внешних зависимостей)")
    sub = parser.add_subparsers(dest="command", required=True)
    build_parser = sub.add_parser("build", help="Создать промежуточные стадии AST главы")
    build_parser.add_argument("chapter", type=Path, help="Исходник, например chapters/zh/0001.md")
    build_parser.add_argument("--max-chapter", type=int, help="Порог анти-спойлера; по умолчанию номер из имени файла")
    build_parser.add_argument("--index", type=Path, default=DEFAULT_INDEX, help="Путь к wiki/_index.json")
    build_parser.add_argument("--out", type=Path, default=DEFAULT_AST_DIR, help="Каталог промежуточных стадий")
    all_parser = sub.add_parser("build-all", help="Построить AST для всех Markdown-исходников глав")
    all_parser.add_argument("--source-dir", type=Path, default=ROOT / "chapters" / "zh")
    all_parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    all_parser.add_argument("--out", type=Path, default=DEFAULT_AST_DIR)
    all_parser.add_argument("--max-chapter", type=int, help="Общий порог анти-спойлера для всех файлов")
    check_parser = sub.add_parser("check-translation", help="Сверить AST-сущности с русским файлом")
    check_parser.add_argument("ast_json", type=Path)
    check_parser.add_argument("translation", type=Path)
    check_parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    check_parser.add_argument("--strict", action="store_true", help="Завершиться с кодом 1, если есть отсутствующие формы")
    args = parser.parse_args()
    try:
        if args.command == "build":
            output = build(args.chapter, args.index.resolve(), args.out.resolve(), args.max_chapter)
            doc = json.loads((output / "04-review.json").read_text(encoding="utf-8"))
            print(f"AST готов: {output} | упоминаний: {doc['annotated_mentions']} | сущностей: {doc['distinct_entities']} | на проверку: {len(doc['review_items'])}")
            return 0
        if args.command == "build-all":
            if not args.index.is_file():
                raise FileNotFoundError(f"Не найден индекс вики: {args.index}; выполните wiki_tool.py build")
            index_data = json.loads(args.index.read_text(encoding="utf-8"))
            source_dir = args.source_dir.resolve()
            source_files = sorted(path for path in source_dir.glob("*.md") if path.name.lower() != "readme.md")
            if not source_files:
                raise ValueError(f"В каталоге нет Markdown-исходников: {source_dir}")
            output_root = args.out.resolve()
            failures: list[tuple[Path, str]] = []
            mentions = entity_mentions = review_count = 0
            review_reasons: dict[str, int] = {}
            for number, source in enumerate(source_files, start=1):
                try:
                    output = build(source, args.index, output_root, args.max_chapter, index_data)
                    report = json.loads((output / "04-review.json").read_text(encoding="utf-8"))
                    mentions += report["annotated_mentions"]
                    entity_mentions += report["distinct_entities"]
                    review_count += len(report["review_items"])
                    for item in report["review_items"]:
                        reason = item.get("reason", "unspecified")
                        review_reasons[reason] = review_reasons.get(reason, 0) + 1
                except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
                    failures.append((source, str(exc)))
                if number % 100 == 0 or number == len(source_files):
                    print(f"Обработано {number}/{len(source_files)} файлов...")
            batch_summary = {
                "schema": "wiki-linked-text-ast-batch/v1",
                "source_dir": str(source_dir),
                "source_files": len(source_files),
                "succeeded": len(source_files) - len(failures),
                "failed": [{"source": str(path), "error": reason} for path, reason in failures],
                "annotated_mentions": mentions,
                "entity_references": entity_mentions,
                "review_items": review_count,
                "review_items_by_reason": dict(sorted(review_reasons.items())),
                "wiki_index_sha256": hashlib.sha256(args.index.read_bytes()).hexdigest(),
            }
            (output_root / "00-build-summary.json").write_text(
                json.dumps(batch_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(f"Готово: {len(source_files) - len(failures)}/{len(source_files)} файлов; "
                  f"отметок: {mentions}; суммарных сущностей: {entity_mentions}; "
                  f"элементов review: {review_count}; каталог: {output_root}")
            for source, reason in failures:
                print(f"ОШИБКА {source}: {reason}", file=sys.stderr)
            return 1 if failures else 0
        return validate_translation(args.ast_json, args.translation, args.index, args.strict)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
