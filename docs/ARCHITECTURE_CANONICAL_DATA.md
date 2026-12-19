# Каноническая архитектура данных: `public` vs `ai_staffing`

Документ фиксирует границу ответственности между двумя схемами PostgreSQL без их слияния, переноса таблиц или удаления данных.

## Принцип единого источника правды

| Схема | Назначение | Канонические сущности |
|---|---|---|
| `public` | Операционная OLTP-БД приложения Django | `accounts_customuser`, `matching_employeeprofile`, `matching_skill`, `matching_employeeskill`, `matching_workloadentry`, `matching_employeeunavailability`, `projects_project`, `projects_projectmember`, `workflows_workflowtask`, `workflows_taskreport` |
| `ai_staffing` | Аналитический контур и MLOps | `model_training_runs`, `model_versions`, `model_coefficients`, `model_metrics`, `model_comparisons`, `task_recommendations`, `task_recommendation_candidates`, `task_assignments`, `task_assignment_snapshots`, `task_executions`, `task_outcomes`, `assignment_decisions`, `audit_log` |

## Обнаруженное дублирование (текущее состояние)

В `ai_staffing` существуют таблицы-зеркала (`employees`, `skills`, `employee_skills`, `employee_workload`, `employee_absences`, `tasks`, `task_required_skills`), которые исторически создавались для автономного SQL-слоя. В рабочей БД `pms_db` большинство из них пусто (`0` строк), а актуальные данные живут в `public`.

## Целевое правило работы

1. **Чтение оперативных данных** (навыки, проекты, задачи, загрузка, отпуска, роли) всегда выполняется из `public` через Django ORM (`select_related` / `prefetch_related`).
2. **Запись в `ai_staffing`** ограничивается:
   - неизменяемыми снимками признаков (`task_assignment_snapshots`, `task_recommendation_candidates`);
   - решениями о назначении (`task_assignments`, `assignment_decisions`);
   - фактическими исходами выполнения (`task_executions`, `task_outcomes`);
   - реестром и метриками моделей (`model_versions`, `model_coefficients`, `model_metrics`, `model_comparisons`, `model_training_runs`).
3. **Связь между схемами** выполняется по стабильным идентификаторам `external_id` / `user_id` / `task_id`. Запрещены фиктивные fallback-подстановки (`Project.objects.first()`, `EmployeeProfile.objects.first()`).

## Поэтапный план без разрушения миграций

- **Этап 1 (выполнен):** Убраны скрытые fallback-подстановки в `sync_task()` и `record_task_outcome()`. Расчёт `K, P, T, Q, A, D` ведётся из `public` с сохранением снимков в `ai_staffing`.
- **Этап 2 (P1):** Постепенно отказаться от записи зеркал `employee_skills`, `employee_workload`, `employee_absences`, `task_required_skills` в `ai_staffing`, заменив их JSONB-полями снимков в `task_assignment_snapshots`.
- **Этап 3 (P2):** Добавить регулярную сверку согласованности `external_id` (management command read-only check) и ролевые права PostgreSQL (`app_oltp` / `ml_reader`).

## Как обучать ML-модели без вырождения

Для `staffing_recommendation_model` требуется:
- минимум **10** (рекомендуется **50+**) завершённых связок `task_assignment_snapshots` → `task_executions` → `task_outcomes`;
- оба целевых класса (`0` и `1`) как в обучающей, так и в тестовой выборке;
- при дисбалансе классов использовать `class_weight="balanced"` в `POST /api/matching/staffing-train/` (включено в UI кнопке «Обучить на новых данных»).

Если в тестовой базе (например, `pms_synthv2_test`) нет завершённых исходов `task_outcomes`, обучение корректно отклоняется с `400 Bad Request` / ошибкой с точным числом найденных записей, а система продолжает работать на `v1.0-expert` (явно помеченной как экспертный baseline).
