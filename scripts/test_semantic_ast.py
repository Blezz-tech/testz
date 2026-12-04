import json
import tempfile
import unittest
from pathlib import Path

from semantic_ast import build, collect_matches, render_annotated, make_segments


class SemanticAstTests(unittest.TestCase):
    def setUp(self):
        self.entities = {
            "char.alpha": {"id": "char.alpha", "first_chapter": 1, "parent": None},
            "loc.long": {"id": "loc.long", "first_chapter": 1, "parent": None},
            "char.future": {"id": "char.future", "first_chapter": 9, "parent": None},
            "char.amb1": {"id": "char.amb1", "first_chapter": 1, "parent": None},
            "char.amb2": {"id": "char.amb2", "first_chapter": 1, "parent": None},
        }

    def test_longest_match_wins_and_future_entities_are_filtered(self):
        text = "甲乙丙，甲乙"
        lookup = {"甲": ["char.alpha"], "甲乙丙": ["loc.long"], "甲乙": ["char.future"]}
        matches, review = collect_matches(text, lookup, self.entities, 1)
        self.assertEqual([(m["start"], m["end"], m["ids"]) for m in matches],
                         [(0, 3, ["loc.long"]), (4, 5, ["char.alpha"])])
        self.assertEqual(len(review), 1)
        self.assertEqual(review[0]["reason"], "overlap_suppressed")
        self.assertNotIn("char.future", [entity_id for match in matches for entity_id in match["ids"]])

    def test_ambiguous_surface_is_not_tagged(self):
        matches, review = collect_matches("甲乙", {"甲乙": ["char.amb1", "char.amb2"]}, self.entities, 1)
        self.assertEqual(matches, [])
        self.assertEqual(review[0]["reason"], "multiple_wiki_targets")

    def test_rendering_preserves_source_around_entities(self):
        source = "看见甲乙。"
        matches, _ = collect_matches(source, {"甲乙": ["char.alpha"]}, self.entities, 1)
        segments = make_segments(source, matches)
        self.assertEqual(render_annotated(segments), "看见{{char.alpha|甲乙}}。")
        self.assertEqual("".join(seg.get("text", seg.get("surface", "")) for seg in segments), source)

    def test_build_writes_all_stages_and_offsets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "0001.md"
            source.write_text("第一章\n甲乙。", encoding="utf-8")
            index = root / "index.json"
            index.write_text(json.dumps({
                "schema_version": "test",
                "entities": {"char.alpha": {"id": "char.alpha", "type": "character", "zh": "甲乙",
                    "zh_aliases": [], "ru": "Альфа", "ru_aliases": [], "first_chapter": 1,
                    "scan_skip": False, "links_to": [], "path": "wiki/alpha.md"}},
                "zh_lookup": {"甲乙": ["char.alpha"]},
            }), encoding="utf-8")
            out = build(source, index, root / "ast")
            self.assertEqual({p.name for p in out.iterdir()}, {
                "01-annotated.md", "02-ast.json", "03-wiki-subgraph.json", "04-review.json"
            })
            ast = json.loads((out / "02-ast.json").read_text(encoding="utf-8"))
            entity = next(seg for seg in ast["segments"] if seg["kind"] == "entity")
            self.assertEqual(source.read_text(encoding="utf-8")[entity["start"]:entity["end"]], entity["surface"])
            self.assertEqual(ast["entity_ids"], ["char.alpha"])


if __name__ == "__main__":
    unittest.main()
