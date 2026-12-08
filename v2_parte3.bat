@echo off
chcp 65001 >nul
rem Aplica a parte 3 da v2 CAP na branch v2-cap-grade-horarios.
cd /d "%~dp0"
set "LOG=%~dp0v2_parte3.log"
echo === Parte 3 da v2 CAP (%date% %time%) > "%LOG%"
set "GIT=git"
where git >nul 2>&1
if errorlevel 1 (
  for /d %%d in ("%LOCALAPPDATA%\GitHubDesktop\app-*") do if exist "%%d\resources\app\git\cmd\git.exe" set "GIT=%%d\resources\app\git\cmd\git.exe"
)
"%GIT%" status --porcelain --untracked-files=no > "%TEMP%\v2_status.txt" 2>&1
for %%A in ("%TEMP%\v2_status.txt") do if %%~zA GTR 0 (
  type "%TEMP%\v2_status.txt" >> "%LOG%"
  echo *** PARADO: ha alteracoes nao commitadas. Nada foi alterado. >> "%LOG%"
  goto fim
)
"%GIT%" checkout v2-cap-grade-horarios >> "%LOG%" 2>&1 || goto erro
"%GIT%" -c user.name="Esther Quarterolli" -c user.email="115496105+estherquarterolli@users.noreply.github.com" am -3 "%~dp0v2-cap-parte3.patch" >> "%LOG%" 2>&1 || (
  "%GIT%" am --abort >> "%LOG%" 2>&1
  goto erro
)
"%GIT%" log --oneline -3 >> "%LOG%" 2>&1
echo *** OK: parte 3 aplicada. Rode project_root\_iniciar_cap.bat para ver no localhost. >> "%LOG%"
goto fim
:erro
echo *** FALHOU no passo acima. >> "%LOG%"
:fim
type "%LOG%"
echo.
pause
