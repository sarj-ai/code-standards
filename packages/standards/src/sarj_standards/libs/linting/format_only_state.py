from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from collections.abc import Generator

    from .format_only import LayoutProof


@dataclass(slots=True)
class KeptProof:
    proof: LayoutProof | None = None


KEPT: Final[ContextVar[KeptProof | None]] = ContextVar("kept_layout_proof", default=None)


@contextmanager
def kept_proof() -> Generator[None]:
    with KEPT.set(KeptProof()):
        yield
