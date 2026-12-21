# ProjectMS — Система управления IT-проектами с ИИ-подбором исполнителей (AI Staffing)

> **Тема магистерской диссертации:** «Разработка интеллектуальной системы подбора исполнителей в системе управления IT-проектами на основе использования большой языковой модели».

## Что есть в проекте (и чего нет)

**Реализовано:**
- **Управление проектами и процессами:** проекты, WBS-планы, диаграмма Ганта, календарь ресурсов, канбан-процессы, SLA, журнал аудита, уведомления, RBAC (4 системные роли).
- **ИИ-подбор исполнителей (`/matching`):**
  - **AI Staffing (`K, P, T, Q, A, D`)**: строгий расчёт `as_of` (без временной утечки), LLM-анализ задач (`qwen3:4b`) с JSON-схемой и fallback, RAG по Базе знаний, прогноз трудозатрат (`Ridge`, `P10–P90`) и сроков (`Deadline LogReg`).
  - **Эвристический подбор (`w₁–w₅`)**: настраиваемые веса критериев.
  - **Управление моделями:** реестр версий, активация/откат, gate-проверка, явное разделение ML-моделей, `LLM (qwen3:4b)` и `Embeddings (qwen3-embedding:0.6b)`.
  - **Эксперименты:** сравнительная таблица, 5 графиков, абляция `E1–E8`, реальная отмена, экспорт `CSV / JSON / печатный отчёт PDF`.
- **База знаний и ИИ-ассистент:** поиск по документам (`.txt`, `.md`, `.csv`, `.docx`) и голосовой ввод (**TinyASR** RU/EN/UZ и **Faster-Whisper**, опционально).
- **Воспроизводимые seed-данные:** `seed_data` + `matching/experiments/fixtures/synthetic_v2_seed42/` (30 сотрудников, 300 задач) + `seed_knowledge_base`. Отдельный `.sql`-дамп в Git не нужен.

**Ограничения (честно):**
- Локальная **Ollama** (`qwen3:4b`, `qwen3-embedding:0.6b`) **необязательна**: без неё подбор работает в детерминированном fallback-режиме.
- Экспериментальный датасет `synthetic_v2_seed42` — **синтетический** (отделён от реального обучения ML).
- Голосовой движок **TinyASR** — опционален и в `.env.example` отключён по умолчанию.
- Настроенные демо-пароли предназначены **только для локальной проверки**, не для публичного сервера.

## Быстрый старт одной командой (после `git clone`)

```powershell
git clone https://github.com/RvadRA/project-management-system.git
cd project-management-system
```

**Windows (PowerShell) — Docker (рекомендуется):**
```powershell
.\setup.ps1 -Docker
```
**Windows (PowerShell) — локально без Docker:**
```powershell
.\setup.ps1
```
**Linux / macOS:**
```bash
chmod +x setup.sh
./setup.sh --docker   # или ./setup.sh для локального запуска
```

Скрипт автоматически: создаёт `.env` (со случайным `DJANGO_SECRET_KEY`), поднимает контейнеры (или venv), применяет миграции, инициализирует `ai_staffing` (`v1.0-expert`), загружает демо-роли, **30 сотрудников + 300 задач (`synthetic_v2_seed42`)** и Базу знаний, выполняет `manage.py check`.

## Проверенные демо-роли (проверено на `pms_synthv2_test` и синхронизировано в `seed_data`)

Безопасные демо-пароли предназначены **только для локальной установки**. Не используйте их на сервере с внешним доступом.

| Системная роль | Логин | Пароль | Роль в БД |
| --- | --- | --- | --- |
| Администратор | `admin` | `PMS_Admin_2026!` | `ADMIN` |
| Руководитель портфеля | `g.orlova` | `PMS_Portfolio_2026!` | `GENERAL_MANAGER` |
| Менеджер проекта | `p.sidorov` | `PMS_Manager_2026!` | `MANAGER` |
| Сотрудник | `a.ivanov` | `PMS_Employee_2026!` | `EMPLOYEE` |

Эти четыре пары логин/пароль проверены через Django `authenticate()` на базе `pms_synthv2_test` и теперь точно так же создаются командой `seed_data --allow-demo-passwords --sync-demo-passwords`. Дополнительные демо-сотрудники (`seed_data`) используют пароль `password123`.

> Подробная шпаргалка по Docker (запуск, остановка, логи, переключение `pms_db` / `pms_synthv2_test`, Ollama GPU): **[DOCKER_GUIDE_RU.md](DOCKER_GUIDE_RU.md)**.

## Требования

Для обоих вариантов нужны:

- Git;
- PostgreSQL 15 с расширением `pgvector`;
- Python 3.12+;
- Node.js 22+;
- доступ к сети для установки пакетов.

Для Docker-варианта дополнительно нужен Docker Desktop с включённым Docker
Engine. Для варианта без Docker нужен Redis.

Ollama необязательна. Без Ollama приложение запускается с детерминированным
fallback-подбором исполнителей.

## Скачать проект

```powershell
git clone https://github.com/RvadRA/project-management-system.git
cd project-management-system
Copy-Item .env.example .env
```

Все следующие команды выполняются из корня проекта.

## Вариант A: установка с Docker Desktop

Откройте Docker Desktop и дождитесь состояния Docker Engine is running.
Задайте в `.env` изолированную тестовую базу:

```dotenv
DJANGO_DEBUG=True
DJANGO_SECRET_KEY=<любая длинная случайная строка>
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
CORS_ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
CSRF_TRUSTED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
DJANGO_USE_HTTPS=False

DB_NAME=pms_synthv2_test
DB_PASSWORD=projectms_local_dev_only
DOCKER_DB_USER=pms_user
DB_DOCKER_PORT=5433

CELERY_BROKER_URL=redis://redis:6379/0
CELERY_RESULT_BACKEND=redis://redis:6379/0
DOCKER_OLLAMA_BASE_URL=http://host.docker.internal:11434
```

Соберите и запустите сервисы:

```powershell
docker compose up --build -d
docker compose ps
```

Backend автоматически применит миграции. Затем создайте полную демо-базу:

```powershell
docker compose exec backend python manage.py seed_data
docker compose exec backend python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
```

Команда создаёт/проверяет миграции, системные данные, стандартные демо-роли,
30 синтетических сотрудников и 300 синтетических задач из fixture.

Проверка:

```powershell
docker compose exec backend python manage.py check
docker compose logs -f backend
```

Откройте:

- приложение: http://localhost:5173
- API: http://localhost:8000
- Django admin: http://localhost:8000/admin/

Остановить без удаления данных:

```powershell
docker compose down
```

Не используйте `docker compose down -v`: она удаляет PostgreSQL volume.

## Вариант B: установка без Docker на Windows

### 1. PostgreSQL

Установите PostgreSQL 15 и запомните пароль пользователя `postgres`. В
SQL Shell или pgAdmin выполните:

```sql
CREATE DATABASE pms_synthv2_test;
\c pms_synthv2_test
CREATE EXTENSION IF NOT EXISTS vector;
```

Выполнение второй строки возможно только при подключении к
`pms_synthv2_test`. Если локальный PostgreSQL слушает другой порт, задайте его
в `.env`.

Установите и запустите Redis в WSL2:

```bash
sudo service redis-server start
redis-cli ping
```

Ответ Redis должен быть `PONG`.

### 2. Backend

```powershell
py -3.12 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Если активация сценариев PowerShell запрещена:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

В `.env` задайте только одно значение `DB_NAME`:

```dotenv
DJANGO_DEBUG=True
DJANGO_SECRET_KEY=<любая длинная случайная строка>
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
CORS_ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
CSRF_TRUSTED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
DJANGO_USE_HTTPS=False

DB_NAME=pms_synthv2_test
DB_USER=postgres
DB_PASSWORD=<пароль PostgreSQL>
DB_HOST=127.0.0.1
DB_PORT=5432

CELERY_BROKER_URL=redis://127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/0
OLLAMA_BASE_URL=http://localhost:11434
```

Создайте и наполните тестовую базу:

```powershell
python manage.py migrate
python manage.py init_ai_staffing --seed-expert
python manage.py seed_data
python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
python manage.py check
```

### 3. Запустить Backend

Первый терминал:

```powershell
.\venv\Scripts\Activate.ps1
python manage.py runserver 127.0.0.1:8000
```

Второй терминал — Frontend:

```powershell
cd frontend
npm ci
npm run dev
```

Третий терминал — Celery, если нужны фоновые задачи:

```powershell
.\venv\Scripts\Activate.ps1
celery -A config worker -l info -P solo
```

На Windows для Redis используйте установленный в WSL2 сервер. Backend и
Frontend достаточно для проверки интерфейса.

## Установка без Docker в Linux/macOS

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt

cd frontend
npm ci
cd ..

python manage.py migrate
python manage.py init_ai_staffing --seed-expert
python manage.py seed_data
python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
python manage.py check
```

Запустите backend, frontend и Redis в отдельных терминалах:

```bash
python manage.py runserver 127.0.0.1:8000
```

```bash
cd frontend
npm run dev
```

```bash
redis-server
```

Для Celery:

```bash
celery -A config worker -l info
```

## Создание данных отдельно

Управляющие команды можно выполнять отдельно:

```powershell
python manage.py seed_data
python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
```

Для Docker:

```powershell
docker compose exec backend python manage.py seed_data
docker compose exec backend python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
```

Синтетическая seed-модель лежит в репозитории:

```text
matching/experiments/fixtures/synthetic_v2_seed42/
├── manifest.json
├── employees.jsonl
└── tasks.jsonl
```

Чтобы удалить только синтетический набор из базы:

```powershell
python manage.py import_synthetic_v2 --prefix REVIEW --rollback --yes
```

## Что проверить

1. Войдите под `admin` и откройте Django admin.
2. Войдите под `g.orlova` и проверьте список портфеля.
3. Войдите под `p.sidorov` и проверьте закреплённые проекты.
4. Войдите под `a.ivanov` и проверьте личные задачи.
5. Проверьте проекты, этапы WBS, Gantt-план и календарь.
6. Проверьте процессы, канбан-задачи и смену статусов.
7. Проверьте сотрудников, роли, навыки и загрузку.
8. В разделе подбора создайте требование к задаче и сравните кандидатов.
9. Проверьте управление моделями, эксперименты и экспорт отчёта.
10. Проверьте журнал действий и уведомления.

Для проверки системных ролей используйте реальные учётные записи из таблицы
выше: `admin`, `g.orlova`, `p.sidorov` и аккаунты сотрудников.

## Ollama и ИИ-функции

Ollama необязательна для запуска и просмотра проекта. Для полной проверки
установите Ollama и модели:

```powershell
ollama pull qwen3:4b
ollama pull qwen3-embedding:0.6b
```

Для Docker Windows база Ollama обычно доступна по адресу
`http://host.docker.internal:11434`.

## Возможные ошибки

- Проверьте, что Docker Engine запущен:
  `docker compose ps`.
- Проверьте backend: `python manage.py check`.
- Проверьте PostgreSQL порт 5432 локально или 5433 для Docker.
- Проверьте Redis порт 6379 локально или 6380 при Docker-маппинге.
- В `.env` должно быть ровно одно значение `DB_NAME=pms_synthv2_test`.
- Не публикуйте `.env`, его пароль и демо-пароли с боевым приложением.
- Если миграция или импорт остановился, повторно выполните:
  `python manage.py migrate`, `python manage.py seed_data` и
  `python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12`.
- Для полной очистки тестовой базы подключайтесь только к
  `pms_synthv2_test`; не удаляйте volume или базу производственного сервера.

## Основные адреса

| Сервис | Адрес |
| --- | --- |
| Frontend | http://localhost:5173 |
| Backend API | http://localhost:8000/api |
| Django admin | http://localhost:8000/admin |
| PostgreSQL локально | 127.0.0.1:5432 |
| PostgreSQL Docker | 127.0.0.1:5433 |
| Redis локально | 127.0.0.1:6379 |
| Redis Docker | 127.0.0.1:6380 |
