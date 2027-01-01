from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from collections.abc import Sequence
from pathlib import Path


_BUILT_OR_DOWNLOADED: Final = (
    ".git",
    "node_modules",
    "site-packages",
    ".venv",
    "venv",
    ".cache",
    "__pycache__",
    "build",
    "dist",
    "*.gguf",
    "*.onnx",
    "*.pt",
    "*.safetensors",
)


@dataclass(frozen=True, slots=True)
class _IgnoreFile:
    directory: Path
    patterns: Sequence[str]


def is_ignored(target: Path, root: Path) -> bool:
    files = [_IgnoreFile(root, _BUILT_OR_DOWNLOADED)]
    for parent in reversed(target.relative_to(root).parents):
        directory = root / parent
        files.append(_IgnoreFile(directory, _patterns(directory / ".gitignore")))
        path = directory / target.relative_to(directory).parts[0]
        if _last_match_ignores(files, path, is_file=path == target):
            return True
    return False


def _last_match_ignores(files: Sequence[_IgnoreFile], path: Path, *, is_file: bool) -> bool:
    ignored = False
    for file in files:
        relative = PurePosixPath(path.relative_to(file.directory).as_posix())
        for pattern in file.patterns:
            restores = pattern.startswith("!")
            body = pattern.removeprefix("!").removeprefix("\\").replace("[^", "[!")
            if "\\" in body:
                return True
            if relative.full_match(_anchored(body)) and not (restores and is_file and body.endswith("/")):
                ignored = not restores
    return ignored


def _anchored(pattern: str) -> str:
    body = pattern.rstrip("/")
    return body.removeprefix("/") if "/" in body else f"**/{body}"


def _patterns(file: Path) -> tuple[str, ...]:
    try:
        lines = file.read_text(encoding="utf-8-sig").splitlines()
    except OSError, UnicodeDecodeError:
        return ()
    return tuple(line.rstrip() for line in lines if line.strip("!/ \t") and not line.startswith("#"))
