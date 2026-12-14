#!/usr/bin/env python3
"""Create a spoiler-aware, entity-linked translator brief for one source chapter.

The brief is a navigation aid built from imported wiki records. It never treats
imported data or staged proposals as verified facts.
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
DEFAULT_CHAPTER_INDEX = ROOT / "chapters" / "zh" / "index.json"
DEFAULT_RECORDS = ROOT / "relations" / "entities"
BODY_KINDS = {"markdown_text", "markdown_list_or_quote", "markdown_table", "html_or_spoiler"}


def chapter_number(path: Path) -> int | None:
    match = re.match(r"^(\d+)", path.stem)
    return int(match.group(1)) if match else None


def markdown_fence(text: str) -> str:
    longest = max((len(match.group(0)) for match in re.finditer(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def chapter_registry_entry(chapter_file: Path, registry: dict[str, Any]) -> dict[str, Any]:
    file_name = chapter_file.name
    entries = registry.get("entries")
    if not isinstance(entries, list):
        raise ValueError("Реестр глав должен содержать список entries")
    entry = next((item for item in entries if isinstance(item, dict) and item.get("file") == file_name), None)
    if entry is None:
        raise ValueError(f"Файл {file_name} отсутствует в реестре глав; возможно, это synopsis или посторонний файл")
    status = entry.get("status")
    if status == "duplicate":
        raise ValueError(f"Глава {file_name} — дубликат {entry.get('duplicate_of')}; подготовьте справку для оригинальной записи")
    if status == "missing_stub":
        raise ValueError(f"Глава {file_name} — заглушка без исходного текста; переводческая справка не создана")
    if status != "ok":
        raise ValueError(f"Статус главы {file_name} не разрешает перевод: {status!r}")
    return entry


def resolve_chapter_number(entry: dict[str, Any], override: int | None = None) -> int:
    if override is not None:
        if override < 0:
            raise ValueError("Номер главы должен быть неотрицательным")
        return override
    value = entry.get("chapter_number_in_title")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return 0


def validate_chapter_source(chapter_file: Path, entry: dict[str, Any]) -> None:
    if not chapter_file.is_file():
        raise FileNotFoundError(f"Не найден исходник главы: {chapter_file}")
    expected = entry.get("sha256_16")
    actual = hashlib.sha256(chapter_file.read_bytes()).hexdigest()[:16]
    if isinstance(expected, str) and expected != actual:
        raise ValueError(f"Хеш {chapter_file.name} не совпадает с реестром глав; обновите или проверьте источник")


def find_future_name_candidates(source: str, lookup: dict[str, Any], entities: dict[str, Any], chapter: int) -> list[dict[str, Any]]:
    import semantic_ast

    all_matches, all_ambiguous = semantic_ast.collect_matches(source, lookup, entities, None)
    grouped: dict[tuple[int, int], set[str]] = {}
    for item in all_matches + all_ambiguous:
        start, end = item.get("start"), item.get("end")
        future_ids: set[str] = set()
        for entity_id in item.get("ids", []):
            metadata = entities.get(entity_id, {})
            try:
                first_chapter = int(metadata.get("first_chapter", 0))
            except (TypeError, ValueError):
                continue
            if first_chapter > chapter:
                future_ids.add(entity_id)
        if future_ids and isinstance(start, int) and isinstance(end, int):
            grouped.setdefault((start, end), set()).update(future_ids)
    return [
        {"start": start, "end": end, "candidate_count": len(ids)}
        for (start, end), ids in sorted(grouped.items())
    ]


def record_is_visible(record: dict[str, Any], chapter: int) -> bool:
    scope = record.get("chapter_scope")
    if not isinstance(scope, dict):
        return False
    known_from = scope.get("known_from_chapter")
    if isinstance(known_from, int) and not isinstance(known_from, bool):
        return known_from <= chapter and known_from > 0
    start, end = scope.get("chapter_from"), scope.get("chapter_to")
    return (
        isinstance(start, int) and not isinstance(start, bool) and start > 0
        and isinstance(end, int) and not isinstance(end, bool) and end > 0
        and end <= chapter
    )


def string_list(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def load_entity_records(entity_id: str, records_dir: Path) -> list[dict[str, Any]]:
    folder = records_dir / entity_id
    result: list[dict[str, Any]] = []
    if not folder.is_dir():
        return result
    for path in sorted(folder.glob("*.jsonl")):
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: некорректный JSON: {exc}") from exc
            if isinstance(record, dict):
                result.append(record)
    return result


def _visible_notes(records: list[dict[str, Any]], chapter: int, include_unscoped: bool):
    visible: list[dict[str, Any]] = []
    withheld_unscoped = 0
    withheld_future = 0
    for record in records:
        if record.get("record_type") not in {"translation_note", "chapter_fact_text", "relation_section_note"}:
            continue
        if record.get("kind") not in BODY_KINDS:
            continue
        text = record.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        if record_is_visible(record, chapter):
            visible.append(record)
            continue
        scope = record.get("chapter_scope") if isinstance(record.get("chapter_scope"), dict) else {}
        has_scope = any(scope.get(key) is not None for key in ("known_from_chapter", "chapter_from", "chapter_to"))
        if has_scope:
            if record.get("record_type") != "relation_section_note":
                withheld_future += 1
        elif include_unscoped and record.get("record_type") == "translation_note":
            visible.append(record)
        elif record.get("record_type") != "relation_section_note":
            withheld_unscoped += 1
    visible.sort(key=lambda item: (item.get("order", 0), item.get("record_id", "")))
    return visible, withheld_unscoped, withheld_future


def select_recent_notes(notes: list[dict[str, Any]], chapter: int, limit: int) -> tuple[list[dict[str, Any]], int]:
    if limit < 1:
        raise ValueError("max_notes_per_entity должен быть положительным")
    if len(notes) <= limit:
        return notes, 0
    current: list[dict[str, Any]] = []
    for record in notes:
        scope = record.get("chapter_scope", {})
        if not isinstance(scope, dict):
            continue
        if scope.get("known_from_chapter") == chapter or (
            scope.get("chapter_from") == chapter and scope.get("chapter_to") == chapter
        ):
            current.append(record)
    current_ids = {record.get("record_id") for record in current}
    other = [record for record in notes if record.get("record_id") not in current_ids]
    other.sort(key=lambda item: (item.get("order", 0), item.get("record_id", "")), reverse=True)
    chosen = current + other[:max(0, limit - len(current))]
    chosen.sort(key=lambda item: (item.get("order", 0), item.get("record_id", "")))
    return chosen, len(notes) - len(chosen)


def _format_note(record: dict[str, Any]) -> list[str]:
    scope = record.get("chapter_scope", {})
    status = record.get("status", "unknown")
    lines = [f"#### `{record.get('record_id', '')}` · `{status}`"]
    if isinstance(scope, dict):
        start, end = scope.get("chapter_from"), scope.get("chapter_to")
        if isinstance(start, int) and isinstance(end, int):
            lines.append(f"Глава(ы) в исходной карточке: `{start}`–`{end}`.")
        elif scope.get("known_from_chapter") is not None:
            lines.append(f"Видимость по метаданным: с главы `{scope['known_from_chapter']}`.")
        elif status == "imported_unreviewed":
            lines.append("Временная область не размечена; возможны спойлеры.")
    text = str(record.get("text", "")).rstrip("\n")
    fence = markdown_fence(text)
    lines.extend(["", fence + "text", text, fence, ""])
    return lines


def build_brief(
    chapter_file: Path,
    index_data: dict[str, Any],
    records_dir: Path = DEFAULT_RECORDS,
    chapter: int | None = None,
    include_unscoped_notes: bool = False,
    max_notes_per_entity: int = 2,
) -> str:
    chapter_file = chapter_file.resolve()
    if not chapter_file.is_file():
        raise FileNotFoundError(f"Не найден исходник главы: {chapter_file}")
    source = chapter_file.read_text(encoding="utf-8")
    number = chapter if chapter is not None else chapter_number(chapter_file)
    if number is None:
        raise ValueError("Не удалось определить номер главы; укажите --chapter-number")
    import semantic_ast  # scripts/ is added by caller and test harness

    entities = index_data.get("entities")
    lookup = index_data.get("zh_lookup")
    if not isinstance(entities, dict) or not isinstance(lookup, dict):
        raise ValueError("wiki index должен содержать entities и zh_lookup")
    matches, ambiguous = semantic_ast.collect_matches(source, lookup, entities, number)
    future_candidates = find_future_name_candidates(source, lookup, entities, number)
    future_ranges = [(item["start"], item["end"]) for item in future_candidates]
    # If a surface also maps to a later-gated entity, don't silently select an
    # earlier card merely because its candidate first_chapter is smaller.
    matches = [item for item in matches if not any(
        item["start"] < end and item["end"] > start for start, end in future_ranges
    )]
    entity_ids = sorted({item["ids"][0] for item in matches})
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    lines = [
        f"# Переводческая справка к главе {number}",
        "",
        f"Источник: `{chapter_file.relative_to(ROOT).as_posix() if chapter_file.is_relative_to(ROOT) else chapter_file}`  ",
        f"SHA-256: `{digest}`  ",
        f"Точные совпадения: **{len(matches)}**, сущностей: **{len(entity_ids)}**, неоднозначных поверхностей: **{len(ambiguous)}**, "
        f"совпадений скрыто как возможные будущие: **{len(future_candidates)}**.",
        "",
        "> Справка построена из импортированной вики и точных совпадений словаря. Метаданные и заметки имеют статус `imported_unreviewed`, если не указано иное. Это не подтверждённые каноном сведения; не используйте как основание для добавления фактов.",
        "> Анти-спойлерный фильтр использует импортированное поле `first_chapter`, которое тоже требует проверки. Непривязанные по главам заметки по умолчанию скрыты.",
        "",
    ]
    if not entity_ids:
        lines.extend(["Совпадений сущностей по текущему словарю не найдено. Это не означает, что в главе нет известных сущностей: возможны отсутствующие алиасы или неразрешённые имена.", ""])
    else:
        lines.extend(["## Сущности, найденные точным поиском", ""])
    for entity_id in entity_ids:
        metadata = entities[entity_id]
        entity_matches = [item for item in matches if item["ids"][0] == entity_id]
        display = metadata.get("ru") or entity_id
        lines.extend([
            f"### {display} · `{entity_id}`",
            "",
            f"- Тип: `{metadata.get('type', 'unknown')}`",
            f"- Китайское имя: `{metadata.get('zh', '')}`",
            f"- Китайские алиасы: {', '.join(f'`{x}`' for x in string_list(metadata.get('zh_aliases'))) or '—'}",
            f"- Русская форма: `{metadata.get('ru', '—')}`",
            f"- Русские алиасы: {', '.join(f'`{x}`' for x in string_list(metadata.get('ru_aliases'))) or '—'}",
            f"- Пиньинь / Палладий: `{metadata.get('pinyin') or '—'}` / `{metadata.get('palladius') or '—'}`",
            f"- `first_chapter` в импортированной вики: `{metadata.get('first_chapter', '—')}`; поле не проверено по оригиналу",
            f"- Карточка: `{metadata.get('path', '—')}`",
            "- Совпадения в главе: " + ", ".join(
                f"`{source[item['start']:item['end']]}` [{item['start']}:{item['end']})" for item in entity_matches
            ),
            "",
        ])
        records = load_entity_records(entity_id, records_dir)
        notes, unscoped_count, future_count = _visible_notes(records, number, include_unscoped_notes)
        notes, omitted_notes = select_recent_notes(notes, number, max_notes_per_entity)
        lines.extend(["#### Справочные заметки, доступные к этой главе", ""])
        if notes:
            if include_unscoped_notes:
                lines.append("> Включены заметки без временной области: они могут содержать спойлеры и требуют ручного просмотра.")
                lines.append("")
            for note in notes:
                lines.extend(_format_note(note))
        else:
            lines.extend(["Нет заметок с явной временной областью, безопасной к этой главе.", ""])
        withheld_relation_notes = sum(
            1 for record in records
            if record.get("record_type") == "relation_section_note"
            and record.get("kind") in BODY_KINDS
            and isinstance(record.get("text"), str) and record.get("text", "").strip()
            and not record_is_visible(record, number)
        )
        lines.extend([
            f"Скрытые из-за неизвестной временной области: заметки `{unscoped_count}`, сведения о регистрах/отношениях `{withheld_relation_notes}`; "
            f"скрытые по временной области (в т. ч. будущие/нулевая глава): `{future_count}`; не показаны из-за лимита: `{omitted_notes}`.",
            "",
        ])

    if future_candidates:
        lines.extend([
            "## Совпадения, скрытые анти-спойлерным фильтром",
            "",
            "> В тексте есть точные совпадения с карточками, у которых импортированное поле `first_chapter` позже текущей главы. Их ID и справочные данные намеренно не раскрыты. Это поле не проверено, поэтому совпадения требуют ручной проверки; здесь не выбирается сущность.",
            "",
        ])
        for item in future_candidates:
            lines.append(
                f"- `{source[item['start']:item['end']]}` [{item['start']}:{item['end']}) — "
                f"скрытых кандидатных карточек: `{item['candidate_count']}`"
            )
        lines.append("")

    if ambiguous:
        lines.extend(["## Неоднозначные совпадения — не разрешены автоматически", ""])
        for item in ambiguous:
            surface = item.get("surface", source[item["start"]:item["end"]])
            targets = ", ".join(f"`{target}`" for target in item.get("ids", []))
            lines.append(f"- `{surface}` [{item['start']}:{item['end']}) → {targets}; `{item.get('reason', 'ambiguous')}`")
        lines.append("")

    lines.extend([
        "## Рекомендации по использованию",
        "",
        "1. Используйте русские формы как справочные варианты, сверяя падеж и контекст предложения.",
        "2. Не выводите родство, владение, статус или мотивы из одного совпадения имени или ссылки.",
        "3. Если правила обращения нужны для этой сцены, проверьте оригинал: неспойлерные отношения не включены, если их временная область неизвестна.",
        "",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Собрать безопасную переводческую справку по одной главе")
    parser.add_argument("chapter", type=Path, help="Исходник главы, например chapters/zh/0001.md")
    parser.add_argument("--chapter-number", type=int, help="Явный номер, например для авторской заметки без номера главы")
    parser.add_argument("--chapter-index", type=Path, default=DEFAULT_CHAPTER_INDEX, help="Реестр глав и статусов источника")
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    parser.add_argument("--output", type=Path, help="Markdown-файл результата; без него печать в stdout")
    parser.add_argument("--include-unscoped-notes", action="store_true", help="Включить непомеченные по главам переводческие заметки (возможны спойлеры)")
    parser.add_argument("--max-notes-per-entity", type=int, default=2, help="Максимум недавних заметок на сущность (заметки самой главы всегда сохраняются)")
    args = parser.parse_args()
    chapter_file = args.chapter if args.chapter.is_absolute() else (ROOT / args.chapter).resolve()
    index_path = args.index if args.index.is_absolute() else (ROOT / args.index).resolve()
    chapter_index_path = args.chapter_index if args.chapter_index.is_absolute() else (ROOT / args.chapter_index).resolve()
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    output = args.output
    if output is not None and not output.is_absolute():
        output = (ROOT / output).resolve()
    try:
        chapter_registry = json.loads(chapter_index_path.read_text(encoding="utf-8"))
        entry = chapter_registry_entry(chapter_file, chapter_registry)
        validate_chapter_source(chapter_file, entry)
        resolved_chapter = resolve_chapter_number(entry, args.chapter_number)
        index_data = json.loads(index_path.read_text(encoding="utf-8"))
        sys.path.insert(0, str(ROOT / "scripts"))
        brief = build_brief(chapter_file, index_data, records_dir, resolved_chapter,
                            args.include_unscoped_notes, args.max_notes_per_entity)
        if output:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(brief, encoding="utf-8")
            print(f"Справка создана: {output}")
        else:
            print(brief, end="")
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
