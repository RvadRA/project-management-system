#!/usr/bin/env bash
set -euo pipefail

MODE="local"
if [[ "${1:-}" == "--docker" ]]; then
  MODE="docker"
fi

if [[ ! -f ".env" ]]; then
  echo "[1/5] Creating .env from .env.example..."
  cp .env.example .env
  SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(36))' 2>/dev/null || echo 'change-me-local-secret-key')"
  sed -i.bak \
    -e "s/^DJANGO_DEBUG=False/DJANGO_DEBUG=True/" \
    -e "s/^DJANGO_USE_HTTPS=True/DJANGO_USE_HTTPS=False/" \
    -e "s/^DJANGO_SECRET_KEY=$/DJANGO_SECRET_KEY=${SECRET}/" \
    -e "s/^DB_NAME=pms_db/DB_NAME=pms_synthv2_test/" \
    -e "s/^DB_PASSWORD=$/DB_PASSWORD=projectms_local_dev_only/" \
    -e "s|^DJANGO_ALLOWED_HOSTS=pms.example.com|DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1|" \
    -e "s|^CORS_ALLOWED_ORIGINS=https://pms.example.com|CORS_ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173|" \
    -e "s|^CSRF_TRUSTED_ORIGINS=https://pms.example.com|CSRF_TRUSTED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173|" \
    .env && rm -f .env.bak
else
  echo "[1/5] Existing .env found — keeping your settings."
fi

if [[ "$MODE" == "docker" ]]; then
  echo "[2/5] Building and starting Docker Compose stack..."
  docker compose up --build -d
  sleep 6
  echo "[3/5] Running migrations and init_ai_staffing..."
  docker compose exec -T backend python manage.py migrate --noinput
  docker compose exec -T backend python manage.py init_ai_staffing --seed-expert
  echo "[4/5] Loading demo roles, synthetic_v2_seed42 dataset and knowledge base..."
  docker compose exec -T backend python manage.py seed_data --allow-demo-passwords --sync-demo-passwords
  docker compose exec -T backend python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
  docker compose exec -T backend python manage.py seed_knowledge_base
  echo "[5/5] Running Django system check..."
  docker compose exec -T backend python manage.py check
else
  echo "[2/5] Setting up Python venv..."
  [[ -d venv ]] || python3 -m venv venv
  source venv/bin/activate
  pip install --quiet -r requirements.txt
  echo "[3/5] Running migrations and init_ai_staffing..."
  python manage.py migrate --noinput
  python manage.py init_ai_staffing --seed-expert
  echo "[4/5] Loading demo roles, synthetic_v2_seed42 dataset and knowledge base..."
  python manage.py seed_data --allow-demo-passwords --sync-demo-passwords
  python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
  python manage.py seed_knowledge_base
  echo "[5/5] Installing frontend packages and checking Django..."
  [[ -d frontend/node_modules ]] || npm --prefix frontend ci
  python manage.py check
fi

cat <<'EOF'

=== ProjectMS is ready! ===
Frontend:     http://localhost:5173
Backend API:  http://localhost:8000/api
Django Admin: http://localhost:8000/admin

Demo accounts (local testing only):
  ADMIN:     admin     / PMS_Admin_2026!
  PORTFOLIO: g.orlova  / PMS_Portfolio_2026!
  MANAGER:   p.sidorov / PMS_Manager_2026!
  EMPLOYEE:  a.ivanov  / PMS_Employee_2026!
EOF
