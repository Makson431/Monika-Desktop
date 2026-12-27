import asyncio
import threading
import queue
from PySide6.QtCore import QObject, Signal


async def cancellable(coroutine, token):
    task = asyncio.create_task(coroutine)
    try:
        while not task.done():
            if token.is_set():
                raise InterruptedError
            await asyncio.wait({task}, timeout=0.09)
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class Workers(QObject):
    event = Signal(int, str, object)

    def __init__(self):
        super().__init__()
        self.queues = {}
        self.closed = threading.Event()

    def submit(self, lane, job, token, fn):
        if lane not in self.queues:
            jobs = queue.Queue(maxsize=1)
            self.queues[lane] = jobs
            threading.Thread(
                target=self._run, args=(lane, jobs), name=lane, daemon=True
            ).start()
        jobs = self.queues[lane]
        try:
            jobs.get_nowait()
        except queue.Empty:
            pass
        jobs.put_nowait((job, token, fn))

    def _run(self, lane, jobs):
        while not self.closed.is_set():
            # Не держим запись микрофона и результат предыдущей задачи в простаивающем потоке.
            fn = result = None
            job, token, fn = jobs.get()
            if token.is_set():
                continue
            try:
                result = fn()
                kind = lane
            except InterruptedError:
                continue
            except Exception as exc:
                kind = "error"
                result = (lane, exc)
            if not token.is_set() and not self.closed.is_set():
                self.event.emit(job, kind, result)
