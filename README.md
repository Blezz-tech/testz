# 《剑来》 — русский перевод и Лор-Вики

Репозиторий проекта перевода романа **Фэнхо Си Чжухоу 《剑来》** («Грядущий меч») на русский язык.

Внутри три вещи, которые работают вместе:

- **`chapters/zh/`** — полный китайский оригинал: 1199 файлов, 12,1 млн знаков, разбитый по главам и очищенный от мусора парсеров. Перевод на русский ведётся в **`chapters/ru/`**.
- **`wiki/`** — каноническая Markdown-Лор-Вики: карточки персонажей, локаций, фракций, культивации, концепций, артефактов, идиом и медиа. В них русский текст, китайский оригинал, пиньинь, Палладий и правила перевода. Переводческие справочники лежат в `wiki/dictionaries/`.
- **`relations/`** — структурированные предложения фактов и связей с доказательствами в `relations/staging/`; компактный `source_record_index.jsonl` сохраняет разрешение старых ссылок evidence на блоки канонических Markdown-карточек.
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
```

Зависимостей нет: только Python 3.10+ и стандартная библиотека.

---

## Структура

| Путь | Что внутри |
| :--- | :--- |
| [`chapters/zh/`](chapters/zh/README.md) | Китайский оригинал по главам + реестр [`index.json`](chapters/zh/index.json) |
| [`chapters/ru/`](chapters/ru/README.md) | Русские переводы, сведения о формате и текущем прогрессе |
| [`relations/`](relations/README.md) | Машиночитаемый источник утверждений и содержимого карточек |
| [`wiki/`](wiki/README.md) | Собранная Лор-Вики, [`INDEX.md`](wiki/INDEX.md), [`_index.json`](wiki/_index.json), переводческие [`словари`](wiki/dictionaries/README.md) |
| [`docs/TRANSLATION_BEST_PRACTICES.md`](docs/TRANSLATION_BEST_PRACTICES.md) | Методика: имена, обращения, регистр, сноски, синтаксис, запреты |
| [`docs/TRANSLATION_WORKFLOW.md`](docs/TRANSLATION_WORKFLOW.md) | Пайплайн перевода главы: от реестра до обновления вики |
| [`scripts/wiki_tool.py`](scripts/wiki_tool.py) | CLI для поиска, проверки и графа связей Wiki: `build`, `index`, `check`, `scan`, `lookup`, `relations` |
| [`scripts/wiki_records.py`](scripts/wiki_records.py) | Проверка карточек Markdown и создание временного индекса для CLI-инструментов |
| [`scripts/semantic_ast.py`](scripts/semantic_ast.py) | Точный entity-linked AST, wiki-подграф и проверка форм перевода; стадии в `chapters/ast/` |
| [`scripts/translation_brief.py`](scripts/translation_brief.py) | Переводческая справка по одной главе с точными сущностями и безопасными по главе заметками |
| [`scripts/split_chapters.py`](scripts/split_chapters.py) | Устаревшая утилита разбивки монолита; не используется для переводов в `chapters/ru/` |

### Что в вики

| Категория | Карточек | Начать с |
| :--- | ---: | :--- |
| Персонажи | 277 | [Чэнь Пинъань](wiki/characters/chen-pingan.md) |
| Локации | 78 | [Грот-небеса Личжу](wiki/locations/lizhu-grotto-heaven.md) |
| Фракции | 55 | [Великая Ли](wiki/factions/great-li-empire.md) |
| Культивация | 12 | [Иерархия ступеней](wiki/cultivation/realms-overview.md) |
| Концепции | 24 | [Судьбоносная удача](wiki/concepts/qiyun.md) |
| Артефакты | 48 | [Мечи Чэнь Пинъаня](wiki/artifacts/chen-pingans-swords.md) |
| Идиомы | 11 | [Даоли и бэньсинь](wiki/idioms/daoli-and-benxin.md) |
| Медиа | 2 | [О романе](wiki/media/novel.md) |
| **Всего в текущем индексе** | **507** | [Полный указатель](wiki/INDEX.md) · [Словарь всех карточек](wiki/dictionaries/all_wiki_objects.json) |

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

Markdown-файлы `wiki/**/*.md` — канонический источник содержимого карточек. `scripts/wiki_records.py check` проверяет структуру и полноту карточек, а CLI-инструменты при необходимости создают воспроизводимый локальный индекс в `.cache/wiki-records/`; он не хранится в Git и не редактируется вручную. `wiki/_index.json` — производный индекс, по которому `scan` находит сущности китайской главы и отсекает карточки с `first_chapter` позже переводимой главы. Описательные правки вносятся непосредственно в Markdown; структурированные предложения фактов и связей живут отдельно в `relations/staging/`.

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
