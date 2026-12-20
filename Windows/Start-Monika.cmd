@echo off
setlocal
if exist "%~dp0MonikaDesktop\MonikaDesktop.exe" (
    "%~dp0MonikaDesktop\MonikaDesktop.exe" %*
    exit /b
)
pushd "%~dp0.." || exit /b 1
where uv >nul 2>&1
if not errorlevel 1 (
    uv run --locked --python 3.12 --extra piper python main.py %*
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py %*
) else (
    echo Install uv or download the portable Windows build from GitHub Releases.
    popd
    pause
    exit /b 1
)
set "app_result=%errorlevel%"
popd
if not "%app_result%"=="0" pause
exit /b %app_result%
