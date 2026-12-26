from functools import lru_cache
import json
from typing import TYPE_CHECKING, Final, NamedTuple, TypeIs

from sarj_python_lint.json_boundary import is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


_MAX_ANCESTORS: Final = 24
_TYPE_BASELINES: Final = (".basedpyright/baseline.json", ".basedpyright-baseline.json")


class Columns(NamedTuple):
    start: int
    end: int


class _Entry(NamedTuple):
    baseline: str
    key: str


def has_accepted_type_errors(path: Path) -> bool:
    return next(_entries(path), None) is not None


def accepted_error_columns(path: Path) -> frozenset[Columns]:
    return frozenset(columns for entry in _entries(path) for columns in _columns(entry.baseline, entry.key))


def _entries(path: Path) -> Iterator[_Entry]:
    absolute = path.absolute()
    for parent in list(absolute.parents)[:_MAX_ANCESTORS]:
        key = f"./{absolute.relative_to(parent).as_posix()}"
        for name in _TYPE_BASELINES:
            try:
                baseline = parent / name
                stat = baseline.stat()
                text = _read(baseline, stat.st_mtime_ns, stat.st_size)
                if f'"{key}"' in text:
                    yield _Entry(text, key)
            except OSError, UnicodeError:
                continue
        if (parent / ".git").exists():
            break


@lru_cache(maxsize=2)
def _read(path: Path, _modified: int, _size: int) -> str:
    return path.read_text(encoding="utf-8")


@lru_cache(maxsize=8)
def _columns(text: str, key: str) -> tuple[Columns, ...]:
    try:
        baseline: object = json.loads(text)  # pyright: ignore[reportAny] -- the shape is checked below.
    except json.JSONDecodeError:
        return ()
    files = baseline.get("files") if is_object_mapping(baseline) else None
    errors = files.get(key) if is_object_mapping(files) else None
    if not _is_list(errors):
        return ()
    return tuple(columns for error in errors if (columns := _error_columns(error)) is not None)


def _is_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _error_columns(error: object) -> Columns | None:
    match error:
        case {"range": {"startColumn": int() as start, "endColumn": int() as end}}:
            return Columns(start, end)
        case _:
            return None
