import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import build_claim_review_pages


class ClaimReviewPageTests(unittest.TestCase):
    def test_renders_claim_and_keeps_unverified_reminders_visible(self):
        proposal = {
            "proposal_id": "batch/0001",
            "kind": "fact",
            "subject_entity_id": "char.sample",
            "predicate": "fact.first_appearance_chapter",
            "value": 12,
            "status": "proposed",
            "evidence": [{
                "source_kind": "wiki_block",
                "source_record_id": "char.sample/frontmatter/0001",
                "start_offset": 10,
                "end_offset": 30,
                "quote": "first_chapter: 12\n",
            }],
        }
        page = build_claim_review_pages.render_page(proposal, {})
        self.assertIn("`proposed`", page)
        self.assertIn("`char.sample` — `fact.first_appearance_chapter` = `12`", page)
        self.assertIn("не подтверждает утверждение", page)
        self.assertIn("Найти соответствующий фрагмент в китайском оригинале", page)
        self.assertIn("Решение рецензента:** pending", page)

    def test_fence_is_longer_than_backtick_runs_in_quote(self):
        fence = build_claim_review_pages.safe_fence("quote ``` with ``")
        self.assertGreater(len(fence), 3)

    def test_writes_one_page_per_proposal_and_refuses_accidental_overwrite(self):
        proposals = [
            {"proposal_id": "batch/0001", "kind": "relation", "subject_entity_id": "a",
             "predicate": "relation.part_of", "object_entity_id": "b", "status": "proposed", "evidence": []},
            {"proposal_id": "batch/0002", "kind": "relation", "subject_entity_id": "c",
             "predicate": "relation.part_of", "object_entity_id": "d", "status": "proposed", "evidence": []},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "pages"
            count = build_claim_review_pages.build_pages(proposals, {}, output)
            self.assertEqual(count, 2)
            self.assertTrue((output / "0001.md").is_file())
            self.assertTrue((output / "0002.md").is_file())
            self.assertIn("Всего предложений: **2**", (output / "README.md").read_text())
            with self.assertRaises(FileExistsError):
                build_claim_review_pages.build_pages(proposals, {}, output)


if __name__ == "__main__":
    unittest.main()
