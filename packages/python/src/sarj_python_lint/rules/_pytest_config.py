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
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import PositiveInt

    from sarj_python_lint.rules._imports import ImportIndex


_MAX_ANCESTORS: Final = 24
_PLUGIN_FLAG: Final = "-p"
_OVERRIDE_FLAG: Final = "-o"
_SHORT_FLAG_MIN_LEN: Final = 2
_NO_ARG_SHORT_FLAGS: Final = frozenset("vqxslaAEhV")
_STANDALONE_VALUE_SHORT_FLAGS: Final = frozenset({"-k", "-m", "-c", "-W", "-r", "-n"})
_LONG_STR_ID_STRATEGY_OPTION: Final = "parametrize_long_str_id_strategy"
_FIXTURE_QUALIFIED_NAMES: Final = frozenset({"pytest.fixture", "pytest_asyncio.fixture"})
_DEDICATED_FILES: Final = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini")
_FILES_IN_PYTEST_ORDER: Final = (*_DEDICATED_FILES, "pyproject.toml", "tox.ini", "setup.cfg")


@dataclass(frozen=True, slots=True)
class _ParsedAddopts:
    plugins: tuple[str, ...]
    ini_overrides: tuple[str, ...] = ()
    overrides_asyncio: bool = False
    has_unparsed: bool = False


class PytestConfig(NamedTuple):
    directory: Path
    asyncio_auto: bool
    asyncio_function_loop_scope: bool = True
    uses_fixtures: bool = False
    addopts_plugins: tuple[str, ...] = ()
    pythonpath: tuple[str, ...] = ()
    has_unparsed_addopts: bool = False
    parametrize_long_str_id_strategy: str | None = None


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
            return PytestConfig(directory, asyncio_auto=False, parametrize_long_str_id_strategy="unknown")
        if is_object_mapping(options):
            raw_addopts = options.get("addopts")
            parsed_addopts = _parse_addopts(raw_addopts)
            return PytestConfig(
                directory,
                options.get("asyncio_mode") == "auto"
                and not parsed_addopts.overrides_asyncio
                and not parsed_addopts.has_unparsed,
                options.get("asyncio_default_test_loop_scope") in {None, "function"},
                "usefixtures" in options,
                parsed_addopts.plugins,
                _parse_pythonpath(options.get("pythonpath")),
                parsed_addopts.has_unparsed,
                _parse_long_str_id_strategy(options, raw_addopts, parsed_addopts),
            )
        if name in _DEDICATED_FILES:
            return PytestConfig(directory, asyncio_auto=False)
    return None


@dataclass(frozen=True, slots=True)
class _ShortFlagMatch:
    flag: str
    attached: str


def _parse_long_str_id_strategy(
    options: Mapping[object, object], raw_addopts: object, parsed_addopts: _ParsedAddopts
) -> str | None:
    raw = options.get(_LONG_STR_ID_STRATEGY_OPTION)
    strategy = raw.strip() if isinstance(raw, str) else None
    if parsed_addopts.has_unparsed and _LONG_STR_ID_STRATEGY_OPTION in str(raw_addopts or ""):
        return "unknown"
    for item in parsed_addopts.ini_overrides:
        key, sep, value = item.partition("=")
        if sep and key.strip() == _LONG_STR_ID_STRATEGY_OPTION:
            strategy = value.strip()
    return strategy


def _parse_addopts(raw: object) -> _ParsedAddopts:
    if (args := _tokenize_addopts(raw)) is None:
        return _ParsedAddopts((), overrides_asyncio=True, has_unparsed=True)
    plugins: list[str] = []
    ini_overrides: list[str] = []
    overrides_asyncio = False
    index = 0
    while index < len(args) and args[index] != "--":
        arg = args[index]
        if arg in _STANDALONE_VALUE_SHORT_FLAGS:
            index += 2
            continue
        if (short := _match_bundled_short_flag(arg)) is not None:
            if (consumed := _consume_flag_value(args, index, short.attached)) is None:
                return _ParsedAddopts(tuple(plugins), tuple(ini_overrides), overrides_asyncio=True, has_unparsed=True)
            index = consumed.next_index
            overrides_asyncio = (
                _apply_flag_value(short.flag, consumed.value, plugins, ini_overrides) or overrides_asyncio
            )
            continue
        if arg == "--override-ini":
            if (consumed := _consume_flag_value(args, index, "")) is None:
                return _ParsedAddopts(tuple(plugins), tuple(ini_overrides), overrides_asyncio=True, has_unparsed=True)
            index = consumed.next_index
            overrides_asyncio = (
                _apply_flag_value(_OVERRIDE_FLAG[1], consumed.value, plugins, ini_overrides) or overrides_asyncio
            )
            continue
        overrides_asyncio = _record_long_arg(arg, ini_overrides) or overrides_asyncio
        index += 1
    return _ParsedAddopts(tuple(plugins), tuple(ini_overrides), overrides_asyncio=overrides_asyncio, has_unparsed=False)


@dataclass(frozen=True, slots=True)
class _ConsumedFlag:
    value: str
    next_index: PositiveInt


def _consume_flag_value(args: Sequence[str], index: int, attached: str) -> _ConsumedFlag | None:
    if attached:
        return _ConsumedFlag(attached, index + 1)
    if index + 1 < len(args):
        return _ConsumedFlag(args[index + 1], index + 2)
    return None


def _record_long_arg(arg: str, ini_overrides: list[str]) -> bool:
    if arg.startswith("--override-ini="):
        override = arg.split("=", 1)[1]
        ini_overrides.append(override)
        return "asyncio" in override.lower()
    return arg.startswith("--asyncio")


def _match_bundled_short_flag(arg: str) -> _ShortFlagMatch | None:
    if not arg.startswith("-") or arg.startswith("--") or len(arg) < _SHORT_FLAG_MIN_LEN:
        return None
    flags = arg[1:]
    for pos, ch in enumerate(flags):
        if ch in {_PLUGIN_FLAG[1], _OVERRIDE_FLAG[1]}:
            return _ShortFlagMatch(ch, flags[pos + 1 :])
        if ch not in _NO_ARG_SHORT_FLAGS:
            return None
    return None


def _apply_flag_value(flag: str, value: str, plugins: list[str], ini_overrides: list[str]) -> bool:
    if flag == _PLUGIN_FLAG[1]:
        return _record_addopts_plugin(plugins, value)
    ini_overrides.append(value)
    return "asyncio" in value.lower()


def _record_addopts_plugin(plugins: list[str], plugin: str) -> bool:
    if "asyncio" in plugin.lower():
        return True
    if not plugin.startswith("no:"):
        plugins.append(plugin)
    return False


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
        if path.name == "pyproject.toml":
            return _toml_pytest_options(_entry(_entry(document, "tool"), "pytest"))
        return _entry(document, "pytest")
    parser = ConfigParser(interpolation=None)
    parser.read_string(text)
    section = "tool:pytest" if path.name == "setup.cfg" else "pytest"
    return dict(parser.items(section)) if parser.has_section(section) else None


def _toml_pytest_options(table: object) -> object:
    if not is_object_mapping(table) or not table:
        return None
    if "ini_options" not in table:
        return table
    ini_options = table["ini_options"]
    if len(table) == 1:
        return ini_options
    if is_object_mapping(ini_options) and ini_options:
        return {}
    return table


def _entry(table: object, key: str) -> object:
    return table.get(key) if is_object_mapping(table) else None
