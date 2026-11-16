import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.db import connection

def fix():
    with connection.cursor() as cursor:
        cursor.execute("""
            CREATE OR REPLACE FUNCTION ai_staffing.set_model_status(
                p_model_version_id UUID,
                p_new_status VARCHAR(30),
                p_actor VARCHAR(200),
                p_reason TEXT DEFAULT NULL
            ) RETURNS VOID
            LANGUAGE plpgsql
            SET search_path = ai_staffing, public
            AS $$
            DECLARE
                v_old_status VARCHAR(30);
                v_model_name VARCHAR(200);
            BEGIN
                IF p_new_status NOT IN ('draft','under_review','approved','active','archived','rejected') THEN
                    RAISE EXCEPTION 'Недопустимый статус модели: %', p_new_status;
                END IF;

                SELECT model_status, model_name
                  INTO v_old_status, v_model_name
                  FROM ai_staffing.model_versions
                 WHERE model_version_id = p_model_version_id
                 FOR UPDATE;

                IF NOT FOUND THEN
                    RAISE EXCEPTION 'Модель % не найдена', p_model_version_id;
                END IF;

                IF p_new_status = 'active' THEN
                    -- Сначала архивируем прежнюю активную версию с тем же именем.
                    UPDATE ai_staffing.model_versions
                       SET model_status = 'archived',
                           archived_at = now()
                     WHERE model_name = v_model_name
                       AND model_status = 'active'
                       AND model_version_id <> p_model_version_id;

                    INSERT INTO ai_staffing.model_status_history
                        (model_version_id, old_status, new_status, changed_by, change_reason)
                    SELECT model_version_id, 'active', 'archived', p_actor,
                           'Автоматическая архивация при активации новой версии'
                      FROM ai_staffing.model_versions
                     WHERE model_name = v_model_name
                       AND model_status = 'archived'
                       AND model_version_id <> p_model_version_id
                       AND archived_at >= now() - interval '1 minute';
                END IF;

                UPDATE ai_staffing.model_versions
                   SET model_status = p_new_status,
                       approved_at = CASE WHEN p_new_status = 'approved' THEN now() ELSE approved_at END,
                       activated_at = CASE WHEN p_new_status = 'active' THEN now() ELSE activated_at END,
                       archived_at = CASE WHEN p_new_status = 'archived' THEN now() ELSE archived_at END
                 WHERE model_version_id = p_model_version_id;

                INSERT INTO ai_staffing.model_status_history
                    (model_version_id, old_status, new_status, changed_by, change_reason)
                VALUES
                    (p_model_version_id, v_old_status, p_new_status, p_actor, p_reason);
            END;
            $$;
        """)
        print("Successfully updated ai_staffing.set_model_status!")

if __name__ == '__main__':
    fix()

