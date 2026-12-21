# ProjectMS: полное руководство для локальной проверки

Это руководство запускает ProjectMS на компьютере рецензента и создаёт отдельную демонстрационную БД `pms_synthv2_test`. Вариант с Docker проще, вариант без Docker использует PostgreSQL и Redis, установленные в Windows. Приложение не подключается к базе автора и не загружает его локальную БД: проект создаёт тестовые записи из включённой синтетической фикстуры.

## 1. Что будет установлено и запущено

- PostgreSQL — проекты, пользователи, задачи и AI Staffing реестр.
- Redis — очередь фоновых задач.
- Django API — `http://localhost:8000`.
- React UI — `http://localhost:5173`.
- Celery worker — фоновые задачи.
- Ollama — необязательна; без неё подбор использует fallback. Для LLM-функций нужны `qwen3:4b` и `qwen3-embedding:0.6b`.

Установите Git. Для варианта A установите Docker Desktop. Для варианта B установите Python 3.12+, Node.js 22+, PostgreSQL 15 с расширением pgvector и Redis (на Windows удобнее запустить Redis в WSL2).

## 2. Получить проект

```powershell
git clone https://github.com/RvadRA/project-management-system.git
cd project-management-system
Copy-Item .env.example .env
```

Все следующие команды выполняются из папки проекта, если отдельно не указано иное.

## Вариант A — Docker Desktop

### A1. Запустить весь стек

Убедитесь, что Docker Desktop открыт и показывает, что Docker Engine запущен. Затем в PowerShell:

```powershell
docker compose up --build -d
docker compose ps
```

При первом запуске скачивание образов и сборка могут занять несколько минут. Backend автоматически применяет миграции. Не запускайте `docker compose down -v`: эта команда удалит том с базой этого Compose-проекта.

### A2. Создать тестовые данные и роли

Выполните один раз после старта:

```powershell
docker compose exec backend python manage.py seed_data
docker compose exec backend python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
```

Эти команды добавят обычную демо-команду с несколькими ролями и отдельные синтетические записи сотрудников, навыков, загрузки, проектов и задач. Повторный импорт `REVIEW` обновляет только записи с этим префиксом. База называется `pms_synthv2_test`, если перед запуском в `.env` задано `DB_NAME=pms_synthv2_test`.

### A3. Открыть приложение

- Приложение: <http://localhost:5173>
- API: <http://localhost:8000>
- Django admin: <http://localhost:8000/admin/>

Остановка без удаления данных: `docker compose down`. Повторный запуск: `docker compose up -d`.

## Вариант B — Windows без Docker

### B1. Установить PostgreSQL и Redis

Установите PostgreSQL 15, запомните пароль пользователя `postgres` и убедитесь, что сервер запущен. Установите расширение pgvector для PostgreSQL 15. Установите Redis в WSL2 и запустите его командой `sudo service redis-server start`; Redis должен слушать `localhost:6379`.

Откройте SQL Shell (psql) или pgAdmin и создайте отдельную тестовую базу:

```sql
CREATE DATABASE pms_synthv2_test;
```

Затем подключитесь к `pms_synthv2_test` и включите расширение:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

Если у пользователя `postgres` уже есть нужные права, отдельного пользователя создавать не нужно.

### B2. Настроить Python и backend

В PowerShell из корня проекта:

```powershell
py -3.12 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Если PowerShell запрещает активацию, можно без изменения системной политики вызывать Python напрямую: `.\venv\Scripts\python.exe`.

Откройте `.env` и задайте локальные параметры БД (вставьте пароль PostgreSQL, который выбрали при установке):

```dotenv
DJANGO_DEBUG=True
DJANGO_USE_HTTPS=False
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
CORS_ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
CSRF_TRUSTED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
DB_NAME=pms_synthv2_test
DB_USER=postgres
DB_PASSWORD=ВАШ_ЛОКАЛЬНЫЙ_ПАРОЛЬ_POSTGRES
DB_HOST=127.0.0.1
DB_PORT=5432
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/0
```

В `.env` должно остаться одно значение `DB_NAME`. Файл `.env` не публикуйте.

Примените миграции и наполните именно `pms_synthv2_test`:

```powershell
python manage.py migrate
python manage.py init_ai_staffing --seed-expert
python manage.py seed_data
python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
```

### B3. Установить frontend и запустить процессы

Откройте второй PowerShell в папке проекта:

```powershell
cd frontend
npm ci
npm run dev
```

В первом окне оставьте backend запущенным командой:

```powershell
python manage.py runserver 127.0.0.1:8000
```

Для фоновых задач откройте третье окно, активируйте venv и запустите worker:

```powershell
cd ПУТЬ_К_ПРОЕКТУ
.\venv\Scripts\Activate.ps1
celery -A config worker -l info -P eventlet
```

Для просмотра основных страниц backend и frontend достаточно. Откройте <http://localhost:5173>.

### Bash (Linux/macOS или Git Bash)

После установки PostgreSQL/Redis и настройки `.env` используйте:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cd frontend && npm ci && cd ..
python manage.py migrate
python manage.py init_ai_staffing --seed-expert
python manage.py seed_data
python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
```

Терминал backend: `source venv/bin/activate && python manage.py runserver 127.0.0.1:8000`.
Терминал frontend: `cd frontend && npm run dev`.
Redis должен быть запущен. Для Celery используйте `celery -A config worker -l info`.

## 3. Учётные записи демо-ролей

Команда `seed_data` создаёт учётные записи только если их ещё нет. Общий тестовый пароль — `password123`; администратор — `admin123`.

| Роль | Логин | Пароль |
| --- | --- | --- |
| Администратор | `admin` | `admin123` |
| Руководитель портфеля | `g.orlova` | `password123` |
| Менеджер проекта | `p.sidorov` | `password123` |
| Сотрудник | `a.ivanov` | `password123` |
| Сотрудник | `m.smirnova` | `password123` |
| Аналитик | `d.petrov` | `password123` |
| Сотрудник | `e.kozlova` | `password123` |
| Сотрудник | `n.volkov` | `password123` |
| QA-сотрудник | `s.lebedeva` | `password123` |

Это публичные локальные демо-пароли. Не используйте их на сервере. Сотрудники, созданные импортом `REVIEW`, имеют непригодный пароль и предназначены для каталога и подбора; для входа в интерфейс используйте перечисленные аккаунты.

## 4. Что проверять в приложении

1. **Дашборд** — сводка проектов и задач, доступная текущей роли.
2. **Мой кабинет** — личные задачи, профиль и уведомления.
3. **Проекты** — список проектов, участники, статусы и план работ. Откройте проект, чтобы посмотреть его задачи и состав.
4. **Процессы** — workflow-процессы и задачи; исполнитель может открыть назначенную задачу и обновлять её статус.
5. **Команда** — сотрудники, их должности, навыки и профиль; данные синтетической группы помечены префиксом `[REVIEW]`.
6. **Подбор команды → Подбор исполнителей** — общий подбор по критериям и подбор под конкретную задачу; выберите задачу и нажмите поиск, чтобы сравнить кандидатов, баллы и объяснения.
7. **Подбор команды → Управление моделями** — текущая активная версия, диагностика обучающих данных, обучение трудозатрат/сроков, реестр, активация разрешённых версий и аналитика. Кандидат со статусом `under_review` gate не прошёл.
8. **Подбор команды → Эксперименты** — запуск сравнения Rule, Embeddings, Hybrid, LogReg, GBDT, LLM и RAG; просмотр истории и выгрузка CSV/JSON/HTML отчёта.
9. **Аналитика** — агрегированные показатели проектов/задач.
10. **Календарь** — сроки и календарные записи.
11. **Библиотека планов работ** — шаблоны и заготовки планирования.
12. **Журнал аудита** — журнал действий, доступ зависит от роли.

Наличие кнопки и возможность записи зависят от роли: сначала войдите под `admin`, затем выйдите и проверьте `p.sidorov` и `a.ivanov`. Ollama-функции в подборе/экспериментах требуют запущенной Ollama; остальные режимы используют fallback.

## 5. Проверка и устранение проблем

- Backend: `python manage.py check`.
- Docker: `docker compose ps`, `docker compose logs -f backend`, `docker compose logs -f frontend`.
- Локально: убедитесь, что PostgreSQL слушает 5432, Redis — 6379, backend — 8000, frontend — 5173.
- Если подключилась не та БД, проверьте единственную строку `DB_NAME` в `.env` и перезапустите backend.
- `seed_data` создаёт только стандартную демо-команду; `import_synthetic_v2 --prefix REVIEW` добавляет большой набор и не удаляет чужие строки.
- Для полной очистки локальной тестовой БД используйте только PostgreSQL admin-инструменты, предварительно убедившись, что подключены именно к `pms_synthv2_test`. Не выполняйте эту операцию на рабочей БД.

