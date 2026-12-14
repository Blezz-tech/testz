import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import extract_parent_location_proposals


def card(entity_id, entity_type, frontmatter):
    return {
        "entity_id": entity_id,
        "source_path": f"wiki/locations/{entity_id}.md",
        "statements": [{
            "kind": "frontmatter",
            "record_id": f"{entity_id}/frontmatter/0001",
            "text": frontmatter,
            "original_metadata": {"type": entity_type},
        }],
    }


class ParentLocationProposalTests(unittest.TestCase):
    def test_extracts_only_explicit_resolved_location_parent(self):
        child = card(
            "loc.child",
            "location",
            "---\nid: loc.child\ntype: location\nparent_location: loc.parent\n---\n",
        )
        parent = card(
            "loc.parent",
            "location",
            "---\nid: loc.parent\ntype: location\n---\n",
        )
        proposals, counts = extract_parent_location_proposals.extract_parent_proposals([child, parent])
        self.assertEqual(len(proposals), 1)
        proposal = proposals[0]
        self.assertEqual(proposal["subject_entity_id"], "loc.child")
        self.assertEqual(proposal["predicate"], "relation.part_of")
        self.assertEqual(proposal["object_entity_id"], "loc.parent")
        self.assertEqual(proposal["status"], "proposed")
        evidence = proposal["evidence"][0]
        self.assertEqual(evidence["quote"], "parent_location: loc.parent\n")
        self.assertEqual(evidence["start_offset"], child["statements"][0]["text"].index("parent_location"))
        self.assertEqual(counts["parent_fields"], 1)

    def test_unresolved_parent_is_skipped(self):
        child = card(
            "loc.child",
            "location",
            "---\nid: loc.child\ntype: location\nparent_location: loc.missing\n---\n",
        )
        proposals, counts = extract_parent_location_proposals.extract_parent_proposals([child])
        self.assertEqual(proposals, [])
        self.assertEqual(counts["skipped_unresolved"], 1)

    def test_other_entity_types_are_ignored(self):
        not_location = card(
            "char.hero",
            "character",
            "---\nid: char.hero\ntype: character\nparent_location: loc.place\n---\n",
        )
        place = card("loc.place", "location", "---\nid: loc.place\ntype: location\n---\n")
        proposals, counts = extract_parent_location_proposals.extract_parent_proposals([not_location, place])
        self.assertEqual(proposals, [])
        self.assertEqual(counts["location_cards"], 1)


if __name__ == "__main__":
    unittest.main()
