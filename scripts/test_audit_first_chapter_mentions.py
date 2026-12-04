import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import audit_first_chapter_mentions


class FirstChapterMentionAuditTests(unittest.TestCase):
    def test_reports_earliest_exact_name_mention_without_promoting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapters = root / "chapters" / "zh"
            chapters.mkdir(parents=True)
            (chapters / "0001.md").write_text("第一章\n\n路人提到陈平安，但这不证明他登场。\n", encoding="utf-8")
            (chapters / "0002.md").write_text("第二章\n\n陈平安走进院子。\n", encoding="utf-8")
            proposals = [{
                "proposal_id": "batch/0001",
                "subject_entity_id": "char.sample",
                "predicate": "fact.first_appearance_chapter",
                "value": 2,
                "status": "proposed",
            }]
            metadata = {"char.sample": {"zh": "陈平安", "zh_aliases": ["平安"]}}
            enriched, counts = audit_first_chapter_mentions.build_mention_audit(
                proposals, metadata, chapters, root=root
            )
            result = enriched[0]
            self.assertEqual(result["status"], "proposed")
            self.assertEqual(result["review_context_search"]["earliest_lexical_match_chapter"], 1)
            self.assertEqual(result["review_context_search"]["finding"], "name_mention_before_candidate_chapter")
            context = result["review_contexts"][0]
            self.assertEqual(context["source_path"], "chapters/zh/0001.md")
            self.assertEqual(context["matched_subject_term"], "陈平安")
            self.assertEqual(context["context_type"], "lexical_cooccurrence_only")
            self.assertEqual(counts["match_before_claimed_chapter"], 1)
            self.assertEqual(counts["chapters_scanned"], 2)

    def test_suppresses_ambiguous_name_and_reports_no_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapters = root / "chapters" / "zh"
            chapters.mkdir(parents=True)
            (chapters / "0001.md").write_text("初一十五葫芦狭刀", encoding="utf-8")
            proposals = [{"subject_entity_id": "art.sample", "value": 1, "status": "proposed"}]
            metadata = {"art.sample": {"zh": "初一", "zh_aliases": ["十五", "葫芦", "狭刀"]}}
            enriched, counts = audit_first_chapter_mentions.build_mention_audit(
                proposals, metadata, chapters, root=root
            )
            self.assertEqual(enriched[0]["review_contexts"], [])
            self.assertEqual(enriched[0]["review_context_search"]["finding"], "no_lexical_match_in_scanned_chapters")
            self.assertEqual(len(enriched[0]["review_context_search"]["suppressed_ambiguous_terms"]), 4)
            self.assertEqual(counts["no_lexical_match"], 1)

    def test_aho_corasick_finds_overlapping_patterns(self):
        matcher = audit_first_chapter_mentions.AhoCorasick({"陈平": {"a"}, "陈平安": {"b"}})
        hits = list(matcher.iter_hits("陈平安"))
        self.assertEqual({(entity_id, term) for _, entity_id, term in hits}, {("a", "陈平"), ("b", "陈平安")})


if __name__ == "__main__":
    unittest.main()
