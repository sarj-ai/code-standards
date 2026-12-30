from contextlib import suppress
import hashlib
import math
import os
from pathlib import Path
import secrets
import time
from typing import Final


KEPT_FOR_SECONDS: Final = 3600
MAX_KEPT_WAIT_SECONDS: Final = 86_400
_SHORTEST_KEPT_WAIT_SECONDS: Final = 1
_PREFIX: Final = "waited-"


def keep_wait(directory: Path, request: str, seconds: float) -> bool:
    if not request or seconds < _SHORTEST_KEPT_WAIT_SECONDS:
        return False
    path = _record(directory, request)
    draft = path.with_name(f"{path.name}.{os.getpid()}-{secrets.token_hex(4)}.tmp")
    try:
        draft.write_text(f"{seconds:.3f}\n", encoding="utf-8")
        draft.replace(path)
    except OSError:
        with suppress(OSError):
            draft.unlink(missing_ok=True)
        return False
    _remove_expired(directory)
    return True


def take_wait(directory: Path, request: str) -> float:
    if not request:
        return 0
    path = _record(directory, request)
    try:
        expired = _is_expired(path)
        seconds = float(path.read_text(encoding="utf-8"))
        path.unlink()
    except OSError, ValueError:
        return 0
    if expired or not math.isfinite(seconds) or seconds < 0:
        return 0
    return min(seconds, MAX_KEPT_WAIT_SECONDS)


def _record(directory: Path, request: str) -> Path:
    return directory / f"{_PREFIX}{hashlib.sha256(request.encode(errors='surrogateescape')).hexdigest()}"


def _is_expired(path: Path) -> bool:
    return not 0 <= time.time() - path.stat().st_mtime <= KEPT_FOR_SECONDS


def _remove_expired(directory: Path) -> None:
    for path in directory.glob(f"{_PREFIX}*"):
        with suppress(OSError):
            if _is_expired(path):
                path.unlink()
