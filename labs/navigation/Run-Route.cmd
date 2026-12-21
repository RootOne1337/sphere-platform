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
set "XDG_CACHE_HOME=%LOCALAPPDATA%"
set "PYOPENCL_CACHE_DIR=%LOCALAPPDATA%\cl"
set "CUDA_CACHE_PATH=%LOCALAPPDATA%\cuda"
set "PYTHONUTF8=1"
if "%~1"=="" (
  echo Run-Route group missions-file.json [--drive]
  echo Example: Run-Route sample01 demo-v1.json
  pause
  exit /b 2
)
"%~dp0runtime\python.exe" -B -u "%~dp0Stand\Field\sa_series.py" %*
exit /b %errorlevel%
