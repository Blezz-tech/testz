import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import extract_first_chapter_proposals


def card(entity_id, text, metadata):
    return {
        "entity_id": entity_id,
        "statements": [{
            "kind": "frontmatter",
            "record_id": f"{entity_id}/frontmatter/0001",
            "text": text,
            "original_metadata": metadata,
        }],
    }


class FirstChapterProposalTests(unittest.TestCase):
    def test_extracts_exact_integer_frontmatter_and_keeps_it_proposed(self):
        source = "---\nid: char.sample\ntype: character\nfirst_chapter: 12\n---\n"
        proposals, counts = extract_first_chapter_proposals.extract_first_chapter_proposals([
            card("char.sample", source, {"first_chapter": 12})
        ])
        self.assertEqual(len(proposals), 1)
        proposal = proposals[0]
        self.assertEqual(proposal["predicate"], "fact.first_appearance_chapter")
        self.assertEqual(proposal["value"], 12)
        self.assertEqual(proposal["status"], "proposed")
        evidence = proposal["evidence"][0]
        self.assertEqual(evidence["quote"], "first_chapter: 12\n")
        self.assertEqual(source[evidence["start_offset"]:evidence["end_offset"]], evidence["quote"])
        self.assertEqual(proposal["temporal_scope"]["valid_from_chapter"], None)
        self.assertEqual(proposal["temporal_scope"]["known_from_chapter"], None)
        self.assertEqual(counts["proposals"], 1)

    def test_malformed_or_duplicate_source_fields_are_skipped(self):
        cases = [
            ("---\nfirst_chapter: twelve\n---\n", 12),
            ("---\nfirst_chapter: 12\nfirst_chapter: 12\n---\n", 12),
        ]
        for source, value in cases:
            with self.subTest(source=source):
                proposals, counts = extract_first_chapter_proposals.extract_first_chapter_proposals([
                    card("char.sample", source, {"first_chapter": value})
                ])
                self.assertEqual(proposals, [])
                self.assertEqual(counts["skipped_malformed"], 1)

    def test_boolean_metadata_is_not_accepted_as_an_integer(self):
        proposals, counts = extract_first_chapter_proposals.extract_first_chapter_proposals([
            card("char.sample", "---\nfirst_chapter: 1\n---\n", {"first_chapter": True})
        ])
        self.assertEqual(proposals, [])
        self.assertEqual(counts["skipped_malformed"], 1)


if __name__ == "__main__":
    unittest.main()
