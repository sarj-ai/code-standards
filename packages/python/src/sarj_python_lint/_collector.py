from __future__ import annotations

from contextlib import contextmanager
import gc
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Generator


@contextmanager
def retained_allocations() -> Generator[None]:
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        gc.freeze()
        if enabled:
            gc.enable()
