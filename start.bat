@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv312\Scripts\python.exe" (
    echo Создаю окружение Python 3.12...
    where py >nul 2>nul
    if errorlevel 1 (
        echo Не найден Python Launcher. Установите Python 3.12 и запустите start.bat снова.
        pause
        exit /b 1
    )
    py -3.12 -m venv .venv312
    if errorlevel 1 (
        echo Не удалось создать окружение Python 3.12.
        pause
        exit /b 1
    )
)

echo Проверяю и устанавливаю зависимости...
".venv312\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Не удалось установить зависимости. Проверьте подключение к интернету.
    pause
    exit /b 1
)

if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo Создан файл .env из шаблона. Для Telegram-бота добавьте токен и ID пользователя.
)

echo Запускаю Freelance Monitor...
".venv312\Scripts\python.exe" -m app.main
if errorlevel 1 echo Приложение завершилось с ошибкой.
pause
