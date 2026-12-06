# Черновые извлечения фактов и связей

Здесь хранятся структурированные предложения и их история review. Проверка или смена статуса не переносит данные автоматически в Markdown-карточки `wiki/`; описательные изменения в канон вносятся отдельно вручную:

```text
relations/staging/extractions/<batch-id>/proposals.jsonl
```

Автоматическое извлечение пока ограничено детерминированными правилами для явных строк владельца артефактов, первых глав и иерархии локаций; общего NLP/LLM-извлечения нет. В `extractions/pilot-001/proposals.jsonl` лежат два вручную подготовленных пилотных предложения — факт о роли и типизированная связь из таблицы персонажа. Оба предложения сверены с главой 1 китайского оригинала и русским переводом, имеют статус `verified` и содержат цитаты из первоисточника; подробности — в `extractions/pilot-001/review-notes.md`. Они остаются staging-записями, не каноническими фактами. Валидатор проверяет структуру и точность цитат, но не подтверждает семантическую истинность утверждений.

## Одна строка JSONL

Минимальная форма предложения:

```json
{
  "proposal_id": "batch-001/0001",
  "kind": "relation",
  "subject_entity_id": "char.example-a",
  "predicate": "relation.mentor_of",
  "object_entity_id": "char.example-b",
  "evidence": [
    {
      "source_kind": "wiki_block",
      "source_record_id": "char.example-a/content/0001",
      "start_offset": 0,
      "end_offset": 24,
      "quote": "точная цитата из исходного блока"
    },
    {
      "source_kind": "chapter",
      "source_path": "chapters/zh/0001.md",
      "source_sha256": "SHA-256 исходного файла",
      "start_offset": 120,
      "end_offset": 130,
      "quote": "精确的原文引文"
    }
  ],
  "temporal_scope": {
    "valid_from_chapter": null,
    "valid_to_chapter": null,
    "known_from_chapter": null
  },
  "provenance": {"method": "manual"},
  "status": "proposed"
}
```

Пример использует условные ID и цитаты, это **не запись о реальных сущностях**. `fact` использует `value` вместо `object_entity_id`; тип факта или отношения и ожидаемые типы сущностей задаются в `relations/schema/predicate_registry.json`.

Смещения — полуоткрытые диапазоны `[start_offset, end_offset)` в Unicode-кодовых точках декодированного UTF-8 текста. Цитата должна буквально совпадать с указанным фрагментом. Для главы также проверяется SHA-256 файла. Ссылка на блок вики показывает происхождение предложения, но сама по себе не является проверкой по оригиналу.

Статусы: `proposed`, `needs_review`, `verified`, `rejected`, `disputed`. Для `verified` обязательны человеческая рецензия и хотя бы одно доказательство из `chapters/zh/`. Проверяющий скрипт подтверждает структуру, типы, ID и точность цитат — **он не решает, следует ли смысл утверждения из цитаты**.

## Первый консервативный экстрактор

`extract_owner_proposals.py` обрабатывает только строки таблиц артефактов с точной меткой `Владелец` или `Кому принадлежит`, где найден ровно один разрешённый ID персонажа или фракции. Многовладельческие, передаточные, временные и неразрешённые случаи пропускаются. Даже прошедшие это правило строки остаются предложениями `proposed`: подпись ячейки не доказывает владение по первоисточнику.

```bash
python3 scripts/extract_owner_proposals.py --overwrite
python3 scripts/typed_claims.py relations/staging/extractions/artifact-owners-001/proposals.jsonl
```

В начальном прогоне получено 11 предложений из 13 явных строк владельца; 2 неоднозначные строки пропущены. Это число — результат текущего среза, не обещание полноты.

Явное целочисленное поле `first_chapter` можно скопировать в предложения факта `fact.first_appearance_chapter`. Это особенно осторожный перенос: метка поля сама по себе не подтверждает, что глава сверена с оригиналом, поэтому весь набор остаётся `proposed`, а временная область не угадывается.

```bash
python3 scripts/extract_first_chapter_proposals.py --overwrite
python3 scripts/typed_claims.py relations/staging/extractions/first-chapter-001/proposals.jsonl
```

Текущий прогон даёт 507 предложений для 507 карточек; это количество явных полей, не количество проверенных появлений.

Для review можно найти первое лексическое упоминание китайского имени/алиаса в главах не позже максимальной кандидатной главы:

```bash
python3 scripts/audit_first_chapter_mentions.py relations/staging/extractions/first-chapter-001/proposals.jsonl
python3 scripts/typed_claims.py relations/staging/extractions/first-chapter-001/proposals-with-mention-audit.jsonl
python3 scripts/build_claim_review_pages.py relations/staging/extractions/first-chapter-001/proposals-with-mention-audit.jsonl --output-dir relations/staging/extractions/first-chapter-001/review-pages --overwrite
```

В текущем срезе среди 507 полей точное имя нашлось раньше заявленной главы в 105 случаях, в самой заявленной главе — в 350, впервые лексически встретилось позже — в 45; для 7 совпадений не найдено. Это только навигационные сигналы: упоминание имени не доказывает появление персонажа/предмета, пропуск может объясняться алиасом, главы позже максимального значения среди кандидатов не сканируются. Статусы не меняются.

Также можно перенести явно заданную иерархию локаций из frontmatter `parent_location` в предложения `relation.part_of`:

```bash
python3 scripts/extract_parent_location_proposals.py --overwrite
python3 scripts/typed_claims.py relations/staging/extractions/location-parent-001/proposals.jsonl
```

Текущий прогон находит 35 явных полей у 78 локаций; все результаты остаются `proposed`, поскольку сами frontmatter-поля импортированы из вики и ещё не сверены с первоисточником.

Для поиска контекстов в оригинале используется отдельная команда:

```bash
python3 scripts/audit_claim_evidence.py relations/staging/extractions/artifact-owners-001/proposals.jsonl
```

Она добавляет `review_contexts` — абзацы, где точные имена субъекта и предмета встретились вместе, — и создаёт рядом `review.md`. Это только лексические совпадения, не доказательства отношения; неоднозначные короткие имена подавляются. Команда не меняет статус. Результаты ручной проверки ownership-предложений записаны в `extractions/artifact-owners-001/review-notes.md` и в поле `review` предложений; статусы там отражают индивидуальные исходы проверки.

## Markdown-очередь ручной проверки

Чтобы получить отдельную Markdown-страницу на каждое предложение, используйте генератор. Он сначала проверяет JSONL валидатором, создаёт `review-pages/0001.md`, `0002.md` и `README.md`-указатель. Страница показывает кандидата, точную импортированную цитату и чек-лист для сверки с оригиналом; генератор не меняет статусы и исходные JSONL.

```bash
python3 scripts/build_claim_review_pages.py relations/staging/extractions/first-chapter-001/proposals.jsonl
```

Для уже существующих страниц требуется явный `--overwrite`. Перегенерация производит копии для чтения: решения рецензентов следует вносить в JSONL, а затем заново собирать страницы.

## Проверка

```bash
python3 scripts/typed_claims.py relations/staging/extractions/<batch-id>/proposals.jsonl
```

Предложения остаются в `relations/staging/` до проверки человеком по первоисточнику. Проверенные описательные изменения вручную вносятся в канонические Markdown-карточки `wiki/`; отдельные типизированные утверждения и связи сохраняются в структурированном staging-формате.
