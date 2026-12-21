# ProjectMS — Система управления IT-проектами с интеллектуальным подбором исполнителей (AI Staffing)

Веб-система управления IT-проектами и процессами с гибридным модулем подбора исполнителей **AI Staffing** (экспертная оценка `K, P, T, Q, A, D`, LLM-анализ задач, семантический поиск / RAG, ML-модели прогнозирования и непрерывного обучения).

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
3. **Непрерывное обучение и эксперименты**
   - Исторические снимки `as_of` (без временной утечки), история навыков (`EmployeeSkillHistory`) и загрузки (`WorkloadEntryHistory`), учёт командного вклада (`EmployeeTaskContribution`) и модулей проекта (`ProjectModule`), IPS-взвешивание в `StaffingMLTrainer`.
   - Воспроизводимый экспериментальный стенд `matching/experiments/` (`rule`, `embedding`, `hybrid`, `ml_logreg`, `gbdt_balanced`, `ltr_catboost`, `direct_llm`, `random`, `popularity`).
4. **База знаний и ИИ-ассистент**
   - Поиск и ответы по `.txt`, `.md`, `.csv` и `.docx` материалам через `assistant/services.py` и персистентное векторное хранилище `ai_staffing.document_embeddings`.
5. **Безопасность и RBAC**
   - 4 системные роли (`ADMIN`, `PM`, `MANAGER`, `EMPLOYEE`), проектные права участников, защита главного администратора (`is_superuser`) и последнего `ADMIN` от удаления.

## Локальный запуск (разработка)

### Backend
```bash
python -m venv venv
venv\Scripts\activate  # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
copy .env.example .env  # настройте DB_*, DJANGO_SECRET_KEY
python manage.py migrate
python manage.py init_ai_staffing --seed-expert
python manage.py runserver
```

### Frontend
```bash
cd frontend
npm ci
npm run dev
```

### Полезные команды
```bash
# Проверка системы и тесты
python manage.py check
python manage.py test accounts projects workflows plans matching notifications assistant --noinput
python manage.py test matching --noinput

# Наполнение Базы знаний и индексация векторов
python manage.py seed_knowledge_base

# Проверка готовности к автообучению ML
python manage.py staffing_autotrain --dry-run

# Frontend тесты и сборка
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

## Деплой на сервер (Docker Compose)

Подробная инструкция и чек-лист: [DEPLOYMENT_READINESS_RU.md](DEPLOYMENT_READINESS_RU.md).

```bash
cp .env.prod.example .env
# Заполните DJANGO_SECRET_KEY, DB_PASSWORD, ALLOWED_HOSTS, CORS_ALLOWED_ORIGINS, CSRF_TRUSTED_ORIGINS
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec backend python manage.py createsuperuser
```

## Архитектурные документы
- [docs/ARCHITECTURE_CANONICAL_DATA.md](docs/ARCHITECTURE_CANONICAL_DATA.md) — канонические источники данных (`public` и `ai_staffing`)
- [experiments/README.md](experiments/README.md) — описание научного экспериментального стенда
- [DEPLOYMENT_READINESS_RU.md](DEPLOYMENT_READINESS_RU.md) — инструкция по развёртыванию на сервере
