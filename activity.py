"""Локальная сводка об активности. Не запрашивает содержимое окон или клавиши."""
import asyncio
import ctypes
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Activity:
    category: str = "general"
    hour: int = 12
    idle: float | None = None
    fullscreen: bool = False
    window: int = 0
    music: bool = False


def category(name):
    key = Path(name.lower()).stem.replace(" ", "")
    for group, words in {
        "ide": ("code", "pycharm", "idea", "rider", "devenv", "clion", "xcode", "sublime", "cursor", "jetbrains", "visualstudiocode"),
        "music": ("spotify", "music", "itunes", "foobar", "aimp", "audacious", "rhythmbox", "yandexmusic"),
        "study": ("winword", "excel", "powerpnt", "libreoffice", "obsidian", "notion", "acrord", "zotero", "pages"),
        "video": ("vlc", "mpv", "zoom", "teams", "facetime"),
    }.items():
        if key.startswith(words):
            return group
    return "general"


async def _mpris():
    from dbus_next.aio import MessageBus
    from dbus_next import Message
    bus = await MessageBus().connect()
    try:
        names = await bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                                       interface="org.freedesktop.DBus", member="ListNames"))
        for name in names.body[0]:
            if name.startswith("org.mpris.MediaPlayer2."):
                state = await bus.call(Message(destination=name, path="/org/mpris/MediaPlayer2",
                    interface="org.freedesktop.DBus.Properties", member="Get", signature="ss",
                    body=["org.mpris.MediaPlayer2.Player", "PlaybackStatus"]))
                if state.body and getattr(state.body[0], "value", None) == "Playing":
                    return True
        return False
    finally:
        bus.disconnect()


def _x11():
    from Xlib import X, display
    from Xlib.ext import screensaver
    conn = display.Display()
    try:
        root = conn.screen().root
        idle = None
        if conn.has_extension(screensaver.extname):
            idle = root.screensaver_query_info().idle / 1000
        prop = root.get_full_property(conn.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
        if not prop or not prop.value[0]:
            return "", 0, False, idle
        wid = int(prop.value[0])
        win = conn.create_resource_object("window", wid)
        state = win.get_full_property(conn.intern_atom("_NET_WM_STATE"), X.AnyPropertyType)
        full = bool(state and conn.intern_atom("_NET_WM_STATE_FULLSCREEN") in state.value)
        return (win.get_wm_class() or ("",))[-1], wid, full, idle
    finally:
        conn.close()


def _windows():
    import win32api
    import win32gui
    import win32process
    idle = ((ctypes.windll.kernel32.GetTickCount() - win32api.GetLastInputInfo()) & 0xFFFFFFFF) / 1000
    wid = win32gui.GetForegroundWindow()
    if not wid:
        return "", 0, False, idle
    pid = win32process.GetWindowThreadProcessId(wid)[1]
    rect = win32gui.GetWindowRect(wid)
    bounds = win32api.GetMonitorInfo(win32api.MonitorFromWindow(wid, 2))["Monitor"]
    full = rect == bounds and win32gui.GetClassName(wid) not in {"Progman", "WorkerW", "Shell_TrayWnd"}
    try:
        handle = win32api.OpenProcess(0x410, False, pid)
        try:
            name = win32process.GetModuleFileNameEx(handle, 0)
        finally:
            handle.Close()
    except Exception:
        name = ""
    return name, wid, full, idle


def _mac():
    import Quartz as cg
    flags = cg.kCGWindowListOptionOnScreenOnly | cg.kCGWindowListExcludeDesktopElements
    idle = cg.CGEventSourceSecondsSinceLastEventType(cg.kCGEventSourceStateCombinedSessionState,
                                                     cg.kCGAnyInputEventType)
    displays = cg.CGGetActiveDisplayList(32, None, None)[1]
    for win in cg.CGWindowListCopyWindowInfo(flags, cg.kCGNullWindowID) or ():
        if win.get(cg.kCGWindowLayer) == 0:
            rect = win[cg.kCGWindowBounds]
            box = cg.CGRectMake(*(rect[k] for k in ("X", "Y", "Width", "Height")))
            full = any(cg.CGRectEqualToRect(box, cg.CGDisplayBounds(d)) for d in displays)
            return win.get(cg.kCGWindowOwnerName, ""), int(win[cg.kCGWindowNumber]), full, idle
    return "", 0, False, idle


def sample(platform):
    name, window, full, idle = "", 0, False, None
    music = False
    try:
        if os.name == "nt":
            name, window, full, idle = _windows()
        elif sys.platform == "darwin" and platform == "cocoa":
            name, window, full, idle = _mac()
        elif platform == "xcb":
            name, window, full, idle = _x11()
    except Exception:
        # Окно могло закрыться между двумя запросами.
        pass
    if platform in ("xcb", "wayland", "wayland-egl") and os.getenv("DBUS_SESSION_BUS_ADDRESS"):
        try:
            music = asyncio.run(asyncio.wait_for(_mpris(), 0.6))
        except Exception:
            pass
    return Activity(category(name), datetime.now().hour, idle, full, window, music)
