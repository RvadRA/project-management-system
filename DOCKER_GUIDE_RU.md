# Руководство по запуску ProjectMS в Docker (Windows 11)

Краткая шпаргалка по повседневному запуску, проверке, переключению баз данных и безопасной остановке Docker-стека ([docker-compose.yml](docker-compose.yml)).

> **Важно:** на Windows локальный **Ollama** (`qwen3:4b`, `qwen3-embedding:0.6b`) остаётся **вне Docker**, чтобы использовать GPU (RTX 3060). Контейнеры обращаются к нему по адресу `http://host.docker.internal:11434`.

---

## 1. Первый запуск и обычный старт

```powershell
# Сборка образов и запуск в фоне (первый раз занимает несколько минут)
docker compose up --build -d

# Повторный запуск (быстрый, без пересборки)
docker compose up -d
```

После запуска:
- **Frontend:** http://localhost:5173
- **Backend API:** http://localhost:8000
- **PostgreSQL (Docker):** `127.0.0.1:5433`
- **Redis (Docker):** `127.0.0.1:6380` *(внешний порт 6380, чтобы не конфликтовать с локальным 6379 на Windows)*

---

## 2. Проверка состояния и логи

```powershell
# Статус всех контейнеров и healthcheck
docker compose ps

# Логи в реальном времени (выйти: Ctrl+C)
docker compose logs -f backend
docker compose logs -f celery
docker compose logs -f db
docker compose logs -f frontend

# Последние 50 строк логов
docker compose logs --tail 50 backend
```

---

## 3. Остановка и перезапуск (без потери данных)

```powershell
# Перезапустить только backend и celery (например, после правки .env)
docker compose restart backend celery

# Поставить контейнеры на паузу (остановить процессы)
docker compose stop

# Остановить и удалить контейнеры (БАЗА ДАННЫХ И VOLUMES СОХРАНЯЮТСЯ)
docker compose down
```

> **ОСТОРОЖНО:** команда `docker compose down -v` **удаляет Docker volumes** вместе со всеми данными внутри Docker PostgreSQL! Используйте её только если сознательно хотите полностью очистить Docker-базу. Ваши базы на Windows (`pms_db` / `pms_synthv2_test`) она не затрагивает.

---

## 4. Два независимых режима PostgreSQL

Все настройки прописываются в вашем локальном файле **`.env`** (не в `.env.example`!).

### Режим A — PostgreSQL внутри Docker (новая/изолированная база)
По умолчанию в `docker-compose.yml` используется контейнер `db` (volume `postgres_data`):
```env
DOCKER_DB_HOST=db
DOCKER_DB_PORT=5432
DOCKER_DB_USER=pms_user
DB_NAME=pms_db              # или pms_synthv2_test
```
Если база в Docker пустая (0 пользователей), создайте администратора:
```powershell
docker compose exec backend python manage.py createsuperuser
```

### Режим B — Существующий PostgreSQL на Windows (все ваши данные)
Чтобы видеть свои текущие проекты, сотрудников и входить под обычным логином/паролем:
```env
DOCKER_DB_HOST=host.docker.internal
DOCKER_DB_PORT=5432
DOCKER_DB_USER=postgres
DB_NAME=pms_db              # или pms_synthv2_test
```
После изменения `.env` примените настройки:
```powershell
docker compose up -d backend celery
```

---

## 5. Проверка Ollama из Docker-контейнера

```powershell
# Проверить список доступных моделей на Windows Ollama
docker compose exec backend python -c "import requests; print([m['name'] for m in requests.get('http://host.docker.internal:11434/api/tags', timeout=5).json().get('models', [])])"
```
Ожидаемый ответ: `['qwen3:4b', 'qwen3-embedding:0.6b']`.

*(Если при параллельной нагрузке на GPU появится нехватка VRAM, временно укажите в `.env` строку `OLLAMA_NUM_CTX=2048` и перезапустите `backend`.)*

---

## 6. Полезные команды внутри контейнера

```powershell
# Миграции и системная проверка
docker compose exec backend python manage.py check
docker compose exec backend python manage.py migrate

# Инициализация схемы ai_staffing (если создали новую пустую БД)
docker compose exec backend python manage.py init_ai_staffing --seed-expert

# Наполнение и индексация Базы знаний
docker compose exec backend python manage.py seed_knowledge_base

# Запуск периодического планировщика Celery Beat (опционально)
docker compose --profile beat up -d

# Проверка Redis внутри сети Docker
docker compose exec redis redis-cli ping

# Сбросить только кэш/пересобрать образы после изменения requirements.txt
docker compose build --no-cache backend celery
docker compose up -d
```

---

## 7. Деплой на сервер (Production)

Для боевого сервера используется отдельный файл [docker-compose.prod.yml](docker-compose.prod.yml) и инструкция [DEPLOYMENT_READINESS_RU.md](DEPLOYMENT_READINESS_RU.md). Не смешивайте dev-файл `docker-compose.yml` и prod-файл `docker-compose.prod.yml`.
