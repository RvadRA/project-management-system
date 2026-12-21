# Готовность к деплою и запуск на сервере (ProjectMS)

Документ актуален на состояние ветки `main` с зелёным GitHub Actions CI (`postgres:15-alpine`, Node 24, Python 3.14).

## 1. Состав production-стека (`docker-compose.prod.yml`)

| Сервис | Назначение | Образ / сборка |
|---|---|---|
| `db` | PostgreSQL 15 + `pgvector` | `pgvector/pgvector:pg15` |
| `redis` | Брокер задач и результатов Celery | `redis:7-alpine` |
| `backend` | Django + DRF под `gunicorn` (порт `8000` внутри сети) | `Dockerfile` |
| `celery_worker` | Фоновые задачи (уведомления, автопереобучение) | `Dockerfile` |
| `celery_beat` | Планировщик (`daily_summary_digest`, SLA, ночной `staffing-auto-retrain`) | `Dockerfile` |
| `frontend` | Сборка React/Vite + Nginx (прокси `/api/`, `/admin/`, `/static/`, `/media/`) | `frontend/Dockerfile` + `deploy/nginx.conf` |

При запуске `backend` автоматически выполняет:
1. `python manage.py migrate --noinput`
2. `python manage.py init_ai_staffing --seed-expert`
3. `python manage.py collectstatic --noinput`
4. `gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3 --timeout 120`

## 2. Пошаговый запуск на сервере (Ubuntu/Debian)

1. **Установите Docker и Docker Compose plugin**, склонируйте репозиторий:
   ```bash
   git clone https://github.com/RvadRA/project-management-system.git
   cd project-management-system
   ```

2. **Создайте `.env` из шаблона:**
   ```bash
   cp .env.prod.example .env
   nano .env
   ```
   Обязательно задайте:
   - `DJANGO_DEBUG=False`
   - `DJANGO_SECRET_KEY` (длинная случайная строка)
   - `DB_PASSWORD` (надёжный пароль)
   - `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` (ваш домен/IP)
   - `HTTP_PORT` (по умолчанию `80`; за внешним TLS-прокси оставьте `80` или `8080`)

3. **Запустите стек:**
   ```bash
   docker compose -f docker-compose.prod.yml up -d --build
   ```

4. **Создайте главного администратора:**
   ```bash
   docker compose -f docker-compose.prod.yml exec backend python manage.py createsuperuser
   ```

5. *(Опционально)* **Заполните базовые регламенты Базы знаний:**
   ```bash
   docker compose -f docker-compose.prod.yml exec backend python manage.py seed_knowledge_base
   ```

6. **Проверьте состояние:**
   ```bash
   docker compose -f docker-compose.prod.yml ps
   docker compose -f docker-compose.prod.yml logs -f backend
   ```

## 3. Обновление проекта на сервере

```bash
git pull origin main
docker compose -f docker-compose.prod.yml up -d --build
```

## 4. Чек-лист перед публичным запуском
- [ ] Настроен HTTPS (например, через Caddy / Certbot / внешний Nginx) и включён `SECURE_SSL_REDIRECT=True`.
- [ ] `DJANGO_DEBUG=False`, задан уникальный `DJANGO_SECRET_KEY`.
- [ ] Настроен регулярный `pg_dump` для тома `postgres_data` и бэкап `media_data`.
- [ ] При использовании локального ИИ на сервере: запущена Ollama с моделями `qwen3:4b` и `qwen3-embedding:0.6b` (если Ollama не нужна — оставьте недоступный URL, система безопасно работает в детерминированном fallback-режиме).
- [ ] `TinyASR` и `Faster-Whisper` выключены по умолчанию (`TINYASR_ENABLED=False`, `STT_ENABLED=False`) и включаются отдельно при наличии моделей и CPU/GPU ресурсов.
