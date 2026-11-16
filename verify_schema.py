import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.db import connection

def verify():
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT table_name 
            FROM information_schema.tables 
            WHERE table_schema = 'ai_staffing' 
            ORDER BY table_name;
        """)
        tables = [row[0] for row in cursor.fetchall()]
        print(f"Total tables created in ai_staffing schema: {len(tables)}")
        for t in tables:
            print(f" - {t}")

        # Check views
        cursor.execute("""
            SELECT table_name 
            FROM information_schema.views 
            WHERE table_schema = 'ai_staffing' 
            ORDER BY table_name;
        """)
        views = [row[0] for row in cursor.fetchall()]
        print(f"\nTotal views created in ai_staffing schema: {len(views)}")
        for v in views:
            print(f" - {v}")

        # Check functions
        cursor.execute("""
            SELECT routine_name 
            FROM information_schema.routines 
            WHERE routine_schema = 'ai_staffing';
        """)
        routines = [row[0] for row in cursor.fetchall()]
        print(f"\nTotal routines created: {len(routines)}")
        for r in routines:
            print(f" - {r}")

if __name__ == '__main__':
    verify()

