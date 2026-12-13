# Фронтенд

[← Оглавление документации](./README.md) · [README](../README.md)

**`frontend-vue/`** (Vue 3 + TypeScript + Vite + Pinia) — единственный UI, `GET /`. Подробности
архитектуры и статус по экранам — в [`frontend-vue/README.md`](../frontend-vue/README.md).

`frontend-vue/dist` нужно собрать (`npm run build`) до первого запуска бэкенда — Docker и
EXE-сборка делают это автоматически (см. `backend/Dockerfile`, `installer/build_windows.bat`),
для локального запуска без Docker — см. [Локальный запуск без Docker](local-run.md#локальный-запуск-без-docker).

Код фронтенда проверяют ESLint (`npm run lint`) и Prettier (`npm run format:check`); оба шага входят в CI и блокируют слияние.
Правила, конвенции и настройка `git blame` — в разделе «Линтер и форматирование» [`frontend-vue/README.md`](../frontend-vue/README.md).
