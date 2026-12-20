@echo off
rem Запуск склада двойным щелчком (Windows).
rem Первый запуск: создаёт окружение .venv, ставит зависимости, создаёт .env
rem со случайным SECRET_KEY, создаёт БД и загружает демо-данные.
rem Следующие запуски: сразу стартует сервер и открывает браузер.
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "VENV_PY=.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [1/4] Создаю окружение .venv ...
    py -3 -m venv .venv 2>nul || python -m venv .venv
    if not exist "%VENV_PY%" (
        echo.
        echo Не найден Python. Установите Python 3.11+ с python.org
        echo и при установке отметьте "Add python.exe to PATH".
        pause
        exit /b 1
    )
)

rem Зависимости ставятся заново, только если изменился requirements.txt
fc /b requirements.txt .venv\requirements.installed >nul 2>&1
if errorlevel 1 (
    echo [2/4] Устанавливаю зависимости ...
    "%VENV_PY%" -m pip install --disable-pip-version-check -q -r requirements.txt
    if errorlevel 1 (
        echo.
        echo Не удалось установить зависимости. Проверьте интернет и запустите ещё раз.
        pause
        exit /b 1
    )
    copy /y requirements.txt .venv\requirements.installed >nul
)

if not exist .env (
    echo [3/4] Создаю .env со случайным SECRET_KEY ...
    "%VENV_PY%" -c "import secrets,pathlib; src=pathlib.Path('.env.example').read_text(encoding='utf-8').splitlines(); out=['SECRET_KEY='+secrets.token_hex(32) if l.startswith('SECRET_KEY=') else l for l in src]; pathlib.Path('.env').write_text(chr(10).join(out)+chr(10), encoding='utf-8')"
)

if not exist instance\warehouse.sqlite3 (
    echo [4/4] Создаю базу и загружаю демо-данные ...
    "%VENV_PY%" -m flask --app app init-db
    "%VENV_PY%" -m flask --app app load-demo
) else (
    rem существующая база: только добавить новые колонки, данные не трогаются
    "%VENV_PY%" -m flask --app app init-db >nul
)

echo.
echo Склад запущен: http://127.0.0.1:5000
echo Чтобы остановить, закройте это окно или нажмите Ctrl+C.
echo.
"%VENV_PY%" run.py --open
pause
