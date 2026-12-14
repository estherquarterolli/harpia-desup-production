@echo off
chcp 65001 >nul
rem Parte 5 da v2 CAP: main + ajustes de 14/12 numa branch NOVA (v2-cap-ajustes).
rem A branch atual (v2-cap-grade-horarios) nao e alterada.
cd /d "%~dp0"
set "LOG=%~dp0v2_parte5.log"
echo === Parte 5 da v2 CAP (%date% %time%) > "%LOG%"

set "GIT=git"
where git >nul 2>&1
if errorlevel 1 (
  for /d %%d in ("%LOCALAPPDATA%\GitHubDesktop\app-*") do if exist "%%d\resources\app\git\cmd\git.exe" set "GIT=%%d\resources\app\git\cmd\git.exe"
)
"%GIT%" --version >> "%LOG%" 2>&1 || (echo *** git nao encontrado. >> "%LOG%" & goto fim)

rem 1) Nada pode estar sem commit (o banco local de teste e ignorado).
"%GIT%" status --porcelain --untracked-files=no 2>&1 | findstr /v /c:"local_cap.sqlite3" > "%TEMP%\v2_status.txt"
for %%A in ("%TEMP%\v2_status.txt") do if %%~zA GTR 0 (
  type "%TEMP%\v2_status.txt" >> "%LOG%"
  echo *** PARADO: ha alteracoes nao commitadas. Nada foi alterado. >> "%LOG%"
  goto fim
)

"%GIT%" branch --show-current > "%TEMP%\v2_branch.txt" 2>&1
set "BRANCH="
set /p BRANCH=<"%TEMP%\v2_branch.txt"
echo === branch atual: %BRANCH% >> "%LOG%"
if /i "%BRANCH%"=="v2-cap-ajustes" (
  echo *** Voce ja esta na branch v2-cap-ajustes: a parte 5 ja foi aplicada. >> "%LOG%"
  goto fim
)

rem 2) Traz os commits do pacote para a branch nova.
echo === git fetch do pacote >> "%LOG%"
"%GIT%" fetch "%~dp0v2-cap-parte5.bundle" +v2-cap-ajustes:v2-cap-ajustes >> "%LOG%" 2>&1 || goto erro

rem 3) Confere se a v2-cap-grade-horarios esta igual a base usada (partes 1 a 4).
"%GIT%" diff --quiet v2-cap-grade-horarios "v2-cap-ajustes~4" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo *** PARADO: a v2-cap-grade-horarios tem mudancas que nao estao no pacote: >> "%LOG%"
  "%GIT%" diff --stat v2-cap-grade-horarios "v2-cap-ajustes~4" >> "%LOG%" 2>&1
  "%GIT%" branch -D v2-cap-ajustes >> "%LOG%" 2>&1
  echo Nada foi alterado. Envie este log para gerar o pacote de novo. >> "%LOG%"
  goto fim
)

rem 4) Muda para a branch nova.
echo === git checkout v2-cap-ajustes >> "%LOG%"
"%GIT%" checkout v2-cap-ajustes >> "%LOG%" 2>&1 || goto erro
echo. >> "%LOG%"
"%GIT%" log --oneline -6 >> "%LOG%" 2>&1
echo. >> "%LOG%"
echo *** OK: parte 5 aplicada na branch v2-cap-ajustes. >> "%LOG%"
echo     Rode project_root\_iniciar_cap.bat (aplica as migracoes novas) para ver no localhost. >> "%LOG%"
echo     Para subir ao GitHub: GitHub Desktop, branch v2-cap-ajustes, Publish branch. >> "%LOG%"
goto fim

:erro
echo *** FALHOU no passo acima. >> "%LOG%"

:fim
type "%LOG%"
echo.
pause
