#!/usr/bin/env python3
"""Extract conservative ownership *proposals* from explicitly labeled wiki rows.

Only exact owner labels with one resolved character/faction link are emitted.
Ambiguous and temporal/multi-owner rows are skipped. Output is staging data,
never a canonical fact.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS = ROOT / ".cache" / "wiki-records"
DEFAULT_OUTPUT = ROOT / "relations" / "staging" / "extractions" / "artifact-owners-001" / "proposals.jsonl"
LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)]+)\)")
OWNER_LABELS = {"владелец", "кому принадлежит"}
TEMPORAL_OR_TRANSFER_MARKERS = ("→", "->", "затем", "прежн", "бывш", "ранее", "при первом появлении")
ALLOWED_OWNER_TYPES = {"character", "faction"}


def split_table_cells(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped.startswith("|"):
        return []
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    stripped = stripped[1:]
    return [cell.strip() for cell in stripped.split("|")]


def normalize_label(value: str) -> str:
    value = re.sub(r"[*_`\s]+", " ", value).strip().rstrip(":").strip()
    return value.casefold()


def link_entity_ids(value: str, source_path: str, path_to_id: dict[str, str]) -> list[str]:
    ids: list[str] = []
    source_parent = PurePosixPath(source_path).parent
    for _, target in LINK_RE.findall(value):
        target = target.strip()
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        clean = target.split("#", 1)[0]
        if not clean:
            continue
        resolved = PurePosixPath(source_parent, clean)
        stack: list[str] = []
        for part in resolved.parts:
            if part in ("", "."):
                continue
            if part == "..":
                if stack:
                    stack.pop()
                continue
            stack.append(part)
        rel_path = PurePosixPath(*stack).as_posix()
        entity_id = path_to_id.get(rel_path)
        if entity_id:
            ids.append(entity_id)
    return ids


def explicit_owner_rows(cards: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Return staged proposals and counts for transparent skip reporting."""
    path_to_id: dict[str, str] = {}
    metadata_by_id: dict[str, dict[str, Any]] = {}
    for card in cards:
        entity_id = card.get("entity_id")
        source_path = card.get("source_path")
        if isinstance(entity_id, str) and isinstance(source_path, str):
            path_to_id[source_path] = entity_id
        metadata: dict[str, Any] = {}
        for record in card.get("statements", []):
            if record.get("kind") == "frontmatter" and isinstance(record.get("original_metadata"), dict):
                metadata = record["original_metadata"]
        if isinstance(entity_id, str):
            metadata_by_id[entity_id] = metadata

    proposals: list[dict[str, Any]] = []
    counts = {"artifact_cards": 0, "owner_rows_seen": 0, "proposals": 0,
              "skipped_no_link": 0, "skipped_ambiguous": 0, "skipped_unresolved": 0}
    serial = 0

    for card in cards:
        artifact_id = card.get("entity_id")
        artifact_path = card.get("source_path")
        if not isinstance(artifact_id, str) or not isinstance(artifact_path, str):
            continue
        if metadata_by_id.get(artifact_id, {}).get("type") != "artifact":
            continue
        counts["artifact_cards"] += 1

        for record in card.get("statements", []):
            text = record.get("text")
            record_id = record.get("record_id")
            if not isinstance(text, str) or not isinstance(record_id, str):
                continue
            offset = 0
            for line_no, line in enumerate(text.splitlines(keepends=True), 1):
                cells = split_table_cells(line)
                if len(cells) >= 2 and normalize_label(cells[0]) in OWNER_LABELS:
                    counts["owner_rows_seen"] += 1
                    value = cells[1]
                    linked_ids = link_entity_ids(value, artifact_path, path_to_id)
                    marker_text = value.casefold()
                    if any(marker in marker_text for marker in TEMPORAL_OR_TRANSFER_MARKERS) or len(linked_ids) > 1:
                        counts["skipped_ambiguous"] += 1
                    elif not linked_ids:
                        if LINK_RE.search(value):
                            counts["skipped_unresolved"] += 1
                        else:
                            counts["skipped_no_link"] += 1
                    else:
                        owner_id = linked_ids[0]
                        owner_type = metadata_by_id.get(owner_id, {}).get("type")
                        if owner_type not in ALLOWED_OWNER_TYPES:
                            counts["skipped_unresolved"] += 1
                        else:
                            serial += 1
                            proposals.append({
                                "proposal_id": f"artifact-owners-001/{serial:04d}",
                                "kind": "relation",
                                "subject_entity_id": owner_id,
                                "predicate": "relation.owns",
                                "object_entity_id": artifact_id,
                                "evidence": [{
                                    "source_kind": "wiki_block",
                                    "source_record_id": record_id,
                                    "start_offset": offset,
                                    "end_offset": offset + len(line),
                                    "quote": line,
                                }],
                                "temporal_scope": {
                                    "valid_from_chapter": None,
                                    "valid_to_chapter": None,
                                    "known_from_chapter": None,
                                },
                                "provenance": {
                                    "method": "rule",
                                    "extractor": "scripts/extract_owner_proposals.py",
                                    "rule": "exact owner-label cell + one resolved character/faction link",
                                },
                                "status": "proposed",
                            })
                offset += len(line)

    counts["proposals"] = len(proposals)
    return proposals, counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Выделить кандидаты владения из явно помеченных таблиц артефактов")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--overwrite", action="store_true", help="Перезаписать существующий файл предложений")
    args = parser.parse_args()
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    output = args.output if args.output.is_absolute() else (ROOT / args.output).resolve()
    if output.exists() and not args.overwrite:
        print(f"Файл уже существует (для перезаписи укажите --overwrite): {output}", file=sys.stderr)
        return 2
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import wiki_records  # type: ignore

        cards = [card for _, card in wiki_records.load_all_records(records_dir)]
        proposals, counts = explicit_owner_rows(cards)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in proposals), encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    print(f"Создано предложений: {counts['proposals']} → {output}")
    print("Строки: " + ", ".join(f"{name}={count}" for name, count in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
