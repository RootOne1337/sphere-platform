@echo off
setlocal
if /I not "%~dp0"=="H:\Sphere-Navigation\" exit /b 1
cd /d "%~dp0"
set "TEMP=%~dp0temp"
set "TMP=%TEMP%"
set "TMPDIR=%TEMP%"
set "HOME=%~dp0"
set "USERPROFILE=%~dp0"
set "LOCALAPPDATA=%~dp0cache"
set "APPDATA=%LOCALAPPDATA%"
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
"%~dp0runtime\python.exe" -B "%~dp0Stand\catalog.py" %*
if errorlevel 1 exit /b 1
