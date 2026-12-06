import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import translation_brief


class TranslationBriefTests(unittest.TestCase):
    def test_relation_visibility_requires_temporal_anchor_and_obeys_both_clocks(self):
        self.assertFalse(translation_brief.relation_active_at({"chapter": None}, chapter=10))
        self.assertFalse(translation_brief.relation_active_at(
            {"chapter": 4, "known_from": 2}, chapter=3
        ))
        self.assertFalse(translation_brief.relation_active_at(
            {"chapter": 2, "known_from": 5}, chapter=4
        ))
        self.assertTrue(translation_brief.relation_active_at(
            {"chapter": 2, "until_chapter": 6, "known_from": 3}, chapter=3
        ))
        self.assertFalse(translation_brief.relation_active_at(
            {"chapter": 2, "until_chapter": 6, "known_from": 3}, chapter=7
        ))
        self.assertFalse(translation_brief.relation_active_at(
            {"chapter": "2", "known_from": 1}, chapter=3
        ))
        self.assertFalse(translation_brief.relation_active_at(
            {"chapter": 2, "until_chapter": 1, "known_from": 1}, chapter=3
        ))

    def test_brief_shows_only_temporally_safe_registered_relations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapter = root / "0003.md"
            chapter.write_text("甲出现在这里。", encoding="utf-8")
            index = {
                "entities": {
                    "char.alpha": {"id": "char.alpha", "type": "character", "zh": "甲",
                                   "zh_aliases": [], "ru": "Альфа", "first_chapter": 1,
                                   "path": "wiki/alpha.md"},
                    "char.beta": {"id": "char.beta", "type": "character", "zh": "乙",
                                  "zh_aliases": [], "ru": "Бета", "first_chapter": 1,
                                  "path": "wiki/beta.md"},
                    "char.future": {"id": "char.future", "type": "character", "zh": "丙",
                                    "zh_aliases": [], "ru": "Будущий", "first_chapter": 5,
                                    "path": "wiki/future.md"},
                },
                "zh_lookup": {"甲": ["char.alpha"]},
                "relation_graph": [
                    {"subject": "char.alpha", "predicate": "уважает", "target": "char.beta",
                     "chapter": 2, "until_chapter": 4, "known_from": 3},
                    {"subject": "char.alpha", "predicate": "боится", "target": "char.beta",
                     "chapter": 1, "until_chapter": None, "known_from": 4},
                    {"subject": "char.alpha", "predicate": "связан с", "target": "char.future",
                     "chapter": 1, "until_chapter": None, "known_from": 1},
                    {"subject": "char.alpha", "predicate": "UNSCOPED-RELATION", "target": "char.beta",
                     "chapter": None, "until_chapter": None, "known_from": None},
                ],
            }
            brief = translation_brief.build_brief(
                chapter, index, root / "entities", chapter=3
            )
            self.assertIn("уважает", brief)
            self.assertIn("wiki/alpha.md", brief)
            self.assertNotIn("боится", brief)
            self.assertNotIn("char.future", brief)
            self.assertIn("Скрыто связей с сущностями", brief)
            self.assertNotIn("UNSCOPED-RELATION", brief)
            self.assertIn("не вывод из совместного участия", brief)

    def test_chapter_registry_blocks_duplicates_and_missing_stubs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "0749.md"
            entries = {"entries": [{"file": "0749.md", "status": "duplicate", "duplicate_of": "0748"}]}
            with self.assertRaisesRegex(ValueError, "дубликат 0748"):
                translation_brief.chapter_registry_entry(path, entries)
            entries["entries"][0].update(status="missing_stub", duplicate_of=None)
            with self.assertRaisesRegex(ValueError, "заглушка"):
                translation_brief.chapter_registry_entry(path, entries)

    def test_registry_hash_detects_a_changed_source_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "0001.md"
            path.write_text("original", encoding="utf-8")
            expected = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
            translation_brief.validate_chapter_source(path, {"sha256_16": expected})
            path.write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "не совпадает с реестром"):
                translation_brief.validate_chapter_source(path, {"sha256_16": expected})

    def test_chapter_number_comes_from_title_not_sequence_filename(self):
        entry = {"id": "0749", "chapter_number_in_title": 747}
        self.assertEqual(translation_brief.resolve_chapter_number(entry), 747)
        self.assertEqual(translation_brief.resolve_chapter_number(entry, override=746), 746)
        self.assertEqual(translation_brief.resolve_chapter_number({"entry_type": "foreword"}), 0)

    def test_markdown_fence_cannot_be_closed_by_source_text(self):
        fence = translation_brief.markdown_fence("source contains ``` and ````")
        self.assertEqual(len(fence), 5)

    def test_brief_filters_future_entities_and_unscoped_notes_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapter = root / "0001.md"
            chapter.write_text("第一章，甲出现。乙也在原文中。", encoding="utf-8")
            records = root / "entities"
            folder = records / "char.alpha"
            folder.mkdir(parents=True)
            (folder / "translation.jsonl").write_text("\n".join([
                json.dumps({"record_id": "alpha/safe/1", "record_type": "chapter_fact_text", "kind": "markdown_text",
                            "chapter_scope": {"chapter_from": 1, "chapter_to": 1, "known_from_chapter": None},
                            "status": "imported_unreviewed", "text": "SAFE-CURRENT-CONTEXT"}),
                json.dumps({"record_id": "alpha/future/1", "record_type": "chapter_fact_text", "kind": "markdown_text",
                            "chapter_scope": {"chapter_from": 2, "chapter_to": 2, "known_from_chapter": None},
                            "status": "imported_unreviewed", "text": "FUTURE-SPOILER"}),
                json.dumps({"record_id": "alpha/synopsis/1", "record_type": "chapter_fact_text", "kind": "markdown_text",
                            "chapter_scope": {"chapter_from": 0, "chapter_to": 0, "known_from_chapter": None},
                            "status": "imported_unreviewed", "text": "SYNOPSIS-SPOILER"}),
                json.dumps({"record_id": "alpha/unscoped/1", "record_type": "translation_note", "kind": "markdown_list_or_quote",
                            "chapter_scope": {"chapter_from": None, "chapter_to": None, "known_from_chapter": None},
                            "status": "imported_unreviewed", "text": "UNSCOPED-NOTE"}),
                json.dumps({"record_id": "alpha/relation/1", "record_type": "relation_section_note", "kind": "markdown_text",
                            "chapter_scope": {"chapter_from": None, "chapter_to": None, "known_from_chapter": None},
                            "status": "imported_unreviewed", "text": "UNSCOPED-RELATION"}),
            ]) + "\n", encoding="utf-8")
            index = {
                "entities": {
                    "char.alpha": {"id": "char.alpha", "type": "character", "zh": "甲", "zh_aliases": [],
                                   "ru": "Альфа", "ru_aliases": [], "pinyin": "Jia", "palladius": "Цзя",
                                   "first_chapter": 1, "path": "wiki/alpha.md"},
                    "char.future": {"id": "char.future", "type": "character", "zh": "乙", "zh_aliases": [],
                                    "ru": "Будущий", "first_chapter": 5, "path": "wiki/future.md"},
                },
                "zh_lookup": {"甲": ["char.alpha"], "乙": ["char.future"]},
            }
            brief = translation_brief.build_brief(chapter, index, records, chapter=1)
            self.assertIn("Альфа", brief)
            self.assertNotIn("Будущий", brief)
            self.assertIn("SAFE-CURRENT-CONTEXT", brief)
            self.assertNotIn("FUTURE-SPOILER", brief)
            self.assertNotIn("SYNOPSIS-SPOILER", brief)
            self.assertNotIn("UNSCOPED-NOTE", brief)
            self.assertNotIn("UNSCOPED-RELATION", brief)
            self.assertIn("не проверено по оригиналу", brief)

    def test_current_chapter_notes_are_kept_when_applying_limit(self):
        notes = [
            {"record_id": f"old/{number}", "order": number,
             "chapter_scope": {"chapter_from": number, "chapter_to": number}}
            for number in range(1, 6)
        ]
        notes.append({"record_id": "current/1", "order": 6,
                      "chapter_scope": {"chapter_from": 10, "chapter_to": 10}})
        selected, omitted = translation_brief.select_recent_notes(notes, chapter=10, limit=3)
        self.assertEqual({item["record_id"] for item in selected}, {"old/4", "old/5", "current/1"})
        self.assertEqual(omitted, 3)

    def test_future_identity_collision_suppresses_current_entity_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            chapter = Path(tmp) / "0001.md"
            chapter.write_text("甲在原文中。", encoding="utf-8")
            index = {"entities": {
                "char.alpha": {"id": "char.alpha", "type": "character", "zh": "甲", "zh_aliases": [],
                               "ru": "Альфа", "first_chapter": 1, "path": "wiki/alpha.md"},
                "char.later": {"id": "char.later", "type": "character", "zh": "甲", "zh_aliases": [],
                               "ru": "Поздний", "first_chapter": 9, "path": "wiki/later.md"},
            }, "zh_lookup": {"甲": ["char.alpha", "char.later"]}}
            brief = translation_brief.build_brief(chapter, index, Path(tmp) / "entities", chapter=1)
            self.assertNotIn("Альфа", brief)
            self.assertNotIn("Поздний", brief)
            self.assertIn("Совпадения, скрытые анти-спойлерным фильтром", brief)
            self.assertIn("скрытых кандидатных карточек", brief)

    def test_unscoped_translation_notes_require_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapter = root / "0001.md"
            chapter.write_text("甲", encoding="utf-8")
            folder = root / "entities" / "char.alpha"
            folder.mkdir(parents=True)
            (folder / "translation.jsonl").write_text(json.dumps({
                "record_id": "alpha/note/1", "record_type": "translation_note", "kind": "markdown_text",
                "chapter_scope": {"chapter_from": None, "chapter_to": None, "known_from_chapter": None},
                "status": "imported_unreviewed", "text": "UNSCOPED-NOTE",
            }) + "\n", encoding="utf-8")
            index = {"entities": {"char.alpha": {"id": "char.alpha", "type": "character", "zh": "甲",
                      "zh_aliases": [], "ru": "Альфа", "first_chapter": 1, "path": "wiki/alpha.md"}},
                     "zh_lookup": {"甲": ["char.alpha"]}}
            default = translation_brief.build_brief(chapter, index, root / "entities", chapter=1)
            opted_in = translation_brief.build_brief(chapter, index, root / "entities", chapter=1,
                                                      include_unscoped_notes=True)
            self.assertNotIn("UNSCOPED-NOTE", default)
            self.assertIn("UNSCOPED-NOTE", opted_in)
            self.assertIn("могут содержать спойлеры", opted_in)


if __name__ == "__main__":
    unittest.main()
