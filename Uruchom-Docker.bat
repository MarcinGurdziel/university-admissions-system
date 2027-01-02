@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title Rekrutacja PK - Docker (Mikroserwisy + Kafka)

set "GATEWAY_URL=http://127.0.0.1:8080"
set "HEALTH_URL=%GATEWAY_URL%/gateway/health"
set "DOCKER_DESKTOP_EXE=C:\Program Files\Docker\Docker\Docker Desktop.exe"
set "INTERACTIVE=1"
set "NO_BROWSER=0"
set "CMD_ARG=%~1"
set "OPT_ARG=%~2"

if /I "%OPT_ARG%"=="--no-browser" set "NO_BROWSER=1"

if not "%CMD_ARG%"=="" (
    set "INTERACTIVE=0"
    if /I "%CMD_ARG%"=="start"   goto :do_start
    if /I "%CMD_ARG%"=="rebuild" goto :do_rebuild
    if /I "%CMD_ARG%"=="status"  goto :do_status
    if /I "%CMD_ARG%"=="stop"    goto :do_stop
    if /I "%CMD_ARG%"=="reset"   goto :do_reset
    echo Nieznany parametr: %CMD_ARG%
    echo Dostepne parametry: start [--no-browser], rebuild [--no-browser], status, stop, reset
    exit /b 2
)

:menu
cls
echo ==================================================================
echo   Rekrutacja PK - Docker (4 mikroserwisy + Apache Kafka + 2x PG17)
echo ==================================================================
echo.
echo   1. Uruchom mikroserwisy i otwórz przeglądarkę
echo   2. Przebuduj obrazy i uruchom (po zmianach w kodzie)
echo   3. Pokaż status kontenerów i zdrowie bramy
echo   4. Zatrzymaj kontenery (zachowaj dane)
echo   5. Zatrzymaj i wyczyść dane demo (świeży start)
echo   0. Wyjdź
echo.
set "CHOICE="
set /p "CHOICE=Wybierz opcję [0-5]: "

if "%CHOICE%"=="1" goto :do_start
if "%CHOICE%"=="2" goto :do_rebuild
if "%CHOICE%"=="3" goto :do_status
if "%CHOICE%"=="4" goto :do_stop
if "%CHOICE%"=="5" goto :do_reset
if "%CHOICE%"=="0" exit /b 0
echo.
echo Nieprawidłowy wybór. Spróbuj ponownie.
call :sleep3
goto :menu

:do_start
echo.
call :ensure_docker
if errorlevel 1 goto :after_error
echo [Docker] Uruchamianie kontenerów (docker compose up -d)...
docker compose up -d
if errorlevel 1 (
    echo.
    echo [BŁĄD] Nie udało się uruchomić kontenerów Docker Compose.
    echo Sprawdź, czy port 8080 nie jest zajęty przez inny proces i czy Docker Desktop działa poprawnie.
    goto :after_error
)
call :wait_health
if errorlevel 1 goto :after_error
call :print_info
if "%NO_BROWSER%"=="0" (
    echo Otwieranie przeglądarki: %GATEWAY_URL%/
    start "" "%GATEWAY_URL%/"
)
goto :after_ok

:do_rebuild
echo.
call :ensure_docker
if errorlevel 1 goto :after_error
echo [Docker] Przebudowa obrazów i uruchamianie (docker compose up --build -d)...
docker compose up --build -d
if errorlevel 1 (
    echo.
    echo [BŁĄD] Nie udało się przebudować lub uruchomić kontenerów Docker Compose.
    echo Sprawdź logi powyżej oraz czy port 8080 nie jest zajęty przez inny proces.
    goto :after_error
)
call :wait_health
if errorlevel 1 goto :after_error
call :print_info
if "%NO_BROWSER%"=="0" (
    echo Otwieranie przeglądarki: %GATEWAY_URL%/
    start "" "%GATEWAY_URL%/"
)
goto :after_ok

:do_status
echo.
call :ensure_docker
if errorlevel 1 goto :after_error
echo [Docker] Status kontenerów:
docker compose ps
echo.
echo [Brama] Odpowiedź z %HEALTH_URL%:
where curl.exe >nul 2>&1
if not errorlevel 1 (
    curl.exe -sS --max-time 5 "%HEALTH_URL%"
    echo.
) else (
    powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 '%HEALTH_URL%').Content } catch { Write-Output 'Brama nie odpowiada.' }"
)
echo.
goto :after_ok

:do_stop
echo.
call :ensure_docker
if errorlevel 1 goto :after_error
echo [Docker] Zatrzymywanie kontenerów (dane w wolumenach zostaną zachowane)...
docker compose down
if errorlevel 1 goto :after_error
echo [OK] Kontenery zostały zatrzymane.
goto :after_ok

:do_reset
echo.
call :ensure_docker
if errorlevel 1 goto :after_error
echo [Docker] Zatrzymywanie kontenerów i usuwanie wolumenów demo (docker compose down -v)...
docker compose down -v
if errorlevel 1 goto :after_error
echo [OK] Kontenery i wolumeny danych demo zostały usunięte.
goto :after_ok

:ensure_docker
where docker >nul 2>&1
if errorlevel 1 (
    echo [BŁĄD] Nie znaleziono polecenia "docker" w PATH.
    echo Zainstaluj Docker Desktop i uruchom ponownie komputer lub terminal.
    exit /b 1
)
docker info >nul 2>&1
if not errorlevel 1 exit /b 0

if exist "%DOCKER_DESKTOP_EXE%" (
    echo [Docker] Docker Desktop nie jest uruchomiony. Uruchamianie automatyczne...
    start "" "%DOCKER_DESKTOP_EXE%"
) else (
    echo [BŁĄD] Silnik Docker nie działa, a nie znaleziono pliku:
    echo        %DOCKER_DESKTOP_EXE%
    echo Uruchom Docker Desktop ręcznie i spróbuj ponownie.
    exit /b 1
)

set /a TRY=0
:wait_docker_loop
set /a TRY+=1
if %TRY% GTR 60 (
    echo [BŁĄD] Przekroczono czas oczekiwania (180 s) na uruchomienie Docker Desktop.
    exit /b 1
)
echo [Docker] Oczekiwanie na gotowość silnika Docker (%TRY%/60)...
call :sleep3
docker info >nul 2>&1
if errorlevel 1 goto :wait_docker_loop
echo [OK] Silnik Docker jest gotowy.
exit /b 0

:wait_health
echo.
echo [Brama] Oczekiwanie na gotowość %HEALTH_URL%...
set /a HTRY=0
:wait_health_loop
set /a HTRY+=1
if %HTRY% GTR 60 (
    echo [BŁĄD] Brama nie zgłosiła statusu "ok" w ciągu 180 s.
    echo Sprawdź status poleceniem: docker compose ps
    echo Oraz logi poleceniem: docker compose logs --tail=50
    exit /b 1
)
call :check_health_once
if not errorlevel 1 (
    echo [OK] Brama API Gateway odpowiada poprawnie.
    exit /b 0
)
echo [Brama] Jeszcze startuje (%HTRY%/60)...
call :sleep3
goto :wait_health_loop

:check_health_once
where curl.exe >nul 2>&1
if errorlevel 1 goto :check_health_ps
curl.exe -fsS --max-time 3 "%HEALTH_URL%" 2>nul | findstr /R /C:"\"status\" *: *\"ok\"" >nul
exit /b

:check_health_ps
powershell -NoProfile -Command "try { $r = Invoke-RestMethod -TimeoutSec 3 '%HEALTH_URL%'; if ($r.status -eq 'ok') { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
exit /b

:print_info
echo.
echo ------------------------------------------------------------------
echo   System Rekrutacja PK działa w Dockerze:
echo     Portal główny : %GATEWAY_URL%/
echo     Zdrowie bramy : %GATEWAY_URL%/gateway/health
echo     Status klienta: %GATEWAY_URL%/client/status
echo.
echo   Przykładowe konta demo:
echo     Komisja : komisja      / DemoPass2027!
echo     Kandydat: kandydat001  / DemoPass2027!
echo ------------------------------------------------------------------
echo.
exit /b 0

:sleep3
ping -n 4 127.0.0.1 >nul
exit /b 0

:after_ok
if "%INTERACTIVE%"=="0" exit /b 0
echo.
pause
goto :menu

:after_error
if "%INTERACTIVE%"=="0" exit /b 1
echo.
pause
goto :menu
