import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import wiki_records  # noqa: E402
import wiki_tool  # noqa: E402


class WikiRecordsTests(unittest.TestCase):
    def test_relation_frontmatter_is_lossless_in_record_round_trip(self):
        source = (
            "---\n"
            "id: char.a\n"
            "type: character\n"
            "zh: 甲\n"
            "ru: А\n"
            "first_chapter: 1\n"
            "relations:\n"
            "  - predicate: ученик\n"
            "    target: char.b\n"
            "    chapter: 12\n"
            "    until_chapter: 44\n"
            "---\n"
            "# А\n"
        )
        metadata, _ = wiki_tool.parse_frontmatter(source, Path("fixture.md"))
        _, header, body, _ = wiki_records.split_document(source, Path("fixture.md"), wiki_tool)
        statements = [{
            "record_id": "wiki/char.a/frontmatter/0001", "subject": "char.a",
            "predicate": "wiki.frontmatter", "kind": "frontmatter",
            "original_metadata": metadata, "section": "frontmatter", "order": 0, "text": header,
        }]
        for order, (field, value) in enumerate(metadata.items(), start=1):
            statements.append({
                "record_id": f"wiki/char.a/attribute/{field}", "subject": "char.a",
                "predicate": f"entity.attribute.{field}", "kind": "entity_attribute",
                "field": field, "value": value, "order": order,
            })
        statements.append({
            "record_id": "wiki/char.a/content/00001", "subject": "char.a",
            "predicate": "wiki.content", "kind": "markdown_text",
            "section": "Без раздела", "order": len(statements), "text": body,
        })
        card = {
            "schema": "wiki-knowledge-records/v1", "entity_id": "char.a",
            "source_path": "wiki/characters/a.md", "statements": statements,
        }
        self.assertEqual(wiki_records.render_card(card), source)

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
        records_dir = wiki_records.DEFAULT_RECORDS
        count, errors = wiki_records.check_parity(records_dir)
        self.assertEqual(errors, [])
        self.assertEqual(count, len(list(records_dir.glob("*/entity.json"))))

    def test_entity_is_split_into_type_specific_ledgers(self):
        wiki_records.load_all_records(wiki_records.DEFAULT_RECORDS)
        folder = wiki_records.DEFAULT_RECORDS / "char.chen-pingan"
        self.assertTrue((folder / "entity.json").is_file())
        for filename in ("aliases.jsonl", "translation.jsonl", "facts.jsonl", "relations.jsonl", "content.jsonl"):
            self.assertTrue((folder / filename).is_file(), filename)
        self.assertFalse((ROOT / "relations" / "cards").exists())

    def test_entity_attribute_change_updates_generated_frontmatter(self):
        records_dir = wiki_records.DEFAULT_RECORDS
        wiki_records.load_all_records(records_dir)
        path = records_dir / "char.chen-pingan" / "entity.json"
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
