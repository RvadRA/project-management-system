"""Справочные данные, которые заполняются командой ``seed_reference``.

Здесь нет пользователей, проектов и задач — только каталоги, которые
администратор затем может расширять через раздел «Настройки».
"""

SKILLS = [
    # Backend
    ("Python", "Backend"),
    ("Django", "Backend"),
    ("FastAPI", "Backend"),
    ("Flask", "Backend"),
    ("Node.js", "Backend"),
    ("REST API", "Backend"),
    ("GraphQL", "Backend"),
    ("PostgreSQL", "Backend"),
    ("Redis", "Backend"),
    ("Celery", "Backend"),
    # Database
    ("MySQL", "Database"),
    ("MongoDB", "Database"),
    # Frontend
    ("React", "Frontend"),
    ("TypeScript", "Frontend"),
    ("JavaScript", "Frontend"),
    ("Vue.js", "Frontend"),
    ("CSS/SASS", "Frontend"),
    ("HTML/CSS", "Frontend"),
    ("Tailwind CSS", "Frontend"),
    # DevOps
    ("Docker", "DevOps"),
    ("Kubernetes", "DevOps"),
    ("CI/CD", "DevOps"),
    ("Linux", "DevOps"),
    ("Nginx", "DevOps"),
    # Data
    ("SQL", "Data"),
    ("Pandas", "Data"),
    ("NumPy", "Data"),
    ("Power BI", "Data"),
    ("Apache Airflow", "Data"),
    ("Apache Spark", "Data"),
    # Analytics
    ("Business Analysis", "Analytics"),
    ("BPMN", "Analytics"),
    # Design
    ("Figma", "Design"),
    ("UX Research", "Design"),
    ("UI Design", "Design"),
    # Management
    ("Project Management", "Management"),
    ("Agile/Scrum", "Management"),
    ("Risk Management", "Management"),
    # Tools
    ("Git", "Tools"),
    ("Jira", "Tools"),
    ("Confluence", "Tools"),
    ("Postman", "Tools"),
]

DOMAINS = [
    ("FinTech", "Банковские системы, платежные шлюзы, блокчейн."),
    ("E-commerce", "Интернет-магазины, маркетплейсы, системы лояльности."),
    ("EdTech", "Образовательные платформы, системы тестирования."),
    ("HealthTech", "Медицинские системы, электронные карты, телемедицина."),
    ("GovTech", "Государственные сервисы, автоматизация госслужб."),
    ("Retail", "Автоматизация розничной торговли, складской учет."),
    ("GameDev", "Разработка игр и игровых движков."),
    ("IT Infrastructure", "Облачные решения, системное администрирование."),
]

RISKS = [
    ("Бюджетный перерасход", "Превышение запланированных затрат на разработку или лицензии.", "MEDIUM", "HIGH"),
    ("Задержка поставок", "Несвоевременное получение необходимого оборудования или доступа к API.", "LOW", "MEDIUM"),
    ("Уход ключевого сотрудника", "Риск потери знаний и замедления процесса при увольнении лида.", "MEDIUM", "HIGH"),
    ("Изменение требований", "Scope creep или резкое изменение бизнес-логики заказчиком.", "HIGH", "HIGH"),
    ("Проблемы с производительностью", "Система не выдерживает нагрузку при масштабировании.", "MEDIUM", "MEDIUM"),
    ("Нарушение безопасности", "Утечка персональных данных или взлом системы.", "LOW", "HIGH"),
    ("Технический долг", "Накопление неоптимального кода, затрудняющего поддержку.", "HIGH", "MEDIUM"),
]

PROJECT_ROLES = [
    ("Project Manager", "Ответственность за сроки, бюджет и коммуникацию."),
    ("Senior Developer", "Архитектурные решения и менторство команды."),
    ("Frontend Developer", "Разработка пользовательского интерфейса на React."),
    ("Backend Developer", "Бизнес-логика, API и работа с базами данных."),
    ("QA Engineer", "Тестирование функционала и контроль качества."),
    ("DevOps Engineer", "Настройка CI/CD, серверов и мониторинга."),
    ("UI/UX Designer", "Проектирование интерфейсов и Figma-макеты."),
    ("Business Analyst", "Сбор требований и формализация задач."),
    ("System Architect", "Проектирование высокоуровневой структуры системы."),
]

DEFAULT_CALENDAR_NAME = "Производственный календарь РФ (2026)"
HOLIDAYS_2026 = [
    ("2026-01-01", "Новый год"),
    ("2026-01-02", "Новогодние каникулы"),
    ("2026-01-05", "Новогодние каникулы"),
    ("2026-01-06", "Новогодние каникулы"),
    ("2026-01-07", "Рождество Христово"),
    ("2026-01-08", "Новогодние каникулы"),
    ("2026-02-23", "День защитника Отечества"),
    ("2026-03-08", "Международный женский день"),
    ("2026-05-01", "Праздник Весны и Труда"),
    ("2026-05-09", "День Победы"),
    ("2026-06-12", "День России"),
    ("2026-11-04", "День народного единства"),
]

PLANNING_BLOCKS = [
    ("Ядро Backend (Django/DRF)", "Backend", "MEDIUM", 45, 0.95),
    ("UI Kit & Design System", "Frontend", "LOW", 20, 0.98),
    ("Аналитическая подсистема", "Analytics", "HIGH", 60, 0.85),
    ("Интеграционный слой (API)", "Backend", "MEDIUM", 30, 0.90),
    ("Модуль аутентификации (SSO)", "Security", "LOW", 15, 0.99),
    ("Мобильное приложение (React Native)", "Mobile", "HIGH", 90, 0.80),
]
