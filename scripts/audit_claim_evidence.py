#!/usr/bin/env python3
"""Attach lexical co-occurrence contexts from Chinese chapters to staged proposals.

These are review aids, not proof: the tool does not infer that a passage entails
a claim and never changes proposal status.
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
AMBIGUOUS_SHORT_TERMS = {"初一", "十五", "葫芦", "狭刀"}
CJK_RE = re.compile(r"[\u3400-\u9fff]")
PARAGRAPH_RE = re.compile(r"\S.*?(?=\n[ \t]*\n|\Z)", re.DOTALL)


def load_entity_metadata(records_dir: Path) -> dict[str, dict[str, Any]]:
    sys.path.insert(0, str(ROOT / "scripts"))
    import wiki_records  # type: ignore

    result: dict[str, dict[str, Any]] = {}
    for _, card in wiki_records.load_all_records(records_dir):
        metadata: dict[str, Any] = {}
        for record in card.get("statements", []):
            if record.get("kind") == "frontmatter" and isinstance(record.get("original_metadata"), dict):
                metadata = record["original_metadata"]
                break
        result[card["entity_id"]] = metadata
    return result


def entity_terms(metadata: dict[str, Any], *, object_terms: bool) -> tuple[list[str], list[str]]:
    """Return searchable terms and intentionally suppressed common short terms."""
    canonical: list[str] = []
    for value in [metadata.get("zh")]:
        if isinstance(value, str):
            canonical.extend(part.strip().strip("《》") for part in re.split(r"\s*/\s*", value))
    aliases = metadata.get("zh_aliases") or []
    if object_terms and isinstance(aliases, list):
        canonical.extend(value.strip().strip("《》") for value in aliases if isinstance(value, str))

    accepted: list[str] = []
    suppressed: list[str] = []
    for term in canonical:
        term = term.strip()
        if not term or not CJK_RE.search(term):
            continue
        if term in AMBIGUOUS_SHORT_TERMS:
            suppressed.append(term)
        elif len(term) >= 2 and term not in accepted:
            accepted.append(term)
    accepted.sort(key=lambda value: (-len(value), value))
    return accepted, list(dict.fromkeys(suppressed))


def iter_paragraphs(text: str):
    for match in PARAGRAPH_RE.finditer(text):
        quote = match.group(0)
        yield match.start(), match.end(), quote


def find_contexts(
    proposal: dict[str, Any],
    metadata: dict[str, dict[str, Any]],
    chapters_dir: Path,
    max_contexts: int = 3,
    root: Path = ROOT,
) -> tuple[list[dict[str, Any]], list[str]]:
    subject = proposal.get("subject_entity_id")
    object_id = proposal.get("object_entity_id")
    subject_meta = metadata.get(subject, {})
    object_meta = metadata.get(object_id, {})
    subject_terms, suppressed_subject = entity_terms(subject_meta, object_terms=False)
    object_terms, suppressed_object = entity_terms(object_meta, object_terms=True)
    suppressed = list(dict.fromkeys(suppressed_subject + suppressed_object))
    if not subject_terms or not object_terms:
        return [], suppressed

    contexts: list[dict[str, Any]] = []
    for path in sorted(chapters_dir.glob("[0-9][0-9][0-9][0-9].md")):
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        for start, end, paragraph in iter_paragraphs(text):
            matched_subject = next((term for term in subject_terms if term in paragraph), None)
            if not matched_subject:
                continue
            matched_object = next((term for term in object_terms if term in paragraph), None)
            if not matched_object:
                continue
            rel_path = path.relative_to(root).as_posix()
            contexts.append({
                "source_kind": "chapter",
                "source_path": rel_path,
                "source_sha256": digest,
                "start_offset": start,
                "end_offset": end,
                "quote": paragraph,
                "context_type": "lexical_cooccurrence_only",
                "matched_subject_term": matched_subject,
                "matched_object_term": matched_object,
            })

    # Prefer early and chronological contexts so possible ownership changes are
    # visible. Keep at most one paragraph per chapter to avoid a noisy dump.
    contexts.sort(key=lambda item: (int(Path(item["source_path"]).stem), item["start_offset"]))
    by_chapter: dict[str, dict[str, Any]] = {}
    for context in contexts:
        by_chapter.setdefault(context["source_path"], context)
    ordered = list(by_chapter.values())
    if len(ordered) > max_contexts and max_contexts >= 2:
        selected = ordered[:max_contexts - 1] + [ordered[-1]]
    else:
        selected = ordered[:max_contexts]
    return selected, suppressed


def enrich_proposals(proposal_path: Path, output_path: Path, records_dir: Path, chapters_dir: Path) -> tuple[int, list[dict[str, Any]]]:
    metadata = load_entity_metadata(records_dir)
    proposals = [json.loads(line) for line in proposal_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for proposal in proposals:
        contexts, suppressed = find_contexts(proposal, metadata, chapters_dir)
        proposal["review_contexts"] = contexts
        proposal["review_context_search"] = {
            "method": "exact_name_cooccurrence_in_same_paragraph",
            "warning": "Candidate context only; co-occurrence does not establish the claim.",
            "suppressed_ambiguous_terms": suppressed,
        }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in proposals), encoding="utf-8")
    count = sum(len(item["review_contexts"]) for item in proposals)
    return count, proposals


def render_review_report(proposals: list[dict[str, Any]]) -> str:
    lines = [
        "# Кандидатные контексты по связям владения",
        "",
        "> Это результаты лексического поиска точных имён в одном абзаце, не доказательство владения. Совпадение может быть случайным, а отсутствие совпадения ничего не опровергает. Статусы предложений не меняются.",
        "",
    ]
    for proposal in proposals:
        lines.extend([
            f"## {proposal.get('proposal_id')}",
            "",
            f"Предложение: `{proposal.get('subject_entity_id')}` — `{proposal.get('predicate')}` → `{proposal.get('object_entity_id')}`; статус `{proposal.get('status')}`.",
            "",
        ])
        for source in proposal.get("evidence", []):
            lines.extend([
                f"Исходная строка вики: `{source.get('source_record_id')}`",
                "",
                "```text",
                str(source.get("quote", "")).rstrip("\\n"),
                "```",
                "",
            ])
        contexts = proposal.get("review_contexts", [])
        if not contexts:
            lines.extend(["Совпадений точных имён в одном абзаце не найдено. Проверьте варианты имён и контекст вручную.", ""])
        for context in contexts:
            lines.extend([
                f"Кандидатный контекст: `{context['source_path']}` символы `{context['start_offset']}:{context['end_offset']}`; термины `{context['matched_subject_term']}` + `{context['matched_object_term']}`; SHA-256 `{context['source_sha256']}`.",
                "",
                "```text",
                context["quote"].rstrip("\\n"),
                "```",
                "",
            ])
        suppressed = proposal.get("review_context_search", {}).get("suppressed_ambiguous_terms", [])
        if suppressed:
            lines.extend([f"Подавлены неоднозначные короткие имена: {', '.join(f'`{term}`' for term in suppressed)}.", ""])
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Добавить к staged-предложениям контексты совместного упоминания в главах")
    parser.add_argument("proposal_file", type=Path)
    parser.add_argument("--output", type=Path, help="Файл результата; без него обновляется proposal_file")
    parser.add_argument("--report", type=Path, help="Markdown-отчёт; по умолчанию review.md рядом с JSONL")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    parser.add_argument("--chapters", type=Path, default=ROOT / "chapters" / "zh")
    args = parser.parse_args()
    proposal_path = args.proposal_file if args.proposal_file.is_absolute() else (ROOT / args.proposal_file).resolve()
    output_path = args.output or proposal_path
    if not output_path.is_absolute():
        output_path = (ROOT / output_path).resolve()
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    chapters_dir = args.chapters if args.chapters.is_absolute() else (ROOT / args.chapters).resolve()
    if not chapters_dir.is_relative_to(ROOT / "chapters" / "zh"):
        print("--chapters должен указывать на каталог внутри chapters/zh", file=sys.stderr)
        return 2
    report_path = args.report or output_path.with_name("review.md")
    if not report_path.is_absolute():
        report_path = (ROOT / report_path).resolve()
    try:
        count, proposals = enrich_proposals(proposal_path, output_path, records_dir, chapters_dir)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_review_report(proposals), encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    print(f"Добавлено review-контекстов: {count}; предложения остаются непроверенными: {output_path}")
    print(f"Отчёт: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
