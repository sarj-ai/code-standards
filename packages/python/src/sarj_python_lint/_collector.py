from __future__ import annotations

from contextlib import contextmanager
import gc
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Generator


@contextmanager
def retained_allocations() -> Generator[None]:
    enabled = gc.isenabled()
    freezes = gc.get_freeze_count() == 0
    gc.disable()
    try:
        yield
    finally:
        if freezes:
            gc.freeze()
        if enabled:
            gc.enable()
