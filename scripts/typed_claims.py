#!/usr/bin/env python3
"""Validate staged, evidence-linked fact and relation proposals.

This tool does not extract claims or promote them. It checks that a proposal uses
an allowed predicate, resolves entity IDs, and points to an exact source span.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS = ROOT / ".cache" / "wiki-records"
DEFAULT_PREDICATES = ROOT / "relations" / "schema" / "predicate_registry.json"
ALLOWED_KINDS = {"fact", "relation"}
ALLOWED_STATUSES = {"proposed", "needs_review", "verified", "rejected", "disputed"}
ALLOWED_METHODS = {"manual", "llm", "rule"}


def load_registry(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    predicates = data.get("predicates")
    if not isinstance(predicates, dict):
        raise ValueError(f"{path}: predicates должен быть объектом")
    return predicates


def resolve_source_locator(page: str, locator: dict[str, Any], locator_path: Path) -> str:
    record_id = locator["record_id"]
    start, end = locator["start_offset"], locator["end_offset"]
    expected_length = locator.get("source_length")
    expected_hash = locator.get("source_sha256")
    if (not isinstance(expected_length, int) or isinstance(expected_length, bool)
            or expected_length != end - start or not isinstance(expected_hash, str)):
        raise ValueError(f"{locator_path}: нет digest/длины исходного блока для {record_id}")

    def matches(offset: int) -> bool:
        text = page[offset:offset + expected_length]
        return len(text) == expected_length and hashlib.sha256(text.encode("utf-8")).hexdigest() == expected_hash

    if matches(start):
        return page[start:end]

    # The frontmatter record spans the complete YAML header. When new relation
    # metadata is appended, expose the new header while preserving older quote
    # offsets (edits before a cited quote will still fail exact-span validation).
    if record_id.endswith("/frontmatter/0001") and page.startswith("---\n"):
        header_lines = page.splitlines(keepends=True)
        header_end = next(
            (index for index, line in enumerate(header_lines[1:], start=1) if line.strip() == "---"),
            None,
        )
        if header_end is not None:
            return "".join(header_lines[:header_end + 1])

    # Frontmatter edits can shift body offsets. Search only Markdown line starts;
    # source records are complete YAML/body blocks and begin at a line boundary.
    candidates = [0] + [index + 1 for index, char in enumerate(page) if char == "\n"]
    candidates = [offset for offset in candidates if matches(offset)]
    if not candidates:
        raise ValueError(f"{locator_path}: блок {record_id} изменился или не найден в Markdown")
    resolved = min(candidates, key=lambda offset: abs(offset - start))
    return page[resolved:resolved + expected_length]


def load_entity_and_source_indexes(records_dir: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Return entity types and source record text keyed by stable IDs."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import wiki_records  # type: ignore

    entity_types: dict[str, str] = {}
    source_text: dict[str, str] = {}
    for _, card in wiki_records.load_all_records(records_dir):
        entity_id = card["entity_id"]
        metadata: dict[str, Any] = {}
        for record in card.get("statements", []):
            if record.get("kind") == "frontmatter" and isinstance(record.get("original_metadata"), dict):
                metadata = record["original_metadata"]
            record_id = record.get("record_id")
            text = record.get("text")
            if isinstance(record_id, str) and isinstance(text, str):
                source_text[record_id] = text
        entity_types[entity_id] = str(metadata.get("type", "unknown"))

    # Older staged evidence IDs refer to blocks from the pre-Markdown index.
    # Keep only compact source locators (never copied prose) so existing quotes
    # remain verifiable after the duplicated entity bundles are retired.
    locator_path = ROOT / "relations" / "source_record_index.jsonl"
    locator_pages: dict[str, str] = {}
    for locator in wiki_records.read_jsonl(locator_path):
        record_id = locator.get("record_id")
        rel_path = locator.get("source_path")
        start, end = locator.get("start_offset"), locator.get("end_offset")
        if (not isinstance(record_id, str) or not isinstance(rel_path, str)
                or not rel_path.startswith("wiki/")
                or not isinstance(start, int) or isinstance(start, bool)
                or not isinstance(end, int) or isinstance(end, bool)
                or start < 0 or end <= start):
            raise ValueError(f"{locator_path}: некорректный locator {locator!r}")
        source_path = (ROOT / rel_path).resolve()
        if not source_path.is_relative_to((ROOT / "wiki").resolve()) or not source_path.is_file():
            raise ValueError(f"{locator_path}: недопустимый путь источника {rel_path!r}")
        if rel_path not in locator_pages:
            locator_pages[rel_path] = source_path.read_text(encoding="utf-8")
        source_text[record_id] = resolve_source_locator(locator_pages[rel_path], locator, locator_path)
    return entity_types, source_text


def _check_literal(value: Any, value_type: str) -> bool:
    if value_type == "string":
        return isinstance(value, str)
    if value_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if value_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if value_type == "boolean":
        return isinstance(value, bool)
    return False


def validate_evidence(
    evidence: Any,
    source_text: dict[str, str],
    root: Path = ROOT,
    label_prefix: str = "evidence",
    require_nonempty: bool = True,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(evidence, list):
        return [f"{label_prefix} должен быть списком указаний на источник"]
    if require_nonempty and not evidence:
        return [f"{label_prefix} должен содержать хотя бы одно точное указание на источник"]

    for i, item in enumerate(evidence):
        label = f"{label_prefix}[{i}]"
        if not isinstance(item, dict):
            errors.append(f"{label}: ожидается объект")
            continue
        kind = item.get("source_kind")
        start, end, quote = item.get("start_offset"), item.get("end_offset"), item.get("quote")
        if not isinstance(start, int) or isinstance(start, bool) or not isinstance(end, int) or isinstance(end, bool):
            errors.append(f"{label}: start_offset и end_offset должны быть целыми числами")
            continue
        if start < 0 or end <= start:
            errors.append(f"{label}: некорректный диапазон [{start}, {end})")
            continue
        if not isinstance(quote, str) or not quote:
            errors.append(f"{label}: quote обязателен и не должен быть пустым")
            continue

        if kind == "wiki_block":
            record_id = item.get("source_record_id")
            text = source_text.get(record_id) if isinstance(record_id, str) else None
            if text is None:
                errors.append(f"{label}: неизвестный source_record_id {record_id!r}")
            elif end > len(text) or text[start:end] != quote:
                errors.append(f"{label}: quote не совпадает с указанным фрагментом исходного блока")
        elif kind == "chapter":
            rel_path = item.get("source_path")
            if not isinstance(rel_path, str) or not rel_path.startswith("chapters/zh/"):
                errors.append(f"{label}: source_path должен указывать внутрь chapters/zh/")
                continue
            source_path = (root / rel_path).resolve()
            allowed_root = (root / "chapters" / "zh").resolve()
            if not source_path.is_relative_to(allowed_root):
                errors.append(f"{label}: путь выходит за пределы chapters/zh/")
                continue
            if not source_path.is_file():
                errors.append(f"{label}: исходный файл не найден: {rel_path}")
                continue
            raw = source_path.read_bytes()
            expected_hash = item.get("source_sha256")
            actual_hash = hashlib.sha256(raw).hexdigest()
            if expected_hash != actual_hash:
                errors.append(f"{label}: source_sha256 не совпадает с {rel_path}")
                continue
            text = raw.decode("utf-8")
            if end > len(text) or text[start:end] != quote:
                errors.append(f"{label}: quote не совпадает с указанным фрагментом {rel_path}")
        else:
            errors.append(f"{label}: source_kind должен быть wiki_block или chapter")
    return errors


def validate_proposal(
    proposal: Any,
    entity_types: dict[str, str],
    predicates: dict[str, Any],
    source_text: dict[str, str],
    root: Path = ROOT,
) -> list[str]:
    if not isinstance(proposal, dict):
        return ["строка JSONL должна содержать объект"]
    errors: list[str] = []
    proposal_id = proposal.get("proposal_id")
    if not isinstance(proposal_id, str) or not proposal_id.strip():
        errors.append("proposal_id обязателен")

    kind = proposal.get("kind")
    if kind not in ALLOWED_KINDS:
        errors.append("kind должен быть fact или relation")
    predicate = proposal.get("predicate")
    definition = predicates.get(predicate) if isinstance(predicate, str) else None
    if not isinstance(definition, dict):
        errors.append(f"неизвестный predicate: {predicate!r}")
    elif definition.get("kind") != kind:
        errors.append(f"predicate {predicate!r} не относится к kind={kind!r}")

    subject = proposal.get("subject_entity_id")
    subject_type = entity_types.get(subject) if isinstance(subject, str) else None
    if subject_type is None:
        errors.append(f"неизвестный subject_entity_id: {subject!r}")
    elif isinstance(definition, dict) and subject_type not in definition.get("subject_types", []):
        errors.append(f"тип субъекта {subject_type!r} не разрешён для {predicate!r}")

    if kind == "relation":
        object_id = proposal.get("object_entity_id")
        object_type = entity_types.get(object_id) if isinstance(object_id, str) else None
        if object_type is None:
            errors.append(f"неизвестный object_entity_id: {object_id!r}")
        elif isinstance(definition, dict) and object_type not in definition.get("object_types", []):
            errors.append(f"тип объекта {object_type!r} не разрешён для {predicate!r}")
        if "value" in proposal:
            errors.append("relation не должен содержать literal value")
    elif kind == "fact" and isinstance(definition, dict):
        if "object_entity_id" in proposal:
            errors.append("fact не должен содержать object_entity_id; используйте relation для связи сущностей")
        if "value" not in proposal or not _check_literal(proposal.get("value"), definition.get("value_type", "")):
            errors.append(f"value не соответствует типу {definition.get('value_type')!r} для {predicate!r}")

    status = proposal.get("status")
    if status not in ALLOWED_STATUSES:
        errors.append(f"status должен быть одним из {sorted(ALLOWED_STATUSES)}")
    provenance = proposal.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("method") not in ALLOWED_METHODS:
        errors.append("provenance.method должен быть manual, llm или rule")

    errors.extend(validate_evidence(proposal.get("evidence"), source_text, root))
    if "review_contexts" in proposal:
        contexts = proposal.get("review_contexts")
        errors.extend(validate_evidence(contexts, source_text, root, "review_contexts", require_nonempty=False))
        if isinstance(contexts, list):
            for i, context in enumerate(contexts):
                if isinstance(context, dict) and context.get("context_type") != "lexical_cooccurrence_only":
                    errors.append(f"review_contexts[{i}]: контекст должен быть помечен lexical_cooccurrence_only")
    scope = proposal.get("temporal_scope")
    if scope is not None:
        if not isinstance(scope, dict):
            errors.append("temporal_scope должен быть объектом")
        else:
            for field in ("valid_from_chapter", "valid_to_chapter", "known_from_chapter"):
                value = scope.get(field)
                if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
                    errors.append(f"temporal_scope.{field} должен быть неотрицательным целым числом или null")
            start, end = scope.get("valid_from_chapter"), scope.get("valid_to_chapter")
            if isinstance(start, int) and isinstance(end, int) and end < start:
                errors.append("temporal_scope.valid_to_chapter меньше valid_from_chapter")

    if status == "verified":
        review = proposal.get("review")
        if not isinstance(review, dict) or review.get("decision") != "verified":
            errors.append("verified требует review.decision=verified")
        else:
            if not isinstance(review.get("reviewer"), str) or not review["reviewer"].strip():
                errors.append("verified требует непустой review.reviewer")
            try:
                date.fromisoformat(review.get("reviewed_at", ""))
            except (TypeError, ValueError):
                errors.append("verified требует review.reviewed_at в формате YYYY-MM-DD")
        evidence = proposal.get("evidence")
        if not isinstance(evidence, list) or not any(
            isinstance(item, dict) and item.get("source_kind") == "chapter" for item in evidence
        ):
            errors.append("verified требует хотя бы одно доказательство из chapters/zh/")
    return errors


def check_file(
    path: Path,
    entity_types: dict[str, str],
    predicates: dict[str, Any],
    source_text: dict[str, str],
    root: Path = ROOT,
) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return [f"Не удалось прочитать {path}: {exc}"]
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            proposal = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"{path}:{line_no}: некорректный JSON: {exc}")
            continue
        proposal_id = proposal.get("proposal_id") if isinstance(proposal, dict) else None
        if isinstance(proposal_id, str):
            if proposal_id in seen:
                errors.append(f"{path}:{line_no}: повтор proposal_id {proposal_id!r}")
            seen.add(proposal_id)
        errors.extend(f"{path}:{line_no}: {error}" for error in validate_proposal(
            proposal, entity_types, predicates, source_text, root
        ))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка предложений типизированных фактов и отношений")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS, help="Каталог временного индекса, создаваемого из wiki/")
    parser.add_argument("--predicates", type=Path, default=DEFAULT_PREDICATES, help="Реестр разрешённых предикатов")
    parser.add_argument("proposal_file", type=Path, help="JSONL-файл предложений в relations/staging/")
    args = parser.parse_args()
    path = args.proposal_file if args.proposal_file.is_absolute() else (ROOT / args.proposal_file).resolve()
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    predicates_path = args.predicates if args.predicates.is_absolute() else (ROOT / args.predicates).resolve()
    try:
        entity_types, source_text = load_entity_and_source_indexes(records_dir)
        predicates = load_registry(predicates_path)
        errors = check_file(path, entity_types, predicates, source_text)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"Предложения проверены: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
