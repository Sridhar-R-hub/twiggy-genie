@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Activate or create the project virtual environment first.
  exit /b 1
)
call ".venv\Scripts\activate.bat"
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pip check || goto :failed
python -m ruff check --select I --fix backend || goto :failed
python -m ruff format backend || goto :failed
python -m ruff check backend || goto :failed
python -m ruff format --check backend || goto :failed
python -m pytest backend\tests -q -rN --tb=short || goto :failed
python -m alembic heads || goto :failed
pushd frontend
if exist package-lock.json (
  call npm ci || goto :frontend_failed
) else (
  call npm install || goto :frontend_failed
)
call npm audit --omit=dev || goto :frontend_failed
call npm run typecheck || goto :frontend_failed
call npm run build || goto :frontend_failed
call npx playwright install chromium || goto :frontend_failed
call npm run test:e2e || goto :frontend_failed
popd
echo [PASS] Local backend and frontend checks completed.
if /I not "%~1"=="live" goto :done
python -m backend.scripts.diagnose_genie_test || goto :failed
python -m backend.scripts.migrate_orders --target test verify || goto :failed
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend\tests\auth_integration -q --tb=short || goto :failed
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.migrate_orders --target test verify || goto :failed
python -m backend.scripts.migrate_orders --target main verify || goto :failed
echo [PASS] Isolated live suite and read-only main verification completed.
:done
echo No model calls, migrations, deployment or main writes were performed.
exit /b 0
:frontend_failed
popd
:failed
echo [BLOCKED] Stop here; review the first error before proceeding.
exit /b 1
