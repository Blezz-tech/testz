#!/usr/bin/env python3
"""Stage explicit `first_chapter` frontmatter values as appearance candidates.

The imported field is copied verbatim into a proposal. It is not checked against
the novel, and the resulting claims must not be treated as verified facts.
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
DEFAULT_OUTPUT = ROOT / "relations" / "staging" / "extractions" / "first-chapter-001" / "proposals.jsonl"
FIELD_RE = re.compile(r"^first_chapter\s*:\s*(\d+)\s*$")


def extract_first_chapter_proposals(cards: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    proposals: list[dict[str, Any]] = []
    counts = {"cards": len(cards), "first_chapter_fields": 0, "proposals": 0, "skipped_malformed": 0}
    for card in cards:
        entity_id = card.get("entity_id")
        if not isinstance(entity_id, str):
            continue
        for record in card.get("statements", []):
            if record.get("kind") != "frontmatter" or not isinstance(record.get("text"), str):
                continue
            metadata = record.get("original_metadata")
            if not isinstance(metadata, dict) or "first_chapter" not in metadata:
                continue
            raw = record["text"]
            lines = raw.splitlines(keepends=True)
            matches: list[tuple[int, int, int]] = []
            offset = 0
            for line in lines:
                match = FIELD_RE.match(line.rstrip("\r\n"))
                if match:
                    matches.append((offset, offset + len(line), int(match.group(1))))
                offset += len(line)
            counts["first_chapter_fields"] += 1
            value = metadata["first_chapter"]
            if (not isinstance(value, int) or isinstance(value, bool) or len(matches) != 1
                    or matches[0][2] != value):
                counts["skipped_malformed"] += 1
                continue
            start, end, _ = matches[0]
            quote = raw[start:end]
            proposals.append({
                "proposal_id": f"first-chapter-001/{len(proposals) + 1:04d}",
                "kind": "fact",
                "subject_entity_id": entity_id,
                "predicate": "fact.first_appearance_chapter",
                "value": value,
                "evidence": [{
                    "source_kind": "wiki_block",
                    "source_record_id": record["record_id"],
                    "start_offset": start,
                    "end_offset": end,
                    "quote": quote,
                }],
                "temporal_scope": {
                    "valid_from_chapter": None,
                    "valid_to_chapter": None,
                    "known_from_chapter": None,
                },
                "provenance": {
                    "method": "rule",
                    "extractor": "scripts/extract_first_chapter_proposals.py",
                    "rule": "copy an explicit integer first_chapter frontmatter field",
                    "note": "Imported wiki metadata only; not checked against the novel.",
                },
                "status": "proposed",
            })
    counts["proposals"] = len(proposals)
    return proposals, counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Создать черновые предложения из явного first_chapter в frontmatter")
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
        proposals, counts = extract_first_chapter_proposals(cards)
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
