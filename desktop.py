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


def unix_window_rects():
    if sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa":
        import Quartz as cg

        flags = cg.kCGWindowListOptionOnScreenOnly | cg.kCGWindowListExcludeDesktopElements
        for window in cg.CGWindowListCopyWindowInfo(flags, cg.kCGNullWindowID) or ():
            if window.get(cg.kCGWindowLayer) != 0 or window.get(cg.kCGWindowOwnerPID) == os.getpid():
                continue
            rect = window[cg.kCGWindowBounds]
            yield window[cg.kCGWindowNumber], rect["X"], rect["Y"], rect["Width"], rect["Height"]
    elif QGuiApplication.platformName() == "xcb":
        from Xlib import X, display, error
        try:
            conn = display.Display()
        except (OSError, error.DisplayError):
            return
        try:
            root = conn.screen().root
            def values(window, name):
                prop = window.get_full_property(conn.intern_atom(name), X.AnyPropertyType)
                return prop.value if prop else ()

            excluded = {conn.intern_atom("_NET_WM_WINDOW_TYPE_" + t) for t in ("DOCK", "DESKTOP", "TOOLTIP", "MENU")}
            for xid in reversed(values(root, "_NET_CLIENT_LIST_STACKING")):
                try:
                    window = conn.create_resource_object("window", int(xid))
                    if (os.getpid() in values(window, "_NET_WM_PID") or
                            excluded.intersection(values(window, "_NET_WM_WINDOW_TYPE")) or
                            window.get_attributes().map_state != X.IsViewable):
                        continue
                    geometry = window.get_geometry()
                    pos = root.translate_coords(window, 0, 0)
                    left, right, top, bottom = tuple(values(window, "_NET_FRAME_EXTENTS")) or (0, 0, 0, 0)
                    yield int(xid), pos.x - left, pos.y - top, geometry.width + left + right, geometry.height + top + bottom
                except error.XError:
                    continue
        except (OSError, error.ConnectionClosedError):
            return
        finally:
            try:
                conn.close()
            except (OSError, error.ConnectionClosedError):
                pass


def unix_ledges(screen):
    geometry = screen.geometry()
    scale = screen.devicePixelRatio() if QGuiApplication.platformName() == "xcb" else 1
    covers, found = [], []
    for key, x, y, width, height in unix_window_rects():
        left = geometry.x() + (x - geometry.x()) / scale
        top = geometry.y() + (y - geometry.y()) / scale
        right, bottom = left + width / scale, top + height / scale
        if geometry.y() <= top < geometry.y() + geometry.height() and height > 40:
            for a, z in exposed_segments(max(left, geometry.x()), min(right, geometry.x() + geometry.width()), top, covers):
                if z - a > 45:
                    found.append(Ledge(key, a, z, top, left))
        covers.append((left, top, right, bottom))
    return found


def window_ledges(screen):
    if sys.platform != "win32":
        return unix_ledges(screen)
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
