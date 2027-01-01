import ast
from contextlib import suppress
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final

from sarj_python_lint._repository_words import checkout_files, files_with_any_word, has_unstaged_changes
from sarj_python_lint._source import read_python_source
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_PYTHON: Final = ".py"
_NOTEBOOK: Final = ".ipynb"
_UNREAD_SUFFIXES: Final = frozenset(
    {
        *(".csv", ".json", ".jsonl", ".lock", ".md", ".pyi", ".sql", ".tf", ".toml", ".yaml", ".yml"),
        *(".gif", ".gz", ".ico", ".jpeg", ".jpg", ".map", ".mp3", ".mp4", ".pdf", ".png", ".svg", ".ttf", ".wav"),
        *(".webp", ".woff", ".woff2", ".zip"),
    }
)
_ATTRIBUTE_OR_TEXT: Final = re.compile(
    rb"(?:\.|[\"'](?=\w+[\"']))([A-Za-z_]\w*+)(?!\s*(?:[-+*/%@&|^]|//|\*\*|<<|>>)?=(?!=))"
)
_MOST_FILES: Final = 1000
_MOST_PARSED_FILES: Final = 80


class Checkout(NamedTuple):
    root: Path
    files: Sequence[Path]
    attribute_words: frozenset[str]


@final
class CheckoutFacts:
    def __init__(self) -> None:
        self._checkouts: dict[Path, Checkout | None] = {}

    def around(self, path: Path) -> Checkout | None:
        roots = [parent for parent in path.absolute().parents if (parent / ".git").exists()]
        if len(roots) != 1 or (roots[0] / ".gitmodules").exists():
            return None
        root = roots[0]
        if root not in self._checkouts:
            files = [file for file in checkout_files(root) if _is_searched(file)]
            is_complete = all(file.exists() or file.is_symlink() for file in files)
            self._checkouts[root] = Checkout(root, files, _attribute_words(files)) if is_complete else None
        return self._checkouts[root]


@final
class ProductionModules:
    def __init__(self, context: PythonFileContext, checkout: Checkout) -> None:
        self._context = context
        self._checkout = checkout
        self._texts: dict[Path, str] = {}
        self._trees: dict[Path, ast.Module | None] = {}
        self._files: dict[str, Sequence[Path]] = {}

    def search(self, words: Collection[str]) -> bool:
        missing = sorted(set(words) - self._files.keys())
        if not missing:
            return True
        files = self._naming_any(missing)
        if files is None or len(files) > _MOST_FILES:
            return False
        try:
            self._texts.update((file, _text(file)) for file in files if file not in self._texts)
        except OSError, SyntaxError, ValueError:
            return False
        for word in missing:
            pattern = re.compile(rf"\b{re.escape(word)}\b")
            self._files[word] = [file for file in files if pattern.search(self._texts[file])]
        return True

    def naming(self, word: str) -> Sequence[ast.Module] | None:
        if self._context.tree is None or not self.search([word]):
            return None
        files = [file for file in self._files[word] if file.suffix == _PYTHON]
        if len(files) > _MOST_PARSED_FILES:
            return None
        trees = [tree for file in files if (tree := self._parsed(file)) is not None]
        return [self._context.tree, *trees] if len(trees) == len(files) else None

    def other_texts(self, word: str) -> Sequence[str]:
        return [self._texts[file] for file in self._files.get(word, ()) if file.suffix != _PYTHON]

    def is_in_a_notebook(self, word: str) -> bool:
        return any(file.suffix == _NOTEBOOK for file in self._files.get(word, ()))

    def _naming_any(self, words: Sequence[str]) -> Sequence[Path] | None:
        path = self._context.path.absolute()
        if not self._checkout.files:
            found = files_with_any_word(path, words)
            return None if found is None else sorted(filter(_is_searched, found))
        needles = [word.encode() for word in words]
        files = [file for file in self._checkout.files if file != path and _holds_any(file, needles)]
        return None if len(files) <= _MOST_FILES and has_unstaged_changes(self._checkout.root, files) else files

    def _parsed(self, file: Path) -> ast.Module | None:
        if file not in self._trees:
            try:
                self._trees[file] = ast.parse(self._texts[file])
            except SyntaxError, ValueError, RecursionError:
                self._trees[file] = None
        return self._trees[file]


def _is_searched(path: Path) -> bool:
    return path.suffix not in _UNREAD_SUFFIXES and not is_test_path(path) and not is_test_support_path(path)


def _attribute_words(files: Iterable[Path]) -> frozenset[str]:
    words: set[bytes] = set()
    for file in files:
        if file.suffix == _PYTHON:
            with suppress(OSError):
                words.update(_ATTRIBUTE_OR_TEXT.findall(file.read_bytes()))
    return frozenset(word.decode() for word in words)


def _holds_any(file: Path, needles: Sequence[bytes]) -> bool:
    with suppress(OSError):
        raw = file.read_bytes()
        return any(needle in raw for needle in needles)
    return False


def _text(file: Path) -> str:
    return read_python_source(file) if file.suffix == _PYTHON else file.read_text(encoding="utf-8", errors="ignore")
