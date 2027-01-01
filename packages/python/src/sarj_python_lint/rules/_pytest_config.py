import ast
from configparser import ConfigParser, Error as ConfigParserError
from dataclasses import dataclass
import os
import re
import shlex
import sys
import tomllib
from typing import TYPE_CHECKING, Final, NamedTuple, TypeIs, final
from warnings import catch_warnings, simplefilter

from sarj_python_lint.json_boundary import is_object_mapping
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import PositiveInt

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_MAX_ANCESTORS: Final = 24
_PLUGIN_FLAG: Final = "-p"
_OVERRIDE_FLAG: Final = "-o"
_CONFIG_SHORT_FLAG: Final = "-c"
_CONFIG_LONG_FLAG: Final = "--config-file"
_CONFIG_LONG_PREFIX: Final = "--config-file="
_HYPOTHESIS_PROFILE_FLAG: Final = "--hypothesis-profile"
_HYPOTHESIS_PROFILE_PREFIX: Final = "--hypothesis-profile="
_HYPOTHESIS_PROFILE_ENV: Final = "HYPOTHESIS_PROFILE"
_PROFILE_OVERRIDE_RE: Final = re.compile(r"\b(?:env_files|pythonpath)\s*=")
_SHORT_FLAG_MIN_LEN: Final = 2
_NO_ARG_SHORT_FLAGS: Final = frozenset("vqxslaAEhV")
_STANDALONE_VALUE_SHORT_FLAGS: Final = frozenset({"-k", "-m", "-c", "-W", "-r", "-n"})
_LONG_STR_ID_STRATEGY_OPTION: Final = "parametrize_long_str_id_strategy"
_FIXTURE_QUALIFIED_NAMES: Final = frozenset({"pytest.fixture", "pytest_asyncio.fixture"})
_DEDICATED_FILES: Final = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini")
_FILES_IN_PYTEST_ORDER: Final = (*_DEDICATED_FILES, "pyproject.toml", "tox.ini", "setup.cfg")
_TOML_CONFIG_FILES: Final = ("pytest.toml", ".pytest.toml", "pyproject.toml")
_INI_CONFIG_FILES: Final = ("pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg")
_COLLECTION_ONLY_OPTIONS: Final = frozenset(
    {"minversion", "testpaths", "python_files", "python_classes", "python_functions", "norecursedirs", "markers"}
)


@dataclass(frozen=True, slots=True)
class ResolvedModule:
    path: Path
    tree: ast.Module | None


@dataclass(frozen=True, slots=True)
class _PluginPathCacheEntry:
    path: Path | None


@dataclass(frozen=True, slots=True)
class _PluginCacheKey:
    origin_dir: Path
    config_dir: Path | None
    pythonpath: tuple[str, ...]
    workspace_dirs: tuple[Path, ...]
    module_name: str


@dataclass(frozen=True, slots=True)
class HypothesisAncestorKey:
    origin_dir: Path
    config_dir: Path | None


@dataclass(frozen=True, slots=True)
class _SearchRootsKey:
    origin_dir: Path
    config_dir: Path | None
    pythonpath: tuple[str, ...]
    workspace_dirs: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class _ParsedAddopts:
    plugins: tuple[str, ...]
    ini_overrides: tuple[str, ...] = ()
    overrides_asyncio: bool = False
    overrides_hypothesis_profile: bool = False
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
    hypothesis_profile_overridden: bool = False
    workspace_dirs: tuple[Path, ...] = ()


@final
class PytestConfigFacts:
    def __init__(self) -> None:
        self._configs: dict[Path, PytestConfig | None] = {}
        self._collection_only_dirs: dict[Path, bool] = {}
        self._hypothesis_configs: dict[Path, PytestConfig] = {}
        self._pytest_env_overrides: dict[Path, bool] = {}
        self._top_level_names: dict[Path, frozenset[str]] = {}
        self._file_texts: dict[Path, str | None] = {}
        self._parsed_modules: dict[Path, ast.Module | None] = {}
        self._resolved_plugin_paths: dict[_PluginCacheKey, _PluginPathCacheEntry] = {}
        self._search_roots_cache: dict[_SearchRootsKey, tuple[Path, ...]] = {}
        self._local_top_packages_cache: dict[_SearchRootsKey, frozenset[str]] = {}
        self.hypothesis_ancestor_cache: dict[HypothesisAncestorKey, bool] = {}

    def nearest(self, path: Path) -> PytestConfig | None:
        for directory in list(path.absolute().parents)[:_MAX_ANCESTORS]:
            if directory not in self._configs:
                self._configs[directory] = _directory_config(directory)
            if (config := self._configs[directory]) is not None:
                return config
        return None

    def has_collection_only_ancestry(self, path: Path) -> bool:
        for directory in path.absolute().parents:
            if directory not in self._collection_only_dirs:
                self._collection_only_dirs[directory] = _directory_has_collection_only_config(directory)
            if not self._collection_only_dirs[directory]:
                return False
        return True

    def hypothesis_config(self, path: Path) -> PytestConfig | None:
        if (config := self.nearest(path)) is None or config.hypothesis_profile_overridden:
            return config
        directory = config.directory
        if directory not in self._hypothesis_configs:
            members = _uv_workspace_member_dirs(directory)
            self._hypothesis_configs[directory] = config._replace(
                hypothesis_profile_overridden=members is None, workspace_dirs=members or ()
            )
        return self._hypothesis_configs[directory]

    def pytest_env_overrides(self, directory: Path) -> bool:
        if directory not in self._pytest_env_overrides:
            self._pytest_env_overrides[directory] = pytest_env_overrides_hypothesis_profile(directory)
        return self._pytest_env_overrides[directory]

    def top_level_names(self, directory: Path) -> frozenset[str]:
        if directory not in self._top_level_names:
            self._top_level_names[directory] = _scan_top_level_names(directory)
        return self._top_level_names[directory]

    def read_text_cached(self, path: Path) -> str | None:
        if path not in self._file_texts:
            try:
                self._file_texts[path] = path.read_text(encoding="utf-8")
            except OSError, UnicodeError:
                self._file_texts[path] = None
        return self._file_texts[path]

    def parsed_module(self, path: Path) -> ast.Module | None:
        if path not in self._parsed_modules:
            if (text := self.read_text_cached(path)) is None:
                self._parsed_modules[path] = None
            else:
                self._parsed_modules[path] = _parse_source_text(text)
        return self._parsed_modules[path]

    def cached_plugin_path(self, key: _PluginCacheKey) -> _PluginPathCacheEntry | None:
        return self._resolved_plugin_paths.get(key)

    def store_plugin_path(self, key: _PluginCacheKey, path: Path | None) -> None:
        self._resolved_plugin_paths[key] = _PluginPathCacheEntry(path)

    def search_roots(
        self, origin_path: Path, context: PythonFileContext, config: PytestConfig | None
    ) -> tuple[Path, ...]:
        key = _search_roots_key(origin_path.parent, config)
        if key not in self._search_roots_cache:
            self._search_roots_cache[key] = tuple(_compute_plugin_search_roots(origin_path, context, config))
        return self._search_roots_cache[key]

    def local_top_packages(
        self, origin_path: Path, context: PythonFileContext, config: PytestConfig | None
    ) -> frozenset[str]:
        key = _search_roots_key(origin_path.parent, config)
        if key not in self._local_top_packages_cache:
            names: set[str] = set()
            for root in self.search_roots(origin_path, context, config):
                names.update(self.top_level_names(root))
            self._local_top_packages_cache[key] = frozenset(names)
        return self._local_top_packages_cache[key]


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
            return PytestConfig(
                directory,
                asyncio_auto=False,
                parametrize_long_str_id_strategy="unknown",
                hypothesis_profile_overridden=True,
            )
        if is_object_mapping(options):
            raw_addopts = options.get("addopts")
            parsed_addopts = _parse_addopts(raw_addopts)
            return PytestConfig(
                directory,
                options.get("asyncio_mode") == "auto"
                and not parsed_addopts.overrides_asyncio
                and not parsed_addopts.has_unparsed,
                options.get("asyncio_default_test_loop_scope") in {None, "function"},
                "usefixtures" in options or _has_ini_override(parsed_addopts, "usefixtures"),
                parsed_addopts.plugins,
                _parse_pythonpath(options.get("pythonpath")),
                parsed_addopts.has_unparsed,
                _parse_long_str_id_strategy(options, raw_addopts, parsed_addopts),
                parsed_addopts.overrides_hypothesis_profile or _env_overrides_hypothesis_profile(options),
            )
        if name in _DEDICATED_FILES:
            return PytestConfig(directory, asyncio_auto=False)
    return None


def _directory_has_collection_only_config(directory: Path) -> bool:
    if any((directory / name).exists() for name in ("conftest.py", *_INI_CONFIG_FILES)):
        return False
    for name in _TOML_CONFIG_FILES:
        path = directory / name
        if not path.is_file():
            continue
        try:
            options = _options(path)
        except OSError, UnicodeError, tomllib.TOMLDecodeError:
            return False
        if options is None:
            continue
        if not is_object_mapping(options) or not options.keys() <= _COLLECTION_ONLY_OPTIONS:
            return False
    return True


def _has_ini_override(parsed: _ParsedAddopts, name: str) -> bool:
    return any(item.partition("=")[0].strip() == name for item in parsed.ini_overrides)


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


@dataclass(frozen=True, slots=True)
class _ParsedOption:
    flag: str
    value: str
    next_index: PositiveInt | None


def _parse_addopts(raw: object) -> _ParsedAddopts:
    if (args := _tokenize_addopts(raw)) is None:
        return _ParsedAddopts((), overrides_asyncio=True, overrides_hypothesis_profile=True, has_unparsed=True)
    plugins: list[str] = []
    ini_overrides: list[str] = []
    overrides_asyncio = False
    overrides_hypothesis = False
    index = 0
    while index < len(args) and args[index] != "--":
        arg = args[index]
        if arg in _STANDALONE_VALUE_SHORT_FLAGS:
            overrides_hypothesis = overrides_hypothesis or arg == _CONFIG_SHORT_FLAG
            index += 2
            continue
        if (option := _parse_value_option(args, index)) is not None:
            if option.next_index is None:
                return _ParsedAddopts(
                    tuple(plugins),
                    tuple(ini_overrides),
                    overrides_asyncio=True,
                    overrides_hypothesis_profile=True,
                    has_unparsed=True,
                )
            index = option.next_index
            overrides_asyncio = (
                _apply_flag_value(option.flag, option.value, plugins, ini_overrides) or overrides_asyncio
            )
            continue
        overrides_asyncio = _record_long_arg(arg, ini_overrides) or overrides_asyncio
        overrides_hypothesis = overrides_hypothesis or _arg_overrides_hypothesis_profile(arg)
        index += 1
    overrides_hypothesis = overrides_hypothesis or any(_ini_override_targets_hypothesis(item) for item in ini_overrides)
    return _ParsedAddopts(
        tuple(plugins),
        tuple(ini_overrides),
        overrides_asyncio=overrides_asyncio,
        overrides_hypothesis_profile=overrides_hypothesis,
        has_unparsed=False,
    )


def _parse_value_option(args: Sequence[str], index: int) -> _ParsedOption | None:
    arg = args[index]
    if (short := _match_bundled_short_flag(arg)) is not None:
        flag, attached = short.flag, short.attached
    elif arg == "--override-ini":
        flag, attached = _OVERRIDE_FLAG[1], ""
    else:
        return None
    if (consumed := _consume_flag_value(args, index, attached)) is None:
        return _ParsedOption(flag, "", None)
    return _ParsedOption(flag, consumed.value, consumed.next_index)


def _arg_overrides_hypothesis_profile(arg: str) -> bool:
    return (
        arg in {_HYPOTHESIS_PROFILE_FLAG, _CONFIG_LONG_FLAG}
        or arg.startswith((_HYPOTHESIS_PROFILE_PREFIX, _CONFIG_LONG_PREFIX, "@"))
        or (arg.startswith(_CONFIG_SHORT_FLAG) and not arg.startswith("--") and len(arg) > len(_CONFIG_SHORT_FLAG))
    )


def _ini_override_targets_hypothesis(item: str) -> bool:
    return _HYPOTHESIS_PROFILE_ENV in item or _PROFILE_OVERRIDE_RE.search(item) is not None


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
    if not plugin.startswith("no:"):
        plugins.append(plugin)
    return "asyncio" in plugin.lower()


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


def _env_overrides_hypothesis_profile(options: Mapping[object, object]) -> bool:
    return _HYPOTHESIS_PROFILE_ENV in str(options.get("env")) or _has_env_files(options)


def _has_env_files(options: Mapping[object, object]) -> bool:
    raw = options.get("env_files")
    if isinstance(raw, str):
        return bool(raw.strip())
    return raw is not None and (not _is_object_list(raw) or bool(raw))


def pytest_env_overrides_hypothesis_profile(directory: Path) -> bool:
    pyproject = directory / "pyproject.toml"
    if not pyproject.is_file():
        return False
    try:
        document = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return True
    tool = _entry(document, "tool")
    pytest_options = _entry(tool, "pytest")
    if is_object_mapping(pytest_options) and "ini_options" in pytest_options and len(pytest_options) > 1:
        return True
    pytest_env = _entry(tool, "pytest_env")
    if not is_object_mapping(pytest_env):
        return False
    if any(_HYPOTHESIS_PROFILE_ENV in str(key) for key in pytest_env):
        return True
    return _has_env_files(pytest_env)


def _parse_source_text(text: str) -> ast.Module | None:
    try:
        with catch_warnings():
            simplefilter("ignore", SyntaxWarning)
            return ast.parse(text)
    except SyntaxError, MemoryError, RecursionError:
        return None


@dataclass(frozen=True, slots=True)
class _TopLevelPlugins:
    target: ast.Name
    names: tuple[str, ...] | None


def declared_pytest_plugins(tree: ast.Module) -> tuple[str, ...] | None:
    top_targets: set[ast.Name] = set()
    found: list[str] = []
    for statement in tree.body:
        if (extracted := _extract_top_level_plugins(statement)) is None:
            continue
        if extracted.names is None:
            return None
        top_targets.add(extracted.target)
        found.extend(extracted.names)
    for node in walk_ast(tree):
        if _has_non_literal_pytest_plugins_ref(node, top_targets):
            return None
    return tuple(found)


def _extract_top_level_plugins(statement: ast.stmt) -> _TopLevelPlugins | None:
    match statement:
        case ast.Assign(targets=[ast.Name(id="pytest_plugins") as target], value=value):
            return _TopLevelPlugins(target, _parse_plugin_sequence(value))
        case ast.AnnAssign(target=ast.Name(id="pytest_plugins") as target, value=ast.expr() as value):
            return _TopLevelPlugins(target, _parse_plugin_sequence(value))
        case _:
            return None


def _parse_plugin_sequence(value: ast.expr) -> tuple[str, ...] | None:
    match value:
        case ast.Constant(value=str(text)) if text:
            return (text,)
        case ast.List(elts=items) | ast.Tuple(elts=items):
            if all(isinstance(item, ast.Constant) and isinstance(item.value, str) and item.value for item in items):
                return tuple(
                    item.value for item in items if isinstance(item, ast.Constant) and isinstance(item.value, str)
                )
            return None
        case _:
            return None


def _has_non_literal_pytest_plugins_ref(node: ast.AST, top_targets: Collection[ast.Name]) -> bool:
    match node:
        case ast.alias(name=name, asname=asname) if (asname or name.split(".", 1)[0]) == "pytest_plugins":
            return True
        case ast.Attribute(attr="pytest_plugins"):
            return True
        case ast.Name(id="pytest_plugins") if node not in top_targets:
            return True
        case _:
            return False


def _scan_top_level_names(directory: Path) -> frozenset[str]:
    try:
        with os.scandir(directory) as entries:
            return _collect_top_level_names(entries)
    except OSError:
        return frozenset()


def _collect_top_level_names(entries: Iterable[os.DirEntry[str]]) -> frozenset[str]:
    names: set[str] = set()
    for entry in entries:
        if entry.name.endswith(".py"):
            names.add(entry.name.removesuffix(".py"))
        elif entry.is_dir(follow_symlinks=True):
            names.add(entry.name)
    return frozenset(names)


def resolve_import_path(
    origin_path: Path, module_name: str | None, level: int, context: PythonFileContext, config: PytestConfig | None
) -> Path | None:
    if level > 0:
        base = origin_path.parent
        for _ in range(level - 1):
            base = base.parent
        if not module_name:
            return None
        parts = module_name.split(".")
        if any(not part.isidentifier() for part in parts):
            return None
        target = base.joinpath(*parts)
        for candidate in (target.with_suffix(".py"), target / "__init__.py"):
            if candidate.is_file():
                return candidate.absolute()
        return None
    if not module_name:
        return None
    return _resolve_module_path_cached(origin_path, module_name, context, config)


def has_local_top_package(
    origin_path: Path, top_package: str, context: PythonFileContext, config: PytestConfig | None
) -> bool:
    if not top_package.isidentifier():
        return False
    facts = context.session.pytest_config
    if top_package in facts.local_top_packages(origin_path, context, config):
        return True
    return (
        config is None
        and origin_path.parent.name == top_package
        and origin_path.parent.parent != origin_path.parent
        and top_package in facts.top_level_names(origin_path.parent.parent)
    )


def resolve_plugin_module(
    origin_path: Path, module_name: str, context: PythonFileContext, config: PytestConfig | None
) -> ResolvedModule | None:
    if context.session.project is not None and (unit := context.session.project.source_unit(module_name)) is not None:
        return ResolvedModule(unit.path.absolute(), unit.tree)
    if (resolved := _resolve_module_path_cached(origin_path, module_name, context, config)) is None:
        return None
    return ResolvedModule(resolved, context.session.pytest_config.parsed_module(resolved))


def _resolve_module_path_cached(
    origin_path: Path, module_name: str, context: PythonFileContext, config: PytestConfig | None
) -> Path | None:
    facts = context.session.pytest_config
    key = _PluginCacheKey(
        origin_path.parent,
        None if config is None else config.directory,
        () if config is None else config.pythonpath,
        () if config is None else config.workspace_dirs,
        module_name,
    )
    if (cached := facts.cached_plugin_path(key)) is not None:
        return cached.path
    resolved = _uncached_resolve_module_path(origin_path, module_name, context, config)
    facts.store_plugin_path(key, resolved)
    return resolved


def _uncached_resolve_module_path(
    origin_path: Path, module_name: str, context: PythonFileContext, config: PytestConfig | None
) -> Path | None:
    if context.session.project is not None and (unit := context.session.project.source_unit(module_name)) is not None:
        return unit.path.absolute()
    parts = module_name.split(".")
    if any(not part.isidentifier() for part in parts):
        return None
    top = parts[0]
    facts = context.session.pytest_config
    roots = list(facts.search_roots(origin_path, context, config))
    if config is None and origin_path.parent.name == top and origin_path.parent.parent not in roots:
        roots.append(origin_path.parent.parent)
    matched_top = False
    for root in roots:
        if top not in facts.top_level_names(root):
            continue
        matched_top = True
        target = root.joinpath(*parts)
        for candidate in (target.with_suffix(".py"), target / "__init__.py"):
            if candidate.is_file():
                return candidate.absolute()
    if not matched_top and (top in sys.stdlib_module_names or config is not None):
        return None
    resolved = context.session.local_source.resolve_module(
        origin_path, module_name, 0, facts=context.session.first_party
    )
    return None if resolved is None else resolved.absolute()


def _search_roots_key(origin_dir: Path, config: PytestConfig | None) -> _SearchRootsKey:
    return _SearchRootsKey(
        origin_dir,
        None if config is None else config.directory,
        () if config is None else config.pythonpath,
        () if config is None else config.workspace_dirs,
    )


def _compute_plugin_search_roots(
    origin_path: Path, context: PythonFileContext, config: PytestConfig | None
) -> list[Path]:
    roots: list[Path] = []
    if config is not None:
        _append_intermediate_ancestors(roots, origin_path.parent, config.directory)
        _append_unique_roots(
            roots,
            (
                config.directory,
                config.directory / "src",
                *((config.directory / entry).resolve() for entry in config.pythonpath),
                *config.workspace_dirs,
            ),
        )
    else:
        roots.append(origin_path.parent)
        _append_package_roots(roots, origin_path.parent)
    if (project_root := context.session.first_party.project_root(origin_path)) is not None:
        _append_unique_roots(roots, (project_root,))
        if (src_dir := project_root / "src").is_dir():
            _append_unique_roots(roots, (src_dir,))
    return roots


def _append_intermediate_ancestors(roots: list[Path], origin_dir: Path, stop_dir: Path) -> None:
    current = origin_dir
    for _ in range(_MAX_ANCESTORS):
        if current not in roots:
            roots.append(current)
        if current in {stop_dir, current.parent}:
            break
        current = current.parent


def _append_package_roots(roots: list[Path], origin_dir: Path) -> None:
    current = origin_dir
    while (current / "__init__.py").is_file() and current.parent != current:
        current = current.parent
    if current != origin_dir:
        _append_unique_roots(roots, (current,))


def _append_unique_roots(roots: list[Path], candidates: Iterable[Path]) -> None:
    for candidate in candidates:
        if candidate not in roots:
            roots.append(candidate)


def _uv_workspace_member_dirs(config_directory: Path) -> tuple[Path, ...] | None:
    pyproject = config_directory / "pyproject.toml"
    if not pyproject.is_file():
        return ()
    try:
        document = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return None
    entries = _entry(_entry(_entry(_entry(document, "tool"), "uv"), "workspace"), "members")
    return _explicit_member_dirs(config_directory, entries)


def _explicit_member_dirs(config_directory: Path, entries: object) -> tuple[Path, ...] | None:
    if entries is None:
        return ()
    if not _is_object_list(entries):
        return None
    dirs: list[Path] = []
    for member in entries:
        if (
            not isinstance(member, str)
            or not member
            or any(ch in member for ch in "*?[\x00")
            or member.startswith("/")
            or ".." in member.split("/")
        ):
            return None
        member_dir = config_directory / member
        if member_dir.is_dir():
            dirs.append(member_dir)
            src_dir = member_dir / "src"
            if src_dir.is_dir():
                dirs.append(src_dir)
    return tuple(dirs)
