#!/usr/bin/env python3
"""
Автопроверка русского перевода главы 《剑来》 (chapters/ru/NNNN.md).

Работает на стандартной библиотеке Python 3.10+ — сторонние пакеты не требуются.
Стиль и соглашения — как в `scripts/wiki_tool.py`.

Проверяет четыре блока (см. docs/TRANSLATION_BEST_PRACTICES.md и
docs/TRANSLATION_WORKFLOW.md):

  1. Полнота (анти-пересказ): соотношение длины русского текста к китайскому
     оригиналу и число абзацев. Один китайский иероглиф обычно даёт
     ~3.2–4.8 русских символов с пробелами; заметно более короткий текст
     или схлопнутые абзацы — признак пересказа/пропусков.
  2. Канон вики: логика `wiki_tool.py scan` (поиск `zh`/`zh_aliases` в
     `chapters/zh/NNNN.md` с анти-спойлерным фильтром `first_chapter <= N`)
     и проверка, что каждая найденная сущность присутствует в переводе
     в каноническом русском написании (`ru`, с учётом склонения).
  3. Чистота текста: отсутствие в основном тексте забытых иероглифов,
     пиньиня с диакритикой и служебных фраз ИИ («Перевод главы»,
     «Продолжение следует» и т.п.). Иероглифы в сносках допустимы
     (методика, §5: формула «термин → образ → смысл»).
  4. Сноски: 0–6 на главу (0 — нормально для простой главы, см. методику §5;
     норма 1–6), корректность Markdown-оформления и поля `endnotes`.

Использование:

  python3 scripts/lint_translation.py 0001
      Проверить одну главу по номеру (0001, 1, 001 — все эквивалентны).

  python3 scripts/lint_translation.py chapters/ru/0001.md
      Проверить одну главу по пути к файлу перевода.

  python3 scripts/lint_translation.py --range 0001 0010
      Проверить диапазон глав включительно (батч из 10 глав).

  python3 scripts/lint_translation.py --all
      Проверить все переведённые главы в chapters/ru/.

  python3 scripts/lint_translation.py --range 0001 0010 --strict
      Строгий режим: предупреждения приравниваются к ошибкам
      (код возврата 1 при любом предупреждении).

Код возврата: 0 — ошибок нет (предупреждения допустимы, если не --strict);
1 — есть ошибки (или предупреждения в --strict); 2 — ошибка запуска
(нет файла, неверные аргументы).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------
# Пути (от корня репозитория — родителя каталога scripts/, независимо от cwd)
# --------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parent.parent
ZH_DIR = REPO_ROOT / "chapters" / "zh"
RU_DIR = REPO_ROOT / "chapters" / "ru"
ZH_INDEX_FILE = ZH_DIR / "index.json"
WIKI_INDEX_FILE = REPO_ROOT / "wiki" / "_index.json"

# --------------------------------------------------------------------------
# Пороги полноты (калиброваны по уже переведённым главам 0000–0280:
# медиана соотношения ~3.8, минимум ~2.3, максимум ~4.7; число абзацев
# сохраняется почти 1:1, минимум ~0.96)
# --------------------------------------------------------------------------
RATIO_ERROR_MIN = 1.8   # ниже — почти наверняка пересказ/обрезок
RATIO_WARN_MIN = 2.8    # ниже — подозрительно коротко, нужна ручная вычитка
RATIO_WARN_MAX = 5.5    # выше — подозрительно длинно (вода/накрутка)
PARA_ERROR_MIN = 0.70   # рус. абзацев < 70% от китайских — схлопывание
PARA_WARN_MIN = 0.85    # рус. абзацев < 85% — пропуски абзацев
PARA_WARN_MAX = 1.30    # рус. абзацев > 130% — дробление/вставки

FOOTNOTE_MAX = 6        # норма методики §5: 1–6, ноль — нормально

# Типы сущностей, чьё отсутствие в переводе — ошибка канона.
# Остальные типы (cultivation, concept, idiom, media) — предупреждение:
# термин/идиома может быть передан описательно, это проверяет редактор.
ERROR_TYPES = {"character", "location", "faction", "artifact"}

# Служебные фразы ИИ и служебный мусор (проверяются без учёта регистра).
AI_PHRASES = [
    "перевод главы",
    "продолжение следует",
    "переводчик:",
    "прим. пер.",
    "примечание переводчика",
    "конец главы",
    "глава переведена",
    "черновой перевод",
    "машинный перевод",
    "перевод выполнен",
    "как ии",
    "как языковая модель",
    "to be continued",
    "translator's note",
    "translator note",
]
PLACEHOLDER_RE = re.compile(r"\b(TODO|FIXME|XXX)\b")

CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
# Пиньинь с диакритикой: ā á ǎ à ē é ě è ī í ǐ ì ō ó ǒ ò ū ú ǔ ù ǖ ǘ ǚ ǜ
PINYIN_DIACRITIC_RE = re.compile(
    r"[āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ"
    r"ĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛ]"
)
LATIN_WORD_RE = re.compile(r"[A-Za-z]{3,}")
FOOTNOTE_REF_RE = re.compile(r"\[\^(\d+)\](?!:)")
FOOTNOTE_DEF_RE = re.compile(r"^\[\^(\d+)\]:", re.MULTILINE)
MD_LINK_TARGET_RE = re.compile(r"\]\([^)]*\)")
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
SEPARATOR_RE = re.compile(r"^[\s\-—_*·•\.]+$")


# --------------------------------------------------------------------------
# Разбор файлов перевода
# --------------------------------------------------------------------------
def split_ru_file(text: str) -> tuple[dict[str, Any], str, str]:
    """Делит файл chapters/ru/NNNN.md на (frontmatter, основной текст, сноски).

    Основной текст — всё после frontmatter и до `### Примечания`
    (без заголовка `# Глава ...`). Сноски — текст после заголовка
    `### Примечания` (пустая строка, если раздела нет).
    """
    meta: dict[str, Any] = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            fm_text = parts[1]
            body = parts[2]
            for line in fm_text.splitlines():
                if ":" not in line:
                    continue
                key, raw_val = line.split(":", 1)
                key = key.strip()
                raw_val = raw_val.strip()
                try:
                    meta[key] = int(raw_val)
                except ValueError:
                    meta[key] = raw_val
    if "### Примечания" in body:
        main, notes = body.split("### Примечания", 1)
    else:
        main, notes = body, ""
    # Убираем заголовок главы из основного текста (он не входит в объём/абзацы).
    main_lines = [ln for ln in main.splitlines() if not ln.lstrip().startswith("# ")]
    main = "\n".join(main_lines)
    return meta, main, notes


def split_zh_file(text: str) -> str:
    """Тело китайской главы без строки заголовка (первая строка — титул)."""
    lines = text.splitlines()
    if not lines:
        return ""
    return "\n".join(lines[1:])


def count_paragraphs(text: str) -> int:
    """Число абзацев: блоки, разделённые пустыми строками.

    Игнорируются разделители сцен (`---`, `————`, `* * *`) и заголовки.
    """
    count = 0
    for block in re.split(r"\n\s*\n", text):
        stripped = block.strip()
        if not stripped:
            continue
        if SEPARATOR_RE.match(stripped):
            continue
        if stripped.startswith("#"):
            continue
        count += 1
    return count


def count_zh_cjk(zh_body: str) -> int:
    """Число иероглифов (CJK) в теле китайской главы."""
    return len(CJK_RE.findall("".join(zh_body)))


# --------------------------------------------------------------------------
# Канон вики (логика wiki_tool.py scan)
# --------------------------------------------------------------------------
def load_wiki_index() -> dict[str, Any]:
    """Читает wiki/_index.json; при отсутствии собирает через wiki_tool."""
    if not WIKI_INDEX_FILE.exists():
        try:
            sys.path.insert(0, str(REPO_ROOT / "scripts"))
            import wiki_tool  # type: ignore

            wiki_tool.build_index(verbose=False)
        except Exception as exc:  # pragma: no cover - зависит от окружения
            raise SystemExit(
                f"ОШИБКА: {WIKI_INDEX_FILE} отсутствует и не собран "
                f"(выполните `python3 scripts/wiki_tool.py build`): {exc}"
            )
    return json.loads(WIKI_INDEX_FILE.read_text(encoding="utf-8"))


def scan_entities(
    zh_text: str, max_chapter: int, index_data: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """Повторяет логику `wiki_tool.py scan`: сущности главы с фильтром спойлеров.

    Возвращает {entity_id: {"entity": ..., "matched_terms": {zh_term: count}}}.
    """
    entities = index_data["entities"]
    zh_lookup = index_data["zh_lookup"]
    matched: dict[str, dict[str, Any]] = {}
    for zh_term, entity_ids in zh_lookup.items():
        count = zh_text.count(zh_term)
        if count == 0:
            continue
        for eid in entity_ids:
            ent = entities[eid]
            if ent.get("scan_skip"):
                continue
            if ent["first_chapter"] > max_chapter:
                continue
            slot = matched.setdefault(eid, {"entity": ent, "matched_terms": {}})
            slot["matched_terms"][zh_term] = count
    # Схлопывание подстраниц (как в wiki_tool.scan_chapter).
    root_ids = {
        eid for eid, slot in matched.items() if not slot["entity"].get("parent")
    }
    matched = {
        eid: slot
        for eid, slot in matched.items()
        if not (
            slot["entity"].get("parent")
            and any(
                other in root_ids
                for other in matched
                if other != eid and entities[other]["zh"] == slot["entity"]["zh"]
            )
        )
    }
    return matched


def normalize(text: str) -> str:
    """Нормализация для поиска канона: нижний регистр, ё→е, схлопывание пробелов."""
    text = unicodedata.normalize("NFKC", text).lower().replace("ё", "е")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _canon_candidates(entity: dict[str, Any]) -> list[str]:
    """Кандидаты русского написания: `ru`, `ru_aliases`, Палладий (кириллица)."""
    raw: list[str] = [str(entity.get("ru") or "")]
    raw.extend(str(a) for a in (entity.get("ru_aliases") or []))
    palladius = str(entity.get("palladius") or "")
    if palladius and re.search(r"[\u0400-\u04FF]", palladius):
        raw.append(palladius)
    candidates: list[str] = []
    for item in raw:
        # Отсекаем китайские алиасы (они не являются русским написанием).
        if CJK_RE.search(item):
            continue
        # Отсекаем латиницу (пиньинь) — канон пишется кириллицей.
        if re.search(r"[A-Za-z]", item) and not re.search(r"[\u0400-\u04FF]", item):
            continue
        item = item.strip()
        if len(item) >= 3:
            candidates.append(item)
    return candidates


def _canon_cores(candidate: str) -> list[str]:
    """Ядра кандидата: части по `/`, без скобок и кавычек (для поиска)."""
    cores: list[str] = []
    for part in candidate.split("/"):
        part = part.strip()
        # Отрезаем пояснения в скобках: «Императорский двор (Нынешняя династия)».
        part = re.sub(r"\s*\([^)]*\)", "", part).strip()
        part = part.strip("«»\"'“”‘’*` ")
        if len(part) >= 3:
            cores.append(part)
    return cores


def _stem_present(core_norm: str, ru_norm: str) -> bool:
    """Проверка склонённой формы: самое длинное слово ядра без окончания."""
    words = [w for w in re.split(r"[\s\-—]+", core_norm) if w]
    long_words = [w for w in words if len(w) >= 4]
    if not long_words:
        return False
    longest = max(long_words, key=len)
    # Русское склонение меняет 1–3 последних символа; берём основу.
    stem_len = len(longest) - 2 if len(longest) >= 6 else len(longest) - 1
    stem = longest[:stem_len]
    return len(stem) >= 4 and stem in ru_norm


def canon_status(entity: dict[str, Any], ru_main: str) -> tuple[str, str]:
    """Статус присутствия сущности в переводе.

    Возвращает (статус, пояснение), где статус:
      ok     — каноническое написание найдено (в т.ч. склонённая форма);
      alias  — найдено только не-каноническое написание (алиас/Палладий);
      missing — не найдено ничего.
    """
    ru_norm = normalize(ru_main)
    ru_core = normalize(str(entity.get("ru") or ""))
    # 1) Канон: точное вхождение ядра или его склонённой формы.
    for core in _canon_cores(str(entity.get("ru") or "")):
        core_norm = normalize(core)
        if core_norm and core_norm in ru_norm:
            return "ok", f"канон «{core}»"
        if core_norm and _stem_present(core_norm, ru_norm):
            return "ok", f"канон «{core}» (склонённая форма)"
    # 2) Алиасы и Палладий.
    for cand in _canon_candidates(entity):
        if normalize(cand) == ru_core:
            continue  # уже проверено выше
        for core in _canon_cores(cand):
            core_norm = normalize(core)
            if core_norm and core_norm in ru_norm:
                return "alias", f"алиас «{core}» вместо канона «{entity.get('ru')}»"
            if core_norm and _stem_present(core_norm, ru_norm):
                return "alias", f"алиас «{core}» (склонённая форма) вместо канона"
    return "missing", f"канон «{entity.get('ru')}» не найден"


def _is_generic_hint(entity: dict[str, Any]) -> bool:
    """Нарицательное/ложное срабатывание по scan_hints — только предупреждение."""
    for hint in entity.get("scan_hints") or []:
        low = str(hint).lower()
        if "нарицательн" in low or "ложн" in low or "проверять контекст" in low:
            return True
    return False


# --------------------------------------------------------------------------
# Проверки одной главы
# --------------------------------------------------------------------------
Issue = tuple[str, str, str]  # (уровень, блок, сообщение)


def check_completeness(zh_body: str, ru_main: str) -> list[Issue]:
    """Анти-пересказ: соотношение длин и число абзацев."""
    issues: list[Issue] = []
    zh_cjk = count_zh_cjk(zh_body)
    ru_len = len(ru_main)
    zh_paras = count_paragraphs(zh_body)
    ru_paras = count_paragraphs(ru_main)
    if zh_cjk == 0:
        issues.append(("WARNING", "Полнота", "в оригинале не найдены иероглифы — проверьте файл"))
        return issues
    ratio = ru_len / zh_cjk
    para_ratio = ru_paras / zh_paras if zh_paras else 1.0
    if ratio < RATIO_ERROR_MIN:
        issues.append((
            "ERROR", "Полнота",
            f"русский текст подозрительно короток: {ru_len} симв. / {zh_cjk} иерогл. "
            f"= {ratio:.2f} (норма ~3.2–4.8) — вероятен пересказ или пропуски",
        ))
    elif ratio < RATIO_WARN_MIN:
        issues.append((
            "WARNING", "Полнота",
            f"русский текст короче нормы: {ru_len} симв. / {zh_cjk} иерогл. "
            f"= {ratio:.2f} (норма ~3.2–4.8) — проверьте, нет ли пропусков",
        ))
    elif ratio > RATIO_WARN_MAX:
        issues.append((
            "WARNING", "Полнота",
            f"русский текст подозрительно длинон: {ru_len} симв. / {zh_cjk} иерогл. "
            f"= {ratio:.2f} (норма ~3.2–4.8) — проверьте на воду/накрутку",
        ))
    if para_ratio < PARA_ERROR_MIN:
        issues.append((
            "ERROR", "Полнота",
            f"абзацев заметно меньше, чем в оригинале: {ru_paras} против {zh_paras} "
            f"({para_ratio:.2f}) — вероятны пропущенные абзацы",
        ))
    elif para_ratio < PARA_WARN_MIN:
        issues.append((
            "WARNING", "Полнота",
            f"абзацев меньше, чем в оригинале: {ru_paras} против {zh_paras} "
            f"({para_ratio:.2f}) — проверьте, нет ли пропусков",
        ))
    elif para_ratio > PARA_WARN_MAX:
        issues.append((
            "WARNING", "Полнота",
            f"абзацев заметно больше, чем в оригинале: {ru_paras} против {zh_paras} "
            f"({para_ratio:.2f}) — проверьте на дробление/вставки",
        ))
    return issues


def check_canon(
    zh_text: str, ru_main: str, max_chapter: int, index_data: dict[str, Any]
) -> list[Issue]:
    """Канон вики: все сущности scan должны быть в переводе."""
    issues: list[Issue] = []
    matched = scan_entities(zh_text, max_chapter, index_data)
    if not matched:
        return issues
    missing_errors = 0
    missing_warns = 0
    alias_warns = 0
    details: list[str] = []
    for slot in matched.values():
        ent = slot["entity"]
        status, detail = canon_status(ent, ru_main)
        if status == "ok":
            continue
        level = "ERROR" if ent["type"] in ERROR_TYPES else "WARNING"
        if _is_generic_hint(ent):
            level = "WARNING"
        zh_terms = ", ".join(
            f"{k}×{v}" for k, v in sorted(slot["matched_terms"].items())
        )
        if status == "alias":
            alias_warns += 1
            details.append(f"  - {ent['zh']} → {detail} [{zh_terms}]")
            issues.append((
                "WARNING", "Канон",
                f"{ent['zh']} ({ent['type']}): {detail} [{zh_terms}]",
            ))
        else:
            if level == "ERROR":
                missing_errors += 1
            else:
                missing_warns += 1
            issues.append((
                level, "Канон",
                f"{ent['zh']} ({ent['type']}): {detail} [{zh_terms}]",
            ))
    return issues


def check_cleanliness(ru_main: str, ru_notes: str) -> list[Issue]:
    """Чистота: иероглифы в тексте, пиньинь с диакритикой, фразы ИИ."""
    issues: list[Issue] = []
    # 1) Иероглифы в основном тексте (в сносках допустимы).
    cjk_hits = CJK_RE.findall(ru_main)
    if cjk_hits:
        shown = ", ".join(f"«{h}»" for h in cjk_hits[:5])
        extra = f" и ещё {len(cjk_hits) - 5}" if len(cjk_hits) > 5 else ""
        issues.append((
            "ERROR", "Чистота",
            f"иероглифы в основном тексте: {shown}{extra} "
            f"(в сносках допустимы, в тексте — нет; см. методику §5)",
        ))
    # 2) Пиньинь с диакритикой в основном тексте — ошибка (нужен Палладий).
    pin_main = PINYIN_DIACRITIC_RE.findall(ru_main)
    if pin_main:
        issues.append((
            "ERROR", "Чистота",
            f"пиньинь с диакритикой в основном тексте: {''.join(pin_main[:10])} "
            f"(имена — по Палладию, без пиньиня)",
        ))
    # 3) Пиньинь с диакритикой в сносках — предупреждение (допустимо при
    #    объяснении произношения, но редактор должен проверить).
    pin_notes = PINYIN_DIACRITIC_RE.findall(ru_notes)
    if pin_notes:
        issues.append((
            "WARNING", "Чистота",
            f"пиньинь с диакритикой в сносках: {''.join(pin_notes[:10])} "
            f"(допустимо при объяснении произношения; проверьте, не нужен ли Палладий)",
        ))
    # 4) Латиница в основном тексте (без ссылок и inline-кода).
    stripped = MD_LINK_TARGET_RE.sub("", ru_main)
    stripped = INLINE_CODE_RE.sub("", stripped)
    latin_hits = LATIN_WORD_RE.findall(stripped)
    if latin_hits:
        shown = ", ".join(latin_hits[:5])
        issues.append((
            "WARNING", "Чистота",
            f"латиница в основном тексте: {shown} "
            f"(возможен непереведённый пиньинь/англицизм)",
        ))
    # 5) Служебные фразы ИИ (основной текст + сноски).
    full = (ru_main + "\n" + ru_notes).lower()
    for phrase in AI_PHRASES:
        if phrase in full:
            issues.append((
                "ERROR", "Чистота",
                f"служебная фраза ИИ: «{phrase}» — удалите из перевода",
            ))
    # 6) Плейсхолдеры.
    m = PLACEHOLDER_RE.search(ru_main + "\n" + ru_notes)
    if m:
        issues.append((
            "ERROR", "Чистота",
            f"плейсхолдер «{m.group(0)}» — незавершённый перевод",
        ))
    return issues


def check_footnotes(
    meta: dict[str, Any], ru_main: str, ru_notes: str, chapter_num: int
) -> list[Issue]:
    """Сноски: количество (0–6), Markdown-оформление, поле endnotes."""
    issues: list[Issue] = []
    refs = [int(x) for x in FOOTNOTE_REF_RE.findall(ru_main)]
    defs = [int(x) for x in FOOTNOTE_DEF_RE.findall(ru_notes)]
    # Запрещённые внутриабзацные примечания (методика §5).
    if "[прим" in ru_main.lower():
        issues.append((
            "ERROR", "Сноски",
            "внутриабзацное «[Прим. пер.: …]» запрещено — только надстрочный индекс",
        ))
    # Количество.
    n_defs = len(defs)
    if n_defs > FOOTNOTE_MAX:
        issues.append((
            "WARNING", "Сноски",
            f"сносок {n_defs} (норма 1–6, ноль — нормально) — проверьте каждую "
            f"через фильтр трёх вопросов (методика §5)",
        ))
    # Соответствие ссылок и определений.
    if sorted(set(refs)) != sorted(set(defs)):
        issues.append((
            "ERROR", "Сноски",
            f"ссылки [^{sorted(set(refs))}] не совпадают с определениями "
            f"[^{sorted(set(defs))}] — есть висячие ссылки/определения",
        ))
    if len(defs) != len(set(defs)):
        issues.append((
            "ERROR", "Сноски",
            f"дублирующиеся определения сносок: {defs}",
        ))
    expected = list(range(1, n_defs + 1))
    if defs and defs != expected:
        issues.append((
            "ERROR", "Сноски",
            f"нумерация сносок должна идти подряд с 1: найдено {defs}",
        ))
    # Поле endnotes во frontmatter.
    if "endnotes" not in meta:
        issues.append((
            "ERROR", "Сноски",
            "во frontmatter отсутствует поле `endnotes`",
        ))
    elif int(meta["endnotes"]) != n_defs:
        issues.append((
            "ERROR", "Сноски",
            f"поле `endnotes: {meta['endnotes']}` не совпадает с числом сносок {n_defs}",
        ))
    # Поле chapter во frontmatter.
    if "chapter" not in meta:
        issues.append((
            "ERROR", "Сноски",
            "во frontmatter отсутствует поле `chapter`",
        ))
    elif int(meta["chapter"]) != chapter_num:
        issues.append((
            "ERROR", "Сноски",
            f"поле `chapter: {meta['chapter']}` не совпадает с номером файла {chapter_num}",
        ))
    # Заголовок раздела при наличии сносок.
    if n_defs and "### Примечания" not in ru_notes and "### Примечания" not in ru_main:
        # ru_notes уже отрезана по заголовку; проверяем исходную структуру
        # через наличие определений без заголовка — это WARNING.
        issues.append((
            "WARNING", "Сноски",
            "сноски есть, но нет заголовка `### Примечания`",
        ))
    return issues


def load_zh_status() -> dict[str, str]:
    """Статусы записей из chapters/zh/index.json: {id: status}."""
    if not ZH_INDEX_FILE.exists():
        return {}
    try:
        data = json.loads(ZH_INDEX_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return {e.get("id", ""): e.get("status", "") for e in data.get("entries", [])}


def lint_chapter(
    chapter_num: int,
    index_data: dict[str, Any],
    zh_status: dict[str, str],
) -> tuple[list[Issue], str]:
    """Проверяет главу; возвращает (проблемы, статус файла)."""
    stem = f"{chapter_num:04d}"
    zh_path = ZH_DIR / f"{stem}.md"
    ru_path = RU_DIR / f"{stem}.md"
    status = zh_status.get(stem, "")
    if status in {"duplicate", "missing_stub"}:
        return [], f"пропуск (статус источника: {status} — не переводится)"
    if not zh_path.exists():
        return [("ERROR", "Файл", f"оригинал {zh_path} не найден")], "нет оригинала"
    if not ru_path.exists():
        return [("ERROR", "Файл", f"перевод {ru_path} не найден (глава не переведена)")], "нет перевода"
    zh_text = zh_path.read_text(encoding="utf-8")
    ru_text = ru_path.read_text(encoding="utf-8")
    meta, ru_main, ru_notes = split_ru_file(ru_text)
    zh_body = split_zh_file(zh_text)
    issues: list[Issue] = []
    issues.extend(check_completeness(zh_body, ru_main))
    issues.extend(check_canon(zh_text, ru_main, chapter_num, index_data))
    issues.extend(check_cleanliness(ru_main, ru_notes))
    issues.extend(check_footnotes(meta, ru_main, ru_notes, chapter_num))
    return issues, "проверена"


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def parse_chapter_number(value: str) -> int:
    """Номер главы из строки: 0001, 1, 001, chapters/ru/0001.md и т.п."""
    value = value.strip()
    m = re.search(r"(\d{1,5})", Path(value).stem)
    if not m:
        raise argparse.ArgumentTypeError(
            f"не удалось извлечь номер главы из {value!r} "
            f"(ожидается 0001 или путь chapters/ru/0001.md)"
        )
    return int(m.group(1))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Автопроверка перевода главы 《剑来》: полнота, канон вики, "
        "чистота текста, сноски.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Примеры:\n"
            "  python3 scripts/lint_translation.py 0001\n"
            "  python3 scripts/lint_translation.py chapters/ru/0001.md\n"
            "  python3 scripts/lint_translation.py --range 0001 0010\n"
            "  python3 scripts/lint_translation.py --all --strict\n"
        ),
    )
    parser.add_argument(
        "target",
        nargs="?",
        help="номер главы (0001) или путь к файлу перевода",
    )
    parser.add_argument(
        "--range",
        nargs=2,
        metavar=("START", "END"),
        help="диапазон глав включительно, например --range 0001 0010",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="проверить все переведённые главы в chapters/ru/",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="предупреждения приравниваются к ошибкам (код возврата 1)",
    )
    args = parser.parse_args()

    if args.range and args.target:
        parser.error("укажите либо номер/путь, либо --range, либо --all (не всё сразу)")
    if args.all and (args.target or args.range):
        parser.error("укажите либо --all, либо номер/путь/--range (не всё сразу)")
    if not args.target and not args.range and not args.all:
        parser.error("укажите номер главы, путь, --range START END или --all")

    # Список глав для проверки.
    chapters: list[int] = []
    if args.target:
        chapters = [parse_chapter_number(args.target)]
    elif args.range:
        start = parse_chapter_number(args.range[0])
        end = parse_chapter_number(args.range[1])
        if end < start:
            parser.error(f"конец диапазона ({end}) меньше начала ({start})")
        chapters = list(range(start, end + 1))
    elif args.all:
        chapters = sorted(
            int(p.stem)
            for p in RU_DIR.glob("*.md")
            if p.stem.isdigit()
        )
        if not chapters:
            print(f"ОШИБКА: в {RU_DIR} не найдены файлы переводов", file=sys.stderr)
            sys.exit(2)

    index_data = load_wiki_index()
    zh_status = load_zh_status()

    total_errors = 0
    total_warnings = 0
    checked = 0
    skipped = 0
    missing = 0
    for num in chapters:
        issues, file_status = lint_chapter(num, index_data, zh_status)
        if file_status.startswith("пропуск"):
            skipped += 1
            print(f"=== {num:04d}: {file_status} ===")
            continue
        if file_status in {"нет оригинала", "нет перевода"}:
            missing += 1
            # В --range/--all отсутствующие переводы — не ошибка, а пропуск.
            if args.target:
                for level, block, msg in issues:
                    print(f"  [{level}] {block}: {msg}")
                print(f"=== {num:04d}: {file_status} ===")
                total_errors += sum(1 for lv, _, _ in issues if lv == "ERROR")
            else:
                print(f"=== {num:04d}: {file_status} (пропуск) ===")
            continue
        checked += 1
        errors = [i for i in issues if i[0] == "ERROR"]
        warnings = [i for i in issues if i[0] == "WARNING"]
        total_errors += len(errors)
        total_warnings += len(warnings)
        print(f"=== {num:04d}: {file_status} ===")
        if not issues:
            print("  [OK] полнота, канон, чистота и сноски — без замечаний")
        for level, block, msg in issues:
            print(f"  [{level}] {block}: {msg}")
        print(f"  Итог главы: ошибок {len(errors)}, предупреждений {len(warnings)}")

    print()
    print(
        f"Проверено глав: {checked}, пропущено: {skipped}, "
        f"отсутствует перевод/оригинал: {missing}, "
        f"ошибок: {total_errors}, предупреждений: {total_warnings}"
    )
    if args.strict and total_warnings:
        print("Строгий режим: предупреждения приравнены к ошибкам.")
    if total_errors or (args.strict and total_warnings):
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
