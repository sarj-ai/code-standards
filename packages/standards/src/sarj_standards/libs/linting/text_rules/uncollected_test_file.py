from __future__ import annotations

from configparser import ConfigParser, Error as ConfigParserError
from dataclasses import dataclass
from fnmatch import fnmatch, fnmatchcase
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import tomllib
from typing import final, override

from pydantic import BaseModel, ConfigDict, JsonValue, RootModel, ValidationError

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExampleFile, ExpectedOutcome, Language, RuleCategory, RuleExample


_CONFIG_NAMES = frozenset({"pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg"})
_DEFAULT_PATTERNS = ("test_*.py", "*_test.py")
_ALWAYS_PRUNED = frozenset({"node_modules", "__pycache__", "venv", "site-packages", "build", "dist"})
_EXAMPLE = PurePosixPath("pyproject.toml")
_EXAMPLE_SOURCE = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
_SHOWN = 3
_MAX_FILES = 50_000


class _Mapping(RootModel[dict[str, JsonValue]]):
    pass


class _Tools(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pytest: dict[str, JsonValue] | None = None


class _Pyproject(BaseModel):
    model_config = ConfigDict(extra="ignore")
    tool: _Tools | None = None


class _Objects(RootModel[list[JsonValue]]):
    pass


@dataclass(frozen=True, slots=True)
class _Settings:
    testpaths: tuple[str, ...]
    python_files: tuple[str, ...]
    norecursedirs: tuple[str, ...]
    ignores: tuple[str, ...]
    ignore_globs: tuple[str, ...]


_TEST_DEFINITION = re.compile(r"^\s*(?:async\s+def\s+test|def\s+test|class\s+Test)", re.MULTILINE)


@final
class UncollectedTestFile(Rule):
    id = "test-file-outside-testpaths"
    documentation = RuleMeta(
        code="SARJ321",
        default_level=DefaultLevel.WARNING,
        summary="Every test file must sit under a configured pytest `testpaths` root.",
        rationale=(
            "A run without arguments collects only the configured roots. A test file outside them is never run, "
            "so CI stays green while the test protects nothing."
        ),
        remediation="Add the directory to `testpaths`, move the file under an existing root, or delete it.",
        category=RuleCategory.TESTING,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/pyproject.toml", "**/pytest.ini", "**/tox.ini", "**/setup.cfg"),
        since="9.217.0",
        limitations=(
            (
                "Runs when the pytest configuration file itself is checked and walks the directory beside it. Adding "
                "a test file elsewhere does not re-check an unchanged configuration file."
            ),
            (
                "Only configured `testpaths` define the collected roots. CI jobs that pass explicit paths to pytest "
                "bypass `testpaths` and are not parsed; a configuration without `testpaths`, or whose `testpaths` match no "
                "existing path, is not checked because pytest then collects the whole tree. Only the file pytest "
                "picks in a directory is checked (`pytest.ini`, then `pyproject.toml`, `tox.ini`, `setup.cfg`)."
            ),
            (
                "Test files are files matching `python_files` (default `test_*.py` and `*_test.py`) that define a `test*` function or "
                "`Test*` class, so source modules that merely end in `_test.py` are ignored. Hidden, vendored, "
                "build and `norecursedirs` directories, `--ignore` and `--ignore-glob` options in `addopts`, and nested projects with their "
                "own `pyproject.toml` or `pytest.ini` are skipped. `conftest.py` ignore lists are not read."
            ),
        ),
        references=("https://docs.pytest.org/en/stable/reference/reference.html#confval-testpaths",),
        examples=(
            RuleExample(
                example_id="test-outside-testpaths",
                title="A test file outside the configured roots is never collected",
                outcome=ExpectedOutcome.MATCH,
                files=(
                    ExampleFile(path=_EXAMPLE, source=_EXAMPLE_SOURCE),
                    ExampleFile(path=PurePosixPath("tests/test_core.py"), source="def test_core():\n    pass\n"),
                    ExampleFile(path=PurePosixPath("extras/test_extra.py"), source="def test_extra():\n    pass\n"),
                ),
                focus_path=_EXAMPLE,
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="tests-inside-testpaths",
                title="Every test file sits under a configured root",
                outcome=ExpectedOutcome.NO_MATCH,
                files=(
                    ExampleFile(path=_EXAMPLE, source=_EXAMPLE_SOURCE),
                    ExampleFile(path=PurePosixPath("tests/test_core.py"), source="def test_core():\n    pass\n"),
                    ExampleFile(path=PurePosixPath("tests/unit/test_more.py"), source="def test_more():\n    pass\n"),
                ),
                focus_path=_EXAMPLE,
                expected_count=0,
                public=True,
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        settings = _load(path, source) if path.name in _CONFIG_NAMES and _is_active_config(path, source) else None
        outside = [] if settings is None else _uncollected(path.resolve().parent, settings)
        if not outside:
            return []
        shown = ", ".join(f"`{item}`" for item in outside[:_SHOWN])
        more = f" and {len(outside) - _SHOWN} more" if len(outside) > _SHOWN else ""
        return [
            Finding(
                path=path,
                line=_testpaths_line(source),
                code=self.documentation.code,
                message=(
                    f"{len(outside)} test file(s) sit outside `testpaths` and are never collected: {shown}{more}."
                ),
            )
        ]


_PRECEDENCE = ("pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")


def _is_active_config(path: Path, source: str) -> bool:
    for name in _PRECEDENCE:
        text = source if name == path.name else _sibling(path.parent / name)
        if text is not None and _configures_pytest(name, text):
            return name == path.name
    return False


def _sibling(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return None


def _configures_pytest(name: str, text: str) -> bool:
    if name == "pytest.ini":
        return True
    if name == "pyproject.toml":
        return _pytest_table(text) is not None
    parser = ConfigParser(interpolation=None)
    try:
        parser.read_string(text)
    except ConfigParserError:
        return False
    return parser.has_section("tool:pytest" if name == "setup.cfg" else "pytest")


def _load(path: Path, source: str) -> _Settings | None:
    if path.name == "pyproject.toml":
        return _toml_settings(source) if "pytest" in source else None
    if path.name in _CONFIG_NAMES and "testpaths" in source:
        return _ini_settings(path.name, source)
    return None


def _ini_settings(name: str, source: str) -> _Settings | None:
    parser = ConfigParser(interpolation=None)
    try:
        parser.read_string(source)
    except ConfigParserError:
        return None
    section = "tool:pytest" if name == "setup.cfg" else "pytest"
    if not parser.has_section(section):
        return None
    values: dict[str, JsonValue] = dict(parser.items(section))
    return _settings(values)


def _settings(mapping: dict[str, JsonValue]) -> _Settings | None:
    testpaths = _words(mapping.get("testpaths"))
    if not testpaths:
        return None
    return _Settings(
        testpaths=testpaths,
        python_files=_words(mapping.get("python_files")) or _DEFAULT_PATTERNS,
        norecursedirs=_words(mapping.get("norecursedirs")),
        ignores=_ignores(mapping.get("addopts"), "--ignore"),
        ignore_globs=_ignores(mapping.get("addopts"), "--ignore-glob"),
    )


def _words(value: JsonValue) -> tuple[str, ...]:
    match value:
        case str():
            return tuple(value.split())
        case list():
            return tuple(item for item in _Objects.model_validate(value, strict=True).root if isinstance(item, str))
        case _:
            return ()


def _ignores(addopts: JsonValue, option: str) -> tuple[str, ...]:
    try:
        tokens = shlex.split(addopts) if isinstance(addopts, str) else list(_words(addopts))
    except ValueError:
        return ()
    found: list[str] = []
    for index, token in enumerate(tokens):
        flag, separator, value = token.partition("=")
        if flag != option:
            continue
        if separator:
            found.append(value)
        elif index + 1 < len(tokens):
            found.append(tokens[index + 1])
    return tuple(found)


def _toml_settings(source: str) -> _Settings | None:
    pytest = _pytest_table(source)
    if pytest is None:
        return None
    options = _mapping(pytest.get("ini_options")) or pytest
    return _settings(options)


def _pytest_table(source: str) -> dict[str, JsonValue] | None:
    try:
        project = _Pyproject.model_validate(tomllib.loads(source))
    except tomllib.TOMLDecodeError, ValidationError:
        return None
    return None if project.tool is None else project.tool.pytest


def _mapping(value: JsonValue) -> dict[str, JsonValue]:
    try:
        return _Mapping.model_validate(value, strict=True).root
    except ValidationError:
        return {}


def _uncollected(base: Path, settings: _Settings) -> list[str]:
    roots = _roots(base, settings)
    if not roots:
        return []
    found: list[str] = []
    seen = 0
    for current, directories, files in os.walk(base):
        here = Path(current)
        directories[:] = sorted(d for d in directories if not _skipped_dir(base, here / d, settings))
        seen += len(files)
        found.extend(
            (here / name).relative_to(base).as_posix()
            for name in sorted(files)
            if _is_uncollected(here / name, base, settings, roots)
        )
        if seen > _MAX_FILES:
            break
    return found


def _roots(base: Path, settings: _Settings) -> tuple[Path, ...]:
    roots: list[Path] = []
    for entry in settings.testpaths:
        pattern = entry.removeprefix("./")
        roots.extend(match.resolve() for match in sorted(_expand(base, pattern)))
    return tuple(roots)


def _expand(base: Path, pattern: str) -> list[Path]:
    target = Path(pattern)
    if target.is_absolute():
        base, pattern = Path(target.anchor), target.relative_to(target.anchor).as_posix()
    try:
        return list(base.glob(pattern)) if pattern != "." else [base]
    except NotImplementedError, ValueError:
        return []


def _is_uncollected(file: Path, base: Path, settings: _Settings, roots: tuple[Path, ...]) -> bool:
    relative = file.relative_to(base).as_posix()
    ignored = {item.removeprefix("./") for item in settings.ignores}
    return (
        any(fnmatchcase(file.name, pattern) for pattern in settings.python_files)
        and relative not in ignored
        and not _glob_ignored(file, relative, settings.ignore_globs)
        and not any(file.resolve().is_relative_to(root) for root in roots)
        and _defines_tests(file)
    )


def _glob_ignored(file: Path, relative: str, patterns: tuple[str, ...]) -> bool:
    absolute = file.as_posix()
    return any(
        fnmatch(file.name, pattern)
        if "/" not in pattern
        else any(
            fnmatch(candidate, option) for candidate in (absolute, relative) for option in (pattern, f"*/{pattern}")
        )
        for pattern in patterns
    )


def _defines_tests(path: Path) -> bool:
    try:
        return _TEST_DEFINITION.search(path.read_text(encoding="utf-8", errors="replace")) is not None
    except OSError:
        return False


def _skipped_dir(base: Path, directory: Path, settings: _Settings) -> bool:
    name = directory.name
    if name.startswith(".") or name in _ALWAYS_PRUNED or name.endswith(".egg-info"):
        return True
    relative = directory.relative_to(base).as_posix()
    if any(fnmatchcase(name, pattern) or fnmatchcase(relative, pattern) for pattern in settings.norecursedirs):
        return True
    if any(fnmatchcase(relative, pattern.removeprefix("./").rstrip("/")) for pattern in settings.ignores):
        return True
    return _is_nested_project(directory)


def _is_nested_project(directory: Path) -> bool:
    return (directory / "pyproject.toml").is_file() or (directory / "pytest.ini").is_file()


def _testpaths_line(source: str) -> int:
    match = re.search(r"^\s*testpaths\b", source, re.MULTILINE)
    return source.count("\n", 0, match.start()) + 1 if match else 1
