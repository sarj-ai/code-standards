from json import JSONDecodeError
import linecache
from pathlib import PurePath
import re
import traceback
from typing import Final, NamedTuple


_SHOWN_FRAMES: Final = 3
_INPUT_ERRORS: Final = (OSError, UnicodeError, SyntaxError, MemoryError, JSONDecodeError)
_RAISE_STATEMENT: Final = re.compile(r"\braise\b")
_WORKER_FRAME: Final = re.compile(
    r'^ *File "(?P<path>[^"\n]+)", line (?P<line>\d+), in (?P<function>\S+)\n(?P<source>.*)$', re.MULTILINE
)
_TRACEBACK_START: Final = "Traceback (most recent call last):"
_PACKAGE_PARENTS: Final = ("site-packages", "src")


class _Frame(NamedTuple):
    path: str
    line: int
    function: str
    raises: bool


def failure_text(error: BaseException) -> str:
    text = f"{type(error).__name__}: {error}"
    frames = _worker_frames(error) or _local_frames(error)
    if isinstance(error, _INPUT_ERRORS) or not frames or frames[-1].raises:
        return text
    place = ", then ".join(_place(frame) for frame in frames[-_SHOWN_FRAMES:])
    return f"{text} (this check stopped before it judged your code: {place})"


def _local_frames(error: BaseException) -> tuple[_Frame, ...]:
    return tuple(
        _Frame(frame.filename, frame.lineno or 0, frame.name, _starts_with_raise(frame))
        for frame in traceback.extract_tb(error.__traceback__)
    )


def _starts_with_raise(frame: traceback.FrameSummary) -> bool:
    return linecache.getline(frame.filename, frame.lineno or 0)[frame.colno or 0 :].lstrip().startswith("raise")


def _worker_frames(error: BaseException) -> tuple[_Frame, ...]:
    if type(error.__cause__).__name__ != "_RemoteTraceback":
        return ()
    return tuple(
        _Frame(
            found["path"], int(found["line"]), found["function"], _RAISE_STATEMENT.search(found["source"]) is not None
        )
        for found in _WORKER_FRAME.finditer(str(error.__cause__).rpartition(_TRACEBACK_START)[2])
    )


def _place(frame: _Frame) -> str:
    parts = PurePath(frame.path).parts
    starts = [index + 1 for index, part in enumerate(parts[:-1]) if part in _PACKAGE_PARENTS]
    shown = parts[starts[-1] :] if starts else parts[-2:]
    return f"{'/'.join(shown)}:{frame.line} in {frame.function}"
