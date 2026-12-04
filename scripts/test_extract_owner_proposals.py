import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import extract_owner_proposals


def entity_card(entity_id, path, entity_type, statements=None):
    return {
        "entity_id": entity_id,
        "source_path": path,
        "statements": [
            {"kind": "frontmatter", "original_metadata": {"type": entity_type}},
            *(statements or []),
        ],
    }


class OwnerProposalExtractionTests(unittest.TestCase):
    def test_extracts_only_explicit_single_owner_link_as_proposed(self):
        block = (
            "| Параметр | Сведения |\n"
            "| :--- | :--- |\n"
            "| **Владелец** | [Герой](../characters/hero.md) |\n"
            "| **Владелец** | [Прежний](../characters/old.md) → [Новый](../characters/new.md) |\n"
            "| **Тип** | [Герой](../characters/hero.md) |\n"
        )
        artifact = entity_card("art.sword", "wiki/artifacts/sword.md", "artifact", [
            {"record_id": "art.sword/content/0001", "text": block},
        ])
        hero = entity_card("char.hero", "wiki/characters/hero.md", "character")
        old = entity_card("char.old", "wiki/characters/old.md", "character")
        new = entity_card("char.new", "wiki/characters/new.md", "character")

        proposals, counts = extract_owner_proposals.explicit_owner_rows([artifact, hero, old, new])

        self.assertEqual(len(proposals), 1)
        proposal = proposals[0]
        self.assertEqual(proposal["subject_entity_id"], "char.hero")
        self.assertEqual(proposal["predicate"], "relation.owns")
        self.assertEqual(proposal["object_entity_id"], "art.sword")
        self.assertEqual(proposal["status"], "proposed")
        self.assertEqual(proposal["evidence"][0]["source_record_id"], "art.sword/content/0001")
        self.assertEqual(proposal["evidence"][0]["quote"], "| **Владелец** | [Герой](../characters/hero.md) |\n")
        self.assertEqual(counts["owner_rows_seen"], 2)
        self.assertEqual(counts["skipped_ambiguous"], 1)

    def test_skips_unresolved_and_non_character_owner_links(self):
        block = (
            "| **Кому принадлежит** | [Неизвестный](../characters/missing.md) |\n"
            "| **Владелец** | [Меч](sword.md) |\n"
        )
        artifact = entity_card("art.sword", "wiki/artifacts/sword.md", "artifact", [
            {"record_id": "art.sword/content/0001", "text": block},
        ])
        proposals, counts = extract_owner_proposals.explicit_owner_rows([artifact])
        self.assertEqual(proposals, [])
        self.assertEqual(counts["skipped_unresolved"], 2)

    def test_does_not_extract_rows_from_non_artifact_entities(self):
        block = "| **Владелец** | [Герой](../characters/hero.md) |\n"
        entity = entity_card("concept.idea", "wiki/concepts/idea.md", "concept", [
            {"record_id": "concept.idea/content/0001", "text": block},
        ])
        hero = entity_card("char.hero", "wiki/characters/hero.md", "character")
        proposals, counts = extract_owner_proposals.explicit_owner_rows([entity, hero])
        self.assertEqual(proposals, [])
        self.assertEqual(counts["artifact_cards"], 0)


if __name__ == "__main__":
    unittest.main()
