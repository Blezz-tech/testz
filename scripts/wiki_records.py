#!/usr/bin/env python3
"""Losslessly migrate wiki cards into statement records and build them back.

The records are the editable source representation; Markdown pages are a view.
Every legacy block is represented as subject-predicate-object data while keeping
its exact Markdown rendering text. Semantic assertions are not guessed from
links or prose during import.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS = ROOT / "relations" / "cards"

# Same basic Markdown-link syntax used by wiki_tool.py; source text is preserved
# verbatim regardless of whether a link can be resolved to an entity ID.
MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)]+)\)")
FRONTMATTER_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
CHAPTER_RE = re.compile(r"^#{2,6}\s*Глав(?:а|ы)\s+(\d+)(?:\s*[–—-]\s*(\d+))?\b", re.IGNORECASE)
SPOILER_AFTER_RE = re.compile(r"(?:спойлеры|сведения|подробности)\s+после\s+(\d+)[-–—]?й?\s+глав", re.IGNORECASE)
SPOILER_RANGE_RE = re.compile(r"(?:спойлеры|сведения)\s+(?:главы?\s+)?(\d+)\s*[–—-]\s*(\d+)(?:\s+и\s+далее)?", re.IGNORECASE)
SPOILER_FROM_RE = re.compile(r"(?:спойлеры|сведения)\s+главы?\s+(\d+)\s+и\s+далее", re.IGNORECASE)
INLINE_CHAPTER_RE = re.compile(r"^\s*(?:[-*+]\s+)?Глав(?:а|ы)\s+(\d+)(?:\s*[–—-]\s*(\d+))?\b", re.IGNORECASE)


def load_wiki_tool():
    sys.path.insert(0, str(ROOT / "scripts"))
    import wiki_tool  # type: ignore
    return wiki_tool


def split_document(text: str, path: Path, wiki_tool: Any) -> tuple[dict[str, Any], str, str, str]:
    """Return parsed frontmatter, exact header/body, and exact closing delimiter."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"{path}: нет YAML frontmatter")
    closing = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if closing is None:
        raise ValueError(f"{path}: frontmatter не закрыт")
    header = "".join(lines[: closing + 1])
    body = "".join(lines[closing + 1 :])
    meta, _ = wiki_tool.parse_frontmatter(text, path)
    # Preserve header as a source statement for exact round-tripping. Parsed
    # fields are also available separately for lookup and future editing.
    return meta, header, body, ""


def split_body_parts(body: str) -> list[str]:
    """Split into readable blocks while preserving every source character.

    Paragraphs stay whole; headings, list items, and details tags become their
    own records so chapter and spoiler boundaries can be attached accurately.
    Blank lines are retained as layout records.
    """
    if not body:
        return []
    lines = body.splitlines(keepends=True)
    parts: list[str] = []
    paragraph = ""
    table = ""
    blanks = ""

    def flush_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            parts.append(paragraph)
            paragraph = ""

    def flush_table() -> None:
        nonlocal table
        if table:
            parts.append(table)
            table = ""

    for line in lines:
        if not line.strip():
            flush_paragraph()
            flush_table()
            blanks += line
            continue
        if blanks:
            parts.append(blanks)
            blanks = ""
        stripped = line.strip()
        if stripped.startswith("|"):
            flush_paragraph()
            table += line
            continue
        flush_table()
        if (HEADING_RE.match(stripped) or stripped.startswith("<details")
                or stripped.startswith("</details")
                or re.match(r"^(?:[-*+]\s|\d+[.)]\s|>\s)", stripped)):
            flush_paragraph()
            parts.append(line)
        else:
            paragraph += line
    flush_paragraph()
    flush_table()
    if blanks:
        parts.append(blanks)
    return parts

def slugify(value: str) -> str:
    value = value.strip().lower().replace("ё", "е")
    value = re.sub(r"[^a-zа-я0-9]+", "-", value, flags=re.IGNORECASE).strip("-")
    return value or "root"


def classify_part(raw: str) -> str:
    stripped = raw.strip()
    if not stripped:
        return "layout_separator"
    if stripped.startswith("<details") or stripped.startswith("</details") or "<details" in stripped:
        return "html_or_spoiler"
    if stripped.startswith("|"):
        return "markdown_table"
    if re.match(r"^(?:[-*+]\s|\d+[.)]\s|>\s)", stripped, re.MULTILINE):
        return "markdown_list_or_quote"
    if HEADING_RE.match(stripped):
        return "markdown_heading"
    return "markdown_text"


def link_targets(raw: str, source_path: Path, path_to_id: dict[str, str]) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    for label, target in MD_LINK_RE.findall(raw):
        target = target.strip()
        clean = target.split("#", 1)[0]
        resolved_id = None
        if clean and not clean.startswith(("http://", "https://", "mailto:")):
            target_path = (ROOT / source_path.parent / clean).resolve()
            resolved_id = path_to_id.get(str(target_path))
        links.append({"label": label, "target": target, "target_entity_id": resolved_id,
                      "edge_type": "wiki_link" if resolved_id else "unresolved_or_external_link"})
    return links


def detect_chapter_heading(text: str) -> tuple[int, int | None] | None:
    match = CHAPTER_RE.match(text.strip())
    if not match:
        return None
    start = int(match.group(1))
    end = int(match.group(2)) if match.group(2) else start
    return start, end


def spoiler_gate(text: str) -> dict[str, Any] | None:
    match = SPOILER_AFTER_RE.search(text)
    if match:
        return {"known_from_chapter": int(match.group(1)) + 1, "source": "explicit_details_summary"}
    match = SPOILER_RANGE_RE.search(text)
    if match:
        return {"known_from_chapter": int(match.group(1)), "source": "explicit_details_summary"}
    match = SPOILER_FROM_RE.search(text)
    if match:
        return {"known_from_chapter": int(match.group(1)), "source": "explicit_details_summary"}
    if "<details" in text.lower() and re.search(r"спойлер|более поздн|после главы", text, re.IGNORECASE):
        return {"known_from_chapter": None, "source": "spoiler_marker_without_parseable_threshold"}
    return None


def make_card_record(path: Path, entity_id: str, meta: dict[str, Any], text: str,
                     path_to_id: dict[str, str], wiki_tool: Any) -> dict[str, Any]:
    _, header, body, _ = split_document(text, path, wiki_tool)
    rel_path = path.resolve().relative_to(ROOT).as_posix()
    header_statement = {
        "record_id": f"{entity_id}/frontmatter/0001",
        "subject": entity_id,
        "predicate": "wiki.frontmatter",
        "kind": "frontmatter",
        "original_metadata": meta,
        "section": "frontmatter",
        "order": 0,
        "chapter_scope": {"status": "not_applicable"},
        "text": header,
        "links": [],
        "origin": {"path": rel_path, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()},
        "status": "imported_unreviewed",
    }
    statements = [header_statement]
    order = 1
    for key, value in meta.items():
        statements.append({
            "record_id": f"{entity_id}/attribute/{slugify(str(key))}",
            "subject": entity_id,
            "predicate": f"entity.attribute.{slugify(str(key))}",
            "kind": "entity_attribute",
            "field": str(key),
            "value": value,
            "order": order,
            "chapter_scope": {"status": "not_applicable"},
            "text": f"{key}: {json.dumps(value, ensure_ascii=False)}",
            "status": "imported_unreviewed",
        })
        order += 1

    current_section = ""
    current_heading = ""
    current_chapter_range: tuple[int, int] | None = None
    active_gate: dict[str, Any] | None = None

    for raw in split_body_parts(body):
        local_chapter: tuple[int, int] | None = None
        if raw.strip():
            for line in raw.splitlines():
                heading = HEADING_RE.match(line.strip())
                if heading:
                    hashes, title = heading.group(1), heading.group(2).strip()
                    current_heading = title
                    if len(hashes) <= 2:
                        current_section = title
                        current_chapter_range = None
                    detected = detect_chapter_heading(line.strip())
                    if detected:
                        current_chapter_range = (detected[0], detected[1] or detected[0])
                bullet_chapter = INLINE_CHAPTER_RE.match(line.strip())
                if bullet_chapter and classify_part(raw) == "markdown_list_or_quote":
                    start_chapter = int(bullet_chapter.group(1))
                    end_chapter = int(bullet_chapter.group(2)) if bullet_chapter.group(2) else start_chapter
                    local_chapter = (start_chapter, end_chapter)
            gate_in_block = spoiler_gate(raw)
            if gate_in_block:
                active_gate = gate_in_block
                current_chapter_range = None
        kind = classify_part(raw)
        section = current_section or "Без раздела"
        chapter_scope = local_chapter or current_chapter_range
        statement: dict[str, Any] = {
            "record_id": f"{entity_id}/content/{order:05d}",
            "subject": entity_id,
            "predicate": f"wiki.content.{slugify(section)}",
            "value_type": "markdown",
            "kind": kind,
            "section": section,
            "heading": current_heading or None,
            "order": order,
            "chapter_scope": {
                "chapter_from": chapter_scope[0] if chapter_scope else None,
                "chapter_to": chapter_scope[1] if chapter_scope else None,
                "known_from_chapter": active_gate.get("known_from_chapter") if active_gate else None,
                "temporal_status": (
                    "spoiler_gated" if active_gate and active_gate.get("known_from_chapter") is not None
                    else "spoiler_gate_unparsed" if active_gate
                    else "explicit_chapter_heading" if chapter_scope
                    else "unclassified"
                ),
            },
            "text": raw,
            "links": link_targets(raw, path, path_to_id),
            "status": "imported_unreviewed",
        }
        statements.append(statement)
        # Close a details gate after storing the closing tag. Do not let a
        # chapter scope inside chronology leak into text after the gated block.
        if "</details>" in raw.lower():
            active_gate = None
            current_chapter_range = None
        order += 1

    return {
        "schema": "wiki-knowledge-records/v1",
        "entity_id": entity_id,
        "source_path": rel_path,
        "source_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "statements": statements,
    }


def read_records(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def yaml_scalar(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    raise ValueError(f"Frontmatter не поддерживает значение типа {type(value).__name__}")


def render_frontmatter(entity: dict[str, Any], header_statement: dict[str, Any]) -> str:
    original = header_statement.get("original_metadata", {})
    if entity == original:
        return str(header_statement["text"])
    keys = list(original)
    keys.extend(sorted(key for key in entity if key not in original))
    lines = ["---"]
    for key in keys:
        if key in entity:
            lines.append(f"{key}: {yaml_scalar(entity[key])}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def render_card(card: dict[str, Any]) -> str:
    if card.get("schema") != "wiki-knowledge-records/v1":
        raise ValueError(f"{card.get('source_path', card.get('entity_id'))}: неизвестная схема")
    statements = sorted(card.get("statements", []), key=lambda item: item["order"])
    expected_orders = list(range(len(statements)))
    orders = [int(item["order"]) for item in statements]
    if orders != expected_orders:
        raise ValueError(f"{card.get('source_path')}: порядок записей должен быть непрерывным от 0")
    if not statements or statements[0].get("kind") != "frontmatter":
        raise ValueError(f"{card.get('source_path')}: отсутствует frontmatter-запись")
    output: list[str] = []
    metadata: dict[str, Any] = {}
    for statement in statements:
        if statement.get("subject") != card["entity_id"]:
            raise ValueError(f"{card.get('source_path')}: statement с чужим subject")
        if statement["kind"] == "entity_attribute":
            field = statement.get("field")
            if not isinstance(field, str) or field in metadata:
                raise ValueError(f"{card.get('source_path')}: дублирующее или пустое поле frontmatter")
            metadata[field] = statement.get("value")
        elif not isinstance(statement.get("text"), str):
            raise ValueError(f"{card.get('source_path')}: запись {statement.get('record_id')} без text")
    for statement in statements:
        if statement["kind"] == "frontmatter":
            output.append(render_frontmatter(metadata, statement))
        elif statement["kind"] != "entity_attribute":
            output.append(statement["text"])
    return "".join(output)

def import_cards(records_dir: Path, overwrite: bool = False) -> tuple[int, list[str]]:
    wiki_tool = load_wiki_tool()
    files = wiki_tool.iter_entity_files()
    if records_dir.exists() and any(records_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"{records_dir} уже содержит данные; для повторного импорта укажите --overwrite")
    records_dir.mkdir(parents=True, exist_ok=True)
    meta_by_path: dict[Path, tuple[dict[str, Any], str]] = {}
    path_to_id: dict[str, str] = {}
    for path in files:
        meta, _ = wiki_tool.read_meta(path)
        meta_by_path[path] = (meta, path.read_text(encoding="utf-8"))
        path_to_id[str(path.resolve())] = str(meta["id"])
    errors: list[str] = []
    for path, (meta, text) in meta_by_path.items():
        try:
            card = make_card_record(path, str(meta["id"]), meta, text, path_to_id, wiki_tool)
            target = records_dir / f"{meta['id']}.json"
            target.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (ValueError, OSError, TypeError) as exc:
            errors.append(f"{path}: {exc}")
    return len(files) - len(errors), errors


def load_all_records(records_dir: Path) -> list[tuple[Path, dict[str, Any]]]:
    if not records_dir.is_dir():
        raise FileNotFoundError(f"Нет каталога записей {records_dir}; сначала выполните import")
    files = sorted(records_dir.glob("*.json"))
    if not files:
        raise ValueError(f"В каталоге нет JSON-записей: {records_dir}")
    result: list[tuple[Path, dict[str, Any]]] = []
    seen: set[str] = set()
    for path in files:
        card = read_records(path)
        entity_id = card.get("entity_id")
        if not isinstance(entity_id, str) or not entity_id:
            raise ValueError(f"{path}: отсутствует entity_id")
        if entity_id in seen:
            raise ValueError(f"Повтор entity_id: {entity_id}")
        seen.add(entity_id)
        expected_name = f"{entity_id}.json"
        if path.name != expected_name:
            raise ValueError(f"{path}: имя файла должно быть {expected_name}")
        render_card(card)  # structural validation
        result.append((path, card))
    return result


def check_parity(records_dir: Path, write: bool = False) -> tuple[int, list[str]]:
    wiki_tool = load_wiki_tool()
    records = load_all_records(records_dir)
    errors: list[str] = []
    expected_paths: set[str] = set()
    for _, card in records:
        rel_path = card.get("source_path")
        if not isinstance(rel_path, str) or not rel_path.startswith("wiki/") or not rel_path.endswith(".md"):
            errors.append(f"{card['entity_id']}: неверный source_path={rel_path!r}")
            continue
        target = (ROOT / rel_path).resolve()
        if not target.is_relative_to(ROOT / "wiki"):
            errors.append(f"{card['entity_id']}: путь вышел за пределы wiki/: {rel_path}")
            continue
        expected_paths.add(rel_path)
        rendered = render_card(card)
        if write:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(rendered, encoding="utf-8")
        elif not target.is_file():
            errors.append(f"Не найдена карточка {rel_path}")
        elif target.read_text(encoding="utf-8") != rendered:
            errors.append(f"Карточка отличается от записей: {rel_path}")
    if not write:
        current_paths = {path.resolve().relative_to(ROOT).as_posix() for path in wiki_tool.iter_entity_files()}
        missing_records = current_paths - expected_paths
        stale_records = expected_paths - current_paths
        if missing_records:
            errors.append(f"Нет записей для карточек: {', '.join(sorted(missing_records)[:10])}")
        if stale_records:
            errors.append(f"Записи ссылаются на отсутствующие карточки: {', '.join(sorted(stale_records)[:10])}")
    return len(records), errors


def rebuild_indexes() -> None:
    wiki_tool = load_wiki_tool()
    index = wiki_tool.build_index(verbose=False)
    wiki_tool.write_human_index(index)


def main() -> int:
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description="Машиночитаемые записи вики и детерминированная сборка Markdown-карточек")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS, help="Каталог записей (по умолчанию relations/cards)")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import", help="Однократно перенести существующие карточки в записи с сохранением текста")
    imp.add_argument("--overwrite", action="store_true", help="Перезаписать существующий импорт")
    sub.add_parser("check", help="Проверить, что Markdown-карточки точно совпадают с записями")
    sub.add_parser("build", help="Собрать карточки и производные индексы в wiki/")
    args = parser.parse_args()
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    try:
        if args.command == "import":
            count, errors = import_cards(records_dir, args.overwrite)
            for error in errors:
                print(f"ОШИБКА: {error}", file=sys.stderr)
            print(f"Импортировано карточек: {count}; ошибок: {len(errors)}; каталог: {records_dir}")
            return 1 if errors else 0
        if args.command == "check":
            count, errors = check_parity(records_dir)
            if errors:
                for error in errors:
                    print(f"ОШИБКА: {error}", file=sys.stderr)
                return 1
            print(f"Проверено: {count} карточек; Markdown в wiki/ полностью совпадает с записями.")
            return 0
        count, errors = check_parity(records_dir, write=True)
        if errors:
            for error in errors:
                print(f"ОШИБКА: {error}", file=sys.stderr)
            return 1
        rebuild_indexes()
        print(f"Собрано карточек: {count}; обновлены wiki/_index.json, INDEX.md и словарь.")
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
