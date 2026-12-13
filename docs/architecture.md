# Архитектура

[← Оглавление документации](./README.md) · [README](../README.md)

```text
Browser / EXE
     |
     v
FastAPI + Uvicorn
     |
     +-- SQLAlchemy ORM
     |      |
     |      +-- SQLite (EXE / локально)
     |      +-- PostgreSQL 16 (Docker / сервер)
     |
     +-- Alembic migrations
     |
     +-- openpyxl -> XLSX
```
