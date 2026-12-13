# Локальный запуск без Docker

[← Оглавление документации](./README.md) · [README](../README.md)

Требуется Python 3.12+ и Node.js 22+ (CI и Docker-образ собирают на 26 LTS) (для сборки UI):

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate

pip install -r backend/requirements.txt   # диапазоны версий; для точно тех же версий, что в Docker и CI: см. «Зависимости backend»

cd frontend-vue
npm ci
npm run build   # собирает dist/, который раздаёт бэкенд на '/' (см. frontend-vue/README.md)
cd ..

cd backend
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Если пропустить сборку `frontend-vue`, `/` ответит понятной 500-ошибкой с
подсказкой собрать фронтенд (`npm run build`).
