@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ===============================================
echo  ChipeoClip - Motor en tu PC (YouTube)
echo ===============================================
echo.

REM --- 1. Python ---
set PY=python
%PY% --version >nul 2>&1
if errorlevel 1 set PY=py
%PY% --version >nul 2>&1
if errorlevel 1 (
  echo NO SE ENCONTRO PYTHON. Instalalo de python.org
  echo y marca la casilla "Add python.exe to PATH".
  pause
  exit /b 1
)
echo Python OK:
%PY% --version
REM La carpeta Scripts de Python a veces no queda en el PATH:
%PY% -c "import sysconfig; print(sysconfig.get_path('scripts'))" > "%TEMP%\ccscripts.txt"
set /p CCSCRIPTS=<"%TEMP%\ccscripts.txt"
if defined CCSCRIPTS set "PATH=%CCSCRIPTS%;%PATH%"

REM --- 2. ffmpeg portable ---
if not exist "ffmpeg\bin\ffmpeg.exe" (
  echo Bajando ffmpeg...
  curl -L -o ffmpeg.zip "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
  if not exist ffmpeg.zip (
    echo No se pudo bajar ffmpeg. Revisa el internet.
    pause
    exit /b 1
  )
  powershell -NoProfile -Command "Expand-Archive -Path 'ffmpeg.zip' -DestinationPath 'ffmpeg-tmp' -Force"
  mkdir ffmpeg\bin 2>nul
  for /d %%D in (ffmpeg-tmp\ffmpeg-*-essentials_build) do xcopy "%%D\bin\*" "ffmpeg\bin" /E /Y >nul
  del ffmpeg.zip
  rmdir /S /Q ffmpeg-tmp
)
set "PATH=%~dp0ffmpeg\bin;%PATH%"
ffmpeg -version >nul 2>&1
if errorlevel 1 (
  echo ffmpeg no quedo bien. Borra la carpeta ffmpeg y corre de nuevo.
  pause
  exit /b 1
)
echo ffmpeg OK

REM --- 3b. Node.js (para el PO token de YouTube) ---
node --version >nul 2>&1
if errorlevel 1 (
  echo FALTA NODE.JS. YouTube ahora lo pide para bajar videos.
  echo Bajalo de https://nodejs.org/ y dale al boton verde LTS,
  echo instalalo, y vuelve a correr este archivo.
  pause
  exit /b 1
)
echo Node OK:
node --version

REM --- 3. Herramientas de Python ---
echo Instalando yt-dlp y OpenCV (solo la primera vez)...
%PY% -m pip install -q --disable-pip-version-check yt-dlp opencv-python
yt-dlp --version >nul 2>&1
if errorlevel 1 (
  echo yt-dlp no se instalo. Revisa el internet.
  pause
  exit /b 1
)
echo yt-dlp OK
REM v18: faster-whisper para los subtitulos quemados.
REM Si falla, el clip sale sin subtitulos, no se rompe nada.
%PY% -m pip install -q --disable-pip-version-check faster-whisper

REM --- 4. Cookies (aviso, no obligatorio) ---
if not exist "cookies.txt" (
  echo.
  echo AVISO: no hay cookies.txt en esta carpeta.
  echo Sin cookies YouTube puede pedir verificar que no eres un bot.
  echo Si falla, copia aqui el cookies.txt de la extension.
  echo.
)

REM --- 5. gh (para subir los clips) ---
set "PATH=C:\Program Files\GitHub CLI;%LOCALAPPDATA%\Microsoft\WindowsApps;%PATH%"
gh --version >nul 2>&1
if errorlevel 1 (
  echo Instalando gh para subir los clips...
  winget install --id GitHub.cli -e --accept-source-agreements --accept-package-agreements
  set "PATH=C:\Program Files\GitHub CLI;%LOCALAPPDATA%\Microsoft\WindowsApps;%PATH%"
)
gh --version >nul 2>&1
if errorlevel 1 (
  echo No se pudo instalar gh. Bajalo de https://cli.github.com/
  echo instalalo, y vuelve a correr este archivo.
  pause
  exit /b 1
)
gh auth status >nul 2>&1
if errorlevel 1 (
  echo.
  echo Conecta tu cuenta de GitHub, solo la primera vez...
  gh auth login --web -h github.com -p https --scopes repo,workflow
)

REM --- 6. El link ---
echo.
set /p URL="Pega el link de YouTube y dale Enter: "
if "%URL%"=="" (
  echo No pegaste ningun link.
  pause
  exit /b 1
)

REM --- 7. Trabajo ---
for /f %%J in ('powershell -NoProfile -Command "[Convert]::ToString([int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()),36)"') do set JOB=%%J
echo {"clips":3,"intervalo":5,"durmin":30,"durmax":90,"formato":"vertical"} > cfg.json
echo.
echo Trabajo: %JOB%
echo Bajando y cortando... esto tarda unos minutos.
echo.
%PY% motor_nube.py "%URL%" cfg.json "salida\%JOB%"
if errorlevel 1 (
  echo.
  echo EL MOTOR FALLO. Copia lo que salio arriba y mandamelo.
  pause
  exit /b 1
)

REM --- 8. Subir ---
echo.
echo Subiendo los clips...
gh release view "nube-%JOB%" --repo chipeoclip/chipeo-clip >nul 2>&1
if errorlevel 1 (
  gh release create "nube-%JOB%" "salida\%JOB%\resultado.json" "salida\%JOB%\*.mp4" "salida\%JOB%\*.jpg" --repo chipeoclip/chipeo-clip --title "Clips %JOB%" --notes "Clips automaticos hechos en la PC de ChipeoClip"
) else (
  gh release upload "nube-%JOB%" "salida\%JOB%\resultado.json" "salida\%JOB%\*.mp4" "salida\%JOB%\*.jpg" --repo chipeoclip/chipeo-clip --clobber
)
if errorlevel 1 (
  echo No se pudo subir. Los clips quedaron en salida\%JOB%
  pause
  exit /b 1
)
echo.
echo ===============================================
echo  LISTO. Los clips estan aqui:
echo  https://github.com/chipeoclip/chipeo-clip/releases/tag/nube-%JOB%
echo ===============================================
pause
