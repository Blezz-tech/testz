import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import wiki_tool


class WikiToolRelationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.wiki = self.root / "wiki"
        (self.wiki / "characters").mkdir(parents=True)
        self.index_file = self.wiki / "_index.json"
        self.dictionary_file = self.wiki / "dictionaries" / "all_wiki_objects.json"
        self.patches = [
            patch.object(wiki_tool, "WIKI_DIR", self.wiki),
            patch.object(wiki_tool, "INDEX_FILE", self.index_file),
            patch.object(wiki_tool, "DICTIONARY_FILE", self.dictionary_file),
        ]
        for item in self.patches:
            item.start()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda: [item.stop() for item in reversed(self.patches)])

    def card(self, entity_id, zh, ru, extra=""):
        return (
            "---\n"
            f"id: {entity_id}\n"
            "type: character\n"
            f"zh: {zh}\n"
            f"ru: {ru}\n"
            "first_chapter: 1\n"
            f"{extra}"
            "---\n"
            f"# {ru}\n"
        )

    def test_nested_yaml_relations_build_timed_graph(self):
        (self.wiki / "characters" / "a.md").write_text(
            self.card(
                "char.a", "甲", "А",
                "zh_aliases:\n  - 阿甲\n"
                "relations:\n"
                "  - predicate: ученик\n"
                "    target: char.b\n"
                "    chapter: 12\n"
                "    until_chapter: 45\n"
                "    known_from: 14\n",
            ),
            encoding="utf-8",
        )
        (self.wiki / "characters" / "b.md").write_text(
            self.card("char.b", "乙", "Б"), encoding="utf-8"
        )

        meta, _ = wiki_tool.read_meta(self.wiki / "characters" / "a.md")
        self.assertEqual(meta["zh_aliases"], ["阿甲"])
        index = wiki_tool.build_index(verbose=False)
        self.assertEqual(len(index["relation_graph"]), 1)
        edge = index["relation_graph"][0]
        self.assertEqual(edge["subject"], "char.a")
        self.assertEqual(edge["target"], "char.b")
        self.assertEqual(edge["known_from"], 14)
        self.assertFalse(wiki_tool.relation_visible_at(edge, 11))
        self.assertFalse(wiki_tool.relation_visible_at(edge, 12))
        self.assertTrue(wiki_tool.relation_visible_at(edge, 14))
        self.assertTrue(wiki_tool.relation_visible_at(edge, 45))
        self.assertFalse(wiki_tool.relation_visible_at(edge, 46))
        self.assertEqual(len(wiki_tool.relations_for_entity(index, "char.b", 12)), 0)
        self.assertEqual(len(wiki_tool.relations_for_entity(index, "char.b", 14)), 1)

    def test_scan_prints_relations_active_at_the_chapter(self):
        (self.wiki / "characters" / "a.md").write_text(
            self.card(
                "char.a", "甲", "А",
                "relations:\n  - predicate: ученик\n    target: char.b\n    chapter: 12\n",
            ), encoding="utf-8",
        )
        (self.wiki / "characters" / "b.md").write_text(
            self.card("char.b", "乙", "Б"), encoding="utf-8"
        )
        chapter = self.root / "00012.md"
        chapter.write_text("甲拜乙为师。", encoding="utf-8")
        output = StringIO()
        with redirect_stdout(output):
            wiki_tool.scan_chapter(chapter, 12)
        self.assertIn("Связи на главу 12", output.getvalue())
        self.assertIn("[ученик]", output.getvalue())
        self.assertIn("char.b", output.getvalue())

    def test_relation_target_must_resolve_to_wiki_entity(self):
        (self.wiki / "characters" / "a.md").write_text(
            self.card("char.a", "甲", "А", "relations:\n  - predicate: ученик\n    target: char.missing\n"),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "target .* отсутствует"):
            wiki_tool.build_index(verbose=False)

    def test_invalid_interval_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "until_chapter не может быть меньше chapter"):
            wiki_tool.validate_relations(
                [{"predicate": "ученик", "target": "char.b", "chapter": 45, "until_chapter": 12}],
                Path("fixture.md"),
            )


if __name__ == "__main__":
    unittest.main()
