# Legacy / One-Off Scripts

Эти вспомогательные скрипты перенесены из корня проекта для поддержания чистоты репозитория. Они не используются основным приложением Django, тестами CI или документацией.

- `fix_procedure.py` — разовая проверка/обновление SQL-процедуры `ai_staffing.set_model_status`.
- `init_expert_model.py` — разовая инициализация экспертной модели (заменяется `python manage.py init_ai_staffing --seed-expert`).
- `seed_staffing_data.py` — старый генератор тестовых данных для `ai_staffing`.
- `verify_schema.py` — ручная диагностика таблиц схемы `ai_staffing`.
- `test_api.py`, `test_email.py`, `test_ml_training.py`, `test_staffing_api.py`, `test_staffing_recommend.py` — старые ручные проверки (автотесты запускаются через `python manage.py test`).

Основные рабочие точки входа в корне сохранены:
- `manage.py`
- `populate_templates.py` (упомянут в `INSTALLATION.md`, `QUICK_REFERENCE.md`, `README_RUN.md`)
- `update_thesis_docx.py` (генерация документов ВКР)
