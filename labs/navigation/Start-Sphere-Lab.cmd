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
set "TORCH_HOME=%LOCALAPPDATA%\torch"
set "NUMBA_CACHE_DIR=%LOCALAPPDATA%\numba"
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONIOENCODING=utf-8"
set "PLAYWRIGHT_BROWSERS_PATH=%LOCALAPPDATA%\browser"
set "OMP_NUM_THREADS=2"
set "OPENBLAS_NUM_THREADS=2"
set "MKL_NUM_THREADS=2"
"%~dp0runtime\python.exe" -B -u "%~dp0Stand\start_lab.py" %*
if errorlevel 1 pause
