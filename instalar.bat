@echo off
REM Instala lo que necesita Clip Uploader: uv, FFmpeg y cloudflared.
REM Se puede ejecutar mas de una vez: saltea lo que ya esta y no toca tus claves ni tus datos.
setlocal
cd /d "%~dp0"
echo.
echo  === Instalador de Clip Uploader ===
echo.

if not exist "pyproject.toml" (
  echo  No encuentro los archivos de la app.
  echo  Si abriste el ZIP sin descomprimir: clic derecho en el ZIP, "Extraer todo",
  echo  y ejecuta instalar.bat desde la carpeta nueva.
  goto :fail
)

call :reload_path
call :need uv astral-sh.uv || goto :fail
call :need ffprobe Gyan.FFmpeg || goto :fail
call :need cloudflared Cloudflare.cloudflared || goto :fail

echo.
echo  Preparando la app (la primera vez baja Python y tarda unos minutos)...
uv sync
if errorlevel 1 (
  echo.
  echo  No se pudo preparar la app. Revisa tu conexion a internet y volve a ejecutar instalar.bat.
  goto :fail
)

echo.
echo  Listo. Para abrir la app: doble clic en iniciar.bat
echo.
if not defined NO_PAUSE pause
exit /b 0

:fail
echo.
if not defined NO_PAUSE pause
exit /b 1

REM --- :need programa paquete: lo instala con winget si no esta ---
:need
where %1 >nul 2>nul
if not errorlevel 1 (
  echo  [OK] %1 ya esta instalado.
  exit /b 0
)
where winget >nul 2>nul
if errorlevel 1 (
  echo  No encuentro winget, el instalador de programas de Windows.
  echo  Instala "Instalador de aplicacion" desde https://aka.ms/getwinget y volve a ejecutar instalar.bat.
  exit /b 1
)
echo  Instalando %1 (puede pedirte permiso de administrador)...
winget install --id %2 -e --source winget --accept-source-agreements --accept-package-agreements
call :reload_path
where %1 >nul 2>nul
if not errorlevel 1 (
  echo  [OK] %1 instalado.
  exit /b 0
)
echo  No se pudo instalar %1. Lee el mensaje de arriba, o reinicia la PC y volve a ejecutar instalar.bat.
exit /b 1

REM --- un programa recien instalado no se ve hasta volver a leer el PATH de Windows ---
:reload_path
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')"`) do set "PATH=%%P"
exit /b 0
