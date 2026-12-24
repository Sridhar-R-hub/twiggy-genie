# Source-only CI and official dataset verification

The private competition inputs under `data/raw/` are intentionally Git-ignored.
The official intent count test requires the original bundle locally.
A clean GitHub Actions checkout legitimately lacks this directory.

The backend CI job sets `ALLOW_MISSING_OFFICIAL_DATASET=1`. With that explicit
setting, only the official dataset count test may skip if `data/raw/` does not
exist. If that directory exists but contains incomplete or ambiguous input,
discovery still fails. A complete bundle still undergoes the original assertions.
All synthetic-fixture tests, application tests, linting and formatting retain
their normal checks and failure behavior.

## Local verification (Windows CMD)

Keep your official dataset in its existing location under `data/raw/`.
From the repository root:

```bat
set "ALLOW_MISSING_OFFICIAL_DATASET="
set RUN_POSTGRES_INTEGRATION=0
set RUN_AUTH_POSTGRES_INTEGRATION=0
python -m pytest backend\tests\test_dataset_analysis.py -v --tb=short
```

The official intent test must pass, not skip. A missing or invalid local bundle
is a failure and should be investigated. Never generate substitute official
records, commit the private dataset, or upload secrets to make CI pass.

The four additional tests exercise strict local discovery, permitted absence in
source-only CI, rejection of incomplete input, and discovery of available data.

GitHub CI is a source-only verification; it does not replace local official
dataset verification, PostgreSQL checks, or live AI evaluation.
