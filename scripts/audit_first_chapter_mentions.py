#!/usr/bin/env python3
"""Find earliest exact Chinese-name mentions for first-chapter candidates.

This is a lexical audit aid only. A name mention is not proof that an entity
appears in the story, and no claim status is ever changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS = ROOT / ".cache" / "wiki-records"
AMBIGUOUS_SHORT_TERMS = {"初一", "十五", "葫芦", "狭刀"}
CJK_RE = re.compile(r"[\u3400-\u9fff]")
PARAGRAPH_RE = re.compile(r"\S.*?(?=\n[ \t]*\n|\Z)", re.DOTALL)


class AhoCorasick:
    """Small multi-pattern matcher returning entity/term pairs at each hit."""
    def __init__(self, patterns: dict[str, set[str]]):
        self.next: list[dict[str, int]] = [{}]
        self.fail: list[int] = [0]
        self.outputs: list[list[tuple[str, str]]] = [[]]
        for term, entity_ids in patterns.items():
            node = 0
            for char in term:
                child = self.next[node].get(char)
                if child is None:
                    child = self._new_node()
                    self.next[node][char] = child
                node = child
            self.outputs[node].extend((entity_id, term) for entity_id in sorted(entity_ids))
        queue: deque[int] = deque()
        for child in self.next[0].values():
            if child:
                queue.append(child)
        while queue:
            node = queue.popleft()
            for char, child in self.next[node].items():
                fallback = self.fail[node]
                while fallback and char not in self.next[fallback]:
                    fallback = self.fail[fallback]
                self.fail[child] = self.next[fallback].get(char, 0)
                self.outputs[child].extend(self.outputs[self.fail[child]])
                queue.append(child)

    def _new_node(self) -> int:
        self.next.append({})
        self.fail.append(0)
        self.outputs.append([])
        return len(self.next) - 1

    def iter_hits(self, text: str):
        node = 0
        for index, char in enumerate(text):
            while node and char not in self.next[node]:
                node = self.fail[node]
            node = self.next[node].get(char, 0)
            for entity_id, term in self.outputs[node]:
                yield index - len(term) + 1, entity_id, term


def entity_terms(metadata: dict[str, Any]) -> tuple[list[str], list[str]]:
    values: list[str] = []
    zh = metadata.get("zh")
    if isinstance(zh, str):
        values.extend(part.strip().strip("《》") for part in re.split(r"\s*/\s*", zh))
    aliases = metadata.get("zh_aliases")
    if isinstance(aliases, list):
        values.extend(value.strip().strip("《》") for value in aliases if isinstance(value, str))
    accepted: list[str] = []
    suppressed: list[str] = []
    for term in values:
        term = term.strip()
        if not term or not CJK_RE.search(term):
            continue
        if term in AMBIGUOUS_SHORT_TERMS:
            suppressed.append(term)
        elif len(term) >= 2 and term not in accepted:
            accepted.append(term)
    return accepted, list(dict.fromkeys(suppressed))


def paragraph_span(text: str, position: int) -> tuple[int, int, str]:
    for match in PARAGRAPH_RE.finditer(text):
        if match.start() <= position < match.end():
            return match.start(), match.end(), match.group(0)
    return position, position, ""


def build_mention_audit(
    proposals: list[dict[str, Any]],
    metadata_by_id: dict[str, dict[str, Any]],
    chapters_dir: Path,
    root: Path = ROOT,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    patterns: dict[str, set[str]] = {}
    suppressed_by_id: dict[str, list[str]] = {}
    target_chapters: dict[str, int] = {}
    for proposal in proposals:
        entity_id = proposal.get("subject_entity_id")
        value = proposal.get("value")
        if not isinstance(entity_id, str) or not isinstance(value, int) or isinstance(value, bool):
            continue
        target_chapters[entity_id] = value
        terms, suppressed = entity_terms(metadata_by_id.get(entity_id, {}))
        suppressed_by_id[entity_id] = suppressed
        for term in terms:
            patterns.setdefault(term, set()).add(entity_id)

    matcher = AhoCorasick(patterns)
    max_target = max(target_chapters.values(), default=-1)
    earliest: dict[str, dict[str, Any]] = {}
    chapter_files = sorted(
        (path for path in chapters_dir.glob("[0-9][0-9][0-9][0-9].md")
         if int(path.stem) <= max_target),
        key=lambda path: int(path.stem),
    )
    for path in chapter_files:
        chapter_number = int(path.stem)
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        matched_here: dict[str, tuple[int, str]] = {}
        for position, entity_id, term in matcher.iter_hits(text):
            if entity_id not in earliest:
                previous = matched_here.get(entity_id)
                if previous is None or position < previous[0]:
                    matched_here[entity_id] = (position, term)
        if not matched_here:
            continue
        digest = hashlib.sha256(raw).hexdigest()
        rel_path = path.relative_to(root).as_posix()
        for entity_id, (position, term) in matched_here.items():
            start, end, quote = paragraph_span(text, position)
            earliest[entity_id] = {
                "chapter": chapter_number,
                "context": {
                    "source_kind": "chapter",
                    "source_path": rel_path,
                    "source_sha256": digest,
                    "start_offset": start,
                    "end_offset": end,
                    "quote": quote,
                    "context_type": "lexical_cooccurrence_only",
                    "matched_subject_term": term,
                },
            }

    enriched: list[dict[str, Any]] = []
    counts = {
        "proposals": len(proposals),
        "with_lexical_match": 0,
        "match_before_claimed_chapter": 0,
        "match_at_claimed_chapter": 0,
        "match_after_claimed_chapter": 0,
        "no_lexical_match": 0,
        "chapters_scanned": len(chapter_files),
    }
    for original in proposals:
        proposal = dict(original)
        entity_id = proposal.get("subject_entity_id")
        target = target_chapters.get(entity_id) if isinstance(entity_id, str) else None
        result = earliest.get(entity_id) if isinstance(entity_id, str) else None
        contexts: list[dict[str, Any]] = []
        if result:
            first_chapter = result["chapter"]
            contexts.append(result["context"])
            proposal["review_contexts"] = contexts
            if target is not None and first_chapter < target:
                finding = "name_mention_before_candidate_chapter"
                counts["match_before_claimed_chapter"] += 1
            elif target is not None and first_chapter == target:
                finding = "name_mention_in_candidate_chapter"
                counts["match_at_claimed_chapter"] += 1
            else:
                finding = "first_lexical_match_after_candidate_chapter"
                counts["match_after_claimed_chapter"] += 1
            counts["with_lexical_match"] += 1
        else:
            first_chapter = None
            finding = "no_lexical_match_in_scanned_chapters"
            proposal["review_contexts"] = []
            counts["no_lexical_match"] += 1
        proposal["review_context_search"] = {
            "method": "earliest_exact_chinese_name_mention",
            "warning": "Lexical mention is a review clue, not proof of first appearance or claim truth.",
            "candidate_chapter": target,
            "earliest_lexical_match_chapter": first_chapter,
            "finding": finding,
            "suppressed_ambiguous_terms": suppressed_by_id.get(entity_id, []) if isinstance(entity_id, str) else [],
        }
        enriched.append(proposal)
    return enriched, counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Найти самое раннее точное китайское имя для кандидатов first_chapter")
    parser.add_argument("proposal_file", type=Path)
    parser.add_argument("--output", type=Path, help="Выходной JSONL; по умолчанию proposals-with-mention-audit.jsonl рядом")
    parser.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    parser.add_argument("--chapters", type=Path, default=ROOT / "chapters" / "zh")
    args = parser.parse_args()
    proposal_path = args.proposal_file if args.proposal_file.is_absolute() else (ROOT / args.proposal_file).resolve()
    output_path = args.output or proposal_path.with_name("proposals-with-mention-audit.jsonl")
    if not output_path.is_absolute():
        output_path = (ROOT / output_path).resolve()
    records_dir = args.records if args.records.is_absolute() else (ROOT / args.records).resolve()
    chapters_dir = args.chapters if args.chapters.is_absolute() else (ROOT / args.chapters).resolve()
    if not chapters_dir.is_relative_to((ROOT / "chapters" / "zh").resolve()):
        print("--chapters должен указывать на каталог внутри chapters/zh", file=sys.stderr)
        return 2
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import wiki_records  # type: ignore

        metadata_by_id: dict[str, dict[str, Any]] = {}
        for _, card in wiki_records.load_all_records(records_dir):
            for statement in card.get("statements", []):
                if statement.get("kind") == "frontmatter":
                    metadata_by_id[card["entity_id"]] = statement.get("original_metadata", {})
                    break
        proposals = [json.loads(line) for line in proposal_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        enriched, counts = build_mention_audit(proposals, metadata_by_id, chapters_dir)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in enriched), encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    print(f"Добавлен лексический аудит: {output_path}")
    print("Итоги: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
