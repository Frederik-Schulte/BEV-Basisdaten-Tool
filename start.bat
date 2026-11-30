@echo off
REM ==================================================================
REM  BEV Basisdaten-Tool - Start
REM  Beim ersten Start wird ein portables Python (ca. 11 MB) von
REM  python.org in den Unterordner "python" geladen. Danach laeuft das
REM  Tool ohne Installation, auch von USB-Stick oder Netzlaufwerk.
REM ==================================================================
setlocal
cd /d "%~dp0"
title BEV Basisdaten-Tool
set "PYDIR=%~dp0python"
set "PYURL=https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"

if exist "%PYDIR%\python.exe" goto run

echo Portables Python wird einmalig eingerichtet ...
if not exist "%PYDIR%" mkdir "%PYDIR%"
curl.exe -L --fail -o "%PYDIR%\python_embed.zip" "%PYURL%"
if errorlevel 1 goto fallback
tar.exe -xf "%PYDIR%\python_embed.zip" -C "%PYDIR%"
if errorlevel 1 goto fallback
del "%PYDIR%\python_embed.zip"
if exist "%PYDIR%\python.exe" goto run

:fallback
echo.
echo Download von Python fehlgeschlagen - versuche installiertes Python ...
where py >nul 2>nul && (py -3 "%~dp0app\server.py" & goto end)
where python >nul 2>nul && (python "%~dp0app\server.py" & goto end)
echo.
echo FEHLER: Kein Python verfuegbar. Bitte Internetverbindung pruefen
echo oder python-3.12.x-embed-amd64.zip manuell nach "%PYDIR%" entpacken.
pause
goto end

:run
"%PYDIR%\python.exe" "%~dp0app\server.py"
if errorlevel 1 pause

:end
endlocal
