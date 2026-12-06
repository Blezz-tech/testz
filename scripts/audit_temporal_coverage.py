#!/usr/bin/env python3
"""Read-only audit of temporal-scope coverage in imported Wiki source blocks.

The report proposes review targets only. It never writes chapter scopes to Wiki.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS = ROOT / ".cache" / "wiki-records"
BODY_KINDS = {"markdown_text", "markdown_list_or_quote", "markdown_table", "html_or_spoiler"}
TRANSLATION_RE = re.compile(r"перевод|реч|translation|voice", re.IGNORECASE)
RELATION_RE = re.compile(r"отношен|регистр|собеседник|relationship", re.IGNORECASE)


def classify_temporal_scope(record: dict[str, Any]) -> str:
    scope = record.get("chapter_scope")
    if not isinstance(scope, dict):
        return "missing_scope_object"
    status = scope.get("temporal_status")
    if status == "spoiler_gate_unparsed":
        return "spoiler_gate_unparsed"

    known_from = scope.get("known_from_chapter")
    start, end = scope.get("chapter_from"), scope.get("chapter_to")
    values = (known_from, start, end)
    if any(
        value is not None
        and (not isinstance(value, int) or isinstance(value, bool) or value < 0)
        for value in values
    ):
        return "invalid_scope_value"
    if any(value == 0 for value in values if value is not None):
        return "zero_chapter_scope"
    if start is not None or end is not None:
        if start is None or end is None or end < start:
            return "incomplete_scope"
        return "scoped"
    if known_from is not None:
        return "scoped"
    return "unscoped"


def record_category(record: dict[str, Any]) -> str:
    section = str(record.get("section", ""))
    if TRANSLATION_RE.search(section):
        return "translation"
    if RELATION_RE.search(section):
        return "relations_and_registers"
    return "other"


def audit_records(cards: list[tuple[Path, dict[str, Any]]]) -> dict[str, Any]:
    totals: Counter[str] = Counter()
    by_category: dict[str, Counter[str]] = {
        name: Counter() for name in ("translation", "relations_and_registers", "other")
    }
    candidates: list[dict[str, Any]] = []
    for _, card in cards:
        entity_id = card.get("entity_id")
        source_path = card.get("source_path")
        for record in card.get("statements", []):
            if not isinstance(record, dict) or record.get("kind") not in BODY_KINDS:
                continue
            state = classify_temporal_scope(record)
            category = record_category(record)
            totals[state] += 1
            by_category[category][state] += 1
            if state not in {"unscoped", "spoiler_gate_unparsed", "incomplete_scope", "invalid_scope_value", "missing_scope_object"}:
                continue
            text = record.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            candidates.append({
                "entity_id": entity_id,
                "source_path": source_path,
                "record_id": record.get("record_id"),
                "section": record.get("section"),
                "category": category,
                "scope_state": state,
                "text": text,
            })
    candidates.sort(key=lambda item: (str(item["category"]), str(item["source_path"]), str(item["record_id"])))
    return {
        "body_records": sum(totals.values()),
        "totals": dict(sorted(totals.items())),
        "by_category": {key: dict(sorted(value.items())) for key, value in by_category.items()},
        "candidates": candidates,
    }


def markdown_fence(text: str) -> str:
    runs = [len(match.group(0)) for match in re.finditer(r"`+", text)]
    return "`" * max(3, max(runs, default=0) + 1)


def render_report(report: dict[str, Any], category: str = "translation", limit: int = 50) -> str:
    lines = [
        "# Аудит временной разметки Wiki",
        "",
        "> Отчёт read-only: он не назначает главы и не меняет канонические карточки. Совпадения в тексте, `first_chapter` и порядок записей сами по себе не доказывают `known_from`.",
        "",
        f"Блоков исходного текста: **{report['body_records']}**.",
        "",
        "## Сводка по временной разметке",
        "",
        "| Статус | Блоков |",
        "|---|---:|",
    ]
    for state, count in report["totals"].items():
        lines.append(f"| `{state}` | {count} |")
    lines.extend(["", "## Сводка по типу раздела", "", "| Разделы | Статус | Блоков |", "|---|---|---:|"])
    for category_name, counts in report["by_category"].items():
        for state, count in counts.items():
            lines.append(f"| `{category_name}` | `{state}` | {count} |")

    chosen = [item for item in report["candidates"] if category == "all" or item["category"] == category]
    lines.extend([
        "",
        f"## Кандидаты на ручную проверку: `{category}`",
        "",
        f"Показано: **{min(len(chosen), limit)}** из **{len(chosen)}**. Поле `scope_state` объясняет, почему блок попал в список; никаких дат-кандидатов инструмент не вычисляет.",
        "",
    ])
    for item in chosen[:limit]:
        lines.extend([
            f"### `{item['record_id']}` · `{item['scope_state']}`",
            "",
            f"Сущность: `{item['entity_id']}`; карточка: `{item['source_path']}`; раздел: `{item.get('section') or '—'}`.",
            "",
        ])
        text = item["text"].rstrip("\n")
        fence = markdown_fence(text)
        lines.extend([fence + "text", text, fence, ""])
    if not chosen:
        lines.append("Кандидатов для выбранной категории нет.\n")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Составить read-only отчёт о временной разметке Wiki")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    parser.add_argument("--category", choices=("translation", "relations_and_registers", "other", "all"), default="translation")
    parser.add_argument("--limit", type=int, default=50, help="Максимум блоков-кандидатов в отчёте")
    parser.add_argument("--output", type=Path, help="Путь отчёта; без него выводится в stdout")
    args = parser.parse_args()
    if args.limit < 1:
        print("--limit должен быть положительным", file=sys.stderr)
        return 2
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import wiki_records  # type: ignore
        report = render_report(audit_records(wiki_records.load_all_records(records_dir)), args.category, args.limit)
        if args.output:
            output = args.output if args.output.is_absolute() else (ROOT / args.output).resolve()
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(report, encoding="utf-8")
            print(f"Отчёт создан: {output}")
        else:
            print(report, end="")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
