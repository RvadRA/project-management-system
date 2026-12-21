<#
.SYNOPSIS
  One-command setup for ProjectMS (Windows PowerShell).
.DESCRIPTION
  Creates .env (if missing), starts Docker Compose (-Docker) or uses local venv,
  runs migrations, initializes ai_staffing, seeds demo accounts + synthetic_v2_seed42
  + knowledge base, and prints verified demo credentials.
.EXAMPLE
  .\setup.ps1 -Docker   # Recommended: full stack in Docker Compose
  .\setup.ps1           # Local Python venv + existing PostgreSQL
#>
param(
    [switch]$Docker
)

$ErrorActionPreference = "Stop"

function Ensure-EnvFile {
    if (-not (Test-Path ".env")) {
        Write-Host "[1/5] Creating .env from .env.example..." -ForegroundColor Cyan
        Copy-Item ".env.example" ".env"
        $chars = (48..57) + (65..90) + (97..122)
        $secret = -join ((1..48) | ForEach-Object { [char]($chars | Get-Random) })
        $content = Get-Content ".env" -Raw
        $content = $content -replace "DJANGO_DEBUG=False", "DJANGO_DEBUG=True"
        $content = $content -replace "DJANGO_USE_HTTPS=True", "DJANGO_USE_HTTPS=False"
        $content = $content -replace "DJANGO_SECRET_KEY=", "DJANGO_SECRET_KEY=$secret"
        $content = $content -replace "DB_NAME=pms_db", "DB_NAME=pms_synthv2_test"
        $content = $content -replace "DB_PASSWORD=", "DB_PASSWORD=projectms_local_dev_only"
        $content = $content -replace "DJANGO_ALLOWED_HOSTS=pms.example.com", "DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1"
        $content = $content -replace "CORS_ALLOWED_ORIGINS=https://pms.example.com", "CORS_ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173"
        $content = $content -replace "CSRF_TRUSTED_ORIGINS=https://pms.example.com", "CSRF_TRUSTED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173"
        Set-Content -Path ".env" -Value $content -Encoding UTF8
    } else {
        Write-Host "[1/5] Existing .env found — keeping your settings." -ForegroundColor Yellow
    }
}

function Print-Summary {
    Write-Host ""
    Write-Host "=== ProjectMS is ready! ===" -ForegroundColor Green
    Write-Host "Frontend:     http://localhost:5173"
    Write-Host "Backend API:  http://localhost:8000/api"
    Write-Host "Django Admin: http://localhost:8000/admin"
    Write-Host ""
    Write-Host "Demo accounts (local testing only):" -ForegroundColor Cyan
    Write-Host "  ADMIN:     admin     / PMS_Admin_2026!"
    Write-Host "  PORTFOLIO: g.orlova  / PMS_Portfolio_2026!"
    Write-Host "  MANAGER:   p.sidorov / PMS_Manager_2026!"
    Write-Host "  EMPLOYEE:  a.ivanov  / PMS_Employee_2026!"
    Write-Host ""
}

Ensure-EnvFile

if ($Docker) {
    Write-Host "[2/5] Building and starting Docker Compose stack..." -ForegroundColor Cyan
    docker compose up --build -d
    if ($LASTEXITCODE -ne 0) { throw "docker compose up failed" }

    Write-Host "[3/5] Waiting for backend migrations and healthcheck..." -ForegroundColor Cyan
    Start-Sleep -Seconds 6
    docker compose exec -T backend python manage.py migrate --noinput
    docker compose exec -T backend python manage.py init_ai_staffing --seed-expert

    Write-Host "[4/5] Loading demo roles, synthetic_v2_seed42 dataset and knowledge base..." -ForegroundColor Cyan
    docker compose exec -T backend python manage.py seed_data --allow-demo-passwords --sync-demo-passwords
    docker compose exec -T backend python manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
    docker compose exec -T backend python manage.py seed_knowledge_base

    Write-Host "[5/5] Running Django system check..." -ForegroundColor Cyan
    docker compose exec -T backend python manage.py check
    Print-Summary
} else {
    Write-Host "[2/5] Checking Python venv and dependencies..." -ForegroundColor Cyan
    if (-not (Test-Path "venv\Scripts\python.exe")) {
        python -m venv venv
    }
    .\venv\Scripts\python.exe -m pip install --quiet -r requirements.txt

    Write-Host "[3/5] Applying migrations and initializing ai_staffing..." -ForegroundColor Cyan
    .\venv\Scripts\python.exe manage.py migrate --noinput
    .\venv\Scripts\python.exe manage.py init_ai_staffing --seed-expert

    Write-Host "[4/5] Loading demo roles, synthetic_v2_seed42 dataset and knowledge base..." -ForegroundColor Cyan
    .\venv\Scripts\python.exe manage.py seed_data --allow-demo-passwords --sync-demo-passwords
    .\venv\Scripts\python.exe manage.py import_synthetic_v2 --prefix REVIEW --shift-months 12
    .\venv\Scripts\python.exe manage.py seed_knowledge_base

    Write-Host "[5/5] Installing frontend packages and checking Django..." -ForegroundColor Cyan
    if (-not (Test-Path "frontend\node_modules")) {
        npm.cmd --prefix frontend ci
    }
    .\venv\Scripts\python.exe manage.py check
    Print-Summary
    Write-Host "Start Backend:  .\venv\Scripts\python.exe manage.py runserver" -ForegroundColor Yellow
    Write-Host "Start Frontend: cd frontend; npm run dev" -ForegroundColor Yellow
}
