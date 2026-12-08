@echo off
chcp 65001 >nul
rem Aplica a v2 CAP: checkout V2-esboçosdaesther, pull, nova branch v2-cap-grade-horarios e git am do patch.
cd /d "%~dp0"
set "LOG=%~dp0v2_aplicar.log"
echo === Aplicando a v2 CAP (%date% %time%) > "%LOG%"

rem git do PATH ou o que vem com o GitHub Desktop
set "GIT=git"
where git >nul 2>&1
if errorlevel 1 (
  for /d %%d in ("%LOCALAPPDATA%\GitHubDesktop\app-*") do if exist "%%d\resources\app\git\cmd\git.exe" set "GIT=%%d\resources\app\git\cmd\git.exe"
)
"%GIT%" --version >> "%LOG%" 2>&1 || (echo *** git nao encontrado. >> "%LOG%" & goto fim)

echo. >> "%LOG%"
echo === branch atual >> "%LOG%"
"%GIT%" branch --show-current >> "%LOG%" 2>&1
echo === alteracoes nao commitadas (arquivos versionados) >> "%LOG%"
"%GIT%" status --porcelain --untracked-files=no >> "%LOG%" 2>&1
"%GIT%" status --porcelain --untracked-files=no > "%TEMP%\v2_status.txt" 2>&1
for %%A in ("%TEMP%\v2_status.txt") do if %%~zA GTR 0 (
  echo *** PARADO: ha alteracoes nao commitadas na branch atual. Nada foi alterado. >> "%LOG%"
  goto fim
)

set "EMAIL="
"%GIT%" config user.email > "%TEMP%\v2_email.txt" 2>nul
set /p EMAIL=<"%TEMP%\v2_email.txt"
set "IDENT="
if "%EMAIL%"=="" set IDENT=-c user.name="Esther Quarterolli" -c user.email="115496105+estherquarterolli@users.noreply.github.com"

echo. >> "%LOG%"
echo === git checkout V2-esboçosdaesther >> "%LOG%"
"%GIT%" checkout V2-esboçosdaesther >> "%LOG%" 2>&1 || goto erro
echo === git pull >> "%LOG%"
"%GIT%" pull >> "%LOG%" 2>&1 || goto erro
echo === git checkout -b v2-cap-grade-horarios >> "%LOG%"
"%GIT%" checkout -b v2-cap-grade-horarios >> "%LOG%" 2>&1 || goto erro
echo === git am >> "%LOG%"
"%GIT%" %IDENT% am -3 "%~dp0v2-cap-grade-horarios.patch" >> "%LOG%" 2>&1 || (
  "%GIT%" am --abort >> "%LOG%" 2>&1
  goto erro
)
echo. >> "%LOG%"
"%GIT%" log --oneline -3 >> "%LOG%" 2>&1
echo *** OK: v2 aplicada na branch v2-cap-grade-horarios. >> "%LOG%"
goto fim

:erro
echo *** FALHOU no passo acima. >> "%LOG%"

:fim
type "%LOG%"
echo.
pause
