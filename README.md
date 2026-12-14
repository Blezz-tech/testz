# 《剑来》 — русский перевод и Лор-Вики

Репозиторий проекта перевода романа **Фэнхо Си Чжухоу 《剑来》** («Грядущий меч») на русский язык.

Внутри три вещи, которые работают вместе:

- **`chapters/zh/`** — полный китайский оригинал: 1199 файлов, 12,1 млн знаков, разбитый по главам и очищенный от мусора парсеров. Перевод на русский ведётся в **`chapters/ru/`**.
- **`relations/`** — машиночитаемый источник всех карточек: записи сущностей и блоков содержимого с ID, разделом, текстом, ссылками и доступными временными метками. Markdown-вики собирается из этих записей скриптом `scripts/wiki_records.py`.
- **`wiki/`** — сгенерированная Лор-Вики на **512 карточек**: персонажи, локации, фракции, культивация, концепции, артефакты, идиомы и медиа. С китайским оригиналом, пиньинем, Палладием и правилами перевода. Переводческие справочники лежат в `wiki/dictionaries/`.
- **`docs/`** — методика и рабочий процесс: как переводить, какие сноски ставить, как не потерять канон на 1198 главах.

---

## Быстрый старт

```bash
# проверить, что Markdown-карточки совпадают с машиночитаемыми записями
python3 scripts/wiki_records.py check

# пересобрать Markdown-карточки и индексы из записей
python3 scripts/wiki_records.py build

# проверить YAML, типы, ссылки и дубли в собранной вики
python3 scripts/wiki_tool.py check

# досье сущностей главы перед переводом
python3 scripts/wiki_tool.py scan chapters/zh/0001.md --max-chapter 1

# найти сущность по китайскому или русскому имени
python3 scripts/wiki_tool.py lookup 落魄山

# построить точный лексический AST и wiki-подграф главы
python3 scripts/semantic_ast.py build chapters/zh/0001.md

# собрать анти-спойлерную переводческую справку
python3 scripts/translation_brief.py chapters/zh/0001.md \
  --output chapters/ast/0001/05-translation-brief.md

# экспортировать главы в лёгкий .docx (ru или zh, строго < 15 МБ)
python3 scripts/export_docx.py --lang ru
python3 scripts/export_docx.py --lang zh
```

Зависимостей нет: только Python 3.10+ и стандартная библиотека.

---

## Структура

| Путь | Что внутри |
| :--- | :--- |
| [`chapters/zh/`](chapters/zh/README.md) | Китайский оригинал по главам + реестр [`index.json`](chapters/zh/index.json) |
| [`chapters/ru/`](chapters/ru/README.md) | Русские переводы, сведения о формате и текущем прогрессе |
| [`relations/`](relations/README.md) | Машиночитаемый источник утверждений и содержимого карточек |
| [`wiki/`](wiki/README.md) | Собранная Лор-Вики (512 карточек), [`INDEX.md`](wiki/INDEX.md), [`_index.json`](wiki/_index.json), переводческие [`словари`](wiki/dictionaries/README.md) |
| [`docs/TRANSLATION_BEST_PRACTICES.md`](docs/TRANSLATION_BEST_PRACTICES.md) | Методика: имена, обращения, регистр, сноски, синтаксис, запреты |
| [`docs/TRANSLATION_WORKFLOW.md`](docs/TRANSLATION_WORKFLOW.md) | Пайплайн перевода главы: от реестра до обновления вики |
| [`scripts/wiki_tool.py`](scripts/wiki_tool.py) | CLI для поиска и проверки собранной вики: `build`, `index`, `check`, `scan`, `lookup` |
| [`scripts/wiki_records.py`](scripts/wiki_records.py) | Импорт, проверка точного соответствия и сборка `wiki/` из `relations/entities/` |
| [`scripts/semantic_ast.py`](scripts/semantic_ast.py) | Точный entity-linked AST, wiki-подграф и проверка форм перевода; стадии в `chapters/ast/` |
| [`scripts/translation_brief.py`](scripts/translation_brief.py) | Переводческая справка по одной главе с точными сущностями и безопасными по главе заметками |
| [`scripts/export_docx.py`](scripts/export_docx.py) | Минималистичный экспорт глав (`ru` / `zh`) в `.docx` (`Heading3` + абзац, строго `< 15 МБ`) |
| [`scripts/split_chapters.py`](scripts/split_chapters.py) | Устаревшая утилита разбивки монолита; не используется для переводов в `chapters/ru/` |

### Что в вики

| Категория | Карточек | Начать с |
| :--- | ---: | :--- |
| Персонажи | 279 (в т. ч. 9 подстраниц) | [Чэнь Пинъань](wiki/characters/chen-pingan.md) |
| Локации | 79 | [Грот-небеса Личжу](wiki/locations/lizhu-grotto-heaven.md) |
| Фракции | 55 | [Великая Ли](wiki/factions/great-li-empire.md) |
| Культивация | 12 | [Иерархия ступеней](wiki/cultivation/realms-overview.md) |
| Концепции | 24 | [Судьбоносная удача](wiki/concepts/qiyun.md) |
| Артефакты | 50 | [Мечи Чэнь Пинъаня](wiki/artifacts/chen-pingans-swords.md) |
| Идиомы | 11 | [Даоли и бэньсинь](wiki/idioms/daoli-and-benxin.md) |
| Медиа | 2 | [О романе](wiki/media/novel.md) |
| **Всего в текущем индексе** | **512** | [Полный указатель](wiki/INDEX.md) · [Словарь 96 идиом](wiki/dictionaries/chinese_idioms.json) · [Словарь всех карточек](wiki/dictionaries/all_wiki_objects.json) |

Полный список — [`wiki/INDEX.md`](wiki/INDEX.md).

---

## Как устроена карточка

```yaml
---
id: char.chen-pingan
type: character
zh: 陈平安
zh_aliases: ["平安", "陈公子", "隐官"]
pinyin: Chen Ping'an
palladius: Чэнь Пинъань
ru: Чэнь Пинъань
first_chapter: 1
needs_endnote: true
---
```

Машиночитаемый заголовок + текст с перекрёстными Markdown-ссылками отображаются в сгенерированной карточке. Источник для сборки — `relations/entities/<entity-id>/*.jsonl`; `scripts/wiki_records.py build` генерирует Markdown, затем `wiki/_index.json`, по которому `scan` находит сущности китайской главы и отсекает карточки с `first_chapter` позже переводимой главы. Правки вносятся в `relations/`, а не в сгенерированные файлы `wiki/`.

Подробная схема полей — [wiki/README.md](wiki/README.md).

---

## Принципы проекта

1. **Канон живёт в вики, а не в голове.** Спорное имя, титул или термин сначала попадает в карточку, потом в перевод.
2. **Никаких спойлеров.** Всё, что относится к главам после текущей, скрыто под `<details>` с номером главы; `scan` фильтрует карточки по `first_chapter`.
3. **Смысловой перевод топонимов, Палладий для людей.** «Переулок Глиняных Кувшинов», но «Чэнь Пинъань».
4. **Сноска — инструмент, а не костыль.** 1–6 на главу, каждая проходит фильтр трёх вопросов.
5. **Ни одной внешней картинки.** Вики текстовая целиком.

---

## Требования

- Python **3.10+** (используется `X | None` в аннотациях типов).
- Никаких pip-зависимостей.

---

## Лицензии и права

Китайский оригинал принадлежит **Фэнхо Си Чжухоу** и правообладателям. Тексты в `chapters/` размещены исключительно для переводческой работы. Карточки вики и документы в `docs/` — результат работы участников проекта.
