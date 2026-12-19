import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from matching.ml_trainer import StaffingMLTrainer
from matching.staffing_service import StaffingService

def test():
    print("=== 1. Проверка активной модели до обучения ===")
    before = StaffingService.get_active_model()
    print("Версия:", before["version_label"])
    print("Тип:", before["model_type"])
    print("Коэффициенты:", before["coefficients"])
    print("Intercept:", before["intercept"])

    print("\n=== 2. Запуск адаптивного обучения ML-модели на основе накопленной статистики ===")
    result = StaffingMLTrainer.train_new_version(version_label="v2.0-ml-statistical", auto_activate=True)
    print("Результат обучения:")
    print(" - Статус:", result["status"])
    print(" - Новая версия:", result["version_label"])
    print(" - Размер выборки:", result["sample_size"])
    print(" - Метрики:", result["metrics"])
    print(" - Рассчитанные статистические коэффициенты:", result["coefficients"])
    print(" - Свободный член (intercept):", result["intercept"])

    print("\n=== 3. Проверка активной модели после обучения ===")
    after = StaffingService.get_active_model()
    print("Активная версия:", after["version_label"])
    print("Тип:", after["model_type"])
    print("Коэффициенты:", after["coefficients"])
    print("Intercept:", after["intercept"])

    print("\n=== 4. Список всех зарегистрированных версий (Model Registry) ===")
    versions = StaffingMLTrainer.list_all_versions()
    for v in versions:
        print(f" - [{v['model_status'].upper()}] {v['version_label']} ({v['model_type']}): sample_size={v['sample_size']}, coeffs={v['coefficients']}")

if __name__ == '__main__':
    test()

