@echo off
setlocal
if exist "%~dp0MonikaDesktop\MonikaDesktop.exe" (
    "%~dp0MonikaDesktop\MonikaDesktop.exe" %*
    exit /b
)
pushd "%~dp0.." || exit /b 1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py %*
) else (
    uv run --locked --python 3.12 --extra piper python main.py %*
)
set "app_result=%errorlevel%"
popd
if not "%app_result%"=="0" pause
exit /b %app_result%
