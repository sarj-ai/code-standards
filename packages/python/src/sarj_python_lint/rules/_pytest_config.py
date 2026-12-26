import ast
from configparser import ConfigParser, Error as ConfigParserError
from dataclasses import dataclass
import shlex
import tomllib
from typing import TYPE_CHECKING, Final, NamedTuple, TypeIs, final
from warnings import catch_warnings, simplefilter

from sarj_python_lint.json_boundary import is_object_mapping
from sarj_python_lint.rules._ast_names import terminal_name


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint.rules._imports import ImportIndex


_MAX_ANCESTORS: Final = 24
_PLUGIN_FLAG: Final = "-p"
_PLUGIN_FLAG_LEN: Final = len(_PLUGIN_FLAG)
_FIXTURE_QUALIFIED_NAMES: Final = frozenset({"pytest.fixture", "pytest_asyncio.fixture"})
_DEDICATED_FILES: Final = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini")
_FILES_IN_PYTEST_ORDER: Final = (*_DEDICATED_FILES, "pyproject.toml", "tox.ini", "setup.cfg")


@dataclass(frozen=True, slots=True)
class _ParsedAddoptsPlugins:
    plugins: tuple[str, ...]
    has_unparsed: bool


class PytestConfig(NamedTuple):
    directory: Path
    asyncio_auto: bool
    asyncio_function_loop_scope: bool = True
    uses_fixtures: bool = False
    addopts_plugins: tuple[str, ...] = ()
    pythonpath: tuple[str, ...] = ()
    has_unparsed_addopts: bool = False


@final
class PytestConfigFacts:
    def __init__(self) -> None:
        self._configs: dict[Path, PytestConfig | None] = {}

    def nearest(self, path: Path) -> PytestConfig | None:
        for directory in list(path.absolute().parents)[:_MAX_ANCESTORS]:
            if directory not in self._configs:
                self._configs[directory] = _directory_config(directory)
            if (config := self._configs[directory]) is not None:
                return config
        return None


def conftest_trees(path: Path, config: PytestConfig | None) -> Iterator[ast.Module | None]:
    for directory in list(path.absolute().parents)[:_MAX_ANCESTORS]:
        conftest = directory / "conftest.py"
        if conftest.is_file():
            try:
                with catch_warnings():
                    simplefilter("ignore", SyntaxWarning)
                    tree = ast.parse(conftest.read_text(encoding="utf-8"))
                yield tree
            except OSError, UnicodeError, SyntaxError, MemoryError, RecursionError:
                yield None
        if config is not None and directory == config.directory:
            return


def is_fixture_name(expression: ast.expr, *, imports: ImportIndex | None = None) -> bool:
    if (terminal_name(expression) or "").endswith("fixture"):
        return True
    if imports is None:
        return False
    return imports.resolved_qualified_name(expression) in _FIXTURE_QUALIFIED_NAMES


def _directory_config(directory: Path) -> PytestConfig | None:
    for name in _FILES_IN_PYTEST_ORDER:
        path = directory / name
        if not path.is_file():
            continue
        try:
            options = _options(path)
        except OSError, UnicodeError, tomllib.TOMLDecodeError, ConfigParserError:
            return PytestConfig(directory, asyncio_auto=False)
        if is_object_mapping(options):
            raw_addopts = options.get("addopts")
            overridden = "asyncio" in str(raw_addopts or "")
            parsed_addopts = _parse_addopts_plugins(raw_addopts)
            return PytestConfig(
                directory,
                options.get("asyncio_mode") == "auto" and not overridden,
                options.get("asyncio_default_test_loop_scope") in {None, "function"},
                "usefixtures" in options,
                parsed_addopts.plugins,
                _parse_pythonpath(options.get("pythonpath")),
                parsed_addopts.has_unparsed,
            )
        if name in _DEDICATED_FILES:
            return PytestConfig(directory, asyncio_auto=False)
    return None


def _parse_addopts_plugins(raw: object) -> _ParsedAddoptsPlugins:
    if (args := _tokenize_addopts(raw)) is None:
        return _ParsedAddoptsPlugins((), has_unparsed=True)
    plugins: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == _PLUGIN_FLAG:
            if index + 1 >= len(args):
                return _ParsedAddoptsPlugins(tuple(plugins), has_unparsed=True)
            _append_addopts_plugin(plugins, args[index + 1])
            index += 2
        elif arg.startswith(_PLUGIN_FLAG) and len(arg) > _PLUGIN_FLAG_LEN:
            _append_addopts_plugin(plugins, arg[_PLUGIN_FLAG_LEN:])
            index += 1
        else:
            index += 1
    return _ParsedAddoptsPlugins(tuple(plugins), has_unparsed=False)


def _tokenize_addopts(raw: object) -> list[str] | None:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            return shlex.split(raw)
        except ValueError:
            return None
    if _is_object_list(raw):
        args: list[str] = []
        for item in raw:
            if not isinstance(item, str):
                return None
            args.append(item)
        return args
    return None


def _append_addopts_plugin(plugins: list[str], plugin: str) -> None:
    if not plugin.startswith("no:"):
        plugins.append(plugin)


def _parse_pythonpath(raw: object) -> tuple[str, ...]:
    if isinstance(raw, str):
        return tuple(raw.split())
    if _is_object_list(raw):
        return tuple(item for item in raw if isinstance(item, str))
    return ()


def _is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _options(path: Path) -> object:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".toml":
        document = tomllib.loads(text)
        table = _entry(_entry(document, "tool") if path.name == "pyproject.toml" else document, "pytest")
        return _entry(table, "ini_options") or table
    parser = ConfigParser(interpolation=None)
    parser.read_string(text)
    section = "tool:pytest" if path.name == "setup.cfg" else "pytest"
    return dict(parser.items(section)) if parser.has_section(section) else None


def _entry(table: object, key: str) -> object:
    return table.get(key) if is_object_mapping(table) else None
