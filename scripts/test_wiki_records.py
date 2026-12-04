import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import wiki_records  # noqa: E402
import wiki_tool  # noqa: E402


class WikiRecordsTests(unittest.TestCase):
    def test_body_split_is_lossless_and_exposes_chapter_boundaries(self):
        body = (
            "# Заголовок\n\n"
            "Абзац первая строка.\nПродолжение.\n\n"
            "<details><summary>Спойлеры после 10-й главы</summary>\n"
            "- Глава 12: событие.\n"
            "</details>\n\n"
            "## После спойлера\n"
        )
        parts = wiki_records.split_body_parts(body)
        self.assertEqual("".join(parts), body)
        self.assertIn("<details><summary>Спойлеры после 10-й главы</summary>\n", parts)
        self.assertIn("- Глава 12: событие.\n", parts)
        self.assertEqual(wiki_records.spoiler_gate(parts[4]), {"known_from_chapter": 11, "source": "explicit_details_summary"})

    def test_all_imported_cards_round_trip_exactly(self):
        records_dir = ROOT / "relations" / "entities"
        if not records_dir.is_dir():
            self.skipTest("Run scripts/wiki_records.py import first")
        count, errors = wiki_records.check_parity(records_dir)
        self.assertEqual(errors, [])
        self.assertEqual(count, len(list(records_dir.glob("*/entity.json"))))

    def test_entity_is_split_into_type_specific_ledgers(self):
        folder = ROOT / "relations" / "entities" / "char.chen-pingan"
        if not folder.is_dir():
            self.skipTest("Run scripts/wiki_records.py import first")
        self.assertTrue((folder / "entity.json").is_file())
        for filename in ("aliases.jsonl", "translation.jsonl", "facts.jsonl", "relations.jsonl", "content.jsonl"):
            self.assertTrue((folder / filename).is_file(), filename)
        self.assertFalse((ROOT / "relations" / "cards").exists())

    def test_entity_attribute_change_updates_generated_frontmatter(self):
        records_dir = ROOT / "relations" / "entities"
        path = records_dir / "char.chen-pingan" / "entity.json"
        if not path.is_file():
            self.skipTest("Run scripts/wiki_records.py import first")
        _, card = next(
            item for item in wiki_records.load_all_records(records_dir)
            if item[1]["entity_id"] == "char.chen-pingan"
        )
        ru = next(record for record in card["statements"] if record.get("field") == "ru")
        ru["value"] = "Тестовое имя"
        rendered = wiki_records.render_card(card)
        metadata, body = wiki_tool.parse_frontmatter(rendered, Path("fixture.md"))
        self.assertEqual(metadata["ru"], "Тестовое имя")
        original = Path(ROOT / "wiki" / card["source_path"].removeprefix("wiki/")).read_text(encoding="utf-8")
        original_body = wiki_tool.parse_frontmatter(original, Path("fixture.md"))[1]
        self.assertEqual(body, original_body)


if __name__ == "__main__":
    unittest.main()
