@echo off
rem ---------------------------------------------------------------------------
rem  GazeLens one-click start (Windows). Double-click this file.
rem
rem  Opens two windows -- the API (port 8000) and the web app (port 5180) --
rem  then your browser. Settings with a value in .env (AI key, email, ...)
rem  are loaded first, so AI mode is on whenever .env has a key.
rem  Close the two windows to stop GazeLens.
rem ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0"
title GazeLens starter

if not exist ".venv\Scripts\python.exe" (
  echo.
  echo  Python environment not found ^(.venv^). Set it up first -- see README, "Getting started".
  echo.
  pause
  exit /b 1
)

where npm >nul 2>nul
if errorlevel 1 (
  echo.
  echo  Node.js / npm not found. Install Node.js 18+ from https://nodejs.org and try again.
  echo.
  pause
  exit /b 1
)

rem Already running? Then just open the browser.
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"
if errorlevel 1 (
  echo  GazeLens already seems to be running ^(port 8000 is in use^). Opening the browser.
  start "" http://localhost:5180
  timeout /t 3 >nul
  exit /b 0
)

rem Load every "NAME=value" line from .env that has a value (empty ones are
rem skipped so they can't override built-in defaults). Comments are ignored.
if exist ".env" (
  for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
    if not "%%B"=="" set "%%A=%%B"
  )
  echo  Loaded settings from .env
) else (
  echo  No .env file: starting with default settings ^(AI mode off^).
)

if not exist "frontend-new\node_modules" (
  echo  First run: installing the web app's packages ^(one time, a minute or two^)...
  pushd frontend-new
  call npm install
  popd
)

echo  Starting the API...
start "GazeLens API (close to stop)" cmd /k "cd /d "%~dp0backend" && "%~dp0.venv\Scripts\python.exe" -m uvicorn api.main:app --port 8000"

echo  Starting the web app...
start "GazeLens Web (close to stop)" cmd /k "cd /d "%~dp0frontend-new" && npm run dev"

echo  Waiting for the API to be ready...
powershell -NoProfile -Command "$t=0; while ($t -lt 90) { try { Invoke-WebRequest -UseBasicParsing http://localhost:8000/health -TimeoutSec 2 | Out-Null; exit 0 } catch { Start-Sleep 1; $t++ } }; exit 1"
if errorlevel 1 (
  echo  The API didn't answer within 90 seconds -- check the "GazeLens API" window for errors.
  pause
  exit /b 1
)

start "" http://localhost:5180
echo  GazeLens is running at http://localhost:5180
timeout /t 4 >nul
endlocal
