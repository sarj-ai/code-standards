from json import JSONDecodeError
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
_PACKAGE_PARENTS: Final = ("site-packages", "src")


class _Frame(NamedTuple):
    path: str
    line: int
    function: str
    source: str


def failure_text(error: BaseException) -> str:
    text = f"{type(error).__name__}: {error}"
    frames = _worker_frames(error) or _local_frames(error)
    if isinstance(error, _INPUT_ERRORS) or not frames or _RAISE_STATEMENT.search(frames[-1].source):
        return text
    place = ", called from ".join(_place(frame) for frame in reversed(frames[-_SHOWN_FRAMES:]))
    return f"{text} (code-standards itself failed, so this check did not judge your code: {place})"


def _local_frames(error: BaseException) -> tuple[_Frame, ...]:
    return tuple(
        _Frame(frame.filename, frame.lineno or 0, frame.name, frame.line or "")
        for frame in traceback.extract_tb(error.__traceback__)
    )


def _worker_frames(error: BaseException) -> tuple[_Frame, ...]:
    if type(error.__cause__).__name__ != "_RemoteTraceback":
        return ()
    return tuple(
        _Frame(found["path"], int(found["line"]), found["function"], found["source"])
        for found in _WORKER_FRAME.finditer(str(error.__cause__))
    )


def _place(frame: _Frame) -> str:
    parts = PurePath(frame.path).parts
    starts = [index + 1 for index, part in enumerate(parts[:-1]) if part in _PACKAGE_PARENTS]
    shown = parts[starts[-1] :] if starts else parts[-2:]
    return f"{'/'.join(shown)}:{frame.line} in {frame.function}"
