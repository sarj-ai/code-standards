import ast
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._ast_names import argument_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


class _HookKind(StrEnum):
    PROPERTY = "property"
    COMPUTED_FIELD = "computed_field"
    VALIDATOR = "validator"
    DUNDER = "dunder"


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_PURE_DUNDERS: Final = frozenset({"__eq__", "__hash__", "__repr__"})
_CACHED_PROPERTY: Final = "functools.cached_property"
_DECORATOR_KINDS: Final[Mapping[str, _HookKind]] = MappingProxyType(
    {
        "builtins.property": _HookKind.PROPERTY,
        "pydantic.computed_field": _HookKind.COMPUTED_FIELD,
        "pydantic.fields.computed_field": _HookKind.COMPUTED_FIELD,
        "pydantic.field_validator": _HookKind.VALIDATOR,
        "pydantic.model_validator": _HookKind.VALIDATOR,
        "pydantic.functional_validators.field_validator": _HookKind.VALIDATOR,
        "pydantic.functional_validators.model_validator": _HookKind.VALIDATOR,
    }
)
_EFFECT_MODULES: Final = frozenset(
    {"builtins", "datetime", "io", "os", "pathlib", "random", "secrets", "shutil", "subprocess", "time", "uuid"}
)
_WALL_CLOCK: Final = "wall-clock read"
_AMBIENT_CLOCK: Final = "ambient clock read"
_ENVIRONMENT: Final = "environment access"
_FILESYSTEM: Final = "filesystem I/O"
_PRNG: Final = "ambient PRNG read"
_CLOCK_OWNERS: Final = frozenset({"datetime.datetime", "datetime.date"})
_CLOCK_DATETIME_METHODS: Final = frozenset({"now", "utcnow", "today"})
_PATH_CLASSES: Final = frozenset({"pathlib.Path", "pathlib.PosixPath", "pathlib.WindowsPath"})
_PATH_IO_METHODS: Final = frozenset({"read_text", "read_bytes", "write_text", "write_bytes"})
_PATH_INSTANCE_METHODS: Final = _PATH_IO_METHODS | frozenset(
    {
        "exists",
        "glob",
        "is_dir",
        "is_file",
        "is_symlink",
        "iterdir",
        "lstat",
        "mkdir",
        "open",
        "rename",
        "replace",
        "resolve",
        "rglob",
        "rmdir",
        "stat",
        "touch",
        "unlink",
    }
)
_ENVIRON_NAMES: Final = frozenset({"os.environ", "os.environb"})
_ENVIRON_ATTRS: Final = frozenset({"environ", "environb"})
_EFFECTS: Final[Mapping[str, str]] = MappingProxyType(
    {
        **dict.fromkeys(
            (
                "time.time",
                "time.time_ns",
                "time.monotonic",
                "time.monotonic_ns",
                "time.perf_counter",
                "time.perf_counter_ns",
                "time.process_time",
                "time.process_time_ns",
                "time.thread_time",
                "time.thread_time_ns",
                "time.localtime",
                "time.gmtime",
                "time.ctime",
                "time.asctime",
            ),
            _AMBIENT_CLOCK,
        ),
        "time.sleep": "blocking sleep",
        **dict.fromkeys(("os.getenv", "os.putenv", "os.unsetenv"), _ENVIRONMENT),
        **dict.fromkeys(
            (
                "builtins.open",
                "io.open",
                "os.chdir",
                "os.getcwd",
                "os.listdir",
                "os.lstat",
                "os.makedirs",
                "os.mkdir",
                "os.open",
                "os.remove",
                "os.rename",
                "os.replace",
                "os.rmdir",
                "os.scandir",
                "os.stat",
                "os.unlink",
                "os.walk",
                *(f"{owner}.{method}" for owner in sorted(_PATH_CLASSES) for method in ("cwd", "home")),
            ),
            _FILESYSTEM,
        ),
        **dict.fromkeys(
            ("uuid.uuid1", "uuid.uuid4", "uuid.uuid6", "uuid.uuid7", "uuid.uuid8"), "non-deterministic ID generation"
        ),
    }
)
_PREFIX_EFFECTS: Final = (
    ("shutil.", _FILESYSTEM),
    ("subprocess.", "subprocess execution"),
    ("random.", _PRNG),
    ("secrets.", _PRNG),
)
_NESTING_STATEMENTS: Final[frozenset[type[ast.stmt]]] = frozenset(
    {
        ast.AsyncFor,
        ast.AsyncFunctionDef,
        ast.AsyncWith,
        ast.ClassDef,
        ast.For,
        ast.FunctionDef,
        ast.If,
        ast.Match,
        ast.Try,
        ast.TryStar,
        ast.While,
        ast.With,
    }
)
_MUTATING_CONTAINER_METHODS: Final = frozenset(
    {
        "__delitem__",
        "__setitem__",
        "add",
        "append",
        "appendleft",
        "clear",
        "difference_update",
        "discard",
        "extend",
        "extendleft",
        "insert",
        "intersection_update",
        "move_to_end",
        "pop",
        "popitem",
        "popleft",
        "remove",
        "reverse",
        "rotate",
        "setdefault",
        "sort",
        "subtract",
        "symmetric_difference_update",
        "update",
    }
)


_BAD_PROPERTY = """\
from datetime import UTC, datetime
from dataclasses import dataclass


@dataclass(frozen=True)
class AccessToken:
    expires_at: datetime

    @property
    def is_expired(self) -> bool:
        return datetime.now(UTC) >= self.expires_at
"""

_GOOD_PROPERTY = """\
from datetime import datetime
from dataclasses import dataclass


@dataclass(frozen=True)
class AccessToken:
    expires_at: datetime

    def is_expired_at(self, now: datetime) -> bool:
        return now >= self.expires_at
"""

_BAD_MUTATING_PROPERTY = """\
class Counter:
    def __init__(self) -> None:
        self.count = 0

    @property
    def next_value(self) -> int:
        self.count += 1
        return self.count
"""

_GOOD_MUTATING_PROPERTY = """\
from functools import cached_property


class Counter:
    def __init__(self, values: tuple[int, ...]) -> None:
        self.values = values
        self.count = 0

    def advance(self) -> int:
        self.count += 1
        return self.count

    @cached_property
    def total(self) -> int:
        return sum(self.values)
"""


@final
class NoImpureValueModelOrProperty(Rule):
    id = "no-impure-value-model-or-property"
    code = "SARJ732"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Keep value-model properties, computed fields, validators, and value dunders pure.",
        rationale=(
            "`@property`, `@computed_field`, `@field_validator`, `@model_validator`, and value dunders "
            "(`__eq__`, `__hash__`, `__repr__`) are expected to be pure, deterministic projections of their "
            "inputs. Reading the wall or ambient clock, sleeping, reading or writing the process environment, "
            "performing filesystem or subprocess I/O, drawing from the ambient PRNG or non-deterministic UUID "
            "generators, or mutating `self` inside properties, computed fields, and dunders couples value "
            "semantics to I/O and makes behavior time- and order-dependent."
        ),
        remediation=(
            "Pass timestamps, IDs, configuration values, and loaded file contents as explicit arguments or fields "
            "computed at the I/O boundary. Move stateful mutations out of properties and value dunders into "
            "explicit methods, or use `@functools.cached_property` for memoization."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks `@property`, `@builtins.property`, `@computed_field`, `@field_validator`, "
                "`@model_validator`, and class dunders `__eq__`, `__hash__`, and `__repr__` for import-resolved "
                "`datetime`/`date`/`time` clock reads and `time.sleep`; `os.environ`, `os.environb`, `os.getenv`, "
                "`os.putenv`, and `os.unsetenv`; filesystem I/O via `open`, `io.open`, `builtins.open`, "
                "`read_text`, `read_bytes`, `write_text`, `write_bytes`, I/O methods on `Path(...)` constructor "
                "calls, `Path.cwd()`, `Path.home()`, `os` filesystem calls, and `shutil.*`; `subprocess.*`; "
                "`random.*` and `secrets.*`; and `uuid.uuid1`, `uuid4`, `uuid6`, `uuid7`, and `uuid8`, including "
                "imports local to the hook body."
            ),
            (
                "Checks direct, chained, unpacked, subscript, delete, and mutating container method writes to "
                "`self.<attr>` in `@property`, `@computed_field`, `__eq__`, `__hash__`, and `__repr__`, exempting "
                "`@functools.cached_property` and lazy memoization (`if self._attr is None: self._attr = ...`). "
                "Field normalization writes in `@model_validator` are left to `SARJ401` on frozen models."
            ),
            (
                "Ruff DTZ003, DTZ005, and TID251 own general naive datetime.now() and datetime.utcnow() checks "
                "outside value-model hooks; this rule focuses on hook purity and still flags any clock read "
                "(aware or naive) inside checked hooks."
            ),
            "Effects hidden inside helper functions called from hooks are not followed. Tests, test support, and generated files are excluded.",
        ),
        examples={
            "clock-in-property": RuleExample(
                scenario="impure-property",
                title="A property reads the ambient wall clock",
                outcome=ExampleOutcome.MATCH,
                files={"app/token.py": _BAD_PROPERTY},
                focus_path="app/token.py",
                expected_count=1,
                public=True,
            ),
            "explicit-clock-parameter": RuleExample(
                scenario="impure-property",
                title="A method accepts the reference timestamp explicitly",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/token.py": _GOOD_PROPERTY},
                focus_path="app/token.py",
                expected_count=0,
                public=True,
            ),
            "mutating-property": RuleExample(
                scenario="mutating-property",
                title="A property mutates its receiver on every read",
                outcome=ExampleOutcome.MATCH,
                files={"app/counter.py": _BAD_MUTATING_PROPERTY},
                focus_path="app/counter.py",
                expected_count=1,
                public=True,
            ),
            "pure-method-or-cached-property": RuleExample(
                scenario="mutating-property",
                title="An explicit method mutates state and a cached property memoizes",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/counter.py": _GOOD_MUTATING_PROPERTY},
                focus_path="app/counter.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if is_test_path(context.path) or is_test_support_path(context.path) or not _has_hook_token(context.source):
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = context.module_imports
        hooks: list[_Hook] = []
        _collect_hooks(
            tree.body, hooks, imports, in_class=False, prop_unshadowed=imports.builtin_is_unshadowed("property")
        )
        if not hooks or context.generated:
            return []
        file_scope = _FileScope(
            bindings={
                name: target.module if target.symbol is None else f"{target.module}.{target.symbol}"
                for name, target in imports.bindings.items()
                if target.module.partition(".")[0] in _EFFECT_MODULES
            },
            open_unshadowed=imports.builtin_is_unshadowed("open"),
        )
        diagnostics = [
            Diagnostic(
                path=context.path,
                line=finding.node.lineno,
                col=finding.node.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=finding.message,
            )
            for hook in hooks
            for finding in _HookChecker(hook, file_scope).findings()
            if not context.suppressions.is_suppressed(finding.node.lineno, self.code)
        ]
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


@dataclass(frozen=True, slots=True)
class _Hook:
    fn: _Function
    kind: _HookKind


@dataclass(frozen=True, slots=True)
class _Finding:
    node: ast.expr
    message: str


@dataclass(frozen=True, slots=True)
class _FileScope:
    bindings: Mapping[str, str]
    open_unshadowed: bool


@dataclass(frozen=True, slots=True)
class _HookScope:
    module_bindings: Mapping[str, str]
    local_bound: frozenset[str]
    local_imports: Mapping[str, str | None]
    open_unshadowed: bool

    def target(self, name: str) -> str | None:
        if name in self.local_imports:
            return None if name in self.local_bound else self.local_imports[name]
        if name in self.local_bound:
            return None
        return self.module_bindings.get(name)

    def qualified_name(self, node: ast.expr) -> str | None:
        parts: list[str] = []
        current = node
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if not isinstance(current, ast.Name) or (target := self.target(current.id)) is None:
            return None
        parts.append(target)
        return ".".join(reversed(parts))

    def builtin_open(self) -> bool:
        return self.open_unshadowed and "open" not in self.local_bound and "open" not in self.local_imports


def _has_hook_token(source: str) -> bool:
    if "@" in source and (
        "property" in source or "computed_field" in source or "field_validator" in source or "model_validator" in source
    ):
        return True
    return "__eq__" in source or "__hash__" in source or "__repr__" in source


def _collect_hooks(
    statements: Sequence[ast.stmt], hooks: list[_Hook], imports: ImportIndex, *, in_class: bool, prop_unshadowed: bool
) -> None:
    for statement in statements:
        if type(statement) not in _NESTING_STATEMENTS:
            continue
        match statement:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                kind = _pure_hook_kind(statement, imports, in_class=in_class, prop_unshadowed=prop_unshadowed)
                if kind is not None:
                    hooks.append(_Hook(statement, kind))
                _collect_hooks(statement.body, hooks, imports, in_class=False, prop_unshadowed=prop_unshadowed)
            case ast.ClassDef():
                _collect_hooks(statement.body, hooks, imports, in_class=True, prop_unshadowed=prop_unshadowed)
            case _:
                for block in _nested_blocks(statement):
                    _collect_hooks(block, hooks, imports, in_class=in_class, prop_unshadowed=prop_unshadowed)


def _nested_blocks(statement: ast.stmt) -> list[list[ast.stmt]]:
    match statement:
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return [body, orelse]
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return [body]
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            return [body, orelse, finalbody, *(handler.body for handler in handlers)]
        case ast.Match(cases=cases):
            return [case.body for case in cases]
        case _:
            return []


def _pure_hook_kind(fn: _Function, imports: ImportIndex, *, in_class: bool, prop_unshadowed: bool) -> _HookKind | None:
    kind: _HookKind | None = None
    for decorator in fn.decorator_list:
        match decorator:
            case ast.Call(func=ast.Name(id="property")) | ast.Name(id="property") if prop_unshadowed:
                decorator_kind: _HookKind | None = _HookKind.PROPERTY
            case ast.Call(func=target) | target:
                qualified = imports.resolved_qualified_name(target)
                if qualified is None:
                    continue
                if qualified == _CACHED_PROPERTY:
                    return None
                decorator_kind = _DECORATOR_KINDS.get(qualified)
        if kind is None:
            kind = decorator_kind
    if kind is None and in_class and fn.name in _PURE_DUNDERS:
        return _HookKind.DUNDER
    return kind


@final
class _HookChecker:
    def __init__(self, hook: _Hook, file_scope: _FileScope) -> None:
        fn = hook.fn
        self._fn = fn
        self._file_scope = file_scope
        self._label = {
            _HookKind.PROPERTY: f"@property `{fn.name}`",
            _HookKind.COMPUTED_FIELD: f"@computed_field `{fn.name}`",
            _HookKind.VALIDATOR: f"validator `{fn.name}`",
            _HookKind.DUNDER: f"`{fn.name}`",
        }[hook.kind]
        positional = [*fn.args.posonlyargs, *fn.args.args]
        self._receiver = positional[0].arg if positional else "self"
        self._check_mutation = hook.kind is not _HookKind.VALIDATOR
        self._findings: list[_Finding] = []
        self._calls: list[ast.Call] = []
        self._references: list[ast.Name | ast.Attribute] = []
        self._local_bound = argument_names(fn.args)
        self._local_imports: dict[str, str | None] = {}
        self._memo_attrs: dict[int, str] = {}

    def findings(self) -> list[_Finding]:
        stack: list[ast.AST] = list(self._fn.body)
        while stack:
            node = stack.pop()
            if self._visit(node):
                stack.extend(child_nodes(node))
        scope = _HookScope(
            self._file_scope.bindings,
            frozenset(self._local_bound),
            self._local_imports,
            self._file_scope.open_unshadowed,
        )
        self._findings.extend(
            _Finding(
                call,
                f"{self._label} performs impure {effect} (`{ast.unparse(call.func)}`); "
                "pass the value explicitly from the I/O boundary instead.",
            )
            for call in self._calls
            if (effect := _call_effect(call, scope)) is not None
        )
        self._findings.extend(
            _Finding(
                reference,
                f"{self._label} accesses ambient process environment (`{qualified}`); "
                "inject configuration explicitly instead.",
            )
            for reference in self._references
            if (qualified := scope.qualified_name(reference)) in _ENVIRON_NAMES
        )
        return self._findings

    def _visit(self, node: ast.AST) -> bool:
        match node:
            case ast.Name(ctx=ast.Load()):
                self._references.append(node)
                return False
            case (
                ast.Name(id=name)
                | ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.ClassDef(name=name)
            ):
                self._local_bound.add(name)
                return False
            case ast.Call():
                self._calls.append(node)
                if self._check_mutation and (mutated := _mutated_container(node, self._receiver)) is not None:
                    self._report_mutation(mutated)
            case ast.Attribute(attr=attr) if attr in _ENVIRON_ATTRS:
                self._references.append(node)
            case ast.Import() | ast.ImportFrom():
                _bind_local_imports(node, self._local_imports)
            case (
                ast.arg(arg=name)
                | ast.ExceptHandler(name=str() as name)
                | ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
            ):
                self._local_bound.add(name)
            case ast.If(test=test, body=body) if self._check_mutation:
                if (memo_attr := _lazy_memo_attr(test, self._receiver)) is not None:
                    self._memo_attrs.update(dict.fromkeys(map(id, body), memo_attr))
            case ast.Assign() if self._check_mutation:
                self._check_store(node, self._memo_attrs.get(id(node)))
            case ast.stmt() if self._check_mutation:
                self._check_store(node, None)
            case _:
                pass
        return True

    def _check_store(self, statement: ast.stmt, memo_attr: str | None) -> None:
        for target in _store_targets(statement):
            for attribute in _mutated_attributes(target, self._receiver, memo_attr):
                self._report_mutation(attribute)

    def _report_mutation(self, attribute: ast.Attribute) -> None:
        self._findings.append(
            _Finding(
                attribute,
                f"{self._label} mutates `{self._receiver}.{attribute.attr}`; keep properties and value dunders "
                "side-effect free (or use `@functools.cached_property` for memoization).",
            )
        )


def _bind_local_imports(node: ast.Import | ast.ImportFrom, local_imports: dict[str, str | None]) -> None:
    match node:
        case ast.Import(names=names):
            for alias in names:
                root = alias.name.partition(".")[0]
                _bind_local_import(local_imports, alias.asname or root, alias.name if alias.asname else root)
        case ast.ImportFrom(module=str(module), level=0, names=names):
            for alias in names:
                if alias.name != "*":
                    _bind_local_import(local_imports, alias.asname or alias.name, f"{module}.{alias.name}")
        case ast.ImportFrom(names=names):
            for alias in names:
                if alias.name != "*":
                    _bind_local_import(local_imports, alias.asname or alias.name, None)


def _bind_local_import(local_imports: dict[str, str | None], local: str, target: str | None) -> None:
    local_imports[local] = target if local_imports.get(local, target) == target else None


def _call_effect(call: ast.Call, scope: _HookScope) -> str | None:
    match call.func:
        case ast.Name(id="open") if scope.builtin_open():
            return _FILESYSTEM
        case ast.Attribute(attr=attr) if attr in _PATH_IO_METHODS:
            return _FILESYSTEM
        case ast.Attribute(attr=attr, value=ast.Call(func=constructor)) if (
            attr in _PATH_INSTANCE_METHODS and scope.qualified_name(constructor) in _PATH_CLASSES
        ):
            return _FILESYSTEM
        case _:
            pass
    if (qualified := scope.qualified_name(call.func)) is None:
        return None
    if (effect := _EFFECTS.get(qualified)) is not None:
        return effect
    owner, _, attr = qualified.rpartition(".")
    if owner in _CLOCK_OWNERS and attr in _CLOCK_DATETIME_METHODS:
        return _WALL_CLOCK
    return next((effect for prefix, effect in _PREFIX_EFFECTS if qualified.startswith(prefix)), None)


def _store_targets(node: ast.stmt) -> list[ast.expr]:
    match node:
        case ast.Assign(targets=targets):
            return targets
        case ast.Delete(targets=targets):
            return targets
        case ast.AnnAssign(target=target, value=ast.expr()):
            return [target]
        case ast.AugAssign(target=target):
            return [target]
        case _:
            return []


def _receiver_attribute(node: ast.expr, receiver: str) -> ast.Attribute | None:
    match node:
        case ast.Attribute(value=ast.Name(id=name)) if name == receiver:
            return node
        case _:
            return None


def _mutated_attributes(target: ast.expr, receiver: str, memo_attr: str | None) -> Iterator[ast.Attribute]:
    match target:
        case ast.Tuple(elts=elements) | ast.List(elts=elements):
            for element in elements:
                yield from _mutated_attributes(element, receiver, memo_attr)
        case ast.Starred(value=value):
            yield from _mutated_attributes(value, receiver, memo_attr)
        case ast.Subscript():
            base = target.value
            while isinstance(base, ast.Subscript):
                base = base.value
            if (attribute := _receiver_attribute(base, receiver)) is not None:
                yield attribute
        case ast.Attribute(attr=attr):
            if attr != memo_attr and _receiver_attribute(target, receiver) is not None:
                yield target
        case _:
            pass


def _mutated_container(call: ast.Call, receiver: str) -> ast.Attribute | None:
    match call.func:
        case ast.Attribute(attr=attr, value=value) if attr in _MUTATING_CONTAINER_METHODS:
            return _receiver_attribute(value, receiver)
        case _:
            return None


def _lazy_memo_attr(test: ast.expr, receiver: str) -> str | None:
    match test:
        case ast.Compare(
            left=ast.Attribute(value=ast.Name(id=name), attr=attr),
            ops=[ast.Is()],
            comparators=[ast.Constant(value=None)],
        ) if name == receiver and attr.startswith("_"):
            return attr
        case _:
            return None
