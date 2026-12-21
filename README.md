# ProjectMS — Система управления IT-проектами с интеллектуальным подбором исполнителей (AI Staffing)

Веб-система управления IT-проектами и процессами с гибридным модулем подбора исполнителей **AI Staffing** (экспертная оценка `K, P, T, Q, A, D`, LLM-анализ задач, семантический поиск / RAG, ML-модели прогнозирования и непрерывного обучения).

> **Тема магистерской диссертации:** «Разработка интеллектуальной системы подбора исполнителей в системе управления IT-проектами на основе использования большой языковой модели».

## Быстрый запуск для проверки проекта

Для первого запуска нужны Git и Docker Desktop с Docker Compose. В корне клонированного репозитория выполните:

```bash
git clone https://github.com/RvadRA/project-management-system.git
cd project-management-system
cp .env.example .env
docker compose up --build -d
```

В Windows PowerShell команда копирования файла выглядит так:

```powershell
Copy-Item .env.example .env
docker compose up --build -d
```

После готовности контейнеров откройте `http://localhost:5173`. Чтобы получить демонстрационные проекты, задачи и сотрудников, выполните один раз:

```bash
docker compose exec backend python manage.py seed_data
docker compose exec backend python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
```

Войдите под локальной демонстрационной учётной записью `admin` / `admin123`. Это общедоступный пароль только для локального просмотра; не используйте его на сервере и не публикуйте приложение в интернет с этой учётной записью. Повторный запуск команд безопасен для данных с префиксом `REVIEW`; импорт обновляет только записи этого синтетического набора. Основная фикстура содержит 30 синтетических сотрудников и 300 задач. Это сгенерированные данные, а не копия пользовательской или рабочей базы.

Остановка без удаления базы: `docker compose down`. Docker volume сохраняется. Не запускайте `docker compose down -v`, если хотите сохранить данные.

Локальная Ollama не обязательна для просмотра приложения: без неё AI Staffing использует доступные fallback-методы. Чтобы проверить LLM и эмбеддинги, отдельно установите Ollama и модели `qwen3:4b` и `qwen3-embedding:0.6b`; см. раздел [Локальный ИИ](#локальный-ии-ollama--опционально).

## Основной стек

- **Backend:** Python 3.14, Django 6.0, Django REST Framework, SimpleJWT, Celery + Redis
- **Database:** PostgreSQL 15+ (`public` — операционные данные, `ai_staffing` — снимки, решения, результаты и ML-реестр) + поддержка `pgvector` (с автоматическим fallback на `double precision[]`)
- **Frontend:** React 19, TypeScript, Vite, Tailwind CSS, Recharts, Vitest
- **AI / ML / STT:**
  - Локальная **Ollama** (`qwen3:4b` для анализа задач и ответов по документам, `qwen3-embedding:0.6b` для эмбеддингов 1024-dim)
  - `scikit-learn` (`LogisticRegression`, `Ridge` + интервалы `P10–P90`, `HistGradientBoostingClassifier`) и опциональный `CatBoost` / `CatBoostRanker`
  - Голосовой ввод: **TinyASR** (RU / EN / UZ) и **Faster-Whisper**
- **CI/CD:** GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) — Backend (`postgres:15-alpine`) + Frontend (`npm ci`, `vitest`, `tsc -b && vite build`)

## Ключевые возможности

1. **Управление проектами, WBS и процессами**
   - Проекты, этапы (WBS), критический путь (CPM), диаграмма Ганта, календарь ресурсов, каталог шаблонов планирования, канбан-процессы с SLA и приёмкой задач.
2. **Интеллектуальный подбор команды (`/matching`)**
   - **AI Staffing (`K, P, T, Q, A, D`):** извлечение навыков через LLM (`TASK_ANALYSIS_SCHEMA`) с fallback по каталогу, жёсткие фильтры обязательных навыков и доступности, байесовский расчёт `T`, RAG-источники из Базы знаний, прогноз трудозатрат (`Ridge`, `P10–P90 ч`) и срока (`Deadline LogReg`), честные объяснения и `data_gaps`.
   - **Эвристический подбор (`w₁–w₅`):** настраиваемые веса (компетенции, опыт, доступность, результаты, бюджет).
   - **Управление моделями:** отдельная вкладка с реестром версий, выбором алгоритма (`LogReg balanced` / `CatBoost balanced`), обучением по чистым историческим снимкам `v2.0-asof` (`time_holdout`), откатом версий и аналитикой (`VIF`, `PSI`, калибровка, `Acceptance Rate`).
   - **Эксперименты (`/matching` → вкладка «Эксперименты»):** реальный статус и история запусков из `/api/matching/experiments/`, сравнительная таблица и 5 графиков (`Top-1/Top-3`, `MRR/NDCG@3`, `Coverage/False Excl.`, `Latency p50`, абляция `E1–E8`), автоматический научный вывод и экспорт (`CSV / JSON / печатный отчёт PDF`).
3. **Непрерывное обучение и эксперименты**
   - Исторические снимки `as_of` (без временной утечки), история навыков (`EmployeeSkillHistory`) и загрузки (`WorkloadEntryHistory`), учёт командного вклада (`EmployeeTaskContribution`) и модулей проекта (`ProjectModule`), IPS-взвешивание в `StaffingMLTrainer`.
   - Воспроизводимый экспериментальный стенд `matching/experiments/` (`rule`, `embedding`, `hybrid`, `ml_logreg`, `gbdt_balanced`, `ltr_catboost`, `direct_llm`, `random`, `popularity`).
4. **База знаний и ИИ-ассистент**
   - Поиск и ответы по `.txt`, `.md`, `.csv` и `.docx` материалам через `assistant/services.py` и персистентное векторное хранилище `ai_staffing.document_embeddings`.
5. **Безопасность и RBAC**
   - 4 системные роли (`ADMIN`, `PM`, `MANAGER`, `EMPLOYEE`), проектные права участников, защита главного администратора (`is_superuser`) и последнего `ADMIN` от удаления.

## Локальный запуск (разработка)

### Вариант A: Локальный PostgreSQL на Windows (порт `5432`, пользователь `postgres`)

Это основной вариант локальной разработки. Настройки по умолчанию берутся из `.env`.

**1. Первичная настройка (один раз):**
```powershell
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env  # заполните DB_*, DJANGO_SECRET_KEY
python manage.py migrate
python manage.py init_ai_staffing --seed-expert
```

**2. Запуск Backend (Windows PowerShell):**
> В PowerShell вместо `export` используется `$env:ПЕРЕМЕННАЯ="значение"`.
```powershell
$env:DB_NAME="pms_db"          # основная БД (или "pms_synthv2_test" для тестовых данных)
$env:DB_USER="postgres"
$env:DB_HOST="127.0.0.1"
$env:DB_PORT="5432"
.\venv\Scripts\python.exe manage.py runserver
```

*(То же самое в **Git Bash** или Linux/macOS:)*
```bash
DB_NAME=pms_db DB_USER=postgres DB_HOST=127.0.0.1 DB_PORT=5432 ./venv/Scripts/python.exe manage.py runserver
```

**3. Запуск Frontend (в отдельном терминале):**
```powershell
cd frontend
npm ci      # только при первой установке или изменении зависимостей
npm run dev
```

После запуска:
- **Frontend:** `http://localhost:5173`
- **Backend API:** `http://localhost:8000`

### Вариант B: Локальный стек в Docker Compose (Windows 11 + host Ollama GPU)

Для разработки на Windows 11 (16 GB RAM, RTX 3060) **Ollama остаётся на Windows** (для использования GPU), а контейнеры (`db`, `redis`, `backend`, `celery`, `frontend`) обращаются к ней через `http://host.docker.internal:11434`.

В `.env` можно переключать активную БД:
- `DB_NAME=pms_db` — основная рабочая база;
- `DB_NAME=pms_synthv2_test` — тестовая база для разработки и проверки.

```powershell
docker compose up --build
docker compose ps
docker compose logs -f backend
docker compose logs -f celery
docker compose down
```
> Команда `docker compose down` **не удаляет** данные PostgreSQL (volume `postgres_data` сохраняется). Удаление данных требует отдельной команды `docker compose down -v` (осторожно: удалит БД!).

Для запуска периодического планировщика (опционально):
```powershell
docker compose --profile beat up -d
```

Проверка соединения с Ollama на Windows из контейнера `backend`:
```powershell
docker compose exec backend python -c "import requests; print(requests.get('http://host.docker.internal:11434/api/tags', timeout=5).json())"
```

### Режимы тестирования Ollama (`mock` / `local` / `server`)
```powershell
# CI и обычные unit-тесты (реальная Ollama явно пропускается)
$env:OLLAMA_TEST_MODE="mock"
.\venv\Scripts\python.exe manage.py test matching --noinput

# Интеграционная проверка на локальной Ollama (qwen3:4b + qwen3-embedding:0.6b)
$env:OLLAMA_TEST_MODE="local"
.\venv\Scripts\python.exe manage.py test matching.tests.RealOllamaIntegrationTests --noinput

# Проверка на удалённом сервере Ollama
$env:OLLAMA_TEST_MODE="server"
$env:OLLAMA_BASE_URL="http://your-ollama-host:11434"
.\venv\Scripts\python.exe manage.py test matching.tests.RealOllamaIntegrationTests --noinput
```

### Локальный ИИ (Ollama) — опционально
```powershell
ollama pull qwen3:4b
ollama pull qwen3-embedding:0.6b
```
Если Ollama недоступна, подбор исполнителей автоматически работает в детерминированном fallback-режиме.

### Полезные команды
```powershell
# Проверка системы и тесты
.\venv\Scripts\python.exe manage.py check
.\venv\Scripts\python.exe manage.py test accounts projects workflows plans matching notifications assistant --noinput
.\venv\Scripts\python.exe manage.py test matching --noinput

# Наполнение Базы знаний и индексация векторов
.\venv\Scripts\python.exe manage.py seed_knowledge_base

# Проверка готовности к автообучению ML
.\venv\Scripts\python.exe manage.py staffing_autotrain --dry-run

# Frontend тесты и сборка
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

## Деплой на сервер (Docker Compose)

Подробная инструкция и чек-лист: [DEPLOYMENT_READINESS_RU.md](DEPLOYMENT_READINESS_RU.md).

В production все сервисы запускаются в контейнерах через [docker-compose.prod.yml](docker-compose.prod.yml): `db` (`pgvector/pgvector:pg15`), `redis`, `backend` (Gunicorn + автомиграции + `init_ai_staffing`), `celery_worker`, `celery_beat`, `frontend` (Nginx + собранный React).

1. **Установите и подготовьте Ollama на сервере** (до или после старта контейнеров, чтобы модели были скачаны локально на сервере):
   ```bash
   ollama pull qwen3:4b
   ollama pull qwen3-embedding:0.6b
   ```
   В `.env` на сервере укажите `OLLAMA_BASE_URL=http://host.docker.internal:11434` (или URL отдельного Ollama-сервера/контейнера). Если Ollama не установлена, система запустится в fallback-режиме.

2. **Настройте `.env` и запустите проект:**
   ```bash
   cp .env.prod.example .env
   # Заполните DJANGO_SECRET_KEY, DB_PASSWORD, ALLOWED_HOSTS, CORS_ALLOWED_ORIGINS, CSRF_TRUSTED_ORIGINS
   docker compose -f docker-compose.prod.yml up -d --build
   docker compose -f docker-compose.prod.yml exec backend python manage.py createsuperuser
   ```
   При необходимости также можно выполнить индексацию Базы знаний:
   ```bash
   docker compose -f docker-compose.prod.yml exec backend python manage.py seed_knowledge_base
   ```

## Архитектурные документы
- [DOCKER_GUIDE_RU.md](DOCKER_GUIDE_RU.md) — подробная шпаргалка по Docker (запуск, остановка, логи, переключение БД и Ollama)
- [docs/ARCHITECTURE_CANONICAL_DATA.md](docs/ARCHITECTURE_CANONICAL_DATA.md) — канонические источники данных (`public` и `ai_staffing`)
- [experiments/README.md](experiments/README.md) — описание научного экспериментального стенда
- [DEPLOYMENT_READINESS_RU.md](DEPLOYMENT_READINESS_RU.md) — инструкция по развёртыванию на сервере
