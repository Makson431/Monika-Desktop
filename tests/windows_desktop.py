"""Интеграционная проверка с двумя собственными Win32-окнами на основном экране."""

import multiprocessing
import sys
import time
import unittest


def create_windows(rect, notify, stop):
    import ctypes
    import win32con
    import win32gui

    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    windows = []
    try:
        for title in ("Monika Desktop · опора", "Monika Desktop · перекрытие"):
            windows.append(
                win32gui.CreateWindowEx(
                    win32con.WS_EX_TOPMOST,
                    "STATIC",
                    title,
                    win32con.WS_POPUP,
                    *rect,
                    0,
                    0,
                    0,
                    None,
                )
            )
        win32gui.ShowWindow(windows[0], win32con.SW_SHOWNOACTIVATE)
        notify.send(windows)
        while not stop.wait(0.01):
            win32gui.PumpWaitingMessages()
    finally:
        for hwnd in windows:
            win32gui.DestroyWindow(hwnd)
        notify.close()


@unittest.skipUnless(sys.platform == "win32", "Требуется оконная система Windows")
class DesktopContact(unittest.TestCase):
    def test_move_cover_minimize_and_close(self):
        import win32api
        import win32con
        import win32gui
        from PySide6.QtWidgets import QApplication
        from desktop import window_ledges, work_area
        from physics import Body

        app = QApplication.instance() or QApplication([])
        self.assertEqual(app.platformName(), "windows")
        screen = app.primaryScreen()
        area = work_area(screen)
        monitor = next(
            item
            for item in (
                win32api.GetMonitorInfo(entry[0])
                for entry in win32api.EnumDisplayMonitors()
            )
            if item["Flags"] & 1
        )
        left, top, right, bottom = monitor["Work"]
        width = (right - left) // 2
        height = (bottom - top) // 5
        x = left + (right - left) // 6
        y = top + (bottom - top) // 2
        ctx = multiprocessing.get_context("spawn")
        rx, tx = ctx.Pipe(duplex=False)
        stop = ctx.Event()
        process = ctx.Process(
            target=create_windows, args=((x, y, width, height), tx, stop)
        )
        process.start()
        tx.close()
        self.addCleanup(rx.close)

        def finish():
            stop.set()
            process.join(4)
            if process.is_alive():
                process.terminate()
                process.join(3)

        self.addCleanup(finish)
        self.assertTrue(rx.poll(8), "Тестовое окно не открылось")
        platform, cover = rx.recv()

        def edges(count):
            end = time.monotonic() + 3
            while True:
                app.processEvents()
                snapshot = window_ledges(screen)
                own = [s for s in snapshot if s.key == platform]
                if len(own) == count:
                    return snapshot, sorted(own, key=lambda s: s.left)
                if time.monotonic() > end:
                    self.fail(f"Ожидалось {count} участков кромки, получено {own}")
                time.sleep(0.025)

        scene, first = edges(1)
        ledge = first[0]
        body = Body(area, (ledge.left + ledge.right) / 2, ledge.y - 40)
        body.width, body.height = 70, 90
        body.world(area, scene)
        for _ in range(90):
            body.advance(1 / 120)
        self.assertEqual(body.support.key, platform)
        old_x = body.x
        scale = screen.devicePixelRatio()
        dx, dy = int(40 * scale), int(25 * scale)
        flags = win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW
        win32gui.SetWindowPos(
            platform, win32con.HWND_TOPMOST, x + dx, y + dy, width, height, flags
        )
        scene, moved = edges(1)
        body.world(area, scene)
        self.assertAlmostEqual(body.x, old_x + dx / scale, delta=1)
        self.assertAlmostEqual(body.feet, ledge.y + dy / scale, delta=1)

        # Перекрываем только центр. Края остаются доступными для посадки.
        win32gui.SetWindowPos(
            cover,
            win32con.HWND_TOPMOST,
            x + dx + width // 3,
            y + dy - 12,
            width // 3,
            height,
            flags,
        )
        scene, split = edges(2)
        self.assertLess(split[0].right, body.x)
        self.assertGreater(split[1].left, body.x)
        body.world(area, scene)
        self.assertIsNone(body.support)
        win32gui.ShowWindow(cover, win32con.SW_HIDE)
        edges(1)
        win32gui.ShowWindow(platform, win32con.SW_MINIMIZE)
        edges(0)
        win32gui.ShowWindow(platform, win32con.SW_RESTORE)
        scene, restored = edges(1)
        body.world(area, scene)
        body.feet, body.support = restored[0].y, restored[0]
        stop.set()
        process.join(4)
        self.assertEqual(process.exitcode, 0)
        scene, _ = edges(0)
        body.world(area, scene)
        self.assertIsNone(body.support)
        before = body.feet
        body.advance(0.1)
        self.assertGreater(body.feet, before)
