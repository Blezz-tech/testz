import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import audit_claim_evidence


class AuditClaimEvidenceTests(unittest.TestCase):
    def test_finds_exact_same_paragraph_cooccurrence_without_judging_truth(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            chapter = root / "chapters" / "zh" / "0001.md"
            chapter.parent.mkdir(parents=True)
            chapter.write_text("无关段落。\n\n陈平安拿起养剑葫。\n\n其他段落。\n", encoding="utf-8")
            proposal = {"subject_entity_id": "char.a", "object_entity_id": "art.gourd"}
            metadata = {
                "char.a": {"zh": "陈平安"},
                "art.gourd": {"zh": "养剑葫", "zh_aliases": ["葫芦"]},
            }

            contexts, suppressed = audit_claim_evidence.find_contexts(
                proposal, metadata, chapter.parent, root=root
            )

            self.assertEqual(len(contexts), 1)
            self.assertEqual(contexts[0]["source_path"], "chapters/zh/0001.md")
            self.assertEqual(contexts[0]["quote"], "陈平安拿起养剑葫。")
            self.assertEqual(contexts[0]["context_type"], "lexical_cooccurrence_only")
            self.assertEqual(contexts[0]["source_sha256"], hashlib.sha256(chapter.read_bytes()).hexdigest())
            self.assertEqual(suppressed, ["葫芦"])

    def test_suppresses_ambiguous_short_names(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            chapter = root / "chapters" / "zh" / "0001.md"
            chapter.parent.mkdir(parents=True)
            chapter.write_text("李宝瓶在正月初一来到。\n", encoding="utf-8")
            metadata = {
                "char.a": {"zh": "李宝瓶"},
                "art.swords": {"zh": "初一 / 十五", "zh_aliases": ["初一", "十五"]},
            }
            contexts, suppressed = audit_claim_evidence.find_contexts(
                {"subject_entity_id": "char.a", "object_entity_id": "art.swords"},
                metadata,
                chapter.parent,
                root=root,
            )
            self.assertEqual(contexts, [])
            self.assertEqual(set(suppressed), {"初一", "十五"})


if __name__ == "__main__":
    unittest.main()
