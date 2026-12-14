#!/usr/bin/env python3
"""Минималистичный экспортер глав (.md) в лёгкий Microsoft Word (.docx).

Работает исключительно на стандартной библиотеке Python 3 (без внешних зависимостей).
Каждый сгенерированный .docx состоит строго из двух элементов документа:
  - заголовок главы: стиль Heading3 (h3)
  - текст главы: обычные абзацы (Normal)

Никаких титульных страниц, оглавлений, колонтитулов, таблиц и сносок.
Поддерживает выбор языка (`--lang ru` или `--lang zh`) и гарантирует размер
каждого выходного .docx строго меньше лимита (по умолчанию < 15 МБ; при
превышении автоматически делит корпус на сбалансированные тома по границам глав).

Примеры использования:
  # Русский перевод (chapters/ru -> build/sword_comes_ru.docx)
  python3 scripts/export_docx.py
  python3 scripts/export_docx.py --lang ru --from 0 --to 50

  # Китайский оригинал (chapters/zh -> build/sword_comes_zh.docx или _part1/_part2)
  python3 scripts/export_docx.py --lang zh
  python3 scripts/export_docx.py -l zh --from 1 --to 500 -o build/zh_1_500.docx
"""

from __future__ import annotations

import argparse
import io
import math
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Iterable
from xml.sax.saxutils import escape as xml_escape

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

# Строго меньше 15 МБ и в десятичных MB (15_000_000), и в двоичных MiB (15 * 1024 * 1024)
DEFAULT_MAX_SIZE_BYTES = 14_900_000

INVALID_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x84\x86-\x9f]")
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)
FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]]+)\]:\s*(.*)$")
FOOTNOTE_REF_RE = re.compile(r"\[\^[^\]]+\]")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
MD_CODE_RE = re.compile(r"`([^`]+)`")
MD_BI_RE = re.compile(r"\*\*\*(.+?)\*\*\*")
MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
MD_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
NOTES_HEADING_RE = re.compile(r"^#{2,4}\s+(?:Примечания|注释)\s*$", re.I)

LANG_PRESETS: dict[str, dict[str, str]] = {
    "ru": {
        "input": "chapters/ru",
        "output": "build/sword_comes_ru.docx",
        "word_lang": "ru-RU",
    },
    "zh": {
        "input": "chapters/zh",
        "output": "build/sword_comes_zh.docx",
        "word_lang": "zh-CN",
    },
}


def xesc(text: str) -> str:
    return xml_escape(INVALID_XML_RE.sub("", text))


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


def strip_markdown_inline(text: str) -> str:
    """Снимает inline-разметку Markdown, оставляя чистый текст абзаца."""
    text = FOOTNOTE_REF_RE.sub("", text)
    text = MD_LINK_RE.sub(r"\1", text)
    text = MD_CODE_RE.sub(r"\1", text)
    text = MD_BI_RE.sub(r"\1", text)
    text = MD_BOLD_RE.sub(r"\1", text)
    text = MD_ITALIC_RE.sub(r"\1", text)
    return text.strip()


def parse_chapter_file(path: Path, lang: str, include_notes: bool = False) -> tuple[str, list[str]]:
    """Читает .md файл главы и возвращает (заголовок_h3, список_абзацев)."""
    raw = path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(raw)
    lines = body.splitlines()

    has_h1 = any(re.match(r"^#\s+", ln) for ln in lines)
    is_zh_plain = (
        not meta
        and not has_h1
        and (lang == "zh" or (path.parent.name == "zh" and path.parent.parent.name == "chapters"))
    )

    title: str | None = None
    paragraphs: list[str] = []

    if is_zh_plain:
        for ln in lines:
            s = ln.strip()
            if not s:
                continue
            if title is None:
                title = s
            else:
                paragraphs.append(s)
        return (title or path.stem), paragraphs

    # Markdown-главы (например, chapters/ru/*.md)
    # Отсекаем завершающий блок примечаний (`---` + `### Примечания` + `[^n]: ...`), если не включён --include-notes
    if not include_notes:
        cut_idx: int | None = None
        for idx, ln in enumerate(lines):
            if NOTES_HEADING_RE.match(ln.strip()):
                cut_idx = idx
                break
        if cut_idx is not None:
            while cut_idx > 0 and not lines[cut_idx - 1].strip():
                cut_idx -= 1
            if cut_idx > 0 and lines[cut_idx - 1].strip() in ("---", "***", "___"):
                cut_idx -= 1
            lines = lines[:cut_idx]

    i = 0
    n = len(lines)
    while i < n:
        s = lines[i].strip()
        i += 1
        if not s:
            continue

        # Пропускаем определения сносок, если они вне секции примечаний
        m_fn = FOOTNOTE_DEF_RE.match(s)
        if m_fn:
            if include_notes:
                note_text = strip_markdown_inline(f"[{m_fn.group(1)}] {m_fn.group(2)}")
                if note_text:
                    paragraphs.append(note_text)
            while i < n and (lines[i].startswith("    ") or lines[i].startswith("\t")):
                i += 1
            continue

        # Пропускаем HTML-обёртки и чисто Markdown-разделители --- / *** / ___
        if s in ("---", "***", "___") or s.startswith(("<details>", "</details>")):
            continue

        m_h = HEADING_RE.match(s)
        if m_h:
            h_text = strip_markdown_inline(m_h.group(2))
            if title is None and len(m_h.group(1)) == 1:
                title = h_text
            elif h_text:
                paragraphs.append(h_text)
            continue

        # Цитаты / списки приводим к обычному абзацу
        if s.startswith(">"):
            s = re.sub(r"^>\s?", "", s)
        s = strip_markdown_inline(s)
        if s:
            paragraphs.append(s)

    if title is None:
        title = (
            meta.get("title_ru")
            or meta.get("title_zh")
            or meta.get("ru")
            or meta.get("title")
            or path.stem
        )
    return title, paragraphs


def render_chapter_xml(title: str, paragraphs: list[str]) -> str:
    """Рендерит одну главу строго двумя элементами: Heading3 + обычные абзацы."""
    parts = [f'<w:p><w:pPr><w:pStyle w:val="Heading3"/></w:pPr><w:r><w:t>{xesc(title)}</w:t></w:r></w:p>']
    for p in paragraphs:
        parts.append(f"<w:p><w:r><w:t>{xesc(p)}</w:t></w:r></w:p>")
    return "".join(parts)


def build_minimal_docx_bytes(chapter_xmls: list[str], word_lang: str) -> bytes:
    """Собирает минимальный валидный .docx в памяти (ровно 2 стиля: Normal и Heading3)."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:styles xmlns:w="{W_NS}">'
        "<w:docDefaults><w:rPrDefault><w:rPr>"
        f'<w:lang w:val="{word_lang}" w:eastAsia="zh-CN"/>'
        "</w:rPr></w:rPrDefault></w:docDefaults>"
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/>'
        "</w:style>"
        '<w:style w:type="paragraph" w:styleId="Heading3">'
        '<w:name w:val="heading 3"/>'
        '<w:basedOn w:val="Normal"/>'
        '<w:next w:val="Normal"/>'
        "<w:qFormat/>"
        '<w:pPr><w:keepNext/><w:outlineLvl w:val="2"/></w:pPr>'
        '<w:rPr><w:b/><w:sz w:val="26"/><w:szCs w:val="26"/></w:rPr>'
        "</w:style>"
        "</w:styles>"
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>'
        f"{''.join(chapter_xmls)}"
        "<w:sectPr/></w:body></w:document>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("word/_rels/document.xml.rels", doc_rels)
        zf.writestr("word/styles.xml", styles)
        zf.writestr("word/document.xml", document)
    return buf.getvalue()


def partition_balanced(items: list[str], k: int) -> list[list[str]]:
    """Делит список XML-глав на k примерно равных по байтовому весу последовательных частей."""
    if k <= 1 or len(items) <= 1:
        return [items]
    weights = [len(x.encode("utf-8")) for x in items]
    total = sum(weights)
    target = total / k
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_w = 0
    for idx, (item, w) in enumerate(zip(items, weights)):
        remaining_items = len(items) - idx
        remaining_chunks = k - len(chunks)
        if cur and remaining_chunks > 1 and (cur_w + w > target and cur_w >= target * 0.7 or remaining_items == remaining_chunks - 1):
            chunks.append(cur)
            cur = [item]
            cur_w = w
        else:
            cur.append(item)
            cur_w += w
    if cur:
        chunks.append(cur)
    return chunks


def export_docx_under_limit(
    chapter_xmls: list[str],
    output_path: Path,
    word_lang: str,
    max_size_bytes: int | None,
) -> list[tuple[Path, int, int]]:
    """Пишет один .docx или автоматически делит на сбалансированные части строго < max_size_bytes.

    Возвращает список (путь, размер_в_байтах, число_глав).
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    single_bytes = build_minimal_docx_bytes(chapter_xmls, word_lang)

    if max_size_bytes is None or len(single_bytes) < max_size_bytes:
        output_path.write_bytes(single_bytes)
        return [(output_path, len(single_bytes), len(chapter_xmls))]

    # Автоматическое разбиение на сбалансированные тома, каждый строго < max_size_bytes
    k = max(2, math.ceil(len(single_bytes) / (max_size_bytes * 0.90)))
    while True:
        chunks = partition_balanced(chapter_xmls, k)
        built = [build_minimal_docx_bytes(ch, word_lang) for ch in chunks]
        if all(len(b) < max_size_bytes for b in built):
            results: list[tuple[Path, int, int]] = []
            stem = output_path.stem
            suffix = output_path.suffix or ".docx"
            for part_idx, (chunk, data) in enumerate(zip(chunks, built), 1):
                part_path = output_path.with_name(f"{stem}_part{part_idx}{suffix}")
                part_path.write_bytes(data)
                results.append((part_path, len(data), len(chunk)))
            return results
        if k >= len(chapter_xmls):
            raise RuntimeError(
                f"Невозможно уложить даже отдельную главу в лимит {max_size_bytes} байт."
            )
        k += 1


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
        description="Собрать главы (.md) в минималистичный .docx (только Heading3 + абзацы, строго < 15 МБ)."
    )
    p.add_argument(
        "-l",
        "--lang",
        choices=("ru", "zh"),
        default=None,
        help="Язык глав: ru (chapters/ru, по умолчанию) или zh (chapters/zh).",
    )
    p.add_argument(
        "-i",
        "--input",
        nargs="+",
        default=None,
        help="Входная папка или список файлов/папок (по умолчанию: chapters/ru или chapters/zh).",
    )
    p.add_argument(
        "-o",
        "--output",
        default=None,
        help="Путь к выходному .docx (по умолчанию: build/sword_comes_{lang}.docx).",
    )
    p.add_argument(
        "-p",
        "--pattern",
        default=None,
        help='Glob-шаблон для .md файлов (по умолчанию "[0-9]*.md" для chapters/{ru,zh}, иначе "*.md").',
    )
    p.add_argument(
        "-r",
        "--recursive",
        action="store_true",
        help="Искать .md файлы рекурсивно.",
    )
    p.add_argument(
        "--include-readme",
        action="store_true",
        help="Включать README.md при обходе директорий.",
    )
    p.add_argument(
        "--include-notes",
        action="store_true",
        help="Добавлять примечания в конце глав как обычные абзацы (по умолчанию исключаются).",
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
        "--max-size-mb",
        type=float,
        default=14.9,
        help="Строгий верхний предел размера каждого .docx в десятичных МБ (по умолчанию 14.9 < 15 МБ; 0 — без лимита).",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Только вывести список найденных файлов, не создавая .docx.",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    explicit_inputs = [Path(x) for x in args.input] if args.input else None
    lang = args.lang or detect_lang_from_inputs(explicit_inputs)
    preset = LANG_PRESETS[lang]

    inputs = explicit_inputs if explicit_inputs else [Path(preset["input"])]
    output = Path(args.output or preset["output"])
    max_size_bytes = int(args.max_size_mb * 1_000_000) if args.max_size_mb > 0 else None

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
        for f in files:
            print(f)
        print(f"Всего файлов ({lang}): {len(files)}")
        return 0

    chapter_xmls: list[str] = []
    total_paragraphs = 0
    for f in files:
        title, paragraphs = parse_chapter_file(f, lang=lang, include_notes=args.include_notes)
        chapter_xmls.append(render_chapter_xml(title, paragraphs))
        total_paragraphs += len(paragraphs)

    written = export_docx_under_limit(
        chapter_xmls=chapter_xmls,
        output_path=output,
        word_lang=preset["word_lang"],
        max_size_bytes=max_size_bytes,
    )

    for out_path, size_bytes, ch_count in written:
        size_mb = size_bytes / 1_000_000.0
        size_mib = size_bytes / (1024 * 1024)
        print(
            f"Готово [{lang}]: {out_path} — {size_mb:.2f} МБ ({size_mib:.2f} МиБ, {size_bytes} байт) | "
            f"глав (h3): {ch_count}"
        )
    print(f"Итого: файлов .docx: {len(written)}, глав (h3): {len(chapter_xmls)}, абзацев: {total_paragraphs}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
