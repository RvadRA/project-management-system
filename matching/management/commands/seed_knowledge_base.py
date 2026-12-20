"""
Идемпотентное наполнение Базы знаний (`projects.KnowledgeMaterial`) и векторного
индекса (`ai_staffing.document_embeddings`) техническими документами и регламентами.
"""
from django.core.management.base import BaseCommand
from projects.models import KnowledgeMaterial, Project


ORG_DOCUMENTS = [
    {
        'title': 'Стандарт разработки REST API на Django и DRF',
        'category': 'DOC',
        'tags': ['Django', 'DRF', 'PostgreSQL', 'REST', 'API'],
        'description': 'Единые правила проектирования эндпоинтов, сериализаторов, пагинации и оптимизации ORM-запросов.',
        'text_instruction': (
            'Все новые API-эндпоинты реализуются на Django REST Framework с явными Serializers и Permission-классами. '
            'Для предотвращения N+1 запросов обязательно применять select_related (FK) и prefetch_related (M2M). '
            'Валидация входных данных выполняется на уровне сериализатора, бизнес-логика выносится в сервисный слой.'
        ),
    },
    {
        'title': 'Регламент работы с PostgreSQL и миграциями',
        'category': 'INSTRUCTION',
        'tags': ['PostgreSQL', 'SQL', 'Migrations', 'Indexing'],
        'description': 'Правила безопасного изменения схемы БД, создания индексов и предотвращения блокировок.',
        'text_instruction': (
            'Все изменения схемы фиксируются через Django migrations без ручного редактирования применённых миграций. '
            'Для фильтрации по датам и внешним ключам создаются B-Tree индексы, для JSONB — GIN. '
            'Перед выкладкой проверяется план выполнения критических запросов через EXPLAIN ANALYZE.'
        ),
    },
    {
        'title': 'Архитектурное руководство по фронтенду (React + TypeScript + Vite)',
        'category': 'DOC',
        'tags': ['React', 'TypeScript', 'Vite', 'Tailwind', 'UI'],
        'description': 'Структура компонентов, типизация API-клиентов и требования к доступности интерфейса.',
        'text_instruction': (
            'Компоненты строятся функционально с явной типизацией props и ответов API в src/types/. '
            'Модальные окна и диалоги должны поддерживать прокрутку (max-h-[90vh], overflow-y-auto) на малых экранах. '
            'Перед сборкой обязательно прохождение tsc -b и vitest.'
        ),
    },
    {
        'title': 'Спецификация AI Staffing: критерии K, P, T, Q, A, D и защита от утечки данных',
        'category': 'SPEC',
        'tags': ['AI', 'ML', 'CatBoost', 'LogisticRegression', 'RAG', 'Ollama'],
        'description': 'Методика расчёта шести критериев подбора исполнителей, исторических снимков as_of и обучения моделей.',
        'text_instruction': (
            'Система оценивает кандидатов по критериям K (компетенции с учётом давности использования), '
            'P (опыт в проекте/домене), T (аналогичные задачи), Q (качество), A (доступность в период задачи), D (соблюдение сроков). '
            'При обучении моделей (LogisticRegression, CatBoost, Ridge) используются только снимки v2.0-asof строго до даты старта задачи.'
        ),
    },
    {
        'title': 'Регламент контейнеризации, CI/CD и тестирования (Docker + GitHub Actions)',
        'category': 'INSTRUCTION',
        'tags': ['Docker', 'Kubernetes', 'CI/CD', 'Pytest', 'Redis', 'Celery'],
        'description': 'Требования к сборке контейнеров, фоновым задачам Celery и автоматическим проверкам.',
        'text_instruction': (
            'Фоновые задачи (автопереобучение, уведомления, асинхронный анализ) выполняются через Celery + Redis. '
            'Перед слиянием ветки запускаются Django system check, unit/integration тесты, Vitest и production-сборка Vite.'
        ),
    },
    {
        'title': 'Руководство по информационной безопасности и разграничению прав (RBAC)',
        'category': 'INSTRUCTION',
        'tags': ['Security', 'RBAC', 'JWT', 'Audit'],
        'description': 'Модель ролей, защита персональных данных сотрудников и аудит критических операций.',
        'text_instruction': (
            'Доступ к проектам, файлам базы знаний и управлению моделями регулируется ролевой моделью (ADMIN, PM, EMPLOYEE). '
            'Все критические изменения моделей ML, назначений и ролей фиксируются в журнале аудита.'
        ),
    },
]


class Command(BaseCommand):
    help = 'Наполняет Базу знаний (KnowledgeMaterial) технической документацией и индексирует эмбеддинги.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--skip-embeddings',
            action='store_true',
            help='Не вычислять векторные эмбеддинги через Ollama.',
        )

    def handle(self, *args, **options):
        created_count = 0
        updated_count = 0

        for doc in ORG_DOCUMENTS:
            obj, created = KnowledgeMaterial.objects.get_or_create(
                title=doc['title'],
                project=None,
                defaults={
                    'category': doc['category'],
                    'description': doc['description'],
                    'text_instruction': doc['text_instruction'],
                    'tags': doc['tags'],
                },
            )
            if created:
                created_count += 1
            else:
                updated_count += 1

        # Для первых 5 активных проектов создаём проектную спецификацию, если её ещё нет
        for proj in Project.objects.order_by('id')[:5]:
            title = f'Технический паспорт проекта: {proj.name}'
            domain = getattr(proj, 'domain', '') or 'IT'
            tech = getattr(proj, 'tech_stack', None) or []
            tech_str = ', '.join(tech) if isinstance(tech, list) and tech else 'стандартный стек'
            _, created = KnowledgeMaterial.objects.get_or_create(
                title=title,
                project=proj,
                defaults={
                    'category': 'SPEC',
                    'description': f'Архитектура, домен ({domain}) и технологический стек проекта {proj.name}.',
                    'text_instruction': (
                        f'Проект "{proj.name}" относится к домену {domain}. '
                        f'Используемый стек технологий: {tech_str}. '
                        f'При подборе исполнителей учитывать знание архитектуры проекта и соблюдение дедлайнов.'
                    ),
                    'tags': [domain] + (tech[:5] if isinstance(tech, list) else []),
                    'created_by': getattr(proj, 'owner', None),
                },
            )
            if created:
                created_count += 1

        indexed_count = 0
        if not options['skip_embeddings']:
            try:
                from assistant.services import _material_text
                from matching.vector_store import get_or_create_embeddings
                mats = list(KnowledgeMaterial.objects.all()[:100])
                items = [('knowledge_material', str(m.id), _material_text(m)) for m in mats]
                vecs = get_or_create_embeddings(items)
                indexed_count = len(vecs)
            except Exception as exc:
                self.stdout.write(self.style.WARNING(f'Индексация эмбеддингов пропущена: {exc}'))

        self.stdout.write(self.style.SUCCESS(
            f'База знаний обновлена: создано={created_count}, уже существовало={updated_count}, '
            f'векторов проиндексировано={indexed_count}.'
        ))
