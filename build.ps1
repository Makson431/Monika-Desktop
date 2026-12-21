param([switch]$Piper)
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    # Ставим зафиксированные версии библиотек и PyInstaller в .venv проекта.
    $buildArgs = @("sync", "--locked", "--python", "3.12", "--extra", "build")
    if ($Piper) { $buildArgs += @("--extra", "piper") }
    & uv @buildArgs
    if ($LASTEXITCODE -ne 0) { throw "Не удалось установить зависимости сборки." }

    # Проверяем приложение до упаковки. У тестов своя временная база данных.
    & uv run --no-sync python -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { throw "Проверки не прошли. Сборка остановлена." }

    & uv run --no-sync python voice_pack.py
    if ($LASTEXITCODE -ne 0) { throw "Не удалось подготовить голос Моники." }

    # PyInstaller создаёт EXE и папку с Qt, кодеками, спрайтами и лицензиями.
    & uv run --no-sync pyinstaller MonikaDesktop.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller не завершил сборку." }
    Write-Host "Готово. Запуск: dist\MonikaDesktop\MonikaDesktop.exe"
}
finally {
    Pop-Location
}

