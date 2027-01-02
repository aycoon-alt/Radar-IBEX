@echo off
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto deps
where py >nul 2>nul
if errorlevel 1 (python -m venv .venv) else (py -3 -m venv .venv)
if errorlevel 1 goto failed
:deps
.venv\Scripts\python.exe -c "import flask,zoneinfo;zoneinfo.ZoneInfo('Europe/Madrid')" >nul 2>nul
if errorlevel 1 .venv\Scripts\python.exe -m pip install Flask==3.1.3 tzdata
if errorlevel 1 goto failed
set "RADAR_BACKUP_DIR=%~dp0copias"
.venv\Scripts\python.exe local.py
if errorlevel 1 goto failed
exit /b
:failed
echo Revisa Python 3.12 y la conexion para instalar dependencias.
pause
