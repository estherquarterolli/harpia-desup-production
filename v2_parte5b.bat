@echo off
chcp 65001 >nul
rem Parte 5 (b) da v2 CAP: cria a branch v2-cap-ajustes a partir da sua branch atual
rem e junta nela a main + ajustes de 14/12. A v2-cap-grade-horarios nao e alterada.
cd /d "%~dp0"
set "LOG=%~dp0v2_parte5b.log"
echo === Parte 5b da v2 CAP (%date% %time%) > "%LOG%"

set "GIT=git"
where git >nul 2>&1
if errorlevel 1 (
  for /d %%d in ("%LOCALAPPDATA%\GitHubDesktop\app-*") do if exist "%%d\resources\app\git\cmd\git.exe" set "GIT=%%d\resources\app\git\cmd\git.exe"
)
"%GIT%" --version >> "%LOG%" 2>&1 || (echo *** git nao encontrado. >> "%LOG%" & goto fim)
set IDENT=-c user.name="Esther Quarterolli" -c user.email="115496105+estherquarterolli@users.noreply.github.com"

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
if /i not "%BRANCH%"=="v2-cap-grade-horarios" (
  echo *** PARADO: abra a branch v2-cap-grade-horarios antes de rodar. Nada foi alterado. >> "%LOG%"
  goto fim
)
"%GIT%" show-ref --verify --quiet refs/heads/v2-cap-ajustes
if not errorlevel 1 (
  echo *** A branch v2-cap-ajustes ja existe: a parte 5 ja foi aplicada. >> "%LOG%"
  goto fim
)

rem 2) Traz os commits do pacote para uma branch temporaria.
echo === git fetch do pacote >> "%LOG%"
"%GIT%" fetch "%~dp0v2-cap-parte5.bundle" +v2-cap-ajustes:v2-cap-pacote5 >> "%LOG%" 2>&1 || goto erro

rem 3) Confere o codigo: so podem diferir o banco de teste e os arquivos do pacote.
"%GIT%" diff --quiet v2-cap-grade-horarios v2-cap-pacote5~4 -- . ":(exclude)project_root/local_cap.sqlite3" ":(exclude)v2-cap-parte5.bundle" ":(exclude)v2_parte5.bat" ":(exclude)v2_parte5b.bat" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo *** PARADO: a v2-cap-grade-horarios tem mudancas de codigo que nao estao no pacote: >> "%LOG%"
  "%GIT%" diff --stat v2-cap-grade-horarios v2-cap-pacote5~4 >> "%LOG%" 2>&1
  "%GIT%" branch -D v2-cap-pacote5 >> "%LOG%" 2>&1
  echo Nada foi alterado. Envie este log. >> "%LOG%"
  goto fim
)

rem 4) Branch nova a partir da atual + merge do pacote (mantem seus commits).
echo === git checkout -b v2-cap-ajustes >> "%LOG%"
"%GIT%" checkout -b v2-cap-ajustes >> "%LOG%" 2>&1 || goto erro
echo === git merge do pacote >> "%LOG%"
"%GIT%" %IDENT% merge --no-edit -X theirs -m "v2 CAP: main + ajustes de 14/12 (turmas, turno, eixos, grade alternativa, justificativas)" v2-cap-pacote5 >> "%LOG%" 2>&1 || (
  "%GIT%" merge --abort >> "%LOG%" 2>&1
  "%GIT%" checkout v2-cap-grade-horarios >> "%LOG%" 2>&1
  "%GIT%" branch -D v2-cap-ajustes >> "%LOG%" 2>&1
  goto erro
)
rem 5) Confere o resultado: codigo igual ao do pacote (so os seus arquivos de teste diferem).
"%GIT%" diff --quiet HEAD v2-cap-pacote5 -- . ":(exclude)project_root/local_cap.sqlite3" ":(exclude)v2-cap-parte5.bundle" ":(exclude)v2_parte5.bat" ":(exclude)v2_parte5b.bat" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo *** PARADO: o resultado ficou diferente do pacote. Desfazendo. >> "%LOG%"
  "%GIT%" diff --stat HEAD v2-cap-pacote5 >> "%LOG%" 2>&1
  "%GIT%" checkout v2-cap-grade-horarios >> "%LOG%" 2>&1
  "%GIT%" branch -D v2-cap-ajustes v2-cap-pacote5 >> "%LOG%" 2>&1
  goto fim
)
"%GIT%" branch -D v2-cap-pacote5 >> "%LOG%" 2>&1
echo. >> "%LOG%"
"%GIT%" log --oneline -6 >> "%LOG%" 2>&1
echo. >> "%LOG%"
echo *** OK: parte 5 aplicada na branch v2-cap-ajustes. >> "%LOG%"
echo     Rode project_root\_iniciar_cap.bat (aplica as migracoes novas) para ver no localhost. >> "%LOG%"
echo     Para subir ao GitHub: GitHub Desktop, branch v2-cap-ajustes, Publish branch. >> "%LOG%"
goto fim

:erro
echo *** FALHOU no passo acima. Nada foi alterado na v2-cap-grade-horarios. >> "%LOG%"

:fim
type "%LOG%"
echo.
pause
