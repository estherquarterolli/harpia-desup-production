@echo off
rem Teste local do CAP + Horarios: banco SQLite separado, nao toca no Supabase. Pode apagar depois.
cd /d "%~dp0"

rem 1) Encerra servidores antigos deste ambiente (eles seguram o arquivo de log aberto e a porta 8000).
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.ExecutablePath -like '*.venv_teste*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>&1
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8000 " ^| findstr LISTENING') do taskkill /f /t /pid %%p >nul 2>&1
timeout /t 2 /nobreak >nul

rem 2) Prepara o ambiente.
where py >nul 2>&1
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")
if not exist ".venv_teste\Scripts\python.exe" (
  echo Criando ambiente virtual...
  %PY% -m venv .venv_teste
)
call ".venv_teste\Scripts\activate.bat"
echo Instalando dependencias...
python -m pip install -q -r requirements.txt
set "SECRET_KEY=teste-local-nao-usar-em-producao"
set "DJANGO_SETTINGS_MODULE=config.settings.development"
set "DATABASE_URL=sqlite:///local_cap.sqlite3"
set "EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend"
set "CELERY_TASK_ALWAYS_EAGER=true"

rem 3) Verificacoes, migracoes e dados de demonstracao (a saida aparece nesta janela).
echo.
echo === check
python manage.py check
if errorlevel 1 goto erro
echo.
echo === migrate (aplica tambem a migracao nova de horarios)
python manage.py migrate --noinput
if errorlevel 1 goto erro
echo.
echo === seed
python manage.py seed_cap_demo
if errorlevel 1 goto erro

rem 4) Servidor (log em arquivo novo a cada execucao).
set "LOG=%~dp0iniciar_cap_servidor.log"
echo.
echo === Servidor em http://127.0.0.1:8000/  (feche esta janela para parar)
start "" http://127.0.0.1:8000/
python manage.py runserver 127.0.0.1:8000 --noreload > "%LOG%" 2>&1
pause
exit /b 0

:erro
echo.
echo *** Falhou. Copie o texto acima e envie para o suporte. ***
pause
exit /b 1
