@echo off
rem Teste local do CAP: banco SQLite separado, nao toca no Supabase. Pode apagar depois.
cd /d "%~dp0"
set "LOG=%~dp0iniciar_cap.log"
> "%LOG%" echo === inicio %date% %time%
where py >nul 2>&1
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")
if not exist ".venv_teste\Scripts\python.exe" (
  echo === criando ambiente virtual >> "%LOG%"
  %PY% -m venv .venv_teste >> "%LOG%" 2>&1
)
call ".venv_teste\Scripts\activate.bat"
python --version >> "%LOG%" 2>&1
echo === instalando dependencias >> "%LOG%"
python -m pip install -q -r requirements.txt >> "%LOG%" 2>&1
rem libera a porta 8000 se um servidor antigo ficou preso
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8000 " ^| findstr LISTENING') do taskkill /f /pid %%p >nul 2>&1
set "SECRET_KEY=teste-local-nao-usar-em-producao"
set "DJANGO_SETTINGS_MODULE=config.settings.development"
set "DATABASE_URL=sqlite:///local_cap.sqlite3"
set "EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend"
set "CELERY_TASK_ALWAYS_EAGER=true"
echo === check >> "%LOG%"
python manage.py check >> "%LOG%" 2>&1
echo === makemigrations --check >> "%LOG%"
python manage.py makemigrations --check --dry-run >> "%LOG%" 2>&1
echo === migrate >> "%LOG%"
python manage.py migrate >> "%LOG%" 2>&1
echo === seed >> "%LOG%"
python manage.py seed_cap_demo >> "%LOG%" 2>&1
echo === servidor em http://127.0.0.1:8000/ >> "%LOG%"
start "" http://127.0.0.1:8000/
python manage.py runserver 127.0.0.1:8000 >> "%LOG%" 2>&1
pause
