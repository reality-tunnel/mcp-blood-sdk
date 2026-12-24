"""Runs the parts of a test script side by side.

Most of them wait for a time limit of the program under test, so together they take as long as the slowest. A part gets
servers and files of its own, and what it prints appears in one piece when it has ended.
"""

import io
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor


class _PerThread(io.TextIOBase):
    """Standard output that keeps apart what each part prints."""

    def __init__(self, real):
        self.real, self.local = real, threading.local()

    def write(self, text):
        return getattr(self.local, "text", self.real).write(text)

    def flush(self):
        if not hasattr(self.local, "text"):
            self.real.flush()


def together(*parts, workers=8):
    """Calls each part and returns the names of those that raised. A part is a function, or a tuple with its arguments."""
    out = _PerThread(sys.stdout)
    turn, broken = threading.Lock(), []

    def one(part):
        what, *args = part if isinstance(part, tuple) else (part,)
        name = " ".join(getattr(x, "__name__", str(x)) for x in (what, *args))
        out.local.text = io.StringIO()
        start = time.monotonic()
        try:
            what(*args)
        except BaseException:
            # A part that stops halfway has not checked the rest, whatever stopped it.
            print(f"FAIL {name} did not finish\n{traceback.format_exc()}")
            broken.append(name)
        text = out.local.text.getvalue()
        del out.local.text
        with turn:
            out.real.write(f"{text}     {name}: {time.monotonic() - start:.1f} s\n")
            out.real.flush()

    sys.stdout = out
    try:
        with ThreadPoolExecutor(workers) as pool:
            for done in [pool.submit(one, p) for p in parts]:
                done.result()
    finally:
        sys.stdout = out.real
    return broken
