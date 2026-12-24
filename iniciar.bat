@echo off
REM Doble clic para arrancar Clip Uploader (la primera vez, ejecuta antes instalar.bat)
cd /d "%~dp0"
where uv >nul 2>nul && where ffprobe >nul 2>nul && where cloudflared >nul 2>nul && goto :run
REM Falta algo: puede estar recien instalado, asi que se vuelve a leer el PATH de Windows.
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')"`) do set "PATH=%%P"
where uv >nul 2>nul && goto :run
echo.
echo  Falta instalar uv. Ejecuta primero instalar.bat (doble clic) y despues volve a abrir este archivo.
echo.
pause
exit /b 1

:run
uv run app
pause
