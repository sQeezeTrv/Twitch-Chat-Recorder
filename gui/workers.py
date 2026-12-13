from ._common import *

# ==========================================
# ФОНОВЫЕ ЗАДАЧИ (хэши, поиск ID)
# ==========================================

class _WorkerSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class Worker(QRunnable):
    def __init__(self, fn, *args):
        super().__init__()
        self.setAutoDelete(False)  # временем жизни управляет Python (см. _ACTIVE_WORKERS)
        self.fn, self.args = fn, args
        self.signals = _WorkerSignals()

    def run(self):
        try:
            result = self.fn(*self.args)
        except Exception as exc:
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.signals.done.emit(result)


_ACTIVE_WORKERS: set = set()


def run_in_thread(fn, *args, on_done=None, on_fail=None) -> None:
    worker = Worker(fn, *args)
    _ACTIVE_WORKERS.add(worker)
    if on_done:
        worker.signals.done.connect(on_done)
    if on_fail:
        worker.signals.failed.connect(on_fail)
    worker.signals.done.connect(lambda *_: _ACTIVE_WORKERS.discard(worker))
    worker.signals.failed.connect(lambda *_: _ACTIVE_WORKERS.discard(worker))
    QThreadPool.globalInstance().start(worker)


def lookup_logins(client_id: str, client_secret: str, logins: list) -> dict:
    return asyncio.run(core.resolve_logins_to_ids(client_id, client_secret, logins))




def fetch_stream_info(client_id: str, client_secret: str, user_id: str) -> dict | None:
    return asyncio.run(core.fetch_stream_info(client_id, client_secret, user_id))
