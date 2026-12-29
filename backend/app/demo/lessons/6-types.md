Тип столбца и ограничения это первая защита данных. Проверку в коде можно обойти скриптом или ручной правкой, ограничение в базе нельзя.

```sql
CREATE TABLE orders (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id bigint NOT NULL REFERENCES customers (id),
    total numeric(12, 2) NOT NULL CHECK (total >= 0),
    created_at timestamptz NOT NULL DEFAULT now()
);
```

## Что запомнить

- Деньги хранят в `numeric` или в целых копейках, но не в `double precision`.
- Для событий берут `timestamptz`.
- `NULL` не равен ничему, даже другому `NULL`.
- Индекс на столбец с внешним ключом нужно создать самому.

## Попробуйте

Добавьте в таблицу заказов статус и сделайте так, чтобы база не приняла неизвестное значение.
