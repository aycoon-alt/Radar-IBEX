@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Abre primero Iniciar_Windows.bat en la carpeta de IBEX Radar 3.0.
  pause
  exit /b 1
)
.venv\Scripts\python.exe importar_local.py %*
pause
