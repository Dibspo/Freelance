@echo off
setlocal
cd /d "%~dp0"

where uv >nul 2>nul
if not errorlevel 1 (
    set "UV_PROJECT_ENVIRONMENT=.venv312"
    uv sync --locked --python 3.12 --inexact
    if errorlevel 1 (
        echo Failed to prepare the locked Python environment.
        pause
        exit /b 1
    )
    goto configured
)

if not exist ".venv312\Scripts\python.exe" (
    echo Creating Python 3.12 environment...
    where py >nul 2>nul
    if errorlevel 1 (
        echo Python Launcher was not found. Install Python 3.12 and run start.bat again.
        pause
        exit /b 1
    )
    py -3.12 -m venv .venv312
    if errorlevel 1 (
        echo Failed to create the Python 3.12 environment.
        pause
        exit /b 1
    )
)

".venv312\Scripts\python.exe" -m pip --version >nul 2>nul
if errorlevel 1 (
    echo pip is missing. Restoring it...
    ".venv312\Scripts\python.exe" -m ensurepip --upgrade
    if errorlevel 1 (
        echo Failed to restore pip. Delete .venv312 and run start.bat again.
        pause
        exit /b 1
    )
)

echo Installing dependencies...
".venv312\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo Failed to install dependencies. Check your internet connection.
    pause
    exit /b 1
)

:configured
if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo Created .env from the template. Add the bot token and authorized user IDs to run the Telegram bot.
)

echo Starting Freelance Monitor...
".venv312\Scripts\python.exe" -m app.main
set "app_exit_code=%errorlevel%"
if not "%app_exit_code%"=="0" echo Freelance Monitor exited with an error.
pause
exit /b %app_exit_code%
