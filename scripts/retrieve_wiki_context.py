#!/usr/bin/env python3
"""Deterministic, spoiler-aware lexical retrieval of exact Wiki source blocks.

This tool ranks source fragments only. It does not infer or promote facts.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS = ROOT / ".cache" / "wiki-records"
BODY_KINDS = {"markdown_text", "markdown_list_or_quote", "markdown_table", "html_or_spoiler"}
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)


def _query_terms(query: str) -> set[str]:
    normalized = query.casefold()
    terms: set[str] = set()
    for run in CJK_RE.findall(normalized):
        if len(run) == 1:
            terms.add(run)
        else:
            terms.update(run[i:i + 2] for i in range(len(run) - 1))
    terms.update(token for token in WORD_RE.findall(normalized) if len(token) >= 2)
    return terms


def record_visibility(
    record: dict[str, Any], chapter: int, include_unscoped: bool = False
) -> str | None:
    scope = record.get("chapter_scope")
    if not isinstance(scope, dict) or scope.get("temporal_status") == "spoiler_gate_unparsed":
        return None

    known_from = scope.get("known_from_chapter")
    start, end = scope.get("chapter_from"), scope.get("chapter_to")
    for value in (known_from, start, end):
        if value is not None and (
            not isinstance(value, int) or isinstance(value, bool) or value < 0
        ):
            return None

    has_chapter_range = start is not None or end is not None
    if has_chapter_range:
        if start is None or end is None or start <= 0 or end <= 0 or end < start or end > chapter:
            return None
    if known_from is not None:
        if known_from <= 0 or known_from > chapter:
            return None
        if has_chapter_range:
            return f"known_from_chapter={known_from}; главы {start}–{end}"
        return f"known_from_chapter={known_from}"
    if has_chapter_range:
        return f"главы {start}–{end}"

    # Unscoped source blocks are deliberately opt-in: they may contain later
    # plot details despite having no machine-readable spoiler boundary.
    if include_unscoped and scope.get("temporal_status") in {None, "unclassified"}:
        return "неразмеченный фрагмент (включён вручную)"
    return None


def record_is_safe(record: dict[str, Any], chapter: int, include_unscoped: bool = False) -> bool:
    return record_visibility(record, chapter, include_unscoped) is not None


def _entity_aliases(cards: list[tuple[Path, dict[str, Any]]]) -> dict[str, set[str]]:
    aliases: dict[str, set[str]] = {}
    for _, card in cards:
        entity_id = card.get("entity_id")
        if not isinstance(entity_id, str):
            continue
        metadata: dict[str, Any] = {}
        for record in card.get("statements", []):
            if record.get("kind") == "frontmatter":
                candidate = record.get("original_metadata")
                if isinstance(candidate, dict):
                    metadata = candidate
                break
        values: set[str] = {entity_id}
        for field in ("zh", "ru", "pinyin", "palladius", "zh_aliases", "ru_aliases"):
            raw = metadata.get(field)
            if isinstance(raw, str):
                if field == "zh":
                    # Wiki frontmatter sometimes encodes alternate Chinese names
                    # as `canonical / alias`; resolve each independently.
                    values.update(part.strip() for part in re.split(r"\s*/\s*", raw))
                else:
                    values.add(raw.strip())
            elif isinstance(raw, list):
                values.update(item.strip() for item in raw if isinstance(item, str))
        aliases[entity_id] = {value.casefold() for value in values if len(value.strip()) >= 2}
    return aliases


def _alias_in_text(alias: str, text: str) -> bool:
    if CJK_RE.search(alias):
        return alias in text.casefold()
    if len(alias.strip()) < 3:
        return False
    return re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", text, flags=re.IGNORECASE) is not None


def _query_entity_ids(query: str, aliases_by_id: dict[str, set[str]]) -> set[str]:
    return {
        entity_id for entity_id, aliases in aliases_by_id.items()
        if any(_alias_in_text(alias, query) for alias in aliases)
    }


def _rank_record(text: str, query: str, terms: set[str]) -> tuple[int, list[str]]:
    normalized = text.casefold()
    matched = sorted(term for term in terms if term in normalized)
    if not matched:
        return 0, []
    score = len(matched)
    if query.casefold() in normalized:
        score += 8
    return score, matched


def search_records(
    cards: list[tuple[Path, dict[str, Any]]],
    query: str,
    chapter: int,
    limit: int = 5,
    include_unscoped: bool = False,
) -> list[dict[str, Any]]:
    if not query.strip():
        raise ValueError("поисковый запрос не должен быть пустым")
    if not isinstance(chapter, int) or isinstance(chapter, bool) or chapter < 0:
        raise ValueError("номер главы должен быть неотрицательным целым числом")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit должен быть положительным целым числом")

    terms = _query_terms(query)
    aliases_by_id = _entity_aliases(cards)
    entity_ids = _query_entity_ids(query, aliases_by_id)
    results: list[dict[str, Any]] = []
    for _, card in cards:
        source_path = card.get("source_path")
        if not isinstance(source_path, str):
            continue
        for record in card.get("statements", []):
            if not isinstance(record, dict) or record.get("kind") not in BODY_KINDS:
                continue
            text = record.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            visibility = record_visibility(record, chapter, include_unscoped)
            if visibility is None:
                continue
            score, matched_terms = _rank_record(text, query.strip(), terms)
            if not score:
                continue

            entity_relevance = None
            if entity_ids:
                owner_id = card.get("entity_id")
                linked_ids = {
                    link.get("target_entity_id")
                    for link in record.get("links", [])
                    if isinstance(link, dict) and isinstance(link.get("target_entity_id"), str)
                }
                text_alias_matches = {
                    entity_id for entity_id in entity_ids
                    if any(_alias_in_text(alias, text) for alias in aliases_by_id.get(entity_id, set()))
                }
                if owner_id in entity_ids:
                    entity_relevance = "entity_card"
                    score += 8
                elif linked_ids & entity_ids:
                    entity_relevance = "linked_entity"
                    score += 5
                elif text_alias_matches:
                    entity_relevance = "entity_alias_in_text"
                    score += 4
                else:
                    continue

            scope = record.get("chapter_scope")
            scope_status = scope.get("temporal_status") if isinstance(scope, dict) else None
            results.append({
                "score": score,
                "matched_terms": matched_terms,
                "temporal_scope_basis": scope_status or "unknown_or_unclassified",
                "entity_relevance": entity_relevance,
                "matched_entity_ids": sorted(entity_ids),
                "source_path": source_path,
                "record_id": record.get("record_id"),
                "section": record.get("section"),
                "chapter_scope": record.get("chapter_scope"),
                "temporal_visibility": visibility,
                "status": record.get("status", "imported_unreviewed"),
                "text": text,
            })
    results.sort(key=lambda item: (-item["score"], item["source_path"], str(item["record_id"])))
    return results[:limit]


def markdown_fence(text: str) -> str:
    runs = [len(match.group(0)) for match in re.finditer(r"`+", text)]
    return "`" * max(3, max(runs, default=0) + 1)


def render_results(query: str, chapter: int, results: list[dict[str, Any]], include_unscoped: bool) -> str:
    lines = [
        f"# Фрагменты Wiki по запросу: {query}",
        "",
        f"Глава для spoiler-фильтра: **{chapter}**. Найдено: **{len(results)}**.",
        "",
        "> Это лексический поиск по исходным блокам Wiki, а не вывод фактов. Цитаты приведены без пересказа; статус импортированных данных — `imported_unreviewed`, если карточкой не задан иной.",
        "> Временные метки из импортированной Wiki используются только как предварительный spoiler-фильтр; они не сверены здесь с оригиналом и не доказывают первое появление или момент знания читателя.",
        "> Проверяйте фрагмент в указанной карточке и сверяйте оригинал. Совпадение слов не доказывает отношение или причинность.",
        "",
    ]
    if include_unscoped:
        lines.extend([
            "> ВНИМАНИЕ: включены временно неразмеченные фрагменты; они могут содержать спойлеры. Проверяйте каждый результат вручную.",
            "",
        ])
    resolved_entities = sorted({
        entity_id for item in results for entity_id in item.get("matched_entity_ids", [])
    })
    if resolved_entities:
        lines.extend([f"Распознанные ID сущностей в запросе: {', '.join(f'`{item}`' for item in resolved_entities)}.", ""])
    if not results:
        lines.extend(["Безопасных совпадающих фрагментов не найдено. Это не доказывает отсутствие сведений: источники без временной разметки скрыты по умолчанию.", ""])
        return "\n".join(lines)

    for rank, item in enumerate(results, start=1):
        lines.extend([
            f"## {rank}. `{item['record_id']}` · эвристический балл `{item['score']}`",
            "",
            f"Источник: `{item['source_path']}`; раздел: `{item.get('section') or '—'}`; статус: `{item['status']}`.",
            f"Временная разметка для фильтра: `{item['temporal_visibility']}`; основание в Wiki: `{item['temporal_scope_basis']}` (непроверенная подсказка).",
            *([f"Связь с сущностью: `{item['entity_relevance']}`."] if item.get("entity_relevance") else []),
            f"Совпавшие поисковые элементы: {', '.join(f'`{term}`' for term in item['matched_terms'])}.",
            "",
        ])
        text = item["text"].rstrip("\n")
        fence = markdown_fence(text)
        lines.extend([fence + "text", text, fence, ""])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Найти точные spoiler-aware фрагменты в Wiki")
    parser.add_argument("query", help="Китайские имена/термины или слова из Wiki")
    parser.add_argument("--chapter", type=int, required=True, help="Глава, для которой применяется фильтр спойлеров")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS, help="Кэш wiki_records (по умолчанию строится из wiki/)")
    parser.add_argument("--limit", type=int, default=5, help="Максимум результатов")
    parser.add_argument("--include-unscoped", action="store_true", help="Явно включить неразмеченные по времени фрагменты (возможны спойлеры)")
    args = parser.parse_args()
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import wiki_records  # type: ignore
        cards = wiki_records.load_all_records(records_dir)
        results = search_records(cards, args.query, args.chapter, args.limit, args.include_unscoped)
        print(render_results(args.query, args.chapter, results, args.include_unscoped), end="")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
