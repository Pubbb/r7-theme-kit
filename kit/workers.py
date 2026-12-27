"""Worker processes for the checker and the previews. They leave the computer usable, and never outlive the program that started them."""
import multiprocessing
import os
import signal
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager


def _start():
    """Runs first in every worker."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)            # Ctrl+C is for the parent, which then stops us
    parent, pid = multiprocessing.parent_process(), os.getppid()

    def watch():                                            # Windows keeps the old getppid(), so ask for the parent itself too
        while parent.is_alive() and os.getppid() == pid:
            time.sleep(1)
        os._exit(1)
    threading.Thread(target=watch, daemon=True).start()


@contextmanager
def pool(jobs=None):
    """A pool of `jobs` processes; without a number, about 60 % of the processors."""
    ex = ProcessPoolExecutor(jobs or max(1, (os.cpu_count() or 1) * 6 // 10), initializer=_start)
    try:
        yield ex
    except BaseException:                                   # an error or Ctrl+C: don't wait for work nobody needs
        for p in multiprocessing.active_children():
            p.terminate()
        ex.shutdown(wait=False, cancel_futures=True)
        raise
    ex.shutdown()
