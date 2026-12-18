@echo off
REM Launcher aplikacji Rekrutacja PK dla systemu Windows (pakiet przenosny lub lokalne .venv).
cd /d "%~dp0"
REM Kolejnosc wykrywania: gotowy plik RekrutacjaPK.exe, nadrzedne .venv, lokalne .venv.
if exist "RekrutacjaPK.exe" (
  start "" "RekrutacjaPK.exe"
) else if exist "..\.venv\Scripts\pythonw.exe" (
  start "" "..\.venv\Scripts\pythonw.exe" "start.py"
) else if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" "start.py"
) else (
  echo Brak srodowiska. Uzyj gotowego pakietu przenosnego lub instrukcji README.md.
  pause
)
