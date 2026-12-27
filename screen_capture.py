"""Capture a complete desktop, through the compositor's portal on Wayland."""
import asyncio
import hashlib
import os
import sys
import uuid
from contextlib import closing

from PySide6.QtCore import QBuffer, QIODevice, QRect, QSize, Qt, QUrl
from PySide6.QtGui import QImage, QImageReader, QPainter

from jobs import cancellable


def uses_portal():
    return sys.platform.startswith("linux") and (
        os.getenv("XDG_SESSION_TYPE", "").lower() == "wayland" or bool(os.getenv("WAYLAND_DISPLAY"))
    )


def jpeg(image):
    if image.isNull():
        raise OSError("Рабочий стол не предоставил снимок экрана.")
    if max(image.width(), image.height()) > 1920:
        image = image.scaled(QSize(1920, 1920), Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "JPEG", 85):
        raise OSError("Не удалось подготовить снимок экрана.")
    return bytes(buffer.data().toBase64()).decode("ascii")


def capture_screens(screens, *, raw=False):
    bounds = QRect()
    for screen in screens:
        bounds = bounds.united(screen.geometry())
    if bounds.isEmpty():
        raise OSError("Не найден подключённый монитор.")
    # Compose directly at the transmission size, including negative monitor origins.
    factor = min(max(s.devicePixelRatio() for s in screens), 1920 / max(bounds.width(), bounds.height()))
    canvas = QImage(max(1, round(bounds.width() * factor)), max(1, round(bounds.height() * factor)),
                    QImage.Format.Format_RGB32)
    canvas.fill(Qt.GlobalColor.black)
    painter = QPainter(canvas)
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for screen in screens:
            frame = screen.grabWindow(0).toImage()
            if frame.isNull():
                raise OSError(f"Не удалось получить снимок монитора {screen.name()}.")
            area = screen.geometry().translated(-bounds.topLeft())
            x, y = round(area.x() * factor), round(area.y() * factor)
            right = round((area.x() + area.width()) * factor)
            bottom = round((area.y() + area.height()) * factor)
            painter.drawImage(QRect(x, y, right - x, bottom - y), frame, frame.rect())
    finally:
        painter.end()
    return canvas if raw else jpeg(canvas)


async def portal_image(interactive=False):
    from dbus_next import BusType, Message, MessageType, Variant
    from dbus_next.aio import MessageBus

    service = "org.freedesktop.portal.Desktop"
    desktop = "/org/freedesktop/portal/desktop"
    interface = "org.freedesktop.portal.Request"
    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    token = "monika_" + uuid.uuid4().hex
    handle = f"{desktop}/request/{bus.unique_name[1:].replace('.', '_')}/{token}"
    received = asyncio.get_running_loop().create_future()

    def response(msg):
        if (msg.message_type == MessageType.SIGNAL and msg.path == handle and
                msg.interface == interface and msg.member == "Response" and not received.done()):
            received.set_result(msg.body)

    try:
        bus.add_message_handler(response)
        rule = f"type='signal',sender='{service}',interface='{interface}',member='Response'"
        added = await bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                                       interface="org.freedesktop.DBus", member="AddMatch", signature="s", body=[rule]))
        if added.message_type == MessageType.ERROR:
            raise OSError("Не удалось подписаться на ответ портала.")
        reply = await bus.call(Message(destination=service, path=desktop, interface="org.freedesktop.portal.Screenshot",
                                       member="Screenshot", signature="sa{sv}", body=["", {
                                           "handle_token": Variant("s", token), "interactive": Variant("b", interactive)}]))
        if reply.message_type == MessageType.ERROR:
            raise OSError("Портал захвата экрана недоступен. Проверь xdg-desktop-portal и модуль своего рабочего стола.")
        handle = reply.body[0]
        code, result = await received
        if code or "uri" not in result:
            raise OSError("Рабочий стол не разрешил снимок экрана.")
        url = QUrl(result["uri"].value)
        if not url.isLocalFile() or url.host() not in ("", "localhost"):
            raise OSError("Портал вернул некорректный путь к снимку.")
        # The portal owns this file, and chooses where to store it.
        return jpeg(QImageReader(url.toLocalFile()).read())
    finally:
        if not received.done() or received.cancelled():
            from dbus_next import MessageFlag
            await bus.send(Message(destination=service, path=handle, interface=interface, member="Close",
                                   flags=MessageFlag.NO_REPLY_EXPECTED))
        bus.disconnect()


def capture_wayland(cancel, interactive=False):
    try:
        return asyncio.run(cancellable(asyncio.wait_for(portal_image(interactive), timeout=90), cancel))
    except TimeoutError as exc:
        raise OSError("Истекло время ожидания разрешения на снимок экрана.") from exc


def capture_region(screens, source):
    name, area = source
    screen = next((s for s in screens if s.name() == name and s.geometry().contains(area)), None)
    if not screen or area.width() < 12 or area.height() < 12:
        raise OSError("Монитор или область изменились. Выдели участок заново.")
    local = area.translated(-screen.geometry().topLeft())
    image = screen.grabWindow(0, local.x(), local.y(), local.width(), local.height()).toImage()
    if image.isNull():
        raise OSError("Область экрана недоступна.")
    return image


class VisionSession:
    """Кэш ограничен одним кадром и очищается при смене источника или отзыве разрешения."""
    def __init__(self, mode="desktop", target=None):
        self.mode, self.target = mode, target
        self.fingerprint = self.reply = self.ocr = None
        self.closed = self.ocr_only = False

    def close(self):
        self.closed = True
        self.target = self.reply = self.fingerprint = self.ocr = None

    def analyze(self, picture, question, ask, cancel, generating, quiet=False):
        if self.closed or cancel.is_set():
            raise InterruptedError
        if isinstance(picture, QImage):
            picture = jpeg(picture)
        if not picture:
            raise OSError("Не получен кадр выбранного источника.")
        digest = hashlib.sha256(picture.encode("ascii")).digest()
        if self.fingerprint != digest:
            self.fingerprint, self.reply, self.ocr = digest, None, None
        elif self.reply and self.reply[0] == question:
            return None if quiet else self.reply[1]
        if self.closed or cancel.is_set():
            raise InterruptedError
        result = ask(question, [], generating, cancel, image=picture, vision=self)
        if self.closed or cancel.is_set() or self.fingerprint != digest:
            raise InterruptedError
        self.reply = (question, result)
        return result


def x11_windows(cancel):
    """Только метаданные видимых окон. Не читаем ни одного пикселя при выборе."""
    from Xlib import X, display, error
    windows = []
    with closing(display.Display()) as conn:
        for xid in reversed(_x11_clients(conn)):
            if cancel.is_set():
                raise InterruptedError
            try:
                win = conn.create_resource_object("window", int(xid))
                identity = _x11_identity(conn, win)
                if identity is None or win.get_attributes().map_state != X.IsViewable:
                    continue
                prop = win.get_property(conn.intern_atom("_NET_WM_NAME"), X.AnyPropertyType, 0, 256)
                name = (bytes(prop.value).decode("utf-8", "replace") if prop else win.get_wm_name())
                if name:
                    windows.append((identity, str(name)[:200]))
            except (error.XError, UnicodeError, ValueError):
                continue
    return windows


def _x11_clients(conn):
    from Xlib import X
    root = conn.screen().root
    for name in ("_NET_CLIENT_LIST_STACKING", "_NET_CLIENT_LIST"):
        prop = root.get_full_property(conn.intern_atom(name), X.AnyPropertyType)
        if prop is not None and prop.format == 32:
            return prop.value
    return ()


def _x11_identity(conn, win):
    from Xlib import X
    pid = win.get_full_property(conn.intern_atom("_NET_WM_PID"), X.AnyPropertyType)
    if pid is None or len(pid.value) != 1 or pid.value[0] == os.getpid():
        return None
    kind = win.get_full_property(conn.intern_atom("_NET_WM_WINDOW_TYPE"), X.AnyPropertyType)
    if kind and any(conn.intern_atom("_NET_WM_WINDOW_TYPE_" + name) in kind.value
                    for name in ("DOCK", "DESKTOP", "MENU", "TOOLTIP")):
        return None
    return win.id, int(pid.value[0]), win.get_wm_class()


def capture_x11_window(target, cancel):
    """XComposite предоставляет поверхность клиента, включая закрытые другими окнами участки."""
    from Xlib import X, display, error
    from Xlib.ext import composite
    if cancel.is_set():
        raise InterruptedError
    unavailable = "Не удалось получить окно X11. Выбери окно или область заново."
    try:
        with closing(display.Display()) as conn:
            if target[0] not in _x11_clients(conn) or not conn.has_extension(composite.extname):
                raise OSError(unavailable)
            win = conn.create_resource_object("window", target[0])
            if _x11_identity(conn, win) != target or win.get_attributes().map_state != X.IsViewable:
                raise OSError(unavailable)
            geo = win.get_geometry()
            w, h = geo.width, geo.height
            if (not 0 < w*h <= 20_000_000 or geo.depth not in (24, 32)
                    or conn.display.info.image_byte_order != X.LSBFirst or sys.byteorder != "little"):
                raise OSError("Неподдерживаемый размер или формат окна. Выдели область.")
            conn.composite_query_version()
            errors = error.CatchError()
            win.composite_redirect_window(composite.RedirectAutomatic, onerror=errors)
            pix = win.composite_name_window_pixmap(onerror=errors)
            conn.sync()
            if errors.get_error() or cancel.is_set():
                if cancel.is_set():
                    raise InterruptedError
                raise OSError(unavailable)
            # Закрытие выделенного соединения освобождает перенаправление и pixmap.
            raw = pix.get_image(geo.border_width, geo.border_width, w, h, X.ZPixmap, 0xFFFFFFFF)
            if raw is None or len(raw.data) != w*h*4 or _x11_identity(conn, win) != target:
                raise OSError(unavailable)
            return QImage(raw.data, w, h, w*4, QImage.Format.Format_RGB32).copy()
    except (error.XError, error.DisplayError, error.ConnectionClosedError) as exc:
        raise OSError(unavailable) from exc
