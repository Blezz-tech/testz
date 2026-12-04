# Черновые извлечения фактов и связей

Сюда помещаются только предложения, ещё не принятые в канонические записи:

```text
relations/staging/extractions/<batch-id>/proposals.jsonl
```

**Автоматического извлечения пока нет.** В `extractions/pilot-001/proposals.jsonl` лежат два вручную подготовленных пилотных предложения — факт о роли и типизированная связь, выделенные из явных строк таблицы персонажа. Оба имеют статус `proposed` и опираются только на старую карточку; это кандидаты для дальнейшей проверки по оригиналу, а не канонические факты. Текущий этап добавляет формат и структурную проверку, но не подтверждает семантическую истинность утверждений.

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

## Проверка

```bash
python3 scripts/typed_claims.py relations/staging/extractions/<batch-id>/proposals.jsonl
```

Не переносите предложения в `relations/entities/`, пока они не проверены человеком по первоисточнику. Исходные Markdown-блоки в канонических записях сохраняются без изменений, чтобы `wiki_records.py build` продолжал собирать вики без потерь.
