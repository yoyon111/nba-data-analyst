@echo off
setlocal

cd /d "%~dp0"

set "PYTHON_CMD="
if exist ".venv\Scripts\python.exe" set "PYTHON_CMD=.venv\Scripts\python.exe"
if not defined PYTHON_CMD if exist "venv\Scripts\python.exe" set "PYTHON_CMD=venv\Scripts\python.exe"
if not defined PYTHON_CMD for /f "delims=" %%P in ('where python.exe 2^>nul') do if not defined PYTHON_CMD set "PYTHON_CMD=%%P"
if not defined PYTHON_CMD for /f "delims=" %%P in ('where py.exe 2^>nul') do if not defined PYTHON_CMD set "PYTHON_CMD=%%P"

if not defined PYTHON_CMD (
  echo Could not find Python automatically.
  echo Put your virtual environment at ".venv" or "venv" in this folder, or install Python on PATH.
  pause
  exit /b 1
)

set "TARGET_URL=http://127.0.0.1:8010"
set "CHROME_EXE="
set "CHROME_PROFILE_DIR=%~dp0.chrome-profile"
set "SERVER_LOG=%~dp0server.log"
if exist "C:\Program Files\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=C:\Program Files\Google\Chrome\Application\chrome.exe"
if not defined CHROME_EXE if exist "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"

curl -s -X POST -H "X-NBA-Shutdown: local-launcher" "%TARGET_URL%/shutdown" >nul 2>nul
timeout /t 1 /nobreak >nul

echo Starting NBA Sequential Chat server...
echo Log file: %SERVER_LOG%
start "NBA Sequential Chat Server" cmd /k ""%PYTHON_CMD%" -m uvicorn nba_chat_app_clean:app --host 127.0.0.1 --port 8010 1>>"%SERVER_LOG%" 2>>&1"
timeout /t 3 /nobreak >nul

:launch_with_chrome
if defined CHROME_EXE (
  start "" "%CHROME_EXE%" --start-maximized --app="%TARGET_URL%" --user-data-dir="%CHROME_PROFILE_DIR%"
) else (
  start "" "%TARGET_URL%"
)

echo.
echo If the app does not load, check:
echo   %SERVER_LOG%
pause
