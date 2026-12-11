#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -n "${DISPLAY:-}" ]; then
    export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"
fi
if [ -x ./MonikaDesktop/MonikaDesktop ]; then
    exec ./MonikaDesktop/MonikaDesktop "$@"
fi
cd ..
export PATH="$PATH:$HOME/.local/bin:/usr/local/bin"
if ! command -v uv >/dev/null 2>&1; then
    echo 'Для запуска из исходников установи uv или скачай готовую сборку Linux с GitHub Releases.' >&2
    exit 1
fi
exec uv run --locked --python 3.12 --extra piper python main.py "$@"
