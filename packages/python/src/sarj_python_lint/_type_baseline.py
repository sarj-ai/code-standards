from functools import lru_cache
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from pathlib import Path


_MAX_ANCESTORS: Final = 24
_TYPE_BASELINES: Final = (".basedpyright/baseline.json", ".basedpyright-baseline.json")


def has_accepted_type_errors(path: Path) -> bool:
    absolute = path.absolute()
    for parent in list(absolute.parents)[:_MAX_ANCESTORS]:
        entry = f'"./{absolute.relative_to(parent).as_posix()}"'
        for name in _TYPE_BASELINES:
            try:
                baseline = parent / name
                stat = baseline.stat()
                if entry in _read(baseline, stat.st_mtime_ns, stat.st_size):
                    return True
            except OSError, UnicodeError:
                continue
        if (parent / ".git").exists():
            break
    return False


@lru_cache(maxsize=2)
def _read(path: Path, _modified: int, _size: int) -> str:
    return path.read_text(encoding="utf-8")
