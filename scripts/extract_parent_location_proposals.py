#!/usr/bin/env python3
"""Stage explicit `parent_location` frontmatter as typed part-of proposals.

This rule copies an existing structured field. It does not infer hierarchy from
prose and does not promote imported data to verified claims.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS = ROOT / ".cache" / "wiki-records"
DEFAULT_OUTPUT = ROOT / "relations" / "staging" / "extractions" / "location-parent-001" / "proposals.jsonl"
PARENT_LINE_RE = re.compile(r"^parent_location\s*:\s*([A-Za-z0-9_.-]+)\s*$")


def extract_parent_proposals(cards: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    types: dict[str, str] = {}
    paths: dict[str, str] = {}
    for card in cards:
        entity_id, source_path = card.get("entity_id"), card.get("source_path")
        if not isinstance(entity_id, str):
            continue
        metadata: dict[str, Any] = {}
        for record in card.get("statements", []):
            if record.get("kind") == "frontmatter" and isinstance(record.get("original_metadata"), dict):
                metadata = record["original_metadata"]
                break
        types[entity_id] = str(metadata.get("type", "unknown"))
        if isinstance(source_path, str):
            paths[entity_id] = source_path

    proposals: list[dict[str, Any]] = []
    counts = {"location_cards": 0, "parent_fields": 0, "proposals": 0, "skipped_unresolved": 0}
    serial = 0
    for card in cards:
        child_id = card.get("entity_id")
        if not isinstance(child_id, str) or types.get(child_id) != "location":
            continue
        counts["location_cards"] += 1
        for record in card.get("statements", []):
            if record.get("kind") != "frontmatter" or not isinstance(record.get("text"), str):
                continue
            raw = record["text"]
            offset = 0
            for line in raw.splitlines(keepends=True):
                match = PARENT_LINE_RE.match(line.rstrip("\r\n"))
                if match:
                    counts["parent_fields"] += 1
                    parent_id = match.group(1)
                    if types.get(parent_id) != "location":
                        counts["skipped_unresolved"] += 1
                    else:
                        serial += 1
                        proposals.append({
                            "proposal_id": f"location-parent-001/{serial:04d}",
                            "kind": "relation",
                            "subject_entity_id": child_id,
                            "predicate": "relation.part_of",
                            "object_entity_id": parent_id,
                            "evidence": [{
                                "source_kind": "wiki_block",
                                "source_record_id": record["record_id"],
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
                                "extractor": "scripts/extract_parent_location_proposals.py",
                                "rule": "explicit parent_location frontmatter on a location entity",
                            },
                            "status": "proposed",
                        })
                offset += len(line)
    counts["proposals"] = len(proposals)
    return proposals, counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Преобразовать явные parent_location-поля в черновые part_of-связи")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--overwrite", action="store_true")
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
        proposals, counts = extract_parent_proposals(cards)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in proposals), encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    print(f"Создано предложений: {counts['proposals']} → {output}")
    print("Строки: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
