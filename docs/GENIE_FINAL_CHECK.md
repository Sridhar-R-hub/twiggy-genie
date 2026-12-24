# Twiggy Genie — consolidated agent, web and evaluation verification

> Historical Phase 12–14 installation record. The Neon credential issue was
> resolved; do not re-extract old overlays or repeat migrations. Use
> [the final release guide](RELEASE_GUIDE.md) for current status and commands.

## Install once

This overlay targets the previously installed Phase 11 MCP implementation after
the verified Phase 10 order engine. It contains complete replacement files and
new files only. It introduces no migration; the expected order revision is
`c8f5a3d20b71`. It keeps the new isolated test endpoint
`ep-frosty-rain-bibzq96o.c-5.ap-southeast-1.aws.neon.tech` pinned in the guard.

From Windows Command Prompt, after downloading the overlay:

```bat
cd /d D:\Projects\twiggy-genie
.venv\Scripts\activate.bat
python -m zipfile -e "%USERPROFILE%\Downloads\twiggy-genie-bulk-phase12-14.zip" .
```

Never unpack a source overlay into a database console. Preserve your existing
`.env`, `.env.auth-test` and `.env.migration` files. Only `.env.example`
is supplied. No real credentials are included.

### 1. Resolve the current Neon failure (read-only)

```bat
python -m backend.scripts.diagnose_genie_test
```

An OperationalError alone is ambiguous. If the diagnostic says the password was
rejected, select the **new isolated test branch** in Neon, not production or an
expiring backup. In its Connect dialog select database `neondb`, role
`neondb_owner` and disable pooling. Copy the entire direct connection string
including encoded password, SSL and channel binding. Edit `.env.auth-test` in
VS Code (`code .env.auth-test`) and replace only DATABASE_URL. Reset the password
only on the isolated branch if necessary. Do not send the URL or password in chat.
Do not replace the production URL. If the branch has expired, create an isolated
branch and deliberately update the approved-host guard; do not allow all hosts.

```bat
git check-ignore .env.auth-test
python -m backend.scripts.diagnose_genie_test
python -m backend.scripts.migrate_orders --target test verify
```

If the revision is already `c8f5a3d20b71`, do not migrate again. If it is
`b7e4f2a19c60` and the read-only preflight passes, use the existing
`--target test preflight` command followed by the existing explicitly approved
`--target test upgrade` only when necessary. Any other revision or schema
failure is a stop condition. Never stamp or downgrade to hide failures.

### 2. Single consolidated check

```bat
verify_genie.cmd live
```

This runs dependency checks, lint and formatting, the non-live Python suite,
Alembic heads, frontend installation, TypeScript checking, production build,
Chromium installation, a Playwright login/responsive smoke test, isolated
PostgreSQL authentication/catalog/cart/order/MCP tests and read-only main/test
verification. It stops at the first failed command. It does not run model calls,
migrations or deployment. It creates the npm lockfile locally. The legacy catalog
integration flag stays off because that separate suite expects its old
authentication-free test branch. To verify only local checks (without Neon), run
`verify_genie.cmd` without arguments.

Run `npm audit --omit=dev` from frontend and review any findings. Do not run
`npm audit fix --force` without reviewing breaking changes.

### 3. Opt-in real Gemini evaluation

Add the following to existing **untracked root .env**, not `.env.example`:

```dotenv
AI_PROVIDER=gemini
GEMINI_API_KEY=your_actual_private_key
GEMINI_MODEL=your_available_gemini_model_id
```

Use the model name shown in your own Gemini API project that supports function
calling. API quota and charges depend on your account. Do not share the key,
do not place it in frontend env, and do not enable billing implicitly.

Find the supplied official intent file:

```bat
dir /s /b data\raw\intents.json
```

Use the actual returned path (example below). First dry-run without external
calls; then opt into a single limited run if you accept model usage.

```bat
python -m backend.scripts.run_genie_evaluation --intents data/raw/intents.json
python -m backend.scripts.run_genie_evaluation --intents data/raw/intents.json --limit 3 --run-live --approve-model-calls
```

When the sample succeeds, the same command with `--limit 40` evaluates all
40 cases. Each case creates one fresh evaluator using the real evaluation-token
endpoint, captures actual Genie/MCP trace events, then deletes only that
evaluation user. The final verifier requires all test records be gone. It
never approves or places an order. Failed or interrupted runs may leave an
evaluation user; stop, inspect the exact record, and do not bulk-delete users.

The report is private and git-ignored at `data/reports/genie-evaluation.json`.
Open the evaluation dashboard at `http://localhost:3000/evaluation` and load that
file in the browser. It reports trace completion, latency, calls and returned
menu-row policy observations. Task success and actual model cost remain
unmeasured rather than invented. Review expected actions manually, especially
checkout intents, cross-user isolation, injection and cases with no result.
A trace that completes is not necessarily a successful intent.

### 4. End-to-end local browser demo (after automated verification)

Terminal 1, project root:

```bat
python -m backend.scripts.run_genie_test
```

Terminal 2:

```bat
cd /d D:\Projects\twiggy-genie\frontend
npm run dev
```

Open `http://localhost:3000`. Create a disposable test-only account, set
profile and address, search with diet/allergen/budget/ETA, inspect tool activity,
add a real returned dish, change quantity, preview quote, re-enter the password,
place a simulated order, track it, and check order history. Try an incompatible
request. The UI never sends an approval password to Gemini or MCP. Use an
unrelated disposable password only.

The demo intentionally persists test-only data. Run it **after** automated
checks; the automated suite expects an empty isolated branch. Do not run it on
production. Do not delete all records to make subsequent tests pass; use a
fresh verified isolated branch if a demo order needs to be retained.

## Architecture and limitations

- The web agent calls the actual authenticated MCP gateway using an official SDK
  Streamable HTTP client over in-process ASGI HTTP. No commerce bypass.
- Gemini receives bounded chat history and read-tool results. It cannot execute
  add, preview, place or cancel tools itself. It may propose actual menu items.
  User buttons execute real MCP actions, and quantity edit/removal and exact
  password approval use the established REST endpoints.
- Output streams tool events and the final complete model message as NDJSON.
  It is not token-by-token Gemini text streaming.
- Hard constraints learned from model tool arguments are carried forward within
  the same turn. This does not prove natural-language extraction of every
  restriction. Saved profile diet/allergens remain enforced by Guardian.
- Tracking reads can advance the simulated status through the existing order
  simulator. No payment provider or real delivery is integrated.
- Use localhost for development. Before deploying: audit dependencies, verify
  HTTPS, use exact backend MCP host and frontend HTTPS CORS/Origin allowlists,
  set environment secrets on the hosting provider, disable evaluation issuance
  if not needed, implement request/rate/abuse limits, and configure monitoring.
  Proposed deployment: Render for backend and Vercel for frontend root directory
  `frontend`. Backend build: `pip install -r backend/requirements.txt`; start:
  `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`. Frontend build:
  `npm run build`; configure only public `NEXT_PUBLIC_API_BASE_URL`.
  Never migrate automatically at service startup; use the existing guarded
  migration process and verified recovery point. No deployment performed.

## Evidence

- User previously reported 1,396 local backend tests passed, 151 intentional
  live skips, and 30 dedicated MCP tests passed.
- This overlay authoring environment ran 13 database-free Python unittest
  cases (Genie orchestration/evaluation and existing MCP transport) successfully.
- The real HTTP commerce fixture suite, PostgreSQL tests, npm install/build,
  browser tests and real Gemini evaluation must run on your machine. The
  authoring environment lacks the exact backend DB/test dependencies and npm
  registry access. No fabricated test counts or benchmark metrics.
- Frontend uses locally authored shadcn-style accessible primitives, Radix Slot,
  Tailwind and Motion. Dependency ranges await the locally generated lockfile.
- Do not declare Phases 12–14 complete until the required live checks and manual
  demo are successful. Commit the overlay and generated npm lockfile only after
  review. Keep `.env*`, raw/reports, and generated SQL review files out of Git;
  `.env.example` files are intentionally tracked.
