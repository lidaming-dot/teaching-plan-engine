"""离线编号只在一次计划重放内有效。并发重放各有一套计数器。"""

from contextlib import contextmanager
from contextvars import ContextVar
from itertools import count

_counter = ContextVar("counter", default=None)
_standalone = count(1)


@contextmanager
def replay_ids():
    token = _counter.set(count(1))
    try:
        yield
    finally:
        _counter.reset(token)


def new_id(kind: str) -> str:
    return f"{kind}-{next(_counter.get() or _standalone):02d}"
