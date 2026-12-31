"""Small, thread-local progress channel shared by jobs and inference runtimes.

A generation runs on the queue's worker thread. The context variable lets that
thread report progress without changing the public runtime method signatures or
sending progress through the HTTP request thread. Outside a job, reporting is a
no-op (for example, during model warmup).
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Iterator, Optional

ProgressCallback = Callable[[dict[str, object]], None]

_progress_callback: ContextVar[Optional[ProgressCallback]] = ContextVar(
    "freevoice_progress_callback",
    default=None,
)


@contextmanager
def progress_scope(callback: ProgressCallback) -> Iterator[None]:
    """Report progress to ``callback`` in the current worker thread."""
    token = _progress_callback.set(callback)
    try:
        yield
    finally:
        _progress_callback.reset(token)


def report_progress(**update: object) -> None:
    """Best-effort progress reporting; never make inference depend on a UI."""
    callback = _progress_callback.get()
    if callback is None:
        return
    try:
        callback(dict(update))
    except Exception:
        # Progress is observational metadata. A logging/progress failure must
        # not turn an otherwise successful speech generation into a failure.
        return
