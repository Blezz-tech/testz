import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import audit_temporal_coverage as audit


class TemporalCoverageAuditTests(unittest.TestCase):
    def test_scope_classes_fail_closed_on_unparsed_and_invalid_dates(self):
        self.assertEqual(audit.classify_temporal_scope({"chapter_scope": {"known_from_chapter": 4}}), "scoped")
        self.assertEqual(audit.classify_temporal_scope({
            "chapter_scope": {"chapter_from": 2, "chapter_to": 5}
        }), "scoped")
        self.assertEqual(audit.classify_temporal_scope({
            "chapter_scope": {"chapter_from": 0, "chapter_to": 0}
        }), "zero_chapter_scope")
        self.assertEqual(audit.classify_temporal_scope({
            "chapter_scope": {"temporal_status": "spoiler_gate_unparsed"}
        }), "spoiler_gate_unparsed")
        self.assertEqual(audit.classify_temporal_scope({
            "chapter_scope": {"known_from_chapter": True}
        }), "invalid_scope_value")
        self.assertEqual(audit.classify_temporal_scope({"chapter_scope": {}}), "unscoped")

    def test_audit_is_read_only_and_emits_exact_candidate_source_ids(self):
        cards = [(Path("fixture"), {
            "entity_id": "char.alpha",
            "source_path": "wiki/characters/alpha.md",
            "statements": [
                {"kind": "frontmatter", "text": "not a body"},
                {"kind": "markdown_text", "record_id": "wiki/char.alpha/content/1",
                 "section": "Правила перевода", "chapter_scope": {"temporal_status": "unclassified"},
                 "text": "Не размеченное правило цитата."},
                {"kind": "markdown_text", "record_id": "wiki/char.alpha/content/2",
                 "section": "Отношения и регистр", "chapter_scope": {"temporal_status": "spoiler_gate_unparsed"},
                 "text": "Спойлерный блок."},
                {"kind": "markdown_text", "record_id": "wiki/char.alpha/content/3",
                 "section": "Описание", "chapter_scope": {"chapter_from": 1, "chapter_to": 2},
                 "text": "Безопасный по главам блок."},
            ],
        })]
        report = audit.audit_records(cards)
        self.assertEqual(report["body_records"], 3)
        self.assertEqual(report["totals"]["unscoped"], 1)
        self.assertEqual(report["totals"]["spoiler_gate_unparsed"], 1)
        self.assertEqual(len(report["candidates"]), 2)
        rendered = audit.render_report(report, category="translation", limit=10)
        self.assertIn("wiki/char.alpha/content/1", rendered)
        self.assertIn("Не размеченное правило цитата.", rendered)
        self.assertIn("не назначает главы", rendered)
        self.assertNotIn("Спойлерный блок.", rendered)

    def test_limit_and_category_filter_apply_to_review_list(self):
        cards = [(Path("fixture"), {"entity_id": "char.a", "source_path": "wiki/a.md", "statements": [
            {"kind": "markdown_text", "record_id": f"wiki/a/content/{i}",
             "section": section, "chapter_scope": {"temporal_status": "unclassified"}, "text": f"Текст {i}"}
            for i, section in enumerate(("Правила перевода", "Контекст", "Отношения и регистр"), 1)
        ]})]
        report = audit.audit_records(cards)
        translation = audit.render_report(report, category="translation", limit=1)
        self.assertIn("Показано: **1** из **1**", translation)
        self.assertNotIn("Контекст", translation)
        all_items = audit.render_report(report, category="all", limit=2)
        self.assertIn("Показано: **2** из **3**", all_items)


if __name__ == "__main__":
    unittest.main()
