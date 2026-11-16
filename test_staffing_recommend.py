import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from workflows.models import WorkflowTask
from matching.staffing_service import StaffingService

def test():
    task = WorkflowTask.objects.first()
    print(f"Тестируем генерацию рекомендации для задачи: ID={task.id}, '{task.name}'")
    
    rec = StaffingService.generate_task_recommendation(
        task=task,
        required_skills=[
            {"name": "Python", "min_level": 3},
            {"name": "PostgreSQL", "min_level": 2}
        ]
    )

    print("\nСоздана рекомендация ID:", rec["recommendation_id"])
    print("Используемая модель:", rec["model_version"], f"({rec['model_type']})")
    print("Коэффициенты модели:", rec["coefficients"])
    print(f"\nТОП-{len(rec['candidates'])} рекомендованных кандидатов:")
    for c in rec["candidates"]:
        print(f"\n#{c['rank']} {c['full_name']} ({c['position']}) — Итоговый балл: {c['score']:.1%}, Вероятность: {c['probability']:.1%}")
        print("  Критерии: K={K}, P={P}, T={T}, Q={Q}, A={A}, D={D}".format(**c['criteria']))
        print("  Обоснование:", c['explanation'])
        if c['strengths']:
            print("  Сильные стороны:", ", ".join(c['strengths']))
        if c['risks']:
            print("  Риски:", ", ".join(c['risks']))

if __name__ == '__main__':
    test()

