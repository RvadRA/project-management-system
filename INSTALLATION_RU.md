# ProjectMS: установка и демонстрация

## Что понадобится

- Git.
- Docker Desktop с Docker Compose v2.
- Для LLM-функций дополнительно нужна Ollama с моделями `qwen3:4b` и `qwen3-embedding:0.6b`. Без Ollama приложение запускается с доступным fallback-подбором.

## Запуск в Docker

Клонируйте репозиторий и перейдите в его папку:

```bash
git clone https://github.com/RvadRA/project-management-system.git
cd project-management-system
cp .env.example .env
docker compose up --build -d
```

В Windows PowerShell используйте `Copy-Item .env.example .env` вместо `cp`.
Compose соберёт и запустит PostgreSQL, Redis, Django API, Celery и React UI.
При первом запуске Django сам применит миграции и создаст экспертную модель.

Проверить состояние можно командой `docker compose ps`. Страницы приложения:

- UI: <http://localhost:5173>
- API: <http://localhost:8000>
- Django admin: <http://localhost:8000/admin/>

## Демонстрационные данные и вход

После первого старта наполните пустую базу примерами. Эти команды добавляют стандартный демонстрационный набор приложения и отдельный синтетический набор для подбора и ML-экспериментов:

```bash
docker compose exec backend python manage.py seed_data
docker compose exec backend python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
```

Для входа в локальную демонстрацию: `admin` / `admin123`. Пароль общедоступный и годится только для локального просмотра. Не выставляйте такой экземпляр в интернет.

Синтетическая фикстура содержит 30 вымышленных сотрудников и 300 задач. Она не включает записи из локальной базы автора. Команда импорта повторно обновляет данные с префиксом `REVIEW`; остальные строки базы она не удаляет. Для предварительного просмотра импорта без записи используйте:

```bash
docker compose exec backend python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12 --dry-run
```

## Ollama (необязательно)

Установите Ollama на компьютере и загрузите модели:

```bash
ollama pull qwen3:4b
ollama pull qwen3-embedding:0.6b
```

Compose по умолчанию обращается к Ollama на Windows/macOS-хосте через `host.docker.internal:11434`. Проверка из backend:

```bash
docker compose exec backend python -c "import requests; print(requests.get('http://host.docker.internal:11434/api/tags', timeout=5).status_code)"
```

## Остановка и данные

```bash
docker compose down
```

Эта команда останавливает контейнеры, но сохраняет PostgreSQL volume. `docker compose down -v` удаляет volume и базу этого Compose-проекта — не используйте её, если хотите сохранить данные.

Логи: `docker compose logs -f backend`, `docker compose logs -f celery`.
Перезапуск: `docker compose restart`.

## Запуск без Docker

Для локального запуска нужны Python, Node.js, PostgreSQL и Redis. Создайте `.env` на основе `.env.example`, укажите подключение к своей локальной БД, затем:

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py init_ai_staffing --seed-expert
python manage.py seed_data
python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
python manage.py runserver
```

В отдельном терминале:

```bash
cd frontend
npm ci
npm run dev
```

На Windows PowerShell активируйте среду командой `.\venv\Scripts\Activate.ps1`.

## Диагностика

- Если UI не открывается, проверьте `docker compose ps` и логи backend/frontend.
- Если порт занят, остановите другой локальный сервис или измените внешний порт в `.env` (`DB_DOCKER_PORT`, `REDIS_DOCKER_PORT`). Порты UI/API задаются в `docker-compose.yml`.
- Если AI помечен как недоступный, проверьте Ollama и наличие обеих моделей. Обычная работа приложения и эвристический подбор не требуют Ollama.
- Перед отправкой изменений проверьте `git status`; `.env`, локальные дампы БД и runtime-файлы не должны попадать в Git.
