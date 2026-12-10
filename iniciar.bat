@echo off
REM Doble clic para arrancar Clip Uploader (necesita uv instalado: tarea T4)
cd /d "%~dp0"
uv run app
pause
