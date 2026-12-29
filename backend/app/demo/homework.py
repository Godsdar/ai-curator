"""One assignment for the demo course. There are no works: students of the demo submit their own."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.homework.models import Assignment, CriterionRow

TITLE = "Выберите индекс и докажите это планом"
INSTRUCTIONS = """\
Страница заказов покупателя открывается медленно. Таблица и запрос:

```sql
CREATE TABLE orders (
    id bigint PRIMARY KEY,
    customer_id bigint NOT NULL,
    status text NOT NULL,
    created_at timestamptz NOT NULL
);

SELECT id, status, created_at
FROM orders
WHERE customer_id = 42
ORDER BY created_at DESC
LIMIT 20;
```

План без индекса на миллионе строк:

```text
Limit  (cost=17354.70..17357.03 rows=20 width=23) (actual time=61.204..63.911 rows=20 loops=1)
  ->  Gather Merge  (actual time=61.202..63.905 rows=20 loops=1)
        ->  Sort  (actual time=57.310..57.312 rows=17 loops=3)
              Sort Key: created_at DESC
              ->  Parallel Seq Scan on orders  (actual time=0.031..57.120 rows=33 loops=3)
                    Filter: (customer_id = 42)
                    Rows Removed by Filter: 333300
```

Напишите ответ своими словами:

1. Что в этом плане занимает больше всего времени и почему.
2. Команда `CREATE INDEX` для этого запроса и почему столбцы идут в таком порядке.
3. Как проверить, что индекс помог, и чем за него придётся платить.
"""
CRITERIA = (
    (
        "Чтение плана",
        "Назван Seq Scan по orders и видно, что почти все прочитанные строки отброшены фильтром. "
        "Сортировка не названа главной причиной.",
        4,
    ),
    (
        "Выбор индекса",
        "Составной индекс, где customer_id стоит раньше created_at. Объяснено, что так база "
        "сразу находит покупателя и получает строки уже по порядку, без сортировки.",
        4,
    ),
    (
        "Проверка и цена",
        "Предложено повторить EXPLAIN ANALYZE и сравнить планы или время. Названа цена индекса: "
        "более медленная запись или место на диске.",
        2,
    ),
)


async def seed_assignment(db: AsyncSession, lesson_id: uuid.UUID) -> None:
    assignment = Assignment(
        lesson_id=lesson_id,
        title=TITLE,
        instructions_md=INSTRUCTIONS,
        max_attempts=3,
        is_published=True,
    )
    db.add(assignment)
    await db.flush()
    db.add_all(
        CriterionRow(
            assignment_id=assignment.id,
            position=position,
            title=title,
            description=description,
            max_score=max_score,
        )
        for position, (title, description, max_score) in enumerate(CRITERIA, 1)
    )
    await db.commit()
