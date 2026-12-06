#!/usr/bin/env python3
"""Validate Markdown Wiki sources and build disposable machine-readable indexes.

Markdown files in ``wiki/`` are authoritative. The structured entity bundles are
reproducible local cache materialized from those pages for extraction and
validation tools; they must never be edited as a second content source.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS = ROOT / ".cache" / "wiki-records"
ENTITY_ATTRIBUTE_FIELDS = {"ru", "pinyin", "palladius"}
ALIAS_FIELDS = {"zh_aliases", "ru_aliases"}
TRANSLATION_SECTION_RE = re.compile(r"перевод|речев|translation|voice", re.IGNORECASE)
RELATION_SECTION_RE = re.compile(r"отношен|регистр|собеседник|relationship", re.IGNORECASE)
FACT_SECTION_RE = re.compile(r"хронолог|истори[яи]|timeline", re.IGNORECASE)
DATA_FILES = ("aliases.jsonl", "translation.jsonl", "facts.jsonl", "relations.jsonl", "content.jsonl")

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
    """Split into lossless semantic blocks, including one Markdown table row per record."""
    if not body:
        return []
    lines = body.splitlines(keepends=True)
    parts: list[str] = []
    paragraph = ""
    blanks = ""

    def flush_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            parts.append(paragraph)
            paragraph = ""

    for line in lines:
        if not line.strip():
            flush_paragraph()
            blanks += line
            continue
        if blanks:
            parts.append(blanks)
            blanks = ""
        stripped = line.strip()
        if stripped.startswith("|"):
            flush_paragraph()
            parts.append(line)
        elif (HEADING_RE.match(stripped) or stripped.startswith("<details")
              or stripped.startswith("</details")
              or re.match(r"^(?:[-*+]\s|\d+[.)]\s|>\s)", stripped)):
            flush_paragraph()
            parts.append(line)
        else:
            paragraph += line
    flush_paragraph()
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
        "record_id": f"wiki/{entity_id}/frontmatter/0001",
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
            "record_id": f"wiki/{entity_id}/attribute/{slugify(str(key))}",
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
            "record_id": f"wiki/{entity_id}/content/{order:05d}",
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

def classify_storage(statement: dict[str, Any]) -> str:
    section = str(statement.get("section", ""))
    scope = statement.get("chapter_scope", {})
    if RELATION_SECTION_RE.search(section):
        return "relations.jsonl"
    if TRANSLATION_SECTION_RE.search(section):
        return "translation.jsonl"
    if FACT_SECTION_RE.search(section) or scope.get("temporal_status") in {
        "explicit_chapter_heading", "spoiler_gated", "spoiler_gate_unparsed"
    }:
        return "facts.jsonl"
    return "content.jsonl"


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    if records:
        path.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
                        encoding="utf-8")


def write_entity_bundle(records_dir: Path, card: dict[str, Any]) -> None:
    entity_id = card["entity_id"]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", entity_id):
        raise ValueError(f"Недопустимый entity_id для пути: {entity_id!r}")
    folder = records_dir / entity_id
    folder.mkdir(parents=True, exist_ok=True)
    statements = sorted(card["statements"], key=lambda item: item["order"])
    header = statements[0]
    if header.get("kind") != "frontmatter":
        raise ValueError(f"{entity_id}: нет исходного frontmatter")

    base_metadata: dict[str, Any] = {}
    aliases: list[dict[str, Any]] = []
    translations: list[dict[str, Any]] = []
    field_order: dict[str, int] = {}
    alias_fields: list[str] = []
    for statement in statements:
        if statement.get("kind") != "entity_attribute":
            continue
        field = statement["field"]
        value = statement.get("value")
        original_order = int(statement["order"]) - 1
        field_order[field] = original_order
        if field in ALIAS_FIELDS:
            alias_fields.append(field)
            values = value if isinstance(value, list) else [value]
            for alias_order, alias in enumerate(values):
                aliases.append({
                    "record_id": f"wiki/{entity_id}/alias/{slugify(field)}/{alias_order:04d}",
                    "subject": entity_id,
                    "field": field,
                    "language": "zh" if field == "zh_aliases" else "ru",
                    "value": alias,
                    "order": alias_order,
                    "frontmatter_order": original_order,
                    "status": "imported_unreviewed",
                })
        elif field in ENTITY_ATTRIBUTE_FIELDS:
            translations.append({
                "record_id": f"wiki/{entity_id}/translation/metadata/{slugify(field)}",
                "subject": entity_id,
                "kind": "frontmatter_attribute",
                "field": field,
                "value": value,
                "order": original_order,
                "status": "imported_unreviewed",
            })
        else:
            base_metadata[field] = value

    body_records: dict[str, list[dict[str, Any]]] = {name: [] for name in DATA_FILES}
    for statement in statements:
        if statement.get("kind") in {"frontmatter", "entity_attribute"}:
            continue
        filename = classify_storage(statement)
        # Storage is per entity, so subject is implicit in the directory. Keep
        # record_id stable and explicit target IDs in extracted wiki links.
        body_records[filename].append({key: value for key, value in statement.items() if key != "subject"})
        if filename == "translation.jsonl":
            body_records[filename][-1]["record_type"] = "translation_note"
        elif filename == "relations.jsonl":
            body_records[filename][-1]["record_type"] = "relation_section_note"
        elif filename == "facts.jsonl":
            body_records[filename][-1]["record_type"] = "chapter_fact_text"
        else:
            body_records[filename][-1]["record_type"] = "content_block"

    entity_doc = {
        "schema": "wiki-entity-record/v3",
        "entity_id": entity_id,
        "source_path": card["source_path"],
        "imported_source_sha256": card["source_sha256"],
        "frontmatter_raw": header["text"],
        "frontmatter_field_order": field_order,
        "alias_fields": sorted(set(alias_fields)),
        "metadata": base_metadata,
        "status": "imported_unreviewed",
    }
    (folder / "entity.json").write_text(
        json.dumps(entity_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_jsonl(folder / "aliases.jsonl", aliases)
    # Translation fields and body notes share the file but remain different
    # record types, so the renderer and retrieval layer can treat them apart.
    write_jsonl(folder / "translation.jsonl", translations + body_records["translation.jsonl"])
    for filename in ("facts.jsonl", "relations.jsonl", "content.jsonl"):
        write_jsonl(folder / filename, body_records[filename])


def import_cards(records_dir: Path, overwrite: bool = False) -> tuple[int, list[str]]:
    wiki_tool = load_wiki_tool()
    files = wiki_tool.iter_entity_files()
    if records_dir.exists() and any(records_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"{records_dir} уже содержит данные; для повторного импорта укажите --overwrite")
    if overwrite and records_dir.exists():
        shutil.rmtree(records_dir)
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
            write_entity_bundle(records_dir, card)
        except (ValueError, OSError, TypeError, KeyError) as exc:
            errors.append(f"{path}: {exc}")
    return len(files) - len(errors), errors


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_number}: некорректный JSONL: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError(f"{path}:{line_number}: запись должна быть JSON-объектом")
        records.append(record)
    return records


def load_entity_bundle(folder: Path) -> dict[str, Any]:
    entity_path = folder / "entity.json"
    entity = read_records(entity_path)
    entity_id = entity.get("entity_id")
    if entity.get("schema") != "wiki-entity-record/v3" or not isinstance(entity_id, str):
        raise ValueError(f"{entity_path}: неверная схема или нет entity_id")
    metadata = dict(entity.get("metadata", {}))
    statements: list[dict[str, Any]] = []
    wiki_tool = load_wiki_tool()
    original_metadata, _ = wiki_tool.parse_frontmatter(entity["frontmatter_raw"], Path(entity["source_path"]))
    header_statement = {
        "record_id": f"wiki/{entity_id}/frontmatter/0001",
        "subject": entity_id,
        "predicate": "wiki.frontmatter",
        "kind": "frontmatter",
        "original_metadata": original_metadata,
        "section": "frontmatter",
        "order": 0,
        "text": entity["frontmatter_raw"],
    }
    statements.append(header_statement)
    seen_fields: set[str] = set()

    alias_records = read_jsonl(folder / "aliases.jsonl")
    aliases_by_field: dict[str, list[dict[str, Any]]] = {}
    for record in alias_records:
        if record.get("subject") != entity_id:
            raise ValueError(f"{folder}: alias с чужим subject")
        aliases_by_field.setdefault(str(record.get("field")), []).append(record)
    for field in entity.get("alias_fields", []):
        records = sorted(aliases_by_field.get(field, []), key=lambda item: int(item.get("order", 0)))
        metadata[field] = [record["value"] for record in records]

    translation_records = read_jsonl(folder / "translation.jsonl")
    for record in translation_records:
        if record.get("subject", entity_id) != entity_id:
            raise ValueError(f"{folder}: translation запись с чужим subject")
        if record.get("kind") == "frontmatter_attribute":
            field = str(record["field"])
            if field in seen_fields:
                raise ValueError(f"{folder}: повтор frontmatter-поля {field}")
            seen_fields.add(field)
            metadata[field] = record.get("value")
            statements.append({
                "record_id": record["record_id"], "subject": entity_id,
                "predicate": f"entity.attribute.{slugify(field)}", "kind": "entity_attribute",
                "field": field, "value": record.get("value"),
                "order": int(record["order"]) + 1,
                "chapter_scope": {"status": "not_applicable"},
                "text": f"{field}: {json.dumps(record.get('value'), ensure_ascii=False)}",
            })
        else:
            statement = {key: value for key, value in record.items() if key != "record_type"}
            statement["subject"] = entity_id
            statements.append(statement)

    # Restore original frontmatter order for fields moved to typed files.
    field_order = entity.get("frontmatter_field_order", {})
    for field, value in metadata.items():
        if field in seen_fields or field in entity.get("alias_fields", []):
            continue
        statements.append({
            "record_id": f"wiki/{entity_id}/attribute/{slugify(field)}",
            "subject": entity_id, "predicate": f"entity.attribute.{slugify(field)}",
            "kind": "entity_attribute", "field": field, "value": value,
            "order": int(field_order.get(field, len(field_order))) + 1,
            "chapter_scope": {"status": "not_applicable"},
            "text": f"{field}: {json.dumps(value, ensure_ascii=False)}",
        })
    # Alias fields are attribute statements too; the list value is reconstructed
    # from the alias ledger and retains its original YAML position.
    for field in entity.get("alias_fields", []):
        statements.append({
            "record_id": f"wiki/{entity_id}/attribute/{slugify(field)}",
            "subject": entity_id, "predicate": f"entity.attribute.{slugify(field)}",
            "kind": "entity_attribute", "field": field, "value": metadata[field],
            "order": int(field_order.get(field, len(field_order))) + 1,
            "chapter_scope": {"status": "not_applicable"},
            "text": f"{field}: {json.dumps(metadata[field], ensure_ascii=False)}",
        })

    for filename in ("facts.jsonl", "relations.jsonl", "content.jsonl"):
        for record in read_jsonl(folder / filename):
            if record.get("subject", entity_id) != entity_id:
                raise ValueError(f"{folder}: запись в {filename} с чужим subject")
            statement = {key: value for key, value in record.items() if key != "record_type"}
            statement["subject"] = entity_id
            statements.append(statement)

    # Sort and re-number after combining typed files. The original `order` is
    # stable across files and is what ensures exact page rendering.
    statements.sort(key=lambda item: int(item.get("order", 0)))
    return {
        "schema": "wiki-knowledge-records/v1",
        "entity_id": entity_id,
        "source_path": entity["source_path"],
        "statements": statements,
    }


def _default_cache_is_current() -> bool:
    wiki_tool = load_wiki_tool()
    source_files = {str(path.resolve().relative_to(ROOT)) for path in wiki_tool.iter_entity_files()}
    entity_files = list(DEFAULT_RECORDS.glob("*/entity.json")) if DEFAULT_RECORDS.is_dir() else []
    if len(entity_files) != len(source_files):
        return False
    for entity_path in entity_files:
        try:
            entity = read_records(entity_path)
            rel_path = entity.get("source_path")
            if entity.get("schema") != "wiki-entity-record/v3" or rel_path not in source_files:
                return False
            source_path = ROOT / rel_path
            if not source_path.is_file() or hashlib.sha256(source_path.read_bytes()).hexdigest() != entity.get("imported_source_sha256"):
                return False
        except (OSError, ValueError, TypeError):
            return False
    return bool(source_files)


def load_all_records(records_dir: Path) -> list[tuple[Path, dict[str, Any]]]:
    if records_dir.resolve() == DEFAULT_RECORDS.resolve():
        lock_path = ROOT / ".cache" / "wiki-records.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("w", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            if not _default_cache_is_current():
                count, errors = import_cards(DEFAULT_RECORDS, overwrite=True)
                if errors:
                    raise ValueError("Не удалось построить индекс из wiki/: " + "; ".join(errors[:10]))
                if count == 0:
                    raise ValueError("В wiki/ нет карточек для построения индекса")
            return _load_records_from_dir(records_dir)
    return _load_records_from_dir(records_dir)


def _load_records_from_dir(records_dir: Path) -> list[tuple[Path, dict[str, Any]]]:
    if not records_dir.is_dir():
        raise FileNotFoundError(f"Нет каталога записей {records_dir}; сначала выполните import")
    folders = sorted(path.parent for path in records_dir.glob("*/entity.json"))
    if not folders:
        raise ValueError(f"В каталоге нет entity.json: {records_dir}")
    result: list[tuple[Path, dict[str, Any]]] = []
    seen: set[str] = set()
    all_record_ids: set[str] = set()
    for folder in folders:
        card = load_entity_bundle(folder)
        entity_id = card["entity_id"]
        if entity_id in seen:
            raise ValueError(f"Повтор entity_id: {entity_id}")
        seen.add(entity_id)
        for statement in card["statements"]:
            record_id = statement.get("record_id")
            if record_id in all_record_ids:
                raise ValueError(f"Повтор record_id: {record_id}")
            all_record_ids.add(record_id)
        if folder.name != entity_id:
            raise ValueError(f"{folder}: имя каталога должно совпадать с entity_id={entity_id}")
        render_card(card)
        result.append((folder / "entity.json", card))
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
    parser = argparse.ArgumentParser(description="Проверка канонических Markdown-карточек и создание временного индекса")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS, help="Каталог временного индекса (по умолчанию .cache/wiki-records)")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import", help="Создать машинный индекс из текущих карточек wiki/")
    imp.add_argument("--overwrite", action="store_true", help="Пересоздать временный индекс")
    sub.add_parser("check", help="Проверить, что карточки wiki/ корректны и полны")
    sub.add_parser("build", help="Проверить карточки и обновить производные индексы")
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
            print(f"Проверено: {count} карточек Markdown в wiki/; временный индекс успешно пересобран.")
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
