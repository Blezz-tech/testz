import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import retrieve_wiki_context as retrieval


class WikiContextRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.cards = [(Path("unused"), {
            "entity_id": "loc.niping-alley",
            "source_path": "wiki/locations/niping-alley.md",
            "statements": [
                {
                    "kind": "frontmatter",
                    "original_metadata": {"id": "loc.niping-alley", "zh": "泥瓶巷", "ru": "Переулок Глиняных Кувшинов"},
                },
                {
                    "record_id": "wiki/loc.niping-alley/content/0001",
                    "kind": "markdown_text",
                    "section": "Описание",
                    "chapter_scope": {
                        "chapter_from": 2, "chapter_to": 2,
                        "known_from_chapter": 3, "temporal_status": "spoiler_gated",
                    },
                    "status": "imported_unreviewed",
                    "text": "Переулок Глиняных Кувшинов (`泥瓶巷`) — бедная улица.\n",
                },
                {
                    "record_id": "wiki/loc.niping-alley/content/0002",
                    "kind": "markdown_text",
                    "section": "История",
                    "chapter_scope": {
                        "chapter_from": 4, "chapter_to": 4,
                        "known_from_chapter": 4, "temporal_status": "explicit_chapter_heading",
                    },
                    "text": "Поздняя история 泥瓶巷.",
                },
                {
                    "record_id": "wiki/loc.niping-alley/content/0003",
                    "kind": "markdown_text",
                    "section": "Заметки",
                    "chapter_scope": {
                        "chapter_from": None, "chapter_to": None,
                        "known_from_chapter": None, "temporal_status": "unclassified",
                    },
                    "text": "Неразмеченная справка о 泥瓶巷.",
                },
                {
                    "record_id": "wiki/loc.niping-alley/content/0004",
                    "kind": "html_or_spoiler",
                    "section": "Хронология",
                    "chapter_scope": {
                        "chapter_from": None, "chapter_to": None,
                        "known_from_chapter": None, "temporal_status": "spoiler_gate_unparsed",
                    },
                    "text": "Неопределённый спойлер 泥瓶巷.",
                },
                {
                    "record_id": "wiki/loc.niping-alley/content/0005",
                    "kind": "markdown_heading",
                    "section": "Заголовок",
                    "chapter_scope": {
                        "chapter_from": 1, "chapter_to": 1,
                        "known_from_chapter": None, "temporal_status": "explicit_chapter_heading",
                    },
                    "text": "# 泥瓶巷",
                },
            ],
        }), (Path("unused"), {
            "entity_id": "loc.small-town",
            "source_path": "wiki/locations/small-town.md",
            "statements": [{
                "kind": "frontmatter",
                "original_metadata": {"id": "loc.small-town", "zh": "小镇"},
            }, {
                "record_id": "wiki/loc.small-town/content/0001",
                "kind": "markdown_list_or_quote",
                "section": "Правила перевода",
                "chapter_scope": {
                    "chapter_from": 1, "chapter_to": 1,
                    "known_from_chapter": None, "temporal_status": "explicit_chapter_heading",
                },
                "links": [{"target_entity_id": "loc.niping-alley"}],
                "text": "Названия улиц: 泥瓶巷 — Переулок Глиняных Кувшинов.",
            }],
        })]

    def test_search_returns_exact_temporally_safe_source_block(self):
        results = retrieval.search_records(self.cards, "泥瓶巷", chapter=3)
        ids = [item["record_id"] for item in results]
        self.assertEqual(ids[0], "wiki/loc.niping-alley/content/0001")
        self.assertIn("wiki/loc.small-town/content/0001", ids)
        self.assertEqual(results[0]["source_path"], "wiki/locations/niping-alley.md")
        self.assertEqual(results[0]["entity_relevance"], "entity_card")
        rendered = retrieval.render_results("泥瓶巷", 3, results, include_unscoped=False)
        self.assertIn("без пересказа", rendered)
        self.assertIn("не сверены здесь с оригиналом", rendered)
        self.assertIn("основание в Wiki: `spoiler_gated` (непроверенная подсказка)", rendered)
        self.assertIn("Переулок Глиняных Кувшинов (`泥瓶巷`) — бедная улица.", rendered)
        self.assertNotIn("Поздняя история", rendered)

    def test_unscoped_requires_opt_in_but_unparsed_spoiler_stays_hidden(self):
        default = retrieval.search_records(self.cards, "泥瓶巷", chapter=3)
        opted_in = retrieval.search_records(self.cards, "泥瓶巷", chapter=3, include_unscoped=True)
        self.assertNotIn("content/0003", [item["record_id"] for item in default])
        self.assertTrue(any(item["record_id"].endswith("content/0003") for item in opted_in))
        self.assertNotIn("content/0004", [item["record_id"] for item in opted_in])
        rendered = retrieval.render_results("泥瓶巷", 3, opted_in, include_unscoped=True)
        self.assertIn("могут содержать спойлеры", rendered)

    def test_real_wiki_pilot_queries_respect_entity_and_spoiler_gates(self):
        import wiki_records

        cards = wiki_records.load_all_records(wiki_records.DEFAULT_RECORDS)
        before_gate = retrieval.search_records(cards, "阿良 годы спустя", chapter=178)
        at_gate = retrieval.search_records(cards, "阿良 годы спустя", chapter=179)
        self.assertFalse(any(item["record_id"] == "wiki/char.aliang/content/00077" for item in before_gate))
        self.assertEqual(at_gate[0]["record_id"], "wiki/char.aliang/content/00077")

        default_translation = retrieval.search_records(
            cards, "泥瓶巷 смысловой перевод", chapter=1
        )
        reviewed_translation = retrieval.search_records(
            cards, "泥瓶巷 смысловой перевод", chapter=1, include_unscoped=True
        )
        self.assertFalse(default_translation)
        self.assertEqual(reviewed_translation[0]["record_id"], "wiki/loc.niping-alley/content/00016")
        self.assertEqual(
            reviewed_translation[0]["temporal_visibility"],
            "неразмеченный фрагмент (включён вручную)",
        )

    def test_slash_separated_chinese_aliases_resolve_entity_independently(self):
        cards = [(Path("unused"), {
            "entity_id": "artifact.dual-name",
            "source_path": "wiki/artifacts/dual-name.md",
            "statements": [
                {"kind": "frontmatter", "original_metadata": {"zh": "笼中雀 / 井中月"}},
                {"kind": "markdown_text", "record_id": "wiki/artifact.dual-name/content/1",
                 "section": "Описание", "chapter_scope": {"chapter_from": 1, "chapter_to": 1},
                 "text": "井中月是此物的别称。"},
            ],
        })]
        results = retrieval.search_records(cards, "井中月", chapter=1)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["matched_entity_ids"], ["artifact.dual-name"])
        self.assertEqual(results[0]["entity_relevance"], "entity_card")

    def test_limit_and_bad_inputs_are_validated(self):
        with self.assertRaisesRegex(ValueError, "пустым"):
            retrieval.search_records(self.cards, "  ", chapter=1)
        with self.assertRaisesRegex(ValueError, "положительным"):
            retrieval.search_records(self.cards, "泥瓶巷", chapter=1, limit=0)
        with self.assertRaisesRegex(ValueError, "номер главы"):
            retrieval.search_records(self.cards, "泥瓶巷", chapter=True)

    def test_markdown_fence_cannot_be_closed_by_source_text(self):
        self.assertEqual(retrieval.markdown_fence("text with ``` and ````"), "`````")


if __name__ == "__main__":
    unittest.main()
