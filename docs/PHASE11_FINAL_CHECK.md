# Phase 11 — Installation and final verification (Windows CMD)

Starting checkpoint: Phase 10, commit `aaa915e302433aca98c17dc5f6004eb0bc4447c6`.
Database revision remains `c8f5a3d20b71`. The ZIP contains whole replacement
files at their original relative paths, not an entire repository.
Keep your ignored environment files and Neon backup branches unchanged.
No migration upgrade, database reset, or new dataset import is needed.

## 1. Install

Run these commands separately in CMD (not in the SQL editor).
Stop any running Uvicorn instance with Ctrl+C before changing files.

```bat
cd /d D:\Projects\twiggy-genie
.venv\Scripts\activate.bat
git branch --show-current
git --no-pager log -1 --oneline
git status --short
```

Check the branch and checkpoint before extracting; do not overwrite other
uncommitted application work. Existing untracked review SQL/text files
may remain. Download the ZIP into Downloads, then run:

```bat
python -m zipfile -e "%USERPROFILE%\Downloads\twiggy-phase11-mcp.zip" .
python -m pip install -r backend/requirements-dev.txt
python -m pip check
python -m pip show mcp jsonschema
python -m ruff check --select I --fix backend
python -m ruff format backend
python -m ruff check backend
python -m ruff format --check backend
```

Expected: compatible installed dependencies, lint and format clean.
If dependency resolution fails, stop and share the error; do not
unpin unrelated project requirements.

## 2. Local verification

```bat
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pytest backend\tests\test_mcp_transport.py backend\tests\test_mcp_commerce.py -v --tb=short
python -m pytest backend\tests -q -rN --tb=short
python -m alembic heads
```

Expected: all new focused tests pass; full local regression has no failures.
The opt-in live tests remain skipped. The sole Alembic head is
`c8f5a3d20b71`. Previous baseline was 1,366 local passes; actual new pass
count depends on test collection and dependency compatibility.

## 3. Isolated Neon verification

Use only the project-approved authentication test endpoint from
`.env.auth-test`. The migration verifier is read-only in verify mode.

```bat
python -m backend.scripts.migrate_orders --target test verify
set RUN_AUTH_POSTGRES_INTEGRATION=1
python -m pytest backend\tests\auth_integration\test_mcp_live.py -v --tb=short
python -m pytest backend\tests\auth_integration -q --tb=short
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m backend.scripts.migrate_orders --target test verify
python -m backend.scripts.migrate_orders --target main verify
```

Expected: two added live MCP tests and existing live authentication/catalog/
cart/order regressions pass. Production is not targeted by live tests.
Both verifier runs should report 16 public tables, revision c8f5a3d20b71,
unchanged catalog counts (120 restaurants, 3000 dishes, 7 allergens,
3133 dish-allergen links, 1 batch = 6261 records) and fingerprint
30aa4a334537c2260775c41add876c594a52deb8a2bca415b6acda1bc9edf925.
Isolated synthetic user/cart/order records must be cleaned after tests.
Main read-only verification must preserve existing records. For the
initial checkpoint there were no user/cart/order records.

If any test or verifier fails, stop and share the command and error,
without showing credentials. Do not run upgrade or downgrade to solve it.

## 4. Optional local server smoke

Start the existing backend only after the previous checks pass:

```bat
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

From a second CMD:

```bat
curl.exe -i http://127.0.0.1:8000/health
curl.exe -i http://127.0.0.1:8000/ready
curl.exe -i -X POST http://127.0.0.1:8000/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/list\"}"
```

Expected: health/readiness 200; unauthenticated MCP 401 if enabled.
Do not create synthetic users or place test orders on main. The positive
authenticated client flow is verified by the isolated tests.
Stop Uvicorn with Ctrl+C when finished.

## 5. Git review (after all verification)

```bat
git status --short
git --no-pager diff --check
git check-ignore .env .env.migration .env.migration-test .env.auth-test data/raw/ data/reports/
```

Review the modified and new files. Stage only intended source, tests and
documentation after checking the results; exclude .env files, generated
review SQL and raw data. Commit and push only after the checks succeed.
The next milestone is the conversational agent, not another order migration.
