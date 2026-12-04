from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass, field
import os
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, ClassVar, NamedTuple, final, override

from sarj_python_lint._prepared_sources import PreparedSourceInputs, read_scanned_source
from sarj_python_lint._source import symbol_prefilter_source
from sarj_python_lint.rule_base import (
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import comprehension_results
from sarj_python_lint.rules._first_party import FirstPartyFacts, distribution_root
from sarj_python_lint.rules._local_source import LocalSourceFacts
from sarj_python_lint.rules._paths import is_generated, is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._analysis_session import AnalysisSession
    from sarj_python_lint._file_context import PythonFileContext


_MIGRATION_PARTS = frozenset({"alembic", "migration", "migrations", "versions"})
_DESCRIPTOR_DECORATORS = frozenset({"classmethod", "staticmethod"})
_CLASS_PRESERVING_DECORATORS = frozenset(
    {
        ("typing", "final"),
        ("typing", "runtime_checkable"),
        ("typing_extensions", "final"),
        ("typing_extensions", "runtime_checkable"),
    }
)
_QUALIFIED_NAME_PARTS = 2
_SCAN_SKIP_PARTS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".nox",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".uv-cache",
        ".venv",
        "build",
        "dist",
        "generated",
        "node_modules",
        "site-packages",
        "vendor",
        "venv",
    }
)


@dataclass(frozen=True, slots=True)
class _Binding:
    module: str
    symbol: str | None


@dataclass(frozen=True, slots=True)
class _HiddenParameter:
    parameter: ast.arg
    uses_boolean_or: bool


class _LoadedModule(NamedTuple):
    tree: ast.Module
    path: Path


class _CanonicalSymbol(NamedTuple):
    module: str
    symbol: str


@dataclass(slots=True, kw_only=True)
class RuntimeConfigFacts:
    local_source: LocalSourceFacts
    source_inputs: PreparedSourceInputs | None
    modules: dict[Path, ast.Module] = field(default_factory=dict)
    stable_symbols: dict[Path, frozenset[str]] = field(default_factory=dict)
    composition_calls: dict[tuple[Path, str, str], bool] = field(default_factory=dict)
    canonical_symbols: dict[tuple[Path, str, str], _CanonicalSymbol] = field(default_factory=dict)

    @classmethod
    def for_session(cls, session: AnalysisSession) -> RuntimeConfigFacts:
        return cls(local_source=session.local_source, source_inputs=session.source_inputs)


@final
class NoHiddenConstructorFallback(Rule):
    _constructor_facts: RuntimeConfigFacts | None = None
    id = "no-hidden-constructor-fallback"
    code = "SARJ095"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        summary="Constructor option silently falls back to application settings when omitted.",
        rationale="Hidden configuration lookup obscures dependencies and makes construction vary with ambient application state.",
        remediation="Require the constructor argument and resolve any default at the composition root or call site.",
        category=RuleCategory.ARCHITECTURE,
        limitations=(
            "Detection requires a proven local settings provider and a first-party composition call; covers None fallbacks and settings attributes captured directly in module-level class constructor defaults.",
            "Provider instance, class, import and reexport names require one stable module binding. Reassignments, captures, global writers, wildcard imports and unknown class decorators conservatively exclude settings provenance; annotation-only declarations, read-only globals and stable typing final/runtime_checkable decorators remain valid.",
            "Tests, generated files, migrations, descriptors, library environment fallbacks, and unconstructed classes are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="ambient-settings-fallback",
                title="Constructor reads an implicit default from settings",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python("pyproject.toml", "[project]\nname = 'example'\nversion = '0.1.0'\n"),
                    ExampleFile.python("app/__init__.py", "\n"),
                    ExampleFile.python(
                        "app/config.py",
                        "from pydantic_settings import BaseSettings\n"
                        "class Settings(BaseSettings):\n"
                        "    MODEL: str = 'model'\n"
                        "settings = Settings()\n",
                    ),
                    ExampleFile.python(
                        "app/service.py",
                        "from app.config import settings\n\n"
                        "class Generator:\n"
                        "    def __init__(self, *, model: str | None = None) -> None:\n"
                        "        self.model = model or settings.MODEL\n\n"
                        "generator = Generator(model='explicit')\n",
                    ),
                ),
                focus_path=PurePosixPath("app/service.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="explicit-constructor-dependency",
                title="Constructor requires its dependency",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python("pyproject.toml", "[project]\nname = 'example'\nversion = '0.1.0'\n"),
                    ExampleFile.python("app/__init__.py", "\n"),
                    ExampleFile.python(
                        "app/config.py",
                        "from pydantic_settings import BaseSettings\n"
                        "class Settings(BaseSettings):\n"
                        "    MODEL: str = 'model'\n"
                        "settings = Settings()\n",
                    ),
                    ExampleFile.python(
                        "app/service.py",
                        "class Generator:\n"
                        "    def __init__(self, *, model: str) -> None:\n"
                        "        self.model = model\n\n"
                        "generator = Generator(model='explicit')\n",
                    ),
                ),
                focus_path=PurePosixPath("app/service.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def prepare_session(self, session: AnalysisSession) -> None:
        super().prepare_session(session)
        self._constructor_facts = RuntimeConfigFacts.for_session(session)

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if is_test_path(path) or context.generated or any(part.lower() in _MIGRATION_PARTS for part in path.parts):
            return []
        tree = context.tree
        if tree is None:
            return []

        first_party = context.session.first_party
        facts = self._constructor_facts if self._analysis_session is context.session else None
        if facts is None:
            facts = RuntimeConfigFacts.for_session(context.session)
        resolver = RuntimeConfigResolver(path, tree, first_party, facts)
        diagnostics: list[Diagnostic] = []

        def collect_hidden_constructors() -> None:
            for class_node in context.nodes(ast.ClassDef):
                init = next(
                    (
                        statement
                        for statement in reversed(class_node.body)
                        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and statement.name == "__init__"
                    ),
                    None,
                )
                if init is None or _is_descriptor(init):
                    continue
                default_shadowed = _default_scope(class_node, init) if class_node in tree.body else None
                hidden = _hidden_parameters(init, resolver, default_shadowed)
                if not hidden or not _has_composition_call(path, class_node.name, first_party, facts):
                    continue
                diagnostics.append(
                    Diagnostic(
                        path=path,
                        line=hidden[0].parameter.lineno,
                        col=hidden[0].parameter.col_offset + 1,
                        code=self.code,
                        message=_hidden_constructor_message(hidden),
                        severity=Severity.ERROR,
                    )
                )

        collect_hidden_constructors()
        return sorted(diagnostics, key=lambda diagnostic: (diagnostic.line, diagnostic.col))


def _is_descriptor(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(_tail(decorator) in _DESCRIPTOR_DECORATORS for decorator in node.decorator_list)


def _default_scope(owner: ast.ClassDef, init: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    collector = LocalBindingCollector()
    for statement in owner.body:
        if statement is init:
            break
        collector.visit(statement)
    return collector.names


def _hidden_parameters(
    init: ast.FunctionDef | ast.AsyncFunctionDef,
    resolver: RuntimeConfigResolver,
    default_shadowed: set[str] | None = None,
) -> list[_HiddenParameter]:
    positional = (*init.args.posonlyargs, *init.args.args)
    defaulted_positional = positional[-len(init.args.defaults) :] if init.args.defaults else ()
    positional_defaults = zip(defaulted_positional, init.args.defaults, strict=True)
    defaults = (*positional_defaults, *zip(init.args.kwonlyargs, init.args.kw_defaults, strict=True))
    captured = [
        _HiddenParameter(parameter, uses_boolean_or=False)
        for parameter, default in defaults
        if default is not None
        and default_shadowed is not None
        and resolver.is_runtime_config(default, default_shadowed)
    ]
    candidates = {
        parameter.arg: parameter
        for parameter, default in defaults
        if isinstance(default, ast.Constant) and default.value is None
    }
    if not candidates:
        return captured

    hidden: dict[str, bool] = {}
    rebound: set[str] = set()
    shadowed = set(scope_bindings(init))
    receiver = positional[0].arg if positional else None
    for statement in init.body:
        available = candidates.keys() - rebound
        for name, uses_boolean_or in _statement_fallbacks(statement, available, resolver, shadowed, receiver).items():
            hidden[name] = hidden.get(name, False) or uses_boolean_or
        rebound.update(_directly_bound_names(statement) & candidates.keys())
        shadowed.update(_directly_bound_names(statement))
    return captured + [
        _HiddenParameter(parameter, hidden[name]) for name, parameter in candidates.items() if name in hidden
    ]


def _statement_fallbacks(
    statement: ast.stmt,
    candidates: set[str],
    resolver: RuntimeConfigResolver,
    shadowed: set[str],
    receiver: str | None,
) -> dict[str, bool]:
    if isinstance(statement, ast.Assign):
        return _expression_fallbacks(statement.value, candidates, resolver, shadowed)
    if isinstance(statement, ast.AnnAssign) and statement.value is not None:
        return _expression_fallbacks(statement.value, candidates, resolver, shadowed)
    if not isinstance(statement, ast.If) or statement.orelse or len(statement.body) != 1:
        return {}
    parameter = _none_comparison_parameter(statement.test, candidates, expect_not=False)
    if parameter is None:
        return {}
    body = statement.body[0]
    match body:
        case ast.Assign():
            value = (
                body.value
                if len(body.targets) == 1 and _is_fallback_target(body.targets[0], parameter, receiver)
                else None
            )
        case ast.AnnAssign():
            value = body.value if _is_fallback_target(body.target, parameter, receiver) else None
        case _:
            value = None
    return {parameter: False} if value is not None and resolver.is_runtime_config(value, shadowed) else {}


def _expression_fallbacks(
    expression: ast.expr,
    candidates: set[str],
    resolver: RuntimeConfigResolver,
    shadowed: set[str],
) -> dict[str, bool]:
    if isinstance(expression, ast.BoolOp) and isinstance(expression.op, ast.Or):
        match expression.values:
            case [ast.Name(id=parameter), fallback] if parameter in candidates:
                return {parameter: True} if resolver.is_runtime_config(fallback, shadowed) else {}
            case _:
                return {}
    if not isinstance(expression, ast.IfExp):
        return {}
    not_none = _none_comparison_parameter(expression.test, candidates, expect_not=True)
    if (
        not_none is not None
        and isinstance(expression.body, ast.Name)
        and expression.body.id == not_none
        and resolver.is_runtime_config(expression.orelse, shadowed)
    ):
        return {not_none: False}
    is_none = _none_comparison_parameter(expression.test, candidates, expect_not=False)
    if (
        is_none is not None
        and isinstance(expression.orelse, ast.Name)
        and expression.orelse.id == is_none
        and resolver.is_runtime_config(expression.body, shadowed)
    ):
        return {is_none: False}
    return {}


def _none_comparison_parameter(test: ast.expr, candidates: set[str], *, expect_not: bool) -> str | None:
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or len(test.comparators) != 1:
        return None
    operator = test.ops[0]
    if expect_not != isinstance(operator, ast.IsNot):
        return None
    if not isinstance(operator, (ast.Is, ast.IsNot)):
        return None
    pairs = ((test.left, test.comparators[0]), (test.comparators[0], test.left))
    return next(
        (
            name.id
            for name, none_value in pairs
            if isinstance(name, ast.Name)
            and name.id in candidates
            and isinstance(none_value, ast.Constant)
            and none_value.value is None
        ),
        None,
    )


def _directly_bound_names(statement: ast.stmt) -> set[str]:
    match statement:
        case ast.Assign(targets=targets):
            return {name for target in targets for name in _target_names(target)}
        case ast.AnnAssign(target=target):
            return _target_names(target)
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            return {statement.name}
        case _:
            return set()


def _target_names(target: ast.expr) -> set[str]:
    match target:
        case ast.Name():
            return {target.id}
        case ast.Tuple() | ast.List():
            return {name for element in target.elts for name in _target_names(element)}
        case _:
            pass
    return set()


def _is_name(expression: ast.expr, name: str) -> bool:
    return isinstance(expression, ast.Name) and expression.id == name


def _is_fallback_target(expression: ast.expr, parameter: str, receiver: str | None) -> bool:
    return _is_name(expression, parameter) or (
        receiver is not None
        and isinstance(expression, ast.Attribute)
        and expression.attr == parameter
        and _is_name(expression.value, receiver)
    )


@final
class RuntimeConfigResolver:
    def __init__(
        self,
        path: Path,
        tree: ast.Module,
        first_party: FirstPartyFacts,
        facts: RuntimeConfigFacts,
    ) -> None:
        self._path = path
        self._tree = tree
        self._facts = facts
        self._root = distribution_root(path, facts=first_party)
        self._module = _module_name(path, self._root)
        self._imports = _imports(tree, self._module, is_package=path.name == "__init__.py")
        self._settings_cache: dict[tuple[str, str], bool] = {}
        self._settings_class_cache: dict[tuple[str, str], bool] = {}

    def is_runtime_config(self, expression: ast.expr, shadowed: set[str]) -> bool:
        return self._is_settings_attribute(expression, shadowed)

    def _is_settings_attribute(self, expression: ast.expr, shadowed: set[str]) -> bool:
        parts = _attribute_parts(expression)
        if parts is None or len(parts) < _QUALIFIED_NAME_PARTS:
            return False
        if parts[0] in shadowed:
            return False
        if parts[0] not in self._stable_symbols(_LoadedModule(self._tree, self._path)):
            return False
        resolved = _resolve_expression(expression, self._imports)
        if resolved is None:
            if self._module is None:
                return False
            resolved = (*self._module.split("."), *parts)
        for symbol_index in range(len(resolved) - 2, 0, -1):
            module = ".".join(resolved[:symbol_index])
            symbol = resolved[symbol_index]
            if self._is_settings_symbol(module, symbol):
                return True
        return False

    def _is_settings_symbol(self, module: str, symbol: str, seen: frozenset[tuple[str, str]] = frozenset()) -> bool:
        key = (module, symbol)
        cached = self._settings_cache.get(key)
        if cached is not None:
            return cached
        if key in seen:
            return False
        loaded = self._load_module(module)
        if loaded is None:
            self._settings_cache[key] = False
            return False
        tree = loaded.tree
        module_path = loaded.path
        stable = self._stable_symbols(loaded)
        if symbol not in stable:
            self._settings_cache[key] = False
            return False
        imports = _imports(tree, module, is_package=module_path.name == "__init__.py")
        classes = _base_settings_classes(tree, imports, stable)
        factory = _assigned_factory(tree, symbol)
        if factory is not None:
            resolved_factory = _resolve_expression(factory, imports)
            if isinstance(factory, ast.Name) and factory.id in classes:
                self._settings_cache[key] = True
                return True
            if resolved_factory is not None and len(resolved_factory) >= _QUALIFIED_NAME_PARTS:
                factory_module = ".".join(resolved_factory[:-1])
                if self._is_settings_class(factory_module, resolved_factory[-1]):
                    self._settings_cache[key] = True
                    return True
        binding = imports.get(symbol)
        result = (
            binding is not None
            and binding.symbol is not None
            and self._is_settings_symbol(binding.module, binding.symbol, seen | {key})
        )
        self._settings_cache[key] = result
        return result

    def _is_settings_class(
        self,
        module: str,
        symbol: str,
        seen: frozenset[tuple[str, str]] = frozenset(),
    ) -> bool:
        key = (module, symbol)
        cached = self._settings_class_cache.get(key)
        if cached is not None:
            return cached
        if key in seen:
            return False
        loaded = self._load_module(module)
        if loaded is None:
            self._settings_class_cache[key] = False
            return False
        tree = loaded.tree
        module_path = loaded.path
        stable = self._stable_symbols(loaded)
        if symbol not in stable:
            self._settings_class_cache[key] = False
            return False
        imports = _imports(tree, module, is_package=module_path.name == "__init__.py")
        if symbol in _base_settings_classes(tree, imports, stable):
            self._settings_class_cache[key] = True
            return True
        class_node = next(
            (node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == symbol),
            None,
        )
        result = class_node is not None and self._inherits_settings_class(class_node, imports, stable, seen | {key})
        self._settings_class_cache[key] = result
        return result

    def _inherits_settings_class(
        self,
        node: ast.ClassDef,
        imports: dict[str, _Binding],
        stable: frozenset[str],
        seen: frozenset[tuple[str, str]],
    ) -> bool:
        if not _class_decorators_preserve_type(node, imports, stable):
            return False
        for base in node.bases:
            resolved = _stable_import_reference(base, imports, stable)
            if resolved is None or len(resolved) < _QUALIFIED_NAME_PARTS:
                continue
            base_module, base_symbol = ".".join(resolved[:-1]), resolved[-1]
            if self._is_settings_class(base_module, base_symbol, seen):
                return True
        return False

    def _stable_symbols(self, loaded: _LoadedModule) -> frozenset[str]:
        cached = self._facts.stable_symbols.get(loaded.path)
        if cached is None:
            cached = _stable_module_symbols(loaded.tree)
            self._facts.stable_symbols[loaded.path] = cached
        return cached

    def _load_module(self, module: str) -> _LoadedModule | None:
        if module == self._module:
            return _LoadedModule(self._tree, self._path)
        path = self._facts.local_source.resolve_with(_module_path, module, self._root)
        if path is None:
            return None
        return _LoadedModule(_read_module(path, self._facts), path)


def _imports(tree: ast.Module, current_module: str | None, *, is_package: bool = False) -> dict[str, _Binding]:
    bindings: dict[str, _Binding] = {}
    for statement in tree.body:
        match statement:
            case ast.Import():
                _bind_import_modules(statement, bindings)
            case ast.ImportFrom():
                module = _absolute_module(statement, current_module, is_package=is_package)
                if module is None:
                    continue
                for alias in statement.names:
                    if alias.name != "*":
                        bindings[alias.asname or alias.name] = _Binding(module, alias.name)
            case _:
                for name in _directly_bound_names(statement):
                    bindings.pop(name, None)
    return bindings


def _absolute_module(node: ast.ImportFrom, current_module: str | None, *, is_package: bool) -> str | None:
    if node.level == 0:
        return node.module
    if current_module is None:
        return None
    package = current_module.split(".") if is_package else current_module.split(".")[:-1]
    keep = len(package) - (node.level - 1)
    if keep < 0:
        return None
    suffix = node.module.split(".") if node.module else []
    return ".".join([*package[:keep], *suffix])


def _resolve_expression(expression: ast.expr, imports: dict[str, _Binding]) -> tuple[str, ...] | None:
    parts = _attribute_parts(expression)
    if parts is None:
        return None
    binding = imports.get(parts[0])
    if binding is None:
        return None
    prefix = (*binding.module.split("."),) if binding.symbol is None else (*binding.module.split("."), binding.symbol)
    return (*prefix, *parts[1:])


def _attribute_parts(expression: ast.expr) -> tuple[str, ...] | None:
    match expression:
        case ast.Name():
            return (expression.id,)
        case ast.Attribute():
            parent = _attribute_parts(expression.value)
            return (*parent, expression.attr) if parent is not None else None
        case _:
            pass
    return None


def _base_settings_classes(tree: ast.Module, imports: dict[str, _Binding], stable: frozenset[str]) -> set[str]:
    classes = [
        statement
        for statement in tree.body
        if isinstance(statement, ast.ClassDef)
        and statement.name in stable
        and _class_decorators_preserve_type(statement, imports, stable)
    ]
    found = {
        node.name
        for node in classes
        if any(
            _stable_import_reference(base, imports, stable) == ("pydantic_settings", "BaseSettings")
            for base in node.bases
        )
    }
    changed = True
    while changed:
        changed = False
        for node in classes:
            if node.name not in found and any(isinstance(base, ast.Name) and base.id in found for base in node.bases):
                found.add(node.name)
                changed = True
    return found


def _class_decorators_preserve_type(node: ast.ClassDef, imports: dict[str, _Binding], stable: frozenset[str]) -> bool:
    return all(
        _stable_import_reference(decorator, imports, stable) in _CLASS_PRESERVING_DECORATORS
        for decorator in node.decorator_list
    )


def _stable_import_reference(
    expression: ast.expr, imports: dict[str, _Binding], stable: frozenset[str]
) -> tuple[str, ...] | None:
    parts = _attribute_parts(expression)
    if parts is None or parts[0] not in stable:
        return None
    return _resolve_expression(expression, imports)


def _stable_module_symbols(tree: ast.Module) -> frozenset[str]:
    if any(
        isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names) for node in ast.walk(tree)
    ):
        return frozenset()
    bindings: Counter[str] = Counter()
    for statement in tree.body:
        if isinstance(statement, ast.AnnAssign) and statement.value is None:
            continue
        collector = LocalBindingCollector()
        collector.visit(statement)
        bindings.update(collector.names)
    global_writes: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            collector = LocalBindingCollector()
            for statement in node.body:
                collector.visit(statement)
            global_writes.update(collector.names & collector.globals)
    return frozenset(name for name, count in bindings.items() if count == 1 and name not in global_writes)


def _assigned_factory(tree: ast.Module, symbol: str) -> ast.expr | None:
    for statement in tree.body:
        match statement:
            case ast.Assign():
                targets = statement.targets
                value = statement.value
            case ast.AnnAssign():
                targets = [statement.target]
                value = statement.value
            case _:
                continue
        if value is not None and isinstance(value, ast.Call) and any(_is_name(target, symbol) for target in targets):
            return value.func
    return None


def _module_name(path: Path, root: Path | None) -> str | None:
    if root is None:
        return None
    resolved_path = path.resolve()
    resolved_root = root.resolve()
    source_root = resolved_root / "src"
    try:
        relative = resolved_path.relative_to(source_root)
        is_package_root = False
    except ValueError:
        try:
            relative = resolved_path.relative_to(resolved_root)
        except ValueError:
            return None
        is_package_root = (resolved_root / "__init__.py").is_file()
    except OSError:
        return None
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    if is_package_root:
        parts.insert(0, root.name)
    return ".".join(parts) if parts else None


def _module_path(module: str, root: Path | None) -> Path | None:
    if root is None:
        return None
    parts = module.split(".")
    if (root / "__init__.py").is_file() and parts and parts[0] == root.name:
        parts = parts[1:]
    roots = (root, root / "src")
    relatives = (source_root.joinpath(*parts) for source_root in roots)
    candidates = (
        candidate for relative in relatives for candidate in (relative.with_suffix(".py"), relative / "__init__.py")
    )
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def _read_module(path: Path, facts: RuntimeConfigFacts) -> ast.Module:
    cached = facts.modules.get(path)
    if cached is not None:
        return cached
    try:
        tree = ast.parse(read_scanned_source(path, facts.source_inputs), filename=str(path))
    except OSError, SyntaxError, UnicodeError:
        tree = ast.Module(body=[], type_ignores=[])
    facts.modules[path] = tree
    return tree


def _tail(expression: ast.expr) -> str | None:
    parts = _attribute_parts(expression)
    return parts[-1] if parts else None


def _has_composition_call(
    path: Path,
    class_name: str,
    first_party: FirstPartyFacts,
    facts: RuntimeConfigFacts,
) -> bool:
    root = distribution_root(path, facts=first_party)
    module = _module_name(path, root)
    if root is None or module is None:
        return False
    return _distribution_calls_class(root, module, class_name, facts)


def _distribution_calls_class(
    root: Path,
    target_module: str,
    class_name: str,
    facts: RuntimeConfigFacts,
) -> bool:
    key = (root, target_module, class_name)
    if key in facts.composition_calls:
        return facts.composition_calls[key]
    result = _distribution_calls_class_uncached(root, target_module, class_name, facts)
    facts.composition_calls[key] = result
    return result


def _distribution_calls_class_uncached(
    root: Path,
    target_module: str,
    class_name: str,
    facts: RuntimeConfigFacts,
) -> bool:
    skip_directories = _SCAN_SKIP_PARTS | _MIGRATION_PARTS | {"test", "tests"}
    for directory, directory_names, file_names in os.walk(root):
        directory_names[:] = [name for name in directory_names if name.lower() not in skip_directories]
        for file_name in file_names:
            if not file_name.endswith(".py"):
                continue
            candidate = Path(directory) / file_name
            if _candidate_calls_class(candidate, root, target_module, class_name, facts):
                return True
    return False


def _candidate_calls_class(
    candidate: Path, root: Path, target_module: str, class_name: str, facts: RuntimeConfigFacts
) -> bool:
    if is_test_path(candidate):
        return False
    try:
        source = read_scanned_source(candidate, facts.source_inputs)
    except OSError, SyntaxError, UnicodeError:
        return False
    if class_name not in symbol_prefilter_source(source) or is_generated(candidate, source):
        return False
    try:
        tree = ast.parse(source, filename=str(candidate))
    except SyntaxError:
        return False
    module = _module_name(candidate, root)
    if module is None:
        return False
    imports = _imports(tree, module, is_package=candidate.name == "__init__.py")
    return _module_calls_class(tree, module, imports, root, target_module, class_name=class_name, facts=facts)


def _module_calls_class(
    tree: ast.Module,
    module: str,
    imports: dict[str, _Binding],
    root: Path,
    target_module: str,
    *,
    class_name: str,
    facts: RuntimeConfigFacts,
) -> bool:
    for node, shadowed in _calls_with_shadowing(tree):
        parts = _attribute_parts(node.func)
        if parts is not None and parts[0] in shadowed:
            continue
        resolved = _resolve_expression(node.func, imports)
        if resolved is None and isinstance(node.func, ast.Name):
            called_module, called_symbol = module, node.func.id
        elif resolved is not None and len(resolved) >= _QUALIFIED_NAME_PARTS:
            called_module, called_symbol = ".".join(resolved[:-1]), resolved[-1]
        else:
            continue
        if called_symbol != class_name:
            continue
        if _canonical_symbol(root, called_module, called_symbol, facts) == _CanonicalSymbol(target_module, class_name):
            return True
    return False


def _canonical_symbol(
    root: Path,
    module: str,
    symbol: str,
    facts: RuntimeConfigFacts,
) -> _CanonicalSymbol:
    key = (root, module, symbol)
    cached = facts.canonical_symbols.get(key)
    if cached is not None:
        return cached
    canonical = _canonical_symbol_inner(root, module, symbol, frozenset(), facts)
    facts.canonical_symbols[key] = canonical
    return canonical


def _canonical_symbol_inner(
    root: Path,
    module: str,
    symbol: str,
    seen: frozenset[tuple[str, str]],
    facts: RuntimeConfigFacts,
) -> _CanonicalSymbol:
    key = (module, symbol)
    if key in seen:
        return _CanonicalSymbol(module, symbol)
    path = facts.local_source.resolve_with(_module_path, module, root)
    if path is None:
        return _CanonicalSymbol(module, symbol)
    binding = _imports(_read_module(path, facts), module, is_package=path.name == "__init__.py").get(symbol)
    if binding is None or binding.symbol is None:
        return _CanonicalSymbol(module, symbol)
    return _canonical_symbol_inner(root, binding.module, binding.symbol, seen | {key}, facts)


def _calls_with_shadowing(
    node: ast.AST,
    shadowed: frozenset[str] = frozenset(),
    nested_scope_base: frozenset[str] | None = None,
) -> Iterator[tuple[ast.Call, frozenset[str]]]:
    match node:
        case ast.ListComp() | ast.SetComp() | ast.GeneratorExp():
            yield from _comprehension_calls(node.generators, (node.elt,), shadowed, nested_scope_base)
            return
        case ast.DictComp(generators=generators):
            yield from _comprehension_calls(generators, tuple(comprehension_results(node)), shadowed, nested_scope_base)
            return
        case ast.Lambda(args=args, body=body):
            outer_nodes = [*args.defaults, *(default for default in args.kw_defaults if default is not None)]
            for outer in outer_nodes:
                yield from _calls_with_shadowing(outer, shadowed, nested_scope_base)
            lexical_parent = nested_scope_base if nested_scope_base is not None else shadowed
            yield from _calls_with_shadowing(body, lexical_parent | scope_bindings(node))
            return
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            yield from _function_calls(node, shadowed, nested_scope_base)
            return
        case ast.ClassDef(decorator_list=decorators, bases=bases, keywords=keywords, body=body):
            for outer in (*decorators, *bases, *keywords):
                yield from _calls_with_shadowing(outer, shadowed, nested_scope_base)
            lexical_parent = nested_scope_base if nested_scope_base is not None else shadowed
            class_shadowed = lexical_parent | _class_bindings(node)
            for statement in body:
                yield from _calls_with_shadowing(statement, class_shadowed, lexical_parent)
            return
        case ast.Call():
            yield node, shadowed
        case _:
            pass
    for child in ast.iter_child_nodes(node):
        yield from _calls_with_shadowing(child, shadowed, nested_scope_base)


def scope_bindings(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> frozenset[str]:
    collector = LocalBindingCollector()
    for argument in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
        collector.names.add(argument.arg)
    if node.args.vararg is not None:
        collector.names.add(node.args.vararg.arg)
    if node.args.kwarg is not None:
        collector.names.add(node.args.kwarg.arg)
    body = [node.body] if isinstance(node, ast.Lambda) else node.body
    for statement in body:
        collector.visit(statement)
    return frozenset(collector.names - collector.globals)


def _class_bindings(node: ast.ClassDef) -> frozenset[str]:
    collector = LocalBindingCollector()
    for statement in node.body:
        collector.visit(statement)
    return frozenset(collector.names)


class LocalBindingCollector(ast.NodeVisitor):
    def __init__(self) -> None:
        self.names: set[str] = set()
        self.globals: set[str] = set()

    @override
    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.names.add(node.id)

    @override
    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name is not None:
            self.names.add(node.name)
        self.generic_visit(node)

    @override
    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name is not None:
            self.names.add(node.name)
        self.generic_visit(node)

    @override
    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        if node.name is not None:
            self.names.add(node.name)

    @override
    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest is not None:
            self.names.add(node.rest)
        self.generic_visit(node)

    @override
    def visit_Import(self, node: ast.Import) -> None:
        self.names.update(alias.asname or alias.name.partition(".")[0] for alias in node.names)

    @override
    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.names.update(alias.asname or alias.name for alias in node.names if alias.name != "*")

    @override
    def visit_Global(self, node: ast.Global) -> None:
        self.globals.update(node.names)

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.names.add(node.name)
        for outer in (
            *node.decorator_list,
            *node.args.defaults,
            *(default for default in node.args.kw_defaults if default is not None),
        ):
            self.visit(outer)

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.names.add(node.name)
        for outer in (
            *node.decorator_list,
            *node.args.defaults,
            *(default for default in node.args.kw_defaults if default is not None),
        ):
            self.visit(outer)

    @override
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.names.add(node.name)
        for outer in (*node.decorator_list, *node.bases, *node.keywords):
            self.visit(outer)

    @override
    def visit_Lambda(self, node: ast.Lambda) -> None:
        for default in (*node.args.defaults, *(value for value in node.args.kw_defaults if value is not None)):
            self.visit(default)

    @override
    def visit_ListComp(self, node: ast.ListComp) -> None:
        self.visit(node.elt)
        self._visit_generators(node.generators)

    @override
    def visit_SetComp(self, node: ast.SetComp) -> None:
        self.visit(node.elt)
        self._visit_generators(node.generators)

    @override
    def visit_DictComp(self, node: ast.DictComp) -> None:
        for result in comprehension_results(node):
            self.visit(result)
        self._visit_generators(node.generators)

    @override
    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self.visit(node.elt)
        self._visit_generators(node.generators)

    def _visit_generators(self, generators: list[ast.comprehension]) -> None:
        for generator in generators:
            self.visit(generator.iter)
            for condition in generator.ifs:
                self.visit(condition)


def _bind_import_modules(statement: ast.Import, bindings: dict[str, _Binding]) -> None:
    for alias in statement.names:
        bound = alias.asname or alias.name.partition(".")[0]
        module = alias.name if alias.asname else alias.name.partition(".")[0]
        bindings[bound] = _Binding(module, None)


def _comprehension_calls(
    generators: list[ast.comprehension],
    values: tuple[ast.expr, ...],
    shadowed: frozenset[str],
    nested_scope_base: frozenset[str] | None,
) -> Iterator[tuple[ast.Call, frozenset[str]]]:
    lexical_parent = nested_scope_base if nested_scope_base is not None else shadowed
    comprehension_shadowed = lexical_parent
    for index, generator in enumerate(generators):
        iterable_shadowed = shadowed if index == 0 else comprehension_shadowed
        yield from _calls_with_shadowing(generator.iter, iterable_shadowed)
        comprehension_shadowed |= frozenset(_target_names(generator.target))
        for condition in generator.ifs:
            yield from _calls_with_shadowing(condition, comprehension_shadowed)
    for value in values:
        yield from _calls_with_shadowing(value, comprehension_shadowed)


def _function_calls(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    shadowed: frozenset[str],
    nested_scope_base: frozenset[str] | None,
) -> Iterator[tuple[ast.Call, frozenset[str]]]:
    outer_nodes = [
        *node.decorator_list,
        *node.args.defaults,
        *(default for default in node.args.kw_defaults if default is not None),
    ]
    for outer in outer_nodes:
        yield from _calls_with_shadowing(outer, shadowed, nested_scope_base)
    lexical_parent = nested_scope_base if nested_scope_base is not None else shadowed
    local_shadowed = lexical_parent | scope_bindings(node)
    for statement in node.body:
        yield from _calls_with_shadowing(statement, local_shadowed)
    return


def _hidden_constructor_message(hidden: list[_HiddenParameter]) -> str:
    names = ", ".join(f"`{match.parameter.arg}`" for match in hidden)
    noun = "parameter" if len(hidden) == 1 else "parameters"
    verb = "falls" if len(hidden) == 1 else "fall"
    falsey_warning = (
        " A boolean `or` also treats explicit falsey values as omitted."
        if any(match.uses_boolean_or for match in hidden)
        else ""
    )
    return (
        f"Constructor {noun} {names} {verb} back to application settings when omitted; "
        "make the argument required and resolve the fallback at the call site or composition root."
        f"{falsey_warning}"
    )
