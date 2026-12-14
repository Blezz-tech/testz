import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import typed_claims


class TypedClaimsTests(unittest.TestCase):
    def setUp(self):
        self.entities = {
            "char.a": "character",
            "char.b": "character",
            "art.sword": "artifact",
            "loc.place": "location",
            "faction.x": "faction",
        }
        self.predicates = typed_claims.load_registry(typed_claims.DEFAULT_PREDICATES)
        self.source_text = {"char.a/content/0001": "А учился у Б."}

    def relation(self, **updates):
        proposal = {
            "proposal_id": "batch-01/0001",
            "kind": "relation",
            "subject_entity_id": "char.a",
            "predicate": "relation.mentor_of",
            "object_entity_id": "char.b",
            "evidence": [{
                "source_kind": "wiki_block",
                "source_record_id": "char.a/content/0001",
                "start_offset": 0,
                "end_offset": 13,
                "quote": "А учился у Б.",
            }],
            "provenance": {"method": "manual"},
            "status": "proposed",
        }
        proposal.update(updates)
        return proposal

    def test_valid_relation_proposal_with_exact_wiki_evidence(self):
        errors = typed_claims.validate_proposal(
            self.relation(), self.entities, self.predicates, self.source_text
        )
        self.assertEqual(errors, [])

    def test_relation_type_range_is_enforced(self):
        proposal = self.relation(object_entity_id="art.sword")
        errors = typed_claims.validate_proposal(
            proposal, self.entities, self.predicates, self.source_text
        )
        self.assertTrue(any("тип объекта" in error for error in errors))

    def test_wrong_quote_is_rejected(self):
        proposal = self.relation()
        proposal["evidence"][0]["quote"] = "А был учеником Б."
        errors = typed_claims.validate_proposal(
            proposal, self.entities, self.predicates, self.source_text
        )
        self.assertTrue(any("quote не совпадает" in error for error in errors))

    def test_fact_requires_literal_of_registered_type(self):
        proposal = {
            "proposal_id": "batch-01/0002",
            "kind": "fact",
            "subject_entity_id": "char.a",
            "predicate": "fact.role",
            "value": 17,
            "evidence": self.relation()["evidence"],
            "provenance": {"method": "llm", "model": "test-model"},
            "status": "proposed",
        }
        errors = typed_claims.validate_proposal(
            proposal, self.entities, self.predicates, self.source_text
        )
        self.assertTrue(any("value не соответствует" in error for error in errors))

    def test_verified_claim_requires_review_and_original_chapter_span(self):
        proposal = self.relation(status="verified")
        errors = typed_claims.validate_proposal(
            proposal, self.entities, self.predicates, self.source_text
        )
        self.assertTrue(any("review.decision" in error for error in errors))
        self.assertTrue(any("chapters/zh" in error for error in errors))

    def test_empty_review_contexts_are_allowed_but_not_treated_as_evidence(self):
        proposal = self.relation()
        proposal["review_contexts"] = []
        errors = typed_claims.validate_proposal(
            proposal, self.entities, self.predicates, self.source_text
        )
        self.assertEqual(errors, [])

    def test_chapter_evidence_checks_hash_and_exact_character_offsets(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            chapter = root / "chapters" / "zh" / "0001.md"
            chapter.parent.mkdir(parents=True)
            chapter.write_text("正文：甲拜乙为师。\n", encoding="utf-8")
            text = chapter.read_text(encoding="utf-8")
            start = text.index("甲拜乙为师")
            import hashlib
            proposal = self.relation()
            proposal["status"] = "verified"
            proposal["review"] = {
                "decision": "verified",
                "reviewer": "human-reviewer",
                "reviewed_at": "2026-12-04",
            }
            proposal["evidence"].append({
                "source_kind": "chapter",
                "source_path": "chapters/zh/0001.md",
                "source_sha256": hashlib.sha256(chapter.read_bytes()).hexdigest(),
                "start_offset": start,
                "end_offset": start + len("甲拜乙为师"),
                "quote": "甲拜乙为师",
            })
            proposal["review_contexts"] = [
                {**proposal["evidence"][-1], "context_type": "lexical_cooccurrence_only"}
            ]
            errors = typed_claims.validate_proposal(
                proposal, self.entities, self.predicates, self.source_text, root
            )
            self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
