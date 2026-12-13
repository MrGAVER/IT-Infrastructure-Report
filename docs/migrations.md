# Миграции Alembic

[← Оглавление документации](./README.md) · [README](../README.md)

`Base.metadata.create_all()` не используется как механизм создания схемы — схема БД создаётся и
обновляется только миграциями:

```bash
cd backend
alembic upgrade head
```

Новая миграция после изменения моделей:

```bash
cd backend
alembic revision --autogenerate -m "описание изменения"
alembic upgrade head
```

Откат последней миграции:

```bash
alembic downgrade -1
```

Проверка, что модели и миграции не разошлись (ту же команду выполняет CI на SQLite и PostgreSQL; ожидаемый ответ —
`No new upgrade operations detected.`):

```bash
cd backend
alembic upgrade head
alembic check
```

Если `alembic check` находит расхождение, нужна миграция (`alembic revision --autogenerate`) или правка модели. На SQLite
ограничения UNIQUE в сравнении не участвуют (SQLite хранит безымянные ограничения без имени), их наличие проверяет тест
`backend/tests/test_migrations_match_models.py`.

В Docker миграция выполняется автоматически перед запуском Uvicorn (для SQLite — после резервной копии, см. «Обновление образа» в разделе
«Docker»), в EXE — автоматически при старте приложения (тоже после копии).

**Перед обновлением рабочей базы до 2.159.0.** Миграции `c4a9e2d7b185` и `e3b7a15c9d42` (инварианты подключений) **останавливаются с
понятной ошибкой, ничего не меняя**, если в данных уже есть нарушения: какое подключение настоящее (это физический кабель), решает человек,
а не миграция. Найти такие строки заранее:

```sql
-- порт, соединённый сам с собой
SELECT id FROM connections WHERE source_interface_id = destination_interface_id;
-- порт, занятый двумя активными подключениями в одной роли (источник; то же для destination_interface_id)
SELECT source_interface_id, COUNT(*), STRING_AGG(id::text, ', ')
  FROM connections WHERE is_active IS NOT FALSE
 GROUP BY source_interface_id HAVING COUNT(*) > 1;
```

(`STRING_AGG(id::text, …)` — синтаксис PostgreSQL; в SQLite — `GROUP_CONCAT(id, ', ')`.) Следующая ревизия `d6c1a8f3e594` создаёт таблицу
`audit_settings` (срок хранения журнала аудита); у всех трёх ревизий `downgrade()` работает. С 2.161.0 добавлены ещё три (у всех `downgrade()` работает):
`7c3d9a5e1b24` — триггеры, по которым удаление устройства, ВМ, порта, подинтерфейса или источника ИС убирает их открытые порты, ПО и IP-адреса;
**один раз и безвозвратно** удаляет уже осиротевшие записи (с неизвестным `owner_type` не трогает; число удалённых строк пишется в журнал аудита);
`4e8b2d6f9a13` — trigram-индексы поиска по журналу аудита (только PostgreSQL, нужен `pg_trgm`; без расширения пишет предупреждение и завершается успешно);
`c9e4a71b3d58` — таблица одобрений проверок согласованности `consistency_approvals` (она же текущий head). Перед `alembic upgrade head` на PostgreSQL
сделайте копию базы (`docker compose --profile backup run --rm db-backup`; EXE и SQLite в Docker копируют базу сами).
