@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "LOG=%~dp0seed_cap.log"
call .venv_teste\Scripts\activate.bat
set SECRET_KEY=teste-local-nao-usar-em-producao
set DJANGO_SETTINGS_MODULE=config.settings.development
set DATABASE_URL=sqlite:///local_cap.sqlite3
set EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
set CELERY_TASK_ALWAYS_EAGER=true
python manage.py migrate --noinput > "%LOG%" 2>&1
python manage.py seed_cap_demo >> "%LOG%" 2>&1
type "%LOG%"
echo.
echo Pronto. Pode fechar esta janela.
pause
