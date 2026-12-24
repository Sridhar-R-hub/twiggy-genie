@echo off
setlocal
cd /d "%~dp0"
if /I not "%~1"=="evaluate" if /I not "%~1"=="verify" (
  echo Usage: finalize_genie.cmd evaluate "path-to-intents.json"
  echo        finalize_genie.cmd verify
  exit /b 2
)
if /I "%~1"=="evaluate" if not exist "%~2" (
  echo [BLOCKED] Provide the existing intent JSON path.
  exit /b 2
)
call verify_genie.cmd live
if errorlevel 1 goto :failed
if /I "%~1"=="evaluate" (
  echo [PLAN] Resume remaining intent cases with Gemini 3.5 Flash-Lite.
  echo This makes real model requests on the isolated test branch only.
  python -m backend.scripts.run_genie_evaluation --intents "%~2" --limit 40 --resume --continue-on-transient --model gemini-3.5-flash-lite --run-live --approve-model-calls
  if errorlevel 1 goto :evaluation_incomplete
)
echo [PASS] Verification completed; review task outcomes separately.
echo The following step stages reviewed source and asks before commit and push.
python -m backend.scripts.release_genie --commit --push
exit /b %errorlevel%
:evaluation_incomplete
echo [INCOMPLETE] Evaluation did not finish. Do not claim full benchmark success.
echo Source checks passed. You may publish a code checkpoint separately after review.
echo python -m backend.scripts.release_genie --commit --push
exit /b 1
:failed
echo [BLOCKED] Do not publish until the failed verification is reviewed.
exit /b 1
