#!/usr/bin/env python3
"""Build one human-review Markdown page per staged typed claim proposal.

Pages are disposable review views. They never update proposal status or canonical
entity records; any decision must be made in the JSONL and checked separately.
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
DEFAULT_PREDICATES = ROOT / "relations" / "schema" / "predicate_registry.json"


def safe_fence(text: str) -> str:
    """Return a Markdown code fence longer than any run in the quoted source."""
    longest = max((len(match.group(0)) for match in re.finditer(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def render_page(proposal: dict[str, Any], source_text: dict[str, str]) -> str:
    proposal_id = proposal["proposal_id"]
    subject = proposal.get("subject_entity_id", "")
    predicate = proposal.get("predicate", "")
    if proposal.get("kind") == "fact":
        claim = f"`{subject}` — `{predicate}` = `{json.dumps(proposal.get('value'), ensure_ascii=False)}`"
    else:
        claim = f"`{subject}` — `{predicate}` → `{proposal.get('object_entity_id', '')}`"

    lines = [
        f"# Проверка предложения `{proposal_id}`",
        "",
        "> Эта страница сгенерирована из staging и не подтверждает утверждение.",
        "> Статус меняется только в JSONL после сверки с первоисточником.",
        "",
        f"- **Статус:** `{proposal.get('status', 'unknown')}`",
        f"- **Кандидат:** {claim}",
        "- **Временная область:** не интерпретируется этой страницей; см. JSONL.",
        "",
        "## Цитаты-основания предложения",
        "",
    ]
    evidence = proposal.get("evidence", [])
    for number, item in enumerate(evidence, 1):
        if not isinstance(item, dict):
            continue
        lines.extend([
            f"### Источник {number}: `{item.get('source_kind', 'unknown')}`",
            "",
        ])
        if item.get("source_kind") == "wiki_block":
            lines.extend([
                f"- Record: `{item.get('source_record_id', '')}`",
                f"- Offset: `[{item.get('start_offset')}, {item.get('end_offset')})`",
            ])
        elif item.get("source_kind") == "chapter":
            lines.extend([
                f"- Chapter file: `{item.get('source_path', '')}`",
                f"- Offset: `[{item.get('start_offset')}, {item.get('end_offset')})`",
            ])
        quote = item.get("quote", "")
        fence = safe_fence(quote)
        lines.extend(["", fence + "text", quote.rstrip("\n"), fence, ""])

    review_search = proposal.get("review_context_search")
    if isinstance(review_search, dict):
        lines.extend([
            "## Лексические подсказки",
            "",
            "> Совпадение имени — только навигационная подсказка, не доказательство утверждения.",
            "",
            f"Метод: `{review_search.get('method', 'unknown')}`; результат: `{review_search.get('finding', 'unknown')}`; "
            f"кандидатная глава: `{review_search.get('candidate_chapter')}`; "
            f"самое раннее лексическое совпадение: `{review_search.get('earliest_lexical_match_chapter')}`.",
            "",
        ])
        for context in proposal.get("review_contexts", []):
            if not isinstance(context, dict):
                continue
            lines.extend([
                f"Контекст: `{context.get('source_path', '')}`; offset `[{context.get('start_offset')}, {context.get('end_offset')})`; "
                f"совпавший термин `{context.get('matched_subject_term', '')}`; SHA-256 `{context.get('source_sha256', '')}`.",
                "",
            ])
            quote = context.get("quote", "")
            fence = safe_fence(quote)
            lines.extend([fence + "text", quote.rstrip("\\n"), fence, ""])

    lines.extend([
        "## Сверка с первоисточником",
        "",
        "- [ ] Найти соответствующий фрагмент в китайском оригинале.",
        "- [ ] Убедиться, что цитата подтверждает именно этот предикат и субъект.",
        "- [ ] Проверить главу и временные/идентификационные неоднозначности.",
        "",
        "**Решение рецензента:** pending",
        "**Глава оригинала:** не указана",
        "**Цитата оригинала:** не указана",
        "",
        "После проверки обновите предложение в `proposals.jsonl`; эта Markdown-страница — производная копия.",
        "",
    ])
    return "\n".join(lines)


def build_pages(proposals: list[dict[str, Any]], source_text: dict[str, str], output_dir: Path,
                overwrite: bool = False) -> int:
    page_paths = [output_dir / f"{index:04d}.md" for index in range(1, len(proposals) + 1)]
    all_paths = page_paths + [output_dir / "README.md"]
    existing = [path for path in all_paths if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(f"Файлы уже существуют; для перезаписи укажите --overwrite: {existing[0]}")
    output_dir.mkdir(parents=True, exist_ok=True)
    index_lines = [
        "# Очередь ручной проверки предложений",
        "",
        f"Всего предложений: **{len(proposals)}**. Все статусы отражают JSONL; генерация не подтверждает claims.",
        "",
    ]
    for number, (proposal, path) in enumerate(zip(proposals, page_paths), 1):
        path.write_text(render_page(proposal, source_text), encoding="utf-8")
        index_lines.append(
            f"{number}. [{proposal['proposal_id']}]({path.name}) — "
            f"`{proposal.get('subject_entity_id', '')}` / `{proposal.get('predicate', '')}` — "
            f"`{proposal.get('status', 'unknown')}`"
        )
    (output_dir / "README.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")
    return len(proposals)


def main() -> int:
    parser = argparse.ArgumentParser(description="Создать Markdown-страницу ручной проверки для каждого предложения")
    parser.add_argument("proposal_file", type=Path, help="JSONL-файл предложений")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    parser.add_argument("--predicates", type=Path, default=DEFAULT_PREDICATES)
    parser.add_argument("--output-dir", type=Path, help="Каталог страниц (по умолчанию рядом с proposals.jsonl)")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    proposal_file = args.proposal_file if args.proposal_file.is_absolute() else (ROOT / args.proposal_file).resolve()
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    predicates_path = args.predicates if args.predicates.is_absolute() else (ROOT / args.predicates).resolve()
    output_dir = args.output_dir
    if output_dir is None:
        output_dir = proposal_file.parent / "review-pages"
    elif not output_dir.is_absolute():
        output_dir = (ROOT / output_dir).resolve()
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import typed_claims  # type: ignore

        entity_types, source_text = typed_claims.load_entity_and_source_indexes(records_dir)
        predicates = typed_claims.load_registry(predicates_path)
        errors = typed_claims.check_file(proposal_file, entity_types, predicates, source_text)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        proposals = [json.loads(line) for line in proposal_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        count = build_pages(proposals, source_text, output_dir, args.overwrite)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    print(f"Создано страниц: {count} (+ README.md) → {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
