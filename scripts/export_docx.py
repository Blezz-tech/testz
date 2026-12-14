#!/usr/bin/env python3
"""Конвертер Markdown-файлов репозитория в единый файл Microsoft Word (.docx).

Работает исключительно на стандартной библиотеке Python 3 (без внешних зависимостей):
собирает валидный OOXML-архив (.docx), совместимый с Microsoft Word, LibreOffice Writer,
Google Docs и Apple Pages.

Примеры использования:
  # Собрать все переведённые главы из chapters/ru/ в build/sword_comes_ru.docx
  python3 scripts/export_docx.py

  # Собрать китайский оригинал из chapters/zh/ в build/sword_comes_zh.docx
  python3 scripts/export_docx.py --lang zh

  # Собрать главы 1–50 на китайском или русском
  python3 scripts/export_docx.py --lang zh --from 1 --to 50 -o build/sword_comes_zh_01_50.docx
  python3 scripts/export_docx.py --lang ru --from 0 --to 50 -o build/sword_comes_ru_00_50.docx

  # Оставить примечания в конце каждой главы (вместо нижних сносок Word)
  python3 scripts/export_docx.py --footnotes chapter-end

  # Собрать вообще все .md файлы из произвольной папки (например, wiki/ или docs/)
  python3 scripts/export_docx.py -i wiki -r -p "*.md" -o build/lore_wiki.docx --title "Лоро-Вики «Грядёт Меч»"
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable
from xml.sax.saxutils import escape as xml_escape

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML_NS = "http://www.w3.org/XML/1998/namespace"

INVALID_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x84\x86-\x9f]")
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)
FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]]+)\]:\s*(.*)$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
UL_RE = re.compile(r"^[-*+]\s+(.*)$")
OL_RE = re.compile(r"^\d+[.)]\s+(.*)$")
TABLE_SEP_RE = re.compile(r"^\s*\|?(\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$")
DIVIDER_RE = re.compile(r"^[—–\-*_=\s]{3,}$")

LANG_PRESETS: dict[str, dict[str, str]] = {
    "ru": {
        "input": "chapters/ru",
        "output": "build/sword_comes_ru.docx",
        "title": "Грядёт Меч",
        "subtitle": "剑来 (Jiàn Lái) · Русский перевод",
        "author": "Фэнхо Си Чжухоу (烽火戏诸侯)",
        "font": "Georgia",
        "toc_heading": "Содержание",
        "toc_hint": "Обновите поле (F9 или ПКМ → «Обновить поле»), чтобы построить оглавление.",
        "notes_heading": "Примечания",
        "meta_template": "Собрано из {count} файлов · {date}",
        "word_lang": "ru-RU",
    },
    "zh": {
        "input": "chapters/zh",
        "output": "build/sword_comes_zh.docx",
        "title": "剑来",
        "subtitle": "中文原版",
        "author": "烽火戏诸侯",
        "font": "Noto Serif CJK SC",
        "toc_heading": "目录",
        "toc_hint": "请更新域（按 F9 或右键 →「更新域」）以生成目录。",
        "notes_heading": "注释",
        "meta_template": "共 {count} 篇 · {date}",
        "word_lang": "zh-CN",
    },
}

INLINE_TOKEN_RE = re.compile(
    r"""
    (?P<fn>\[\^(?P<fn_id>[^\]]+)\])
    |(?P<code>`(?P<code_text>[^`]+)`)
    |(?P<link>\[(?P<link_text>[^\]]+)\]\((?P<link_url>[^)]+)\))
    |(?P<bi>\*\*\*(?P<bi_text>.+?)\*\*\*)
    |(?P<bold>\*\*(?P<bold_text>.+?)\*\*)
    |(?P<italic>(?<!\*)\*(?!\*)(?P<italic_text>.+?)(?<!\*)\*(?!\*))
    """,
    re.X,
)


def clean_xml(text: str) -> str:
    return INVALID_XML_RE.sub("", text)


def xesc(text: str) -> str:
    return xml_escape(clean_xml(text), {'"': "&quot;", "'": "&apos;"})


def natural_sort_key(path: Path) -> tuple:
    parts = re.split(r"(\d+)", str(path).replace("\\", "/"))
    return tuple(int(p) if p.isdigit() else p.lower() for p in parts)


def parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    m = FRONTMATTER_RE.match(raw)
    if not m:
        return {}, raw
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.lstrip().startswith("-"):
            key, val = line.split(":", 1)
            meta[key.strip()] = val.strip().strip('"').strip("'")
    return meta, raw[m.end() :]


def extract_chapter_number(path: Path, meta: dict[str, str]) -> int | None:
    if "chapter" in meta and meta["chapter"].isdigit():
        return int(meta["chapter"])
    m = re.search(r"(\d+)", path.stem)
    return int(m.group(1)) if m else None


def extract_footnotes(body: str) -> tuple[str, dict[str, str], list[str]]:
    """Извлекает определения сносок [^id]: ... и возвращает (тело, словарь, порядок ключей)."""
    lines = body.splitlines()
    defs: dict[str, str] = {}
    order: list[str] = []
    kept: list[str] = []

    i = 0
    while i < len(lines):
        m = FOOTNOTE_DEF_RE.match(lines[i])
        if m:
            fid = m.group(1).strip()
            parts = [m.group(2).strip()]
            i += 1
            while i < len(lines) and (lines[i].startswith("    ") or lines[i].startswith("\t")):
                parts.append(lines[i].strip())
                i += 1
            text = " ".join(p for p in parts if p)
            if fid not in defs:
                order.append(fid)
            defs[fid] = text
            continue
        kept.append(lines[i])
        i += 1

    return "\n".join(kept), defs, order


def strip_empty_notes_section(body: str) -> str:
    """Убирает осиротевший блок `---` + `### Примечания` после переноса сносок в Word footnotes."""
    lines = body.splitlines()
    while lines and not lines[-1].strip():
        lines.pop()

    # Убираем завершающий заголовок "### Примечания" (или "## Примечания")
    if lines and re.match(r"^#{2,4}\s+Примечания\s*$", lines[-1].strip(), re.I):
        lines.pop()
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and lines[-1].strip() in ("---", "***", "___"):
            lines.pop()
            while lines and not lines[-1].strip():
                lines.pop()

    return "\n".join(lines)


@dataclass
class DocxBuilder:
    title: str
    subtitle: str
    author: str
    lang: str = "ru"
    font: str = "Georgia"
    font_size_pt: float = 11.5
    indent_body: bool = True
    footnotes_mode: str = "word"  # "word" | "chapter-end" | "none"
    include_title_page: bool = True
    include_toc: bool = True
    page_break_between_files: bool = True

    body_xml: list[str] = field(default_factory=list)
    footnotes_xml: list[str] = field(default_factory=list)
    hyperlinks: list[tuple[str, str]] = field(default_factory=list)
    _hyperlink_map: dict[str, str] = field(default_factory=dict)
    _next_fn_id: int = 1
    _next_rel_num: int = 10
    _file_count: int = 0
    _heading1_count: int = 0
    _paragraph_count: int = 0

    def _register_hyperlink(self, url: str) -> str:
        if url in self._hyperlink_map:
            return self._hyperlink_map[url]
        rid = f"rId{self._next_rel_num}"
        self._next_rel_num += 1
        self._hyperlink_map[url] = rid
        self.hyperlinks.append((rid, url))
        return rid

    def _add_word_footnote(self, text: str) -> int:
        fn_id = self._next_fn_id
        self._next_fn_id += 1
        runs_xml = self._render_inline(text, fn_defs=None, inside_footnote=True)
        p_xml = (
            f'<w:footnote w:id="{fn_id}">'
            f"<w:p>"
            f'<w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>'
            f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>'
            f'<w:r><w:t xml:space="preserve"> </w:t></w:r>'
            f"{runs_xml}"
            f"</w:p>"
            f"</w:footnote>"
        )
        self.footnotes_xml.append(p_xml)
        return fn_id

    def _make_run(
        self,
        text: str,
        *,
        bold: bool = False,
        italic: bool = False,
        code: bool = False,
        superscript: bool = False,
        style: str | None = None,
    ) -> str:
        if not text:
            return ""
        rpr: list[str] = []
        if style:
            rpr.append(f'<w:rStyle w:val="{style}"/>')
        if bold:
            rpr.append("<w:b/>")
        if italic:
            rpr.append("<w:i/>")
        if code:
            rpr.append('<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>')
            rpr.append('<w:shd w:val="clear" w:color="auto" w:fill="F3F4F6"/>')
        if superscript:
            rpr.append('<w:vertAlign w:val="superscript"/>')
        rpr_xml = f"<w:rPr>{''.join(rpr)}</w:rPr>" if rpr else ""
        return f'<w:r>{rpr_xml}<w:t xml:space="preserve">{xesc(text)}</w:t></w:r>'

    def _render_inline(
        self,
        text: str,
        fn_defs: dict[str, str] | None,
        *,
        used_fn_ids: set[str] | None = None,
        fn_num_map: dict[str, int] | None = None,
        bold: bool = False,
        italic: bool = False,
        inside_footnote: bool = False,
    ) -> str:
        out: list[str] = []
        pos = 0
        for m in INLINE_TOKEN_RE.finditer(text):
            if m.start() > pos:
                out.append(self._make_run(text[pos : m.start()], bold=bold, italic=italic))
            pos = m.end()

            if m.group("fn") is not None:
                fid = m.group("fn_id").strip()
                if inside_footnote or self.footnotes_mode == "none":
                    continue
                if self.footnotes_mode == "word" and fn_defs and fid in fn_defs:
                    if used_fn_ids is not None:
                        used_fn_ids.add(fid)
                    word_id = self._add_word_footnote(fn_defs[fid])
                    out.append(
                        f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
                        f'<w:footnoteReference w:id="{word_id}"/></w:r>'
                    )
                elif self.footnotes_mode == "chapter-end":
                    if used_fn_ids is not None:
                        used_fn_ids.add(fid)
                    label = str(fn_num_map[fid]) if (fn_num_map and fid in fn_num_map) else fid
                    out.append(self._make_run(f"[{label}]", superscript=True))
                else:
                    # Нераспознанная сноска — оставляем как надстрочный маркер, чтобы не терять данные
                    out.append(self._make_run(f"[{fid}]", superscript=True))

            elif m.group("code") is not None:
                out.append(self._make_run(m.group("code_text"), bold=bold, italic=italic, code=True))

            elif m.group("link") is not None:
                label = m.group("link_text")
                url = m.group("link_url").strip()
                inner = self._render_inline(
                    label,
                    fn_defs,
                    used_fn_ids=used_fn_ids,
                    fn_num_map=fn_num_map,
                    bold=bold,
                    italic=italic,
                    inside_footnote=inside_footnote,
                )
                if url.startswith(("http://", "https://", "mailto:")) and not inside_footnote:
                    rid = self._register_hyperlink(url)
                    # Подсветим гиперссылку стилем Hyperlink для простого текста
                    styled_inner = self._make_run(label, bold=bold, italic=italic, style="Hyperlink")
                    out.append(f'<w:hyperlink r:id="{rid}" w:history="1">{styled_inner}</w:hyperlink>')
                elif url.startswith(("http://", "https://")) and inside_footnote:
                    out.append(inner + self._make_run(f" ({url})", italic=True))
                else:
                    out.append(inner)

            elif m.group("bi") is not None:
                out.append(
                    self._render_inline(
                        m.group("bi_text"),
                        fn_defs,
                        used_fn_ids=used_fn_ids,
                        fn_num_map=fn_num_map,
                        bold=True,
                        italic=True,
                        inside_footnote=inside_footnote,
                    )
                )

            elif m.group("bold") is not None:
                out.append(
                    self._render_inline(
                        m.group("bold_text"),
                        fn_defs,
                        used_fn_ids=used_fn_ids,
                        fn_num_map=fn_num_map,
                        bold=True,
                        italic=italic,
                        inside_footnote=inside_footnote,
                    )
                )

            elif m.group("italic") is not None:
                out.append(
                    self._render_inline(
                        m.group("italic_text"),
                        fn_defs,
                        used_fn_ids=used_fn_ids,
                        fn_num_map=fn_num_map,
                        bold=bold,
                        italic=True,
                        inside_footnote=inside_footnote,
                    )
                )

        if pos < len(text):
            out.append(self._make_run(text[pos:], bold=bold, italic=italic))
        return "".join(out)

    def _append_paragraph(
        self,
        runs_xml: str,
        *,
        style: str = "BookBody",
        page_break_before: bool = False,
        num_id: int | None = None,
        extra_ppr: str = "",
    ) -> None:
        ppr: list[str] = [f'<w:pStyle w:val="{style}"/>']
        if page_break_before:
            ppr.append("<w:pageBreakBefore/>")
        if num_id is not None:
            ppr.append(f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{num_id}"/></w:numPr>')
        if extra_ppr:
            ppr.append(extra_ppr)
        self.body_xml.append(f"<w:p><w:pPr>{''.join(ppr)}</w:pPr>{runs_xml}</w:p>")
        self._paragraph_count += 1

    def add_title_page(self, files_count: int) -> None:
        if not self.include_title_page:
            return
        # Несколько пустых отступов сверху через spacing
        self._append_paragraph(
            self._make_run(self.title),
            style="BookTitle",
            extra_ppr='<w:spacing w:before="2800" w:after="240"/>',
        )
        if self.subtitle:
            self._append_paragraph(
                self._make_run(self.subtitle),
                style="BookSubtitle",
                extra_ppr='<w:spacing w:before="0" w:after="480"/>',
            )
        if self.author:
            self._append_paragraph(
                self._make_run(self.author, italic=True),
                style="BookAuthor",
                extra_ppr='<w:spacing w:before="360" w:after="160"/>',
            )
        date_str = dt.date.today().strftime("%Y-%m-%d")
        preset = LANG_PRESETS.get(self.lang, LANG_PRESETS["ru"])
        meta_line = preset["meta_template"].format(count=files_count, date=date_str)
        self._append_paragraph(
            self._make_run(meta_line),
            style="BookMeta",
            extra_ppr='<w:spacing w:before="2400" w:after="0"/>',
        )

    def add_toc_page(self) -> None:
        if not self.include_toc:
            return
        preset = LANG_PRESETS.get(self.lang, LANG_PRESETS["ru"])
        self._append_paragraph(
            self._make_run(preset["toc_heading"]),
            style="TocHeading",
            page_break_before=True,
        )
        # Стандартное поле оглавления Word (Heading 1..2); обновляется при открытии (w:updateFields)
        toc_p = (
            "<w:p>"
            '<w:pPr><w:pStyle w:val="Normal"/></w:pPr>'
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> TOC \\o "1-2" \\h \\z \\u </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            '<w:r><w:rPr><w:i/><w:color w:val="6B7280"/></w:rPr>'
            f'<w:t>{xesc(preset["toc_hint"])}</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
            "</w:p>"
        )
        self.body_xml.append(toc_p)

    def _add_table(
        self,
        rows: list[list[str]],
        fn_defs: dict[str, str],
        used_fn_ids: set[str],
        fn_num_map: dict[str, int],
    ) -> None:
        if not rows:
            return
        col_count = max(len(r) for r in rows)
        tbl_parts = [
            "<w:tbl>",
            "<w:tblPr>"
            '<w:tblW w:w="0" w:type="auto"/>'
            "<w:tblBorders>"
            '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
            '<w:left w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
            '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
            '<w:right w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
            '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
            '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
            "</w:tblBorders>"
            "<w:tblCellMar>"
            '<w:top w:w="80" w:type="dxa"/><w:left w:w="120" w:type="dxa"/>'
            '<w:bottom w:w="80" w:type="dxa"/><w:right w:w="120" w:type="dxa"/>'
            "</w:tblCellMar>"
            "</w:tblPr>",
        ]
        for r_idx, row in enumerate(rows):
            is_header = r_idx == 0
            tr_pr = "<w:trPr><w:tblHeader/></w:trPr>" if is_header else ""
            cells: list[str] = []
            for c_idx in range(col_count):
                cell_text = row[c_idx] if c_idx < len(row) else ""
                shd = '<w:shd w:val="clear" w:color="auto" w:fill="F1F5F9"/>' if is_header else ""
                runs = self._render_inline(
                    cell_text,
                    fn_defs,
                    used_fn_ids=used_fn_ids,
                    fn_num_map=fn_num_map,
                    bold=is_header,
                )
                cells.append(
                    f"<w:tc><w:tcPr>{shd}</w:tcPr>"
                    f'<w:p><w:pPr><w:pStyle w:val="Normal"/><w:spacing w:before="0" w:after="0"/></w:pPr>'
                    f"{runs}</w:p></w:tc>"
                )
            tbl_parts.append(f"<w:tr>{tr_pr}{''.join(cells)}</w:tr>")
        tbl_parts.append("</w:tbl>")
        # Отступ после таблицы
        tbl_parts.append('<w:p><w:pPr><w:spacing w:before="0" w:after="120"/></w:pPr></w:p>')
        self.body_xml.append("".join(tbl_parts))

    def add_markdown_file(self, path: Path) -> None:
        raw = path.read_text(encoding="utf-8")
        meta, body = parse_frontmatter(raw)
        body, fn_defs, fn_order = extract_footnotes(body)
        if self.footnotes_mode in ("word", "none"):
            body = strip_empty_notes_section(body)

        used_fn_ids: set[str] = set()
        fn_num_map = {fid: idx for idx, fid in enumerate(fn_order, 1)}

        need_page_break = self.page_break_between_files and (
            self._file_count > 0 or self.include_title_page or self.include_toc
        )
        first_block_of_file = True

        lines = body.splitlines()
        has_h1 = any(re.match(r"^#\s+", ln) for ln in lines)
        is_zh_plain = (
            not meta
            and not has_h1
            and not fn_defs
            and (self.lang == "zh" or (path.parent.name == "zh" and path.parent.parent.name == "chapters"))
        )

        i = 0
        n = len(lines)
        if not has_h1:
            # В китайском оригинале (chapters/zh/*.md) заголовок главы идёт первой непустой строкой без `#`
            first_idx = next((idx for idx, ln in enumerate(lines) if ln.strip()), None)
            first_line = lines[first_idx].strip() if first_idx is not None else ""
            use_first_line_as_h1 = (
                first_idx is not None
                and not meta
                and len(first_line) <= 80
                and not first_line.startswith(("```", ">", "|", "<details>"))
                and not UL_RE.match(first_line)
                and not OL_RE.match(first_line)
                and not DIVIDER_RE.match(first_line)
            )
            if use_first_line_as_h1:
                h1_text = first_line
                i = first_idx + 1
            else:
                h1_text = (
                    meta.get("title_ru")
                    or meta.get("title_zh")
                    or meta.get("ru")
                    or meta.get("title")
                    or path.stem
                )
            self._append_paragraph(
                self._make_run(h1_text),
                style="Heading1",
                page_break_before=need_page_break,
            )
            self._heading1_count += 1
            first_block_of_file = False

        while i < n:
            line = lines[i]
            stripped = line.strip()

            if not stripped:
                i += 1
                continue

            # Fenced code block
            if stripped.startswith("```"):
                code_lines: list[str] = []
                i += 1
                while i < n and not lines[i].strip().startswith("```"):
                    code_lines.append(lines[i])
                    i += 1
                if i < n:
                    i += 1
                for idx, cl in enumerate(code_lines):
                    self._append_paragraph(
                        self._make_run(cl if cl else " "),
                        style="CodeBlock",
                        page_break_before=(first_block_of_file and idx == 0 and need_page_break),
                    )
                first_block_of_file = False
                continue

            # HTML <details>/<summary> (например, в wiki/)
            if stripped.startswith("<details>") or stripped.startswith("</details>"):
                m_sum = re.search(r"<summary>(.*?)</summary>", stripped)
                if m_sum:
                    self._append_paragraph(
                        self._make_run(m_sum.group(1), bold=True, italic=True),
                        style="Normal",
                        page_break_before=(first_block_of_file and need_page_break),
                    )
                    first_block_of_file = False
                i += 1
                continue

            # Заголовки
            m_h = HEADING_RE.match(stripped)
            if m_h:
                level = min(len(m_h.group(1)), 4)
                h_text = m_h.group(2).strip()
                style_name = f"Heading{level}"
                runs = self._render_inline(h_text, fn_defs, used_fn_ids=used_fn_ids, fn_num_map=fn_num_map)
                self._append_paragraph(
                    runs,
                    style=style_name,
                    page_break_before=(first_block_of_file and need_page_break),
                )
                if level == 1:
                    self._heading1_count += 1
                first_block_of_file = False
                i += 1
                continue

            # Markdown-таблица
            if "|" in stripped and i + 1 < n and TABLE_SEP_RE.match(lines[i + 1]):
                tbl_rows: list[list[str]] = []

                def split_row(row_str: str) -> list[str]:
                    s = row_str.strip()
                    if s.startswith("|"):
                        s = s[1:]
                    if s.endswith("|"):
                        s = s[:-1]
                    return [c.strip() for c in s.split("|")]

                tbl_rows.append(split_row(stripped))
                i += 2  # пропускаем строку разделителя
                while i < n and "|" in lines[i] and lines[i].strip():
                    tbl_rows.append(split_row(lines[i]))
                    i += 1
                self._add_table(tbl_rows, fn_defs, used_fn_ids, fn_num_map)
                first_block_of_file = False
                continue

            # Разделитель сцен (————) или горизонтальная черта (--- / ***)
            if DIVIDER_RE.match(stripped) and not re.match(r"^[—–-]\s+\S", stripped):
                if "—" in stripped or "–" in stripped:
                    self._append_paragraph(
                        self._make_run("— — —"),
                        style="SceneBreak",
                        page_break_before=(first_block_of_file and need_page_break),
                    )
                else:
                    self._append_paragraph(
                        "",
                        style="RuleLine",
                        page_break_before=(first_block_of_file and need_page_break),
                    )
                first_block_of_file = False
                i += 1
                continue

            # Цитата (> ...)
            if stripped.startswith(">"):
                q_text = re.sub(r"^>\s?", "", stripped)
                runs = self._render_inline(q_text, fn_defs, used_fn_ids=used_fn_ids, fn_num_map=fn_num_map)
                self._append_paragraph(
                    runs,
                    style="Quote",
                    page_break_before=(first_block_of_file and need_page_break),
                )
                first_block_of_file = False
                i += 1
                continue

            # Маркированный список
            m_ul = UL_RE.match(stripped)
            if m_ul:
                runs = self._render_inline(m_ul.group(1), fn_defs, used_fn_ids=used_fn_ids, fn_num_map=fn_num_map)
                self._append_paragraph(
                    runs,
                    style="ListParagraph",
                    num_id=1,
                    page_break_before=(first_block_of_file and need_page_break),
                )
                first_block_of_file = False
                i += 1
                continue

            # Нумерованный список
            m_ol = OL_RE.match(stripped)
            if m_ol:
                runs = self._render_inline(m_ol.group(1), fn_defs, used_fn_ids=used_fn_ids, fn_num_map=fn_num_map)
                self._append_paragraph(
                    runs,
                    style="ListParagraph",
                    num_id=2,
                    page_break_before=(first_block_of_file and need_page_break),
                )
                first_block_of_file = False
                i += 1
                continue

            # Обычный абзац (в chapters/{ru,zh} каждый абзац и каждая реплика диалога — отдельная строка)
            if is_zh_plain:
                runs = self._make_run(stripped)
            else:
                runs = self._render_inline(stripped, fn_defs, used_fn_ids=used_fn_ids, fn_num_map=fn_num_map)
            self._append_paragraph(
                runs,
                style="BookBody" if self.indent_body else "Normal",
                page_break_before=(first_block_of_file and need_page_break),
            )
            first_block_of_file = False
            i += 1

        preset = LANG_PRESETS.get(self.lang, LANG_PRESETS["ru"])
        notes_heading = preset["notes_heading"]

        # Вывод примечаний в конце главы (если выбран режим chapter-end)
        if self.footnotes_mode == "chapter-end" and fn_order:
            # Если в исходнике уже был заголовок "### Примечания", он уже выведен выше;
            # если не было — добавим сами.
            if not re.search(r"^#{2,4}\s+(?:Примечания|注释)\s*$", body, re.M | re.I):
                self._append_paragraph("", style="RuleLine")
                self._append_paragraph(self._make_run(notes_heading), style="Heading3")
            for idx, fid in enumerate(fn_order, 1):
                prefix = self._make_run(f"{idx}. ", bold=True)
                runs = self._render_inline(fn_defs[fid], fn_defs=None, inside_footnote=True)
                self._append_paragraph(prefix + runs, style="ChapterNote")

        # В режиме word: если вдруг в файле были определения сносок без ссылки в тексте — не теряем их
        elif self.footnotes_mode == "word":
            unused = [fid for fid in fn_order if fid not in used_fn_ids]
            if unused:
                self._append_paragraph("", style="RuleLine")
                self._append_paragraph(self._make_run(notes_heading), style="Heading3")
                for fid in unused:
                    prefix = self._make_run(f"[{fid}] ", bold=True)
                    runs = self._render_inline(fn_defs[fid], fn_defs=None, inside_footnote=True)
                    self._append_paragraph(prefix + runs, style="ChapterNote")

        self._file_count += 1

    def _build_styles_xml(self) -> str:
        sz = int(round(self.font_size_pt * 2))  # half-points
        sz_small = max(16, sz - 4)
        sz_h1 = sz + 11
        sz_h2 = sz + 6
        sz_h3 = sz + 2
        sz_h4 = sz
        f = xesc(self.font)
        preset = LANG_PRESETS.get(self.lang, LANG_PRESETS["ru"])
        word_lang = preset["word_lang"]
        east_asia_font = f if self.lang == "zh" else "Noto Serif CJK SC"
        rfonts = f'<w:rFonts w:ascii="{f}" w:hAnsi="{f}" w:cs="{f}" w:eastAsia="{east_asia_font}"/>'

        return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W_NS}">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        {rfonts}
        <w:sz w:val="{sz}"/>
        <w:szCs w:val="{sz}"/>
        <w:color w:val="1F2937"/>
        <w:lang w:val="{word_lang}" w:eastAsia="zh-CN"/>
      </w:rPr>
    </w:rPrDefault>
    <w:pPrDefault>
      <w:pPr>
        <w:spacing w:before="0" w:after="100" w:line="276" w:lineRule="auto"/>
      </w:pPr>
    </w:pPrDefault>
  </w:docDefaults>

  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
    <w:pPr>
      <w:jc w:val="both"/>
      <w:spacing w:before="0" w:after="100" w:line="276" w:lineRule="auto"/>
    </w:pPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="BookBody">
    <w:name w:val="Book Body"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:jc w:val="both"/>
      <w:ind w:firstLine="425"/>
      <w:spacing w:before="0" w:after="80" w:line="276" w:lineRule="auto"/>
    </w:pPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="BookTitle">
    <w:name w:val="Title"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:jc w:val="center"/></w:pPr>
    <w:rPr>
      <w:b/>
      <w:sz w:val="56"/>
      <w:szCs w:val="56"/>
      <w:color w:val="111827"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="BookSubtitle">
    <w:name w:val="Subtitle"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:jc w:val="center"/></w:pPr>
    <w:rPr>
      <w:sz w:val="28"/>
      <w:szCs w:val="28"/>
      <w:color w:val="4B5563"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="BookAuthor">
    <w:name w:val="Book Author"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:jc w:val="center"/></w:pPr>
    <w:rPr>
      <w:sz w:val="26"/>
      <w:szCs w:val="26"/>
      <w:color w:val="374151"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="BookMeta">
    <w:name w:val="Book Meta"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr><w:jc w:val="center"/></w:pPr>
    <w:rPr>
      <w:sz w:val="{sz_small}"/>
      <w:szCs w:val="{sz_small}"/>
      <w:color w:val="6B7280"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="TocHeading">
    <w:name w:val="TOC Heading"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:keepNext/>
      <w:jc w:val="left"/>
      <w:spacing w:before="120" w:after="240"/>
    </w:pPr>
    <w:rPr>
      <w:b/>
      <w:sz w:val="{sz_h1}"/>
      <w:szCs w:val="{sz_h1}"/>
      <w:color w:val="111827"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/>
    <w:basedOn w:val="Normal"/>
    <w:next w:val="BookBody"/>
    <w:qFormat/>
    <w:pPr>
      <w:keepNext/>
      <w:keepLines/>
      <w:jc w:val="left"/>
      <w:spacing w:before="240" w:after="280"/>
      <w:pBdr><w:bottom w:val="single" w:sz="6" w:space="6" w:color="D1D5DB"/></w:pBdr>
      <w:outlineLvl w:val="0"/>
    </w:pPr>
    <w:rPr>
      <w:b/>
      <w:sz w:val="{sz_h1}"/>
      <w:szCs w:val="{sz_h1}"/>
      <w:color w:val="111827"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Heading2">
    <w:name w:val="heading 2"/>
    <w:basedOn w:val="Normal"/>
    <w:next w:val="BookBody"/>
    <w:qFormat/>
    <w:pPr>
      <w:keepNext/>
      <w:keepLines/>
      <w:jc w:val="left"/>
      <w:spacing w:before="240" w:after="140"/>
      <w:outlineLvl w:val="1"/>
    </w:pPr>
    <w:rPr>
      <w:b/>
      <w:sz w:val="{sz_h2}"/>
      <w:szCs w:val="{sz_h2}"/>
      <w:color w:val="1F2937"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Heading3">
    <w:name w:val="heading 3"/>
    <w:basedOn w:val="Normal"/>
    <w:next w:val="Normal"/>
    <w:qFormat/>
    <w:pPr>
      <w:keepNext/>
      <w:keepLines/>
      <w:jc w:val="left"/>
      <w:spacing w:before="180" w:after="100"/>
      <w:outlineLvl w:val="2"/>
    </w:pPr>
    <w:rPr>
      <w:b/>
      <w:sz w:val="{sz_h3}"/>
      <w:szCs w:val="{sz_h3}"/>
      <w:color w:val="374151"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Heading4">
    <w:name w:val="heading 4"/>
    <w:basedOn w:val="Normal"/>
    <w:next w:val="Normal"/>
    <w:qFormat/>
    <w:pPr>
      <w:keepNext/>
      <w:jc w:val="left"/>
      <w:spacing w:before="140" w:after="80"/>
      <w:outlineLvl w:val="3"/>
    </w:pPr>
    <w:rPr>
      <w:b/>
      <w:i/>
      <w:sz w:val="{sz_h4}"/>
      <w:szCs w:val="{sz_h4}"/>
      <w:color w:val="4B5563"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="SceneBreak">
    <w:name w:val="Scene Break"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:jc w:val="center"/>
      <w:spacing w:before="200" w:after="200"/>
    </w:pPr>
    <w:rPr>
      <w:color w:val="6B7280"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="RuleLine">
    <w:name w:val="Rule Line"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:spacing w:before="160" w:after="160"/>
      <w:pBdr><w:bottom w:val="single" w:sz="4" w:space="1" w:color="D1D5DB"/></w:pBdr>
    </w:pPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Quote">
    <w:name w:val="Quote"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:ind w:left="540" w:right="360"/>
      <w:spacing w:before="100" w:after="100" w:line="260" w:lineRule="auto"/>
      <w:pBdr><w:left w:val="single" w:sz="12" w:space="10" w:color="9CA3AF"/></w:pBdr>
    </w:pPr>
    <w:rPr>
      <w:i/>
      <w:color w:val="4B5563"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="CodeBlock">
    <w:name w:val="Code Block"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:jc w:val="left"/>
      <w:ind w:left="360" w:right="360"/>
      <w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>
      <w:shd w:val="clear" w:color="auto" w:fill="F3F4F6"/>
    </w:pPr>
    <w:rPr>
      <w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>
      <w:sz w:val="{sz_small}"/>
      <w:szCs w:val="{sz_small}"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="ListParagraph">
    <w:name w:val="List Paragraph"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:jc w:val="left"/>
      <w:ind w:left="540" w:hanging="270"/>
      <w:spacing w:before="0" w:after="60" w:line="260" w:lineRule="auto"/>
    </w:pPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="ChapterNote">
    <w:name w:val="Chapter Note"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:jc w:val="both"/>
      <w:ind w:left="240" w:hanging="240"/>
      <w:spacing w:before="0" w:after="70" w:line="240" w:lineRule="auto"/>
    </w:pPr>
    <w:rPr>
      <w:sz w:val="{sz_small}"/>
      <w:szCs w:val="{sz_small}"/>
      <w:color w:val="374151"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="FootnoteText">
    <w:name w:val="footnote text"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:jc w:val="left"/>
      <w:spacing w:before="0" w:after="40" w:line="240" w:lineRule="auto"/>
    </w:pPr>
    <w:rPr>
      <w:sz w:val="{sz_small}"/>
      <w:szCs w:val="{sz_small}"/>
      <w:color w:val="374151"/>
    </w:rPr>
  </w:style>

  <w:style w:type="character" w:styleId="FootnoteReference">
    <w:name w:val="footnote reference"/>
    <w:rPr>
      <w:vertAlign w:val="superscript"/>
    </w:rPr>
  </w:style>

  <w:style w:type="paragraph" w:styleId="Footer">
    <w:name w:val="footer"/>
    <w:basedOn w:val="Normal"/>
    <w:pPr>
      <w:jc w:val="center"/>
      <w:spacing w:before="0" w:after="0"/>
    </w:pPr>
    <w:rPr>
      <w:sz w:val="{sz_small}"/>
      <w:szCs w:val="{sz_small}"/>
      <w:color w:val="6B7280"/>
    </w:rPr>
  </w:style>

  <w:style w:type="character" w:styleId="Hyperlink">
    <w:name w:val="Hyperlink"/>
    <w:rPr>
      <w:color w:val="1D4ED8"/>
      <w:u w:val="single"/>
    </w:rPr>
  </w:style>
</w:styles>
"""

    def _build_numbering_xml(self) -> str:
        return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="{W_NS}">
  <w:abstractNum w:abstractNumId="0">
    <w:multiLevelType w:val="singleLevel"/>
    <w:lvl w:ilvl="0">
      <w:start w:val="1"/>
      <w:numFmt w:val="bullet"/>
      <w:lvlText w:val="•"/>
      <w:lvlJc w:val="left"/>
      <w:pPr><w:ind w:left="540" w:hanging="270"/></w:pPr>
    </w:lvl>
  </w:abstractNum>
  <w:abstractNum w:abstractNumId="1">
    <w:multiLevelType w:val="singleLevel"/>
    <w:lvl w:ilvl="0">
      <w:start w:val="1"/>
      <w:numFmt w:val="decimal"/>
      <w:lvlText w:val="%1."/>
      <w:lvlJc w:val="left"/>
      <w:pPr><w:ind w:left="540" w:hanging="270"/></w:pPr>
    </w:lvl>
  </w:abstractNum>
  <w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
  <w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>
</w:numbering>
"""

    def _build_settings_xml(self) -> str:
        return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:settings xmlns:w="{W_NS}">
  <w:updateFields w:val="true"/>
  <w:defaultTabStop w:val="720"/>
  <w:footnotePr>
    <w:footnote w:id="-1"/>
    <w:footnote w:id="0"/>
  </w:footnotePr>
</w:settings>
"""

    def _build_footer_xml(self) -> str:
        return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:ftr xmlns:w="{W_NS}">
  <w:p>
    <w:pPr><w:pStyle w:val="Footer"/></w:pPr>
    <w:r><w:fldChar w:fldCharType="begin"/></w:r>
    <w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>
    <w:r><w:fldChar w:fldCharType="separate"/></w:r>
    <w:r><w:t>1</w:t></w:r>
    <w:r><w:fldChar w:fldCharType="end"/></w:r>
  </w:p>
</w:ftr>
"""

    def _build_footnotes_xml(self) -> str:
        items = "\n  ".join(self.footnotes_xml)
        return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:footnotes xmlns:w="{W_NS}" xmlns:r="{R_NS}">
  <w:footnote w:type="separator" w:id="-1">
    <w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr><w:r><w:separator/></w:r></w:p>
  </w:footnote>
  <w:footnote w:type="continuationSeparator" w:id="0">
    <w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr><w:r><w:continuationSeparator/></w:r></w:p>
  </w:footnote>
  {items}
</w:footnotes>
"""

    def _build_document_xml(self) -> str:
        title_pg = "<w:titlePg/>" if self.include_title_page else ""
        # A4 (11906 x 16838 twips), поля: верх/низ 1134 (~2 см), лево 1417 (~2.5 см), право 1134 (~2 см)
        sect_pr = (
            "<w:sectPr>"
            '<w:footerReference w:type="default" r:id="rId4"/>'
            '<w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1417" w:header="708" w:footer="708" w:gutter="0"/>'
            f"{title_pg}"
            "</w:sectPr>"
        )
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}">'
            "<w:body>"
            f"{''.join(self.body_xml)}"
            f"{sect_pr}"
            "</w:body>"
            "</w:document>\n"
        )

    def _build_document_rels_xml(self) -> str:
        rels = [
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>',
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>',
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/>',
            '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>',
            '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>',
        ]
        for rid, url in self.hyperlinks:
            rels.append(
                f'<Relationship Id="{rid}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
                f'Target="{xesc(url)}" TargetMode="External"/>'
            )
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n  '
            + "\n  ".join(rels)
            + "\n</Relationships>\n"
        )

    def _build_content_types_xml(self) -> str:
        return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
  <Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>
  <Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/>
  <Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>
  <Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>
  <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
  <Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
</Types>
"""

    def _build_root_rels_xml(self) -> str:
        return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
  <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>
"""

    def _build_core_props_xml(self) -> str:
        now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties
  xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
  xmlns:dc="http://purl.org/dc/elements/1.1/"
  xmlns:dcterms="http://purl.org/dc/terms/"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <dc:title>{xesc(self.title)}</dc:title>
  <dc:creator>{xesc(self.author)}</dc:creator>
  <dc:subject>{xesc(self.subtitle)}</dc:subject>
  <dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>
  <dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified>
</cp:coreProperties>
"""

    def _build_app_props_xml(self) -> str:
        return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">
  <Application>export_docx.py</Application>
</Properties>
"""

    def write(self, output_path: Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", self._build_content_types_xml())
            zf.writestr("_rels/.rels", self._build_root_rels_xml())
            zf.writestr("docProps/core.xml", self._build_core_props_xml())
            zf.writestr("docProps/app.xml", self._build_app_props_xml())
            zf.writestr("word/_rels/document.xml.rels", self._build_document_rels_xml())
            zf.writestr("word/styles.xml", self._build_styles_xml())
            zf.writestr("word/settings.xml", self._build_settings_xml())
            zf.writestr("word/numbering.xml", self._build_numbering_xml())
            zf.writestr("word/footer1.xml", self._build_footer_xml())
            zf.writestr("word/footnotes.xml", self._build_footnotes_xml())
            zf.writestr("word/document.xml", self._build_document_xml())


def collect_markdown_files(
    inputs: Iterable[Path],
    pattern: str | None,
    recursive: bool,
    chapter_from: int | None,
    chapter_to: int | None,
    exclude_readme: bool,
) -> list[Path]:
    found: list[Path] = []
    for inp in inputs:
        if inp.is_file():
            found.append(inp)
            continue
        if not inp.is_dir():
            raise FileNotFoundError(f"Путь не найден: {inp}")

        eff_pattern = pattern
        if eff_pattern is None:
            # Для папок с главами по умолчанию берём только пронумерованные главы (0000.md, ...)
            if inp.name in ("ru", "zh") and inp.parent.name == "chapters":
                eff_pattern = "[0-9]*.md"
            else:
                eff_pattern = "*.md"

        iterator = inp.rglob(eff_pattern) if recursive else inp.glob(eff_pattern)
        for p in iterator:
            if not p.is_file():
                continue
            if exclude_readme and p.name.lower() == "readme.md":
                continue
            found.append(p)

    # Убираем дубликаты и сортируем натурально
    unique = sorted(set(found), key=natural_sort_key)

    if chapter_from is not None or chapter_to is not None:
        filtered: list[Path] = []
        for p in unique:
            meta, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
            num = extract_chapter_number(p, meta)
            if num is None:
                continue
            if chapter_from is not None and num < chapter_from:
                continue
            if chapter_to is not None and num > chapter_to:
                continue
            filtered.append(p)
        return filtered

    return unique


def detect_lang_from_inputs(inputs: list[Path] | None) -> str:
    if not inputs:
        return "ru"
    if all(
        (p.name == "zh" and p.parent.name == "chapters")
        or (p.parent.name == "zh" and p.parent.parent.name == "chapters")
        for p in inputs
    ):
        return "zh"
    return "ru"


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Собрать Markdown-файлы (.md) в единый документ Word (.docx) — русский перевод (ru) или китайский оригинал (zh)."
    )
    p.add_argument(
        "-l",
        "--lang",
        choices=("ru", "zh"),
        default=None,
        help="Язык глав: ru (chapters/ru, по умолчанию) или zh (chapters/zh). "
        "Автоматически подставляет входную папку, имя выходного файла, титульник, шрифт и язык Word.",
    )
    p.add_argument(
        "-i",
        "--input",
        nargs="+",
        default=None,
        help="Входная папка или список файлов/папок (по умолчанию: chapters/ru или chapters/zh по --lang).",
    )
    p.add_argument(
        "-o",
        "--output",
        default=None,
        help="Путь к выходному .docx файлу (по умолчанию: build/sword_comes_{lang}.docx).",
    )
    p.add_argument(
        "-p",
        "--pattern",
        default=None,
        help='Glob-шаблон для поиска .md файлов (по умолчанию "[0-9]*.md" для chapters/{ru,zh}, иначе "*.md").',
    )
    p.add_argument(
        "-r",
        "--recursive",
        action="store_true",
        help="Искать .md файлы рекурсивно во всех подкаталогах.",
    )
    p.add_argument(
        "--include-readme",
        action="store_true",
        help="Включать README.md при обходе директорий (по умолчанию пропускаются).",
    )
    p.add_argument(
        "--from",
        dest="chapter_from",
        type=int,
        default=None,
        help="Минимальный номер главы (включительно).",
    )
    p.add_argument(
        "--to",
        dest="chapter_to",
        type=int,
        default=None,
        help="Максимальный номер главы (включительно).",
    )
    p.add_argument(
        "--title",
        default=None,
        help="Название книги на титульной странице (по умолчанию зависит от --lang).",
    )
    p.add_argument(
        "--subtitle",
        default=None,
        help="Подзаголовок на титульной странице (по умолчанию зависит от --lang).",
    )
    p.add_argument(
        "--author",
        default=None,
        help="Автор на титульной странице (по умолчанию зависит от --lang).",
    )
    p.add_argument(
        "--footnotes",
        choices=("word", "chapter-end", "none"),
        default="word",
        help="Режим примечаний: word (нижние сноски Word), chapter-end (в конце главы), none (скрыть).",
    )
    p.add_argument(
        "--font",
        default=None,
        help="Основной шрифт документа (по умолчанию: Georgia для ru, Noto Serif CJK SC для zh).",
    )
    p.add_argument(
        "--font-size",
        type=float,
        default=11.5,
        help="Размер основного шрифта в пунктах (по умолчанию: 11.5).",
    )
    p.add_argument(
        "--no-indent",
        action="store_true",
        help="Отключить красную строку у абзацев основного текста.",
    )
    p.add_argument(
        "--no-title-page",
        action="store_true",
        help="Не добавлять титульную страницу.",
    )
    p.add_argument(
        "--no-toc",
        action="store_true",
        help="Не добавлять страницу с оглавлением.",
    )
    p.add_argument(
        "--no-page-break",
        action="store_true",
        help="Не начинать каждый .md файл с новой страницы.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Только вывести список найденных .md файлов, не создавая .docx.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    explicit_inputs = [Path(x) for x in args.input] if args.input else None
    lang = args.lang or detect_lang_from_inputs(explicit_inputs)
    preset = LANG_PRESETS[lang]

    inputs = explicit_inputs if explicit_inputs else [Path(preset["input"])]
    output = args.output or preset["output"]
    title = args.title if args.title is not None else preset["title"]
    subtitle = args.subtitle if args.subtitle is not None else preset["subtitle"]
    author = args.author if args.author is not None else preset["author"]
    font = args.font or preset["font"]

    files = collect_markdown_files(
        inputs=inputs,
        pattern=args.pattern,
        recursive=args.recursive,
        chapter_from=args.chapter_from,
        chapter_to=args.chapter_to,
        exclude_readme=not args.include_readme,
    )

    if not files:
        print("Не найдено ни одного .md файла по заданным параметрам.", file=sys.stderr)
        return 1

    if args.dry_run:
        for p in files:
            print(p)
        print(f"Всего файлов ({lang}): {len(files)}")
        return 0

    builder = DocxBuilder(
        title=title,
        subtitle=subtitle,
        author=author,
        lang=lang,
        font=font,
        font_size_pt=args.font_size,
        indent_body=not args.no_indent,
        footnotes_mode=args.footnotes,
        include_title_page=not args.no_title_page,
        include_toc=not args.no_toc,
        page_break_between_files=not args.no_page_break,
    )
    builder.add_title_page(len(files))
    builder.add_toc_page()
    for p in files:
        builder.add_markdown_file(p)

    out_path = Path(output)
    builder.write(out_path)
    size_kb = os.path.getsize(out_path) / 1024.0
    print(
        f"Готово [{lang}]: {out_path} ({size_kb:.1f} КБ) — "
        f"файлов: {builder._file_count}, разделов H1: {builder._heading1_count}, "
        f"абзацев: {builder._paragraph_count}, Word-сносок: {builder._next_fn_id - 1}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
