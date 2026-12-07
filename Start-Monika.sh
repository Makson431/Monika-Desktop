#!/bin/sh
set -eu
cd "$(dirname "$0")"
# Finder and some launchers do not inherit the interactive shell's PATH.
export PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"
if ! command -v uv >/dev/null 2>&1; then
    echo 'Установи uv с https://docs.astral.sh/uv/getting-started/installation/ и повтори запуск.' >&2
    exit 1
fi
if [ "$(uname -s)" = Darwin ]; then
    bundle=dist/macos/MonikaDesktop.app
    stamp=build/monika-macos.stamp
    if [ ! -x "$bundle/Contents/MacOS/MonikaDesktop" ] || [ ! -f "$stamp" ] ||
       [ -n "$(find ./*.py MonikaDesktop.spec uv.lock styles.qss pyproject.toml -newer "$stamp" -print | head -n 1)" ] ||
       [ -n "$(find assets models licenses -type f -newer "$stamp" -print | head -n 1)" ]; then
        uv run --locked --python 3.12 --extra build --extra piper pyinstaller --noconfirm --distpath dist/macos MonikaDesktop.spec
        touch "$stamp"
    fi
    exec open "$bundle"
fi
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -n "${DISPLAY:-}" ]; then
    export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"
fi
exec uv run --locked --python 3.12 --extra piper python main.py
