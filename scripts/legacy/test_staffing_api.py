import os
import django
import json

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.test import RequestFactory
from rest_framework.test import APIClient
from accounts.models import CustomUser
from workflows.models import WorkflowTask
from matching.models import EmployeeProfile

def test_api():
    client = APIClient(SERVER_NAME='localhost')
    user = CustomUser.objects.first()
    client.force_authenticate(user=user)

    print("=== 1. GET /api/matching/staffing-models/ ===")
    res = client.get('/api/matching/staffing-models/')
    print("Status:", res.status_code)
    data = res.json()
    print("Active version:", data["active_model"]["version_label"])
    print("Total registered versions:", len(data["all_versions"]))

    task = WorkflowTask.objects.first()
    print(f"\n=== 2. POST /api/matching/staffing-recommend/ для задачи #{task.id} ===")
    res = client.post('/api/matching/staffing-recommend/', {
        "task_id": task.id,
        "required_skills": [{"name": "Python", "min_level": 3}]
    }, format='json')
    print("Status:", res.status_code)
    rec_data = res.json()
    print("Recommendation ID:", rec_data.get("recommendation_id"))
    print(f"Candidates returned: {len(rec_data.get('candidates', []))}")
    if rec_data.get("candidates"):
        top1 = rec_data["candidates"][0]
        print(f"Top 1 candidate: {top1['full_name']} (score={top1['score']}, criteria={top1['criteria']})")

    prof = EmployeeProfile.objects.first()
    print(f"\n=== 3. POST /api/matching/staffing-assign/ (Назначение со снимком) ===")
    res = client.post('/api/matching/staffing-assign/', {
        "task_id": task.id,
        "employee_id": prof.id,
        "recommendation_id": rec_data.get("recommendation_id")
    }, format='json')
    print("Status:", res.status_code)
    assign_data = res.json()
    print("Assignment result:", assign_data)

    print(f"\n=== 4. POST /api/matching/staffing-outcome/ (Фиксация результата выполнения) ===")
    res = client.post('/api/matching/staffing-outcome/', {
        "task_id": task.id,
        "assignment_id": assign_data.get("assignment_id"),
        "accepted": True,
        "quality_score": 95.0,
        "critical_defects": 0,
        "total_defects": 1,
        "rework_count": 0,
        "actual_effort_hours": 7.5
    }, format='json')
    print("Status:", res.status_code)
    print("Outcome result:", res.json())

    print(f"\n=== 5. POST /api/matching/staffing-train/ (Запуск ML обучения через API) ===")
    res = client.post('/api/matching/staffing-train/', {
        "version_label": "v3.0-ml-api",
        "auto_activate": True
    }, format='json')
    print("Status:", res.status_code)
    train_res = res.json()
    print("New trained version:", train_res.get("version_label"))
    print("Metrics:", train_res.get("metrics"))
    print("Trained coefficients:", train_res.get("coefficients"))

if __name__ == '__main__':
    test_api()
