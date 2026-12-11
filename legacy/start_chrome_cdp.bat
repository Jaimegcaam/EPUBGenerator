@echo off
setlocal

set "PROJECT_DIR=%~dp0"
set "VENV_PYTHON=%PROJECT_DIR%.venv\Scripts\python.exe"

if not exist "%VENV_PYTHON%" (
    echo [ERROR] Python virtual environment was not found:
    echo         %VENV_PYTHON%
    echo.
    echo Create the environment and install requirements before starting.
    pause
    exit /b 1
)

cd /d "%PROJECT_DIR%"

echo ========================================
echo   WebNovelCrawler - Starting
echo ========================================
echo.

REM Start backend with the project's virtual environment. -u keeps log lines visible immediately.
start "WebNovelCrawler Server" /min /d "%PROJECT_DIR%" "%VENV_PYTHON%" -u "%PROJECT_DIR%server.py"
echo [OK] Backend started with project venv on http://localhost:5000
echo.

REM Use a dedicated profile so the user's normal Edge windows stay untouched.
set "CDP_PORT=9222"
set "CDP_PROFILE=%LOCALAPPDATA%\WebNovelCrawler\edge-cdp-profile"
set "EDGE_EXE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"

if not exist "%EDGE_EXE%" set "EDGE_EXE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if not exist "%EDGE_EXE%" (
    echo [ERROR] Microsoft Edge was not found. Update EDGE_EXE in this script.
    pause
    exit /b 1
)

if not exist "%CDP_PROFILE%" mkdir "%CDP_PROFILE%"

REM If this endpoint is already running, reuse it instead of starting or closing Edge.
curl.exe --silent --fail http://127.0.0.1:%CDP_PORT%/json/version >nul 2>&1
if not errorlevel 1 goto cdp_ready

REM Do not kill or reuse the user's normal Edge profile.
echo Starting separate WebNovelCrawler CDP Edge window (port %CDP_PORT%)...
start "WebNovelCrawler CDP Edge" "%EDGE_EXE%" --remote-debugging-address=127.0.0.1 --remote-debugging-port=%CDP_PORT% --user-data-dir="%CDP_PROFILE%" --new-window "%~dp0cdp_browser_home.html"
timeout /t 3 /nobreak >nul

curl.exe --silent --fail http://127.0.0.1:%CDP_PORT%/json/version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Edge CDP failed to start on port %CDP_PORT%!
    pause
    exit /b 1
)

:cdp_ready
echo [OK] Edge CDP is running on port %CDP_PORT%.
echo [INFO] Your normal Edge windows were not closed.

echo.
echo ========================================
echo   Ready!
echo ========================================
echo.
echo 1. Open target website in Edge (solve Cloudflare if needed)
echo 2. In extension, enter CDP URL: http://127.0.0.1:9222
echo 3. Click Start Crawl
echo.
echo Press any key to close this window...
pause >nul
