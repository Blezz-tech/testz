import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import export_docx

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ExportDocxTests(unittest.TestCase):
    def _inspect_docx(self, path: Path) -> tuple[list[str], list[str]]:
        h3s: list[str] = []
        body_ps: list[str] = []
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            self.assertEqual(
                names,
                {
                    "[Content_Types].xml",
                    "_rels/.rels",
                    "word/_rels/document.xml.rels",
                    "word/styles.xml",
                    "word/document.xml",
                },
            )
            for member in names:
                ET.fromstring(zf.read(member))

            doc = ET.fromstring(zf.read("word/document.xml"))
            body = doc.find(W + "body")
            self.assertIsNotNone(body)
            for child in list(body):
                if child.tag == W + "sectPr":
                    continue
                # Строго только <w:p> — никаких таблиц, колонтитулов и прочего
                self.assertEqual(child.tag, W + "p")
                ppr = child.find(W + "pPr")
                text = "".join(t.text or "" for t in child.iter(W + "t"))
                if ppr is None:
                    body_ps.append(text)
                else:
                    style = ppr.find(W + "pStyle")
                    self.assertIsNotNone(style)
                    self.assertEqual(style.attrib.get(W + "val"), "Heading3")
                    h3s.append(text)
        return h3s, body_ps

    def test_ru_only_h3_and_paragraphs_strips_notes_and_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ch = root / "0001.md"
            ch.write_text(
                "---\nchapter: 1\ntitle_ru: Проба\n---\n\n"
                "# Глава 1. Проба\n\n"
                "Обычный **жирный** и *курсивный* текст[^1] с [ссылкой](https://example.com).\n\n"
                "---\n\n"
                "### Примечания\n\n"
                "[^1]: Текст примечания.\n",
                encoding="utf-8",
            )
            out = root / "out.docx"
            rc = export_docx.main(["--lang", "ru", "-i", str(ch), "-o", str(out)])
            self.assertEqual(rc, 0)
            h3s, ps = self._inspect_docx(out)
            self.assertEqual(h3s, ["Глава 1. Проба"])
            self.assertEqual(ps, ["Обычный жирный и курсивный текст с ссылкой."])

    def test_zh_plain_title_and_preserves_censored_asterisks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zh_dir = root / "chapters" / "zh"
            zh_dir.mkdir(parents=True)
            ch = zh_dir / "1161.md"
            ch.write_text(
                "第1161章 测试\n\n"
                "\u3000\u3000剑光向*安那边掠去，环绕在*旁。\n",
                encoding="utf-8",
            )
            out = root / "zh.docx"
            rc = export_docx.main(["-i", str(zh_dir), "-o", str(out)])
            self.assertEqual(rc, 0)
            h3s, ps = self._inspect_docx(out)
            self.assertEqual(h3s, ["第1161章 测试"])
            self.assertEqual(ps, ["剑光向*安那边掠去，环绕在*旁。"])

    def test_auto_split_enforces_strict_size_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            for idx in range(1, 9):
                # Несжимаемо-разнообразный текст, чтобы гарантированно перевалить маленький лимит
                body = "\n".join(f"Глава {idx} строка {j} текст {idx * 997 + j * 313}" for j in range(120))
                (src / f"{idx:04d}.md").write_text(f"# Глава {idx}\n\n{body}\n", encoding="utf-8")

            out = root / "split.docx"
            # Ставим строгий лимит 0.005 МБ (5 000 байт)
            rc = export_docx.main(["-l", "ru", "-i", str(src), "-o", str(out), "--max-size-mb", "0.005"])
            self.assertEqual(rc, 0)
            parts = sorted(root.glob("split_part*.docx"))
            self.assertGreaterEqual(len(parts), 2)
            all_h3: list[str] = []
            for p in parts:
                self.assertLess(p.stat().st_size, 5_000)
                h3s, _ = self._inspect_docx(p)
                all_h3.extend(h3s)
            self.assertEqual(all_h3, [f"Глава {i}" for i in range(1, 9)])


if __name__ == "__main__":
    unittest.main()
