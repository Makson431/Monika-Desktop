@echo off
setlocal
pushd "%~dp0" || exit /b 1
uv run --locked --python 3.12 --extra piper python main.py
set "app_result=%errorlevel%"
popd
if not "%app_result%"=="0" pause
exit /b %app_result%
