import ctypes
import os
import sys
from ctypes import wintypes

from PySide6.QtCore import QPoint
from PySide6.QtGui import QGuiApplication

from physics import Bounds, Ledge


def work_area(screen):
    r = screen.availableGeometry()
    return Bounds(r.x(), r.y(), r.x() + r.width(), r.y() + r.height())


def screen_at(x, y):
    return (
        QGuiApplication.screenAt(QPoint(round(x), round(y)))
        or QGuiApplication.primaryScreen()
    )


def exposed_segments(left, right, y, covers):
    segments = [(left, right)]
    for l, t, r, b in covers:
        if t <= y < b:
            segments = [
                (a, z)
                for start, end in segments
                for a, z in ((start, min(end, l)), (max(start, r), end))
                if z > a
            ]
    return segments


def window_ledges(screen):
    if sys.platform != "win32":
        return []
    import pywintypes
    import win32con
    import win32gui
    import win32api
    import win32process

    monitors = [
        win32api.GetMonitorInfo(item[0]) for item in win32api.EnumDisplayMonitors()
    ]
    info = next(
        (s for s in monitors if s["Device"].casefold() == screen.name().casefold()),
        None,
    )
    if not info:
        return []
    native = info["Monitor"]
    origin = screen.geometry().topLeft()
    scale = screen.devicePixelRatio()
    found, covers = [], []
    dwm = ctypes.windll.dwmapi

    def visit(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                return True
            if win32process.GetWindowThreadProcessId(hwnd)[1] == os.getpid():
                return True
            cls = win32gui.GetClassName(hwnd)
            if cls in {
                "Progman",
                "WorkerW",
                "Shell_TrayWnd",
                "Shell_SecondaryTrayWnd",
                "#32768",
            }:
                return True
            cloaked = wintypes.DWORD()
            handle = wintypes.HWND(hwnd)
            dwm.DwmGetWindowAttribute(
                handle, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
            )
            if cloaked.value:
                return True
            rect = wintypes.RECT()
            hr = dwm.DwmGetWindowAttribute(
                handle, 9, ctypes.byref(rect), ctypes.sizeof(rect)
            )
            l, t, r, b = (
                (rect.left, rect.top, rect.right, rect.bottom)
                if hr == 0
                else win32gui.GetWindowRect(hwnd)
            )
            if r <= native[0] or l >= native[2] or b <= native[1] or t >= native[3]:
                return True
            ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if ex & win32con.WS_EX_TRANSPARENT:
                return True
            if r - l > 95 and b - t > 40 and not ex & win32con.WS_EX_TOOLWINDOW:
                for a, z in exposed_segments(
                    max(native[0], l), min(native[2], r), t, covers
                ):
                    if z - a > 45 * scale:

                        def qx(value):
                            return origin.x() + (value - native[0]) / scale

                        found.append(
                            Ledge(
                                hwnd,
                                qx(a),
                                qx(z),
                                origin.y() + (t - native[1]) / scale,
                                qx(l),
                            )
                        )
            covers.append((l, t, r, b))
        except (OSError, RuntimeError, pywintypes.error):
            pass  # Окно могло закрыться между перечислением и чтением границ.
        return True

    win32gui.EnumWindows(visit, None)
    return found
