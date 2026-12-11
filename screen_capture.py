"""Capture a complete desktop, through the compositor's portal on Wayland."""
import asyncio
import os
import sys
import uuid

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
    if max(image.width(), image.height()) > 4096:
        image = image.scaled(QSize(4096, 4096), Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "JPEG", 90):
        raise OSError("Не удалось подготовить снимок экрана.")
    return bytes(buffer.data().toBase64()).decode("ascii")


def capture_screens(screens):
    bounds = QRect()
    for screen in screens:
        bounds = bounds.united(screen.geometry())
    if bounds.isEmpty():
        raise OSError("Не найден подключённый монитор.")
    # Compose directly at the transmission size, including negative monitor origins.
    factor = min(max(s.devicePixelRatio() for s in screens), 4096 / max(bounds.width(), bounds.height()))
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
    return jpeg(canvas)


async def portal_image():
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
                                           "handle_token": Variant("s", token), "interactive": Variant("b", False),
                                           "target": Variant("u", 1)}]))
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


def capture_wayland(cancel):
    try:
        return asyncio.run(cancellable(asyncio.wait_for(portal_image(), timeout=90), cancel))
    except TimeoutError as exc:
        raise OSError("Истекло время ожидания разрешения на снимок экрана.") from exc
