#!/usr/bin/env python3
"""Find unscoped Wiki translation blocks with explicit chapter/reveal wording.

This is a read-only review aid. It never writes a chapter scope to Wiki.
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
DEFAULT_RECORDS = ROOT / ".cache" / "wiki-records"
DEFAULT_CHAPTER_INDEX = ROOT / "chapters" / "zh" / "index.json"
BODY_KINDS = {"markdown_text", "markdown_list_or_quote", "markdown_table", "html_or_spoiler"}
TRANSLATION_RE = re.compile(r"перевод|реч|translation|voice", re.IGNORECASE)
CHAPTER_CUES = (
    ("first_appearance", re.compile(
        r"\bперв(?:ом|ое|ая|ые)\s+появлен(?:ии|ие|ия)[^.\n]{0,100}?\bв главе\s+(\d{1,4})\b",
        re.IGNORECASE,
    )),
    ("explicit_reveal", re.compile(
        r"(?:\bраскрыт(?:о|а|ы)?\b|\bраскрыти(?:я|е)\b)[^.\n]{0,100}?\bв главе\s+(\d{1,4})\b",
        re.IGNORECASE,
    )),
    ("explicit_naming", re.compile(
        r"(?:\bназван(?:о|а|ы)?\b|\bсообщен(?:о|а|ы)?\b)[^.\n]{0,100}?\bв главе\s+(\d{1,4})\b",
        re.IGNORECASE,
    )),
    ("title_adoption", re.compile(
        r"\bпринят(?:о|а|ое|ая|ый|ые)?[^.\n]{0,100}?\bв главе\s+(\d{1,4})\b",
        re.IGNORECASE,
    )),
)
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
PARAGRAPH_RE = re.compile(r"\S.*?(?=\n[ \t]*\n|\Z)", re.DOTALL)


def _unscoped(record: dict[str, Any]) -> bool:
    scope = record.get("chapter_scope")
    if not isinstance(scope, dict) or scope.get("temporal_status") == "spoiler_gate_unparsed":
        return False
    return not any(scope.get(key) is not None for key in (
        "known_from_chapter", "chapter_from", "chapter_to"
    ))


def _chapter_hint(text: str) -> tuple[str, int] | None:
    for hint_type, pattern in CHAPTER_CUES:
        match = pattern.search(text)
        if match:
            return hint_type, int(match.group(1))
    return None


def _entity_terms(metadata: dict[str, Any]) -> list[str]:
    values: list[str] = []
    canonical = metadata.get("zh")
    if isinstance(canonical, str):
        values.extend(part.strip().strip("《》") for part in re.split(r"\s*/\s*", canonical))
    aliases = metadata.get("zh_aliases")
    if isinstance(aliases, list):
        values.extend(value.strip().strip("《》") for value in aliases if isinstance(value, str))
    return list(dict.fromkeys(value for value in values if len(value) >= 2 and CJK_RE.search(value)))


def _source_context(text: str, term: str) -> tuple[int, int, str] | None:
    match = re.search(re.escape(term), text)
    if not match:
        return None
    for paragraph in PARAGRAPH_RE.finditer(text):
        if paragraph.start() <= match.start() < paragraph.end():
            return paragraph.start(), paragraph.end(), paragraph.group(0)
    return match.start(), match.end(), match.group(0)


def _chapter_entries(registry: dict[str, Any]) -> dict[int, list[dict[str, Any]]]:
    result: dict[int, list[dict[str, Any]]] = {}
    for entry in registry.get("entries", []):
        if not isinstance(entry, dict):
            continue
        number = entry.get("chapter_number_in_title")
        if isinstance(number, int) and not isinstance(number, bool) and number > 0:
            result.setdefault(number, []).append(entry)
    return result


def collect_candidates(
    cards: list[tuple[Path, dict[str, Any]]],
    registry: dict[str, Any],
    root: Path = ROOT,
) -> list[dict[str, Any]]:
    by_chapter = _chapter_entries(registry)
    candidates: list[dict[str, Any]] = []
    for _, card in cards:
        entity_id = card.get("entity_id")
        source_path = card.get("source_path")
        if not isinstance(entity_id, str) or not isinstance(source_path, str):
            continue
        metadata: dict[str, Any] = {}
        for record in card.get("statements", []):
            if record.get("kind") == "frontmatter":
                original = record.get("original_metadata")
                if isinstance(original, dict):
                    metadata = original
                break
        terms = _entity_terms(metadata)
        if not terms:
            continue
        for record in card.get("statements", []):
            if not isinstance(record, dict) or record.get("kind") not in BODY_KINDS:
                continue
            if not _unscoped(record) or not TRANSLATION_RE.search(str(record.get("section", ""))):
                continue
            text = record.get("text")
            if not isinstance(text, str):
                continue
            hint = _chapter_hint(text)
            if hint is None:
                continue
            hint_type, chapter_number = hint
            matching_entries = by_chapter.get(chapter_number, [])
            if len(matching_entries) != 1 or matching_entries[0].get("status") != "ok":
                continue
            file_name = matching_entries[0].get("file")
            if not isinstance(file_name, str) or Path(file_name).name != file_name:
                continue
            chapter_path = (root / "chapters" / "zh" / file_name).resolve()
            chapters_root = (root / "chapters" / "zh").resolve()
            if not chapter_path.is_relative_to(chapters_root) or not chapter_path.is_file():
                continue
            raw = chapter_path.read_bytes()
            chapter_text = raw.decode("utf-8")
            # Prefer original-script terms explicitly present in this Wiki
            # block, then fall back to the entity's canonical name/aliases.
            wiki_terms = [term for term in CJK_RUN_RE.findall(text) if len(term) >= 2]
            evidence_terms = list(dict.fromkeys(wiki_terms + terms))
            source_match = next((
                (term, context)
                for term in evidence_terms
                if (context := _source_context(chapter_text, term)) is not None
            ), None)
            if source_match is None:
                continue
            matched_term, context = source_match
            assert context is not None
            start, end, quote = context
            candidates.append({
                "review_status": "candidate_only",
                "entity_id": entity_id,
                "record_id": record.get("record_id"),
                "wiki_source_path": source_path,
                "wiki_quote": text,
                "chapter_reference_in_wiki": chapter_number,
                "hint_type": hint_type,
                "candidate_known_from_chapter": (
                    chapter_number if hint_type in {"explicit_reveal", "explicit_naming", "title_adoption"} else None
                ),
                "imported_first_chapter_unverified": (
                    metadata.get("first_chapter")
                    if isinstance(metadata.get("first_chapter"), int)
                    and not isinstance(metadata.get("first_chapter"), bool) else None
                ),
                "candidate_reason": "unscoped translation text contains a chapter cue; matching Chinese term from the Wiki block or entity card occurs in that original chapter",
                "chapter_evidence": {
                    "source_path": f"chapters/zh/{file_name}",
                    "source_sha256": hashlib.sha256(raw).hexdigest(),
                    "start_offset": start,
                    "end_offset": end,
                    "quote": quote,
                    "matched_wiki_or_entity_term": matched_term,
                },
                "warning": "Lexical occurrence and a Wiki chapter reference are review clues, not proof of first appearance or reader knowledge. Do not apply without human verification.",
            })
    candidates.sort(key=lambda item: (item["chapter_reference_in_wiki"], item["wiki_source_path"], item["record_id"]))
    return candidates


def render_candidates(candidates: list[dict[str, Any]], limit: int = 50) -> str:
    lines = [
        "# Кандидаты на ручную проверку temporal scope",
        "",
        "> Ничего не записано в Wiki. Chapter references and lexical matches are review clues only; they do not confirm first appearance or reader knowledge. Проверяйте оригинал вручную перед любым изменением временной разметки.",
        "",
        f"Кандидатов: **{len(candidates)}**; показано: **{min(limit, len(candidates))}**.",
        "",
    ]
    for item in candidates[:limit]:
        evidence = item["chapter_evidence"]
        lines.extend([
            f"## `{item['entity_id']}` · `{item['record_id']}` · {item['hint_type']}",
            "",
            f"Chapter cue in Wiki: `{item['chapter_reference_in_wiki']}`; candidate known-from: `{item['candidate_known_from_chapter']}` (unverified); imported first_chapter: `{item['imported_first_chapter_unverified']}` (unverified).",
            f"Wiki: `{item['wiki_source_path']}`; original: `{evidence['source_path']}`; точное совпадение термина из Wiki/карточки: `{evidence['matched_wiki_or_entity_term']}`.",
            f"SHA-256: `{evidence['source_sha256']}`; offsets: `{evidence['start_offset']}:{evidence['end_offset']}`.",
            "",
            "Фрагмент правила Wiki:",
            "",
            "```text",
            item["wiki_quote"].rstrip("\n"),
            "```",
            "",
            "Кандидатный контекст оригинала (дословно; не утверждение экстрактора):",
            "",
            "```text",
            evidence["quote"].rstrip("\n"),
            "```",
            "",
            f"> {item['warning']}",
            "",
        ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Найти явные chapter/reveal подсказки для ручной проверки временной разметки")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    parser.add_argument("--chapter-index", type=Path, default=DEFAULT_CHAPTER_INDEX)
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--output", type=Path, help="Путь отчёта; без него выводится в stdout")
    args = parser.parse_args()
    if args.limit < 1:
        print("--limit должен быть положительным", file=sys.stderr)
        return 2
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    index_path = args.chapter_index if args.chapter_index.is_absolute() else (ROOT / args.chapter_index).resolve()
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import wiki_records  # type: ignore
        registry = json.loads(index_path.read_text(encoding="utf-8"))
        candidates = collect_candidates(wiki_records.load_all_records(records_dir), registry)
        report = render_candidates(candidates, args.limit)
        if args.output:
            output = args.output if args.output.is_absolute() else (ROOT / args.output).resolve()
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(report, encoding="utf-8")
            print(f"Отчёт создан: {output}; кандидатов: {len(candidates)}")
        else:
            print(report, end="")
    except (OSError, ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
