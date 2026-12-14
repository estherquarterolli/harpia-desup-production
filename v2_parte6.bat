@echo off
chcp 65001 >nul
rem Parte 6 da v2 CAP: mais dados de demonstracao (seed_cap_demo), na branch v2-cap-ajustes.
cd /d "%~dp0"
set "LOG=%~dp0v2_parte6.log"
echo === Parte 6 da v2 CAP (%date% %time%) > "%LOG%"

set "GIT=git"
where git >nul 2>&1
if errorlevel 1 (
  for /d %%d in ("%LOCALAPPDATA%\GitHubDesktop\app-*") do if exist "%%d\resources\app\git\cmd\git.exe" set "GIT=%%d\resources\app\git\cmd\git.exe"
)
"%GIT%" --version >> "%LOG%" 2>&1 || (echo *** git nao encontrado. >> "%LOG%" & goto fim)
set IDENT=-c user.name="Esther Quarterolli" -c user.email="115496105+estherquarterolli@users.noreply.github.com"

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
if /i not "%BRANCH%"=="v2-cap-ajustes" (
  echo *** PARADO: abra a branch v2-cap-ajustes antes de rodar. Nada foi alterado. >> "%LOG%"
  goto fim
)

echo === git fetch do pacote >> "%LOG%"
"%GIT%" fetch "%~dp0v2-cap-parte6.bundle" +v2-cap-dados:v2-cap-pacote6 >> "%LOG%" 2>&1 || goto erro
echo === git merge >> "%LOG%"
"%GIT%" %IDENT% merge --no-edit v2-cap-pacote6 >> "%LOG%" 2>&1 || (
  "%GIT%" merge --abort >> "%LOG%" 2>&1
  "%GIT%" branch -D v2-cap-pacote6 >> "%LOG%" 2>&1
  goto erro
)
"%GIT%" branch -D v2-cap-pacote6 >> "%LOG%" 2>&1
echo. >> "%LOG%"
"%GIT%" log --oneline -3 >> "%LOG%" 2>&1
echo. >> "%LOG%"
echo *** OK: parte 6 aplicada. Rode project_root\_iniciar_cap.bat: ele cria os dados novos. >> "%LOG%"
goto fim

:erro
echo *** FALHOU no passo acima. Nada foi alterado. >> "%LOG%"

:fim
type "%LOG%"
echo.
pause
