import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import audit_explicit_temporal_hints as audit


class ExplicitTemporalHintTests(unittest.TestCase):
    def test_only_unscoped_explicit_reveal_with_exact_chapter_name_becomes_review_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapter_dir = root / "chapters" / "zh"
            chapter_dir.mkdir(parents=True)
            original = "开篇说明。\n\n少年问道：“丹书真迹是什么？”\n"
            chapter_file = chapter_dir / "0002.md"
            chapter_file.write_text(original, encoding="utf-8")
            card = {
                "entity_id": "artifact.manual",
                "source_path": "wiki/artifacts/manual.md",
                "statements": [
                    {"kind": "frontmatter", "original_metadata": {"zh": "丹书真迹", "first_chapter": 2}},
                    {"kind": "markdown_text", "record_id": "wiki/artifact.manual/content/1",
                     "section": "Правила перевода", "chapter_scope": {"temporal_status": "unclassified"},
                     "text": "**Название раскрыто в главе 2.**\n"},
                    {"kind": "markdown_text", "record_id": "wiki/artifact.manual/content/2",
                     "section": "Правила перевода", "chapter_scope": {"chapter_from": 2, "chapter_to": 2},
                     "text": "Уже размечено в главе 2."},
                    {"kind": "markdown_text", "record_id": "wiki/artifact.manual/content/3",
                     "section": "Правила перевода", "chapter_scope": {"temporal_status": "unclassified"},
                     "text": "Упоминание главы 2 без явного раскрытия."},
                    {"kind": "markdown_text", "record_id": "wiki/artifact.manual/content/4",
                     "section": "Правила перевода", "chapter_scope": {"temporal_status": "unclassified"},
                     "text": "Название связано с обычаем; в главе 2 названию придают смысл."},
                    {"kind": "markdown_text", "record_id": "wiki/artifact.manual/content/5",
                     "section": "Правила перевода", "chapter_scope": {"temporal_status": "unclassified"},
                     "text": "При первом появлении в главе 2 название переводится полностью."},
                    {"kind": "markdown_text", "record_id": "wiki/artifact.manual/content/6",
                     "section": "Правила перевода", "chapter_scope": {"temporal_status": "unclassified"},
                     "text": "До раскрытия полного имени в главе 2 используйте описательную форму."},
                ],
            }
            registry = {"entries": [{"chapter_number_in_title": 2, "file": "0002.md", "status": "ok"}]}
            candidates = audit.collect_candidates([(Path("unused"), card)], registry, root)
            self.assertEqual(len(candidates), 3)
            self.assertEqual(
                [item["record_id"] for item in candidates],
                ["wiki/artifact.manual/content/1", "wiki/artifact.manual/content/5", "wiki/artifact.manual/content/6"],
            )
            candidates_by_id = {item["record_id"]: item for item in candidates}
            candidate = candidates_by_id["wiki/artifact.manual/content/1"]
            self.assertEqual(candidate["review_status"], "candidate_only")
            self.assertEqual(candidate["candidate_known_from_chapter"], 2)
            first_appearance = candidates_by_id["wiki/artifact.manual/content/5"]
            self.assertEqual(first_appearance["hint_type"], "first_appearance")
            self.assertIsNone(first_appearance["candidate_known_from_chapter"])
            self.assertEqual(first_appearance["imported_first_chapter_unverified"], 2)
            self.assertIn("not proof of first appearance", first_appearance["warning"].lower())
            self.assertEqual(candidate["chapter_evidence"]["matched_wiki_or_entity_term"], "丹书真迹")
            quote = candidate["chapter_evidence"]["quote"]
            self.assertIn("丹书真迹", quote)
            self.assertEqual(
                original[candidate["chapter_evidence"]["start_offset"]:candidate["chapter_evidence"]["end_offset"]],
                quote,
            )
            self.assertEqual(candidate["chapter_evidence"]["source_sha256"], hashlib.sha256(chapter_file.read_bytes()).hexdigest())
            rendered = audit.render_candidates(candidates)
            self.assertIn("ничего не записано в Wiki".lower(), rendered.lower())
            self.assertIn("не утверждение экстрактора", rendered)

    def test_no_candidate_without_unique_chapter_mapping_or_exact_original_term(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chapter_dir = root / "chapters" / "zh"
            chapter_dir.mkdir(parents=True)
            (chapter_dir / "0002.md").write_text("这里没有实体名。", encoding="utf-8")
            card = {"entity_id": "artifact.manual", "source_path": "wiki/manual.md", "statements": [
                {"kind": "frontmatter", "original_metadata": {"zh": "丹书真迹"}},
                {"kind": "markdown_text", "record_id": "wiki/artifact.manual/content/1",
                 "section": "Правила перевода", "chapter_scope": {},
                 "text": "Название раскрыто в главе 2."},
            ]}
            registry = {"entries": [
                {"chapter_number_in_title": 2, "file": "0002.md", "status": "ok"},
                {"chapter_number_in_title": 2, "file": "0003.md", "status": "ok"},
            ]}
            self.assertEqual(audit.collect_candidates([(Path("unused"), card)], registry, root), [])


if __name__ == "__main__":
    unittest.main()
