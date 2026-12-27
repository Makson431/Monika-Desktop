"""Короткие фоновые задания для окон. Обновления принимаются только от текущей версии запроса."""
import threading
from PySide6.QtCore import QObject, QThreadPool, Qt, Signal


class Tasks(QObject):
    finished = Signal(str, object, object, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.active = {}
        self.finished.connect(self.dispatch, Qt.ConnectionType.QueuedConnection)
        parent.finished.connect(self.cancel_all)

    def run(self, key, work, done, failed):
        self.cancel(key)
        stop = threading.Event()
        self.active[key] = (stop, done, failed)

        def run():
            if stop.is_set():
                return
            try:
                value, error = work(stop), None
            except Exception as exc:
                value, error = None, exc
            if not stop.is_set():
                try:
                    self.finished.emit(key, stop, value, error)
                except RuntimeError:
                    pass  # окно уже уничтожено
        QThreadPool.globalInstance().start(run)

    def dispatch(self, key, stop, value, error):
        if key in self.active and self.active[key][0] is stop:
            _, done, failed = self.active.pop(key)
            if error is None:
                done(value)
            else:
                failed(error)

    def cancel(self, key):
        previous = self.active.pop(key, None)
        if previous:
            previous[0].set()

    def cancel_all(self):
        for key in list(self.active):
            self.cancel(key)
