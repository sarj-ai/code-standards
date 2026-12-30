from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass
from types import MappingProxyType
from typing import (
    TYPE_CHECKING,
    ClassVar,
    NamedTuple,
    final,
    override,
)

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
from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._ast_names import dotted_name as _dotted
from sarj_python_lint.rules._closed_helpers import dynamic_namespace
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


_CONFIG_ATTRS = frozenset({"return_value", "side_effect"})
_EXCLUDED_MOCK_KEYWORDS = frozenset({None, "new", "new_callable", "_mock_delegate", "wraps"})
_BUILTIN_NAMESPACE = MappingProxyType[str, object](vars(builtins))
_EXCEPTION_TYPES = frozenset(
    name for name, value in _BUILTIN_NAMESPACE.items() if isinstance(value, type) and issubclass(value, BaseException)
)

_MOCK_CONSTRUCTORS = frozenset(
    {
        "AsyncMock",
        "MagicMock",
        "Mock",
        "NonCallableMagicMock",
        "NonCallableMock",
        "create_autospec",
    }
)
_MOCKER_CONFIGURATORS = _MOCK_CONSTRUCTORS | {"patch"}
_UNITTEST_MOCK = frozenset({"unittest.mock"})
_MOCKER = "mocker"
_PATCH_OBJECT_POSITIONAL_ARGUMENTS = 2

_NOT_CALLED_ASSERTIONS = frozenset({"assert_not_called", "assert_not_awaited"})

_INTROSPECTION_ATTRS = frozenset(
    {
        "await_args",
        "await_args_list",
        "await_count",
        "call_args",
        "call_args_list",
        "call_count",
        "called",
        "method_calls",
        "mock_calls",
        "reset_mock",
    }
)
_CHILD_EXCLUDED_ATTRS = _CONFIG_ATTRS | _INTROSPECTION_ATTRS | frozenset({"attach_mock", "configure_mock"})

_STRICT_EFFECT_NODES = (
    ast.Call,
    ast.Await,
    ast.Subscript,
    ast.Attribute,
    ast.Compare,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.AugAssign,
    ast.JoinedStr,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.If,
    ast.Return,
    ast.Yield,
    ast.YieldFrom,
    ast.Raise,
    ast.Delete,
)
_MOCKER_BULK_RESET_ATTRS = frozenset({"resetall", "stopall"})

_ASSERT_PREFIX = "assert"

_FUNC_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)

_NESTED_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@final
class ReviewOnlyMockSetup(Diagnostic):
    __slots__ = ()

    @override
    def format(self) -> str:
        return f"{super().format()} (no fix because an import, patch, or other code may observe this mock setup)"


class _Finding(NamedTuple):
    node: ast.stmt | ast.expr
    message: str
    overwrite: ast.stmt | None = None
    patched: bool = False


class _MockOrigin(NamedTuple):
    name: str
    binding: ast.AST
    call: ast.Call
    owner: ast.AST
    explicit_attrs: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ChildMutations:
    assigned: frozenset[str]
    dynamic_roots: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ConfigureMockEntry:
    target: str
    attr: str
    value: ast.expr


@dataclass(frozen=True, slots=True)
class _ConfigureMockConfig:
    call: ast.Call
    entries: tuple[_ConfigureMockEntry, ...]


@dataclass(frozen=True, slots=True)
class _BlockWithOwner:
    owner: ast.AST
    statements: list[ast.stmt]


@dataclass(frozen=True, slots=True)
class _AssertedContext:
    fn: ast.FunctionDef | ast.AsyncFunctionDef
    origins: Mapping[str, _MockOrigin]
    mutations: _ChildMutations
    provenance: ResourceProvenance
    has_mocker_fixture: bool
    loaded_configs: set[str]
    introspected: set[str]
    effect_limits: Mapping[str, int]
    strict_last_effect: int


class UnusedMockSetup(Rule):
    id: str = "no-provably-dead-mock-configuration"
    code: str = "SARJ067"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        summary="Remove mock behavior configuration proven unable to affect a test.",
        rationale=(
            "A mock behavior value is dead when a same-path write replaces it before observation, or when a "
            "terminal exact-path assertion proves the configured mock was never called."
        ),
        remediation=(
            "Delete the earlier inert configuration, retaining the mock constructor and binding when removing a keyword, or place the intended action before reconfiguration; "
            "delete behavior configuration contradicted by a terminal never-called assertion."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Safe fixes remove only proven inert standalone configuration assignments; proven inert constructor keywords are removed while preserving the constructor, binding and annotation. Commented, annotated, `configure_mock(...)`, and `with patch(...)` or `@patch(...)` keyword configurations remain review-only, as do setups separated from an overwrite by an import or patch call, and setups on patched mocks (`@patch`, `with patch`, or `mocker.patch`) that are only proven unused by a never-called assertion: imports or other code can still observe the patched name.",
            "Only non-generated test paths and stable local names initialized from unittest.mock constructors, `with patch(...) as ...` / `patch.object(...)` context managers, conservative `@patch(...)` / `@patch.object(...)` decorator parameters, or an unshadowed pytest-mock fixture, plus unassigned dotted auto-children rooted at those mocks, are analyzed. Dotted stores, assigned children, configured return-value chains, `wraps`/replacement/unpacked options, parameterizing or unknown decorators, dynamic namespace access, and direct constructor-root or builtin namespace mutation are excluded. Unseen external mutations are not resolved.",
            "Only same-block overwrites and exact-path terminal never-called assertions are checked; defensive fail-fast builtin exception (or exception-sequence) `side_effect` guards on never-called assertions, assertions inside non-patch `with` or `try...finally` blocks, mocks passed as call arguments or otherwise escaped to cross-module helpers or teardown callbacks, trailing property/subscript/operator reads on active patches, uncertain evaluation, native setter/iteration effects, custom hash/equality, control flow, and reads are excluded. Configuration values require literal, unary-literal, builtin `frozenset`, or native primitive provenance.",
        ),
        examples={
            "overwritten-mock-setup": RuleExample(
                title="Mock return value is overwritten before use",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_billing.py": "from unittest.mock import Mock\n\ndef test_charge():\n    charge = Mock()\n    charge.return_value = 1\n    charge.return_value = 2\n    assert charge() == 2\n"
                },
                focus_path="tests/test_billing.py",
                expected_count=1,
                public=True,
            ),
            "mock-used-before-reset": RuleExample(
                title="Test uses each configured value",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_billing.py": "from unittest.mock import Mock\n\ndef test_charge():\n    charge = Mock()\n    charge.return_value = 1\n    assert charge() == 1\n    charge.return_value = 2\n    assert charge() == 2\n"
                },
                focus_path="tests/test_billing.py",
                expected_count=0,
                public=True,
            ),
            "safe-autofix-subset": RuleExample(
                title="A proven subset has a convergent automatic fix",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_service.py": "from unittest.mock import Mock\n"
                    "def test_value():\n"
                    "    value = Mock(return_value=1)\n"
                    "    value.return_value = 2\n"
                    "    assert value() == 2\n"
                },
                fixed_files={
                    "tests/test_service.py": "from unittest.mock import Mock\n"
                    "def test_value():\n"
                    "    value = Mock()\n"
                    "    value.return_value = 2\n"
                    "    assert value() == 2\n"
                },
                focus_path="tests/test_service.py",
                expected_count=1,
            ),
        },
        aliases=("unused-mock-setup",),
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_test_path(path) or context.generated:
            return []
        tree = context.tree
        if tree is None or dynamic_namespace(context):
            return []

        functions = context.nodes(*_FUNC_NODES)
        if not any(_has_mock_origin_candidate(fn) for fn in functions):
            return []
        provenance = context.resource_provenance
        if not provenance.builtin_namespace_untouched:
            return []
        seen: set[tuple[int, int]] = set()
        diags: list[Diagnostic] = []
        for fn in functions:
            findings = list(_dead_setups(fn, provenance))
            if not findings:
                continue
            observers = _intervening_imports_or_patches(fn, provenance)
            for finding in findings:
                position = (finding.node.lineno, finding.node.col_offset + 1)
                if position in seen:
                    continue
                seen.add(position)
                diagnostic = ReviewOnlyMockSetup if _requires_review(finding, observers) else Diagnostic
                diags.append(
                    diagnostic(
                        path=path,
                        line=position[0],
                        col=position[1],
                        code=self.code,
                        severity=Severity.ERROR,
                        message=finding.message,
                    )
                )
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


def _intervening_imports_or_patches(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, provenance: ResourceProvenance
) -> list[ast.stmt | ast.Call]:
    has_mocker_fixture = _has_unshadowed_mocker_fixture(fn)
    return [
        node
        for node in _owned_nodes(fn)
        if isinstance(node, ast.Import | ast.ImportFrom)
        or (isinstance(node, ast.Call) and _is_patch_call(node, provenance, has_mocker_fixture=has_mocker_fixture))
    ]


def _requires_review(finding: _Finding, observers: Sequence[ast.stmt | ast.Call]) -> bool:
    if finding.overwrite is None:
        return finding.patched
    setup = finding.node
    end = (setup.end_lineno or setup.lineno, setup.end_col_offset or setup.col_offset)
    limit = (finding.overwrite.lineno, finding.overwrite.col_offset)
    return any(end <= (node.lineno, node.col_offset) < limit for node in observers)


def _has_mock_origin_candidate(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if any(
        isinstance(statement, ast.Assign | ast.AnnAssign) and isinstance(statement.value, ast.Call)
        for statement in fn.body
    ) or (
        fn.decorator_list
        and (fn.args.posonlyargs or fn.args.args)
        and any(isinstance(decorator, ast.Call) for decorator in fn.decorator_list)
    ):
        return True
    return any(
        isinstance(node, ast.With | ast.AsyncWith)
        and any(
            isinstance(item.context_expr, ast.Call) and isinstance(item.optional_vars, ast.Name) for item in node.items
        )
        for node in _owned_nodes(fn)
    )


def _dead_setups(fn: ast.FunctionDef | ast.AsyncFunctionDef, provenance: ResourceProvenance) -> Iterator[_Finding]:
    origins = _mock_origins(fn, provenance)
    if not origins:
        return
    mutations = _child_mutation_paths(fn)
    yield from _overwritten_before_use(fn, origins, mutations, provenance)
    yield from _asserted_never_called(fn, origins, mutations, provenance)


def _overwritten_before_use(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    origins: Mapping[str, _MockOrigin],
    mutations: _ChildMutations,
    provenance: ResourceProvenance,
) -> Iterator[_Finding]:
    has_mocker_fixture = _has_unshadowed_mocker_fixture(fn)
    for item in _blocks_with_owners(fn):
        if item.owner is fn:
            initial_pending = _decorator_initial_pending(fn, origins, provenance)
        elif isinstance(item.owner, ast.With | ast.AsyncWith):
            initial_pending = _with_item_initial_pending(
                item.owner, origins, provenance, has_mocker_fixture=has_mocker_fixture
            )
        else:
            initial_pending = {}
        yield from _overwritten_block_setups(
            item.statements,
            origins,
            mutations,
            provenance,
            has_mocker_fixture=has_mocker_fixture,
            initial_pending=initial_pending,
        )


def _decorator_initial_pending(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    origins: Mapping[str, _MockOrigin],
    provenance: ResourceProvenance,
) -> dict[str, ast.stmt | ast.expr]:
    pending: dict[str, ast.stmt | ast.expr] = {}
    for origin in origins.values():
        if origin.owner is not fn:
            continue
        for keyword in origin.call.keywords:
            if keyword.arg in _CONFIG_ATTRS and _is_safe_value(keyword.value, provenance):
                pending[f"{origin.name}.{keyword.arg}"] = origin.call
    return pending


def _has_unshadowed_mocker_fixture(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return _has_parameter(fn, _MOCKER) and not any(
        isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) and node.id == _MOCKER
        for node in _owned_nodes(fn)
    )


def _has_parameter(fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
    args = fn.args
    return any(arg.arg == name for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs))


def _owned_nodes(root: ast.AST) -> Iterator[ast.AST]:
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        if node is not root and isinstance(node, _NESTED_SCOPES):
            continue
        stack.extend(reversed(list(children(node))))


def _explicit_attrs(call: ast.Call) -> frozenset[str]:
    return frozenset(
        keyword.arg for keyword in call.keywords if keyword.arg is not None and keyword.arg not in _CONFIG_ATTRS
    )


def _mock_origins(fn: ast.FunctionDef | ast.AsyncFunctionDef, provenance: ResourceProvenance) -> dict[str, _MockOrigin]:
    has_mocker_fixture = _has_unshadowed_mocker_fixture(fn)
    origins: dict[str, _MockOrigin] = {origin.name: origin for origin in _decorator_mock_origins(fn, provenance)}
    for stmt in fn.body:
        match stmt:
            case ast.Assign(targets=[ast.Name() as target], value=ast.Call() as call):
                pass
            case ast.AnnAssign(target=ast.Name() as target, value=ast.Call() as call):
                pass
            case _:
                continue
        if provenance.binding(target.id, call) is target and _is_mock_configurator(
            call, provenance, has_mocker_fixture=has_mocker_fixture
        ):
            origins[target.id] = _MockOrigin(target.id, target, call, stmt, _explicit_attrs(call))
    for node in _owned_nodes(fn):
        if not isinstance(node, ast.With | ast.AsyncWith):
            continue
        for item in node.items:
            match item:
                case ast.withitem(context_expr=ast.Call() as call, optional_vars=ast.Name() as target):
                    pass
                case _:
                    continue
            if provenance.binding(target.id, call) is target and _is_patch_call(
                call, provenance, has_mocker_fixture=has_mocker_fixture
            ):
                origins[target.id] = _MockOrigin(target.id, target, call, node, _explicit_attrs(call))
    return origins


def _decorator_mock_origins(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, provenance: ResourceProvenance
) -> tuple[_MockOrigin, ...]:
    if not fn.name.startswith("test_") or not fn.decorator_list or _is_fixture(fn) or not fn.body:
        return ()
    enclosing = provenance.parents.get(fn)
    if not _is_eligible_decorator_enclosing(enclosing, provenance):
        return ()
    patch_calls = _collect_decorator_patch_calls(fn, provenance)
    if not patch_calls:
        return ()
    positional = [*fn.args.posonlyargs, *fn.args.args]
    if isinstance(enclosing, ast.ClassDef):
        positional = positional[1:]
    if len(positional) < len(patch_calls):
        return ()
    return tuple(
        _MockOrigin(arg.arg, arg, call, fn, _explicit_attrs(call))
        for arg, call in zip(positional, reversed(patch_calls), strict=False)
        if provenance.binding(arg.arg, fn.body[0]) is arg
    )


def _is_eligible_decorator_enclosing(enclosing: ast.AST | None, provenance: ResourceProvenance) -> bool:
    if isinstance(enclosing, ast.Module):
        return True
    return (
        isinstance(enclosing, ast.ClassDef)
        and not enclosing.decorator_list
        and isinstance(provenance.parents.get(enclosing), ast.Module)
    )


def _collect_decorator_patch_calls(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, provenance: ResourceProvenance
) -> tuple[ast.Call, ...]:
    patch_calls: list[ast.Call] = []
    for decorator in fn.decorator_list:
        if isinstance(decorator, ast.Call) and _is_patch_call(decorator, provenance, has_mocker_fixture=False):
            patch_calls.append(decorator)
        elif not _is_non_injecting_pytest_mark(decorator, provenance):
            return ()
    return tuple(patch_calls)


def _is_non_injecting_pytest_mark(decorator: ast.expr, provenance: ResourceProvenance) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if not isinstance(target, ast.Attribute) or target.attr == "parametrize":
        return False
    return provenance.runtime_import_name(target.value) == "pytest.mark"


def _has_excluded_mock_options(call: ast.Call, provenance: ResourceProvenance) -> bool:
    path = _dotted(call.func)
    return (
        path is None
        or path.partition(".")[0] in provenance.mutated
        or any(isinstance(argument, ast.Starred) for argument in call.args)
        or any(keyword.arg in _EXCLUDED_MOCK_KEYWORDS for keyword in call.keywords)
    )


def _is_patch_call(call: ast.Call, provenance: ResourceProvenance, *, has_mocker_fixture: bool) -> bool:
    if _has_excluded_mock_options(call, provenance):
        return False
    func = call.func
    if has_mocker_fixture and isinstance(func, ast.Attribute):
        if isinstance(func.value, ast.Name) and func.value.id == _MOCKER and func.attr == "patch":
            return len(call.args) <= 1
        if (
            func.attr == "object"
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "patch"
            and isinstance(func.value.value, ast.Name)
            and func.value.value.id == _MOCKER
        ):
            return len(call.args) <= _PATCH_OBJECT_POSITIONAL_ARGUMENTS
    qualified = provenance.runtime_import_name(func)
    if qualified == "unittest.mock.patch":
        return len(call.args) <= 1
    if qualified == "unittest.mock.patch.object":
        return len(call.args) <= _PATCH_OBJECT_POSITIONAL_ARGUMENTS
    return False


def _is_mock_configurator(call: ast.Call, provenance: ResourceProvenance, *, has_mocker_fixture: bool) -> bool:
    if _has_excluded_mock_options(call, provenance):
        return False
    func = call.func
    if has_mocker_fixture and isinstance(func, ast.Attribute):
        if isinstance(func.value, ast.Name) and func.value.id == _MOCKER:
            return func.attr in _MOCKER_CONFIGURATORS and (func.attr != "patch" or len(call.args) <= 1)
        if (
            func.attr == "object"
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "patch"
            and isinstance(func.value.value, ast.Name)
            and func.value.value.id == _MOCKER
        ):
            return len(call.args) <= _PATCH_OBJECT_POSITIONAL_ARGUMENTS
    return any(
        provenance.context.imports.resolves(func, sources=_UNITTEST_MOCK, symbol=symbol)
        for symbol in _MOCK_CONSTRUCTORS
    )


def _child_mutation_paths(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> _ChildMutations:
    assigned: set[str] = set()
    dynamic_roots: set[str] = set()
    for node in _owned_nodes(fn):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del)):
            if (path := _dotted(node)) is not None:
                assigned.add(path)
            continue
        if (
            not isinstance(node, ast.Call)
            or not isinstance(node.func, ast.Attribute)
            or (base := _dotted(node.func.value)) is None
        ):
            continue
        if node.func.attr == "attach_mock":
            dynamic_roots.add(base)
        elif node.func.attr == "configure_mock":
            _record_configure_mock_mutations(node, base, assigned, dynamic_roots)
    return _ChildMutations(frozenset(assigned), frozenset(dynamic_roots))


def _record_configure_mock_mutations(call: ast.Call, base: str, assigned: set[str], dynamic_roots: set[str]) -> None:
    if any(keyword.arg is None for keyword in call.keywords):
        dynamic_roots.add(base)
        return
    for keyword in call.keywords:
        if keyword.arg is not None and keyword.arg not in _CONFIG_ATTRS:
            assigned.add(f"{base}.{keyword.arg}")


def _asserted_never_called(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    origins: Mapping[str, _MockOrigin],
    mutations: _ChildMutations,
    provenance: ResourceProvenance,
) -> Iterator[_Finding]:
    if not fn.name.startswith("test_") or _is_fixture(fn):
        return
    origin_names = frozenset(origins)
    ctx = _build_asserted_context(fn, origins, mutations, provenance, origin_names)
    loop_statements = _loop_statement_ids(fn)
    top_not_called = _reachable_not_called(
        fn, fn.body, fn, origin_names, provenance, has_mocker_fixture=ctx.has_mocker_fixture
    )
    for origin in origins.values():
        if origin.owner is fn:
            yield from _unused_call_keyword_setups(
                origin.call, origin, ctx, not_called=top_not_called, min_assert_line=origin.call.lineno
            )
    for item in _blocks_with_owners(fn):
        not_called = _reachable_not_called(
            item.owner, item.statements, fn, origin_names, provenance, has_mocker_fixture=ctx.has_mocker_fixture
        )
        for stmt in item.statements:
            if id(stmt) not in loop_statements:
                yield from _unused_block_statement_setups(stmt, ctx, not_called)


def _build_asserted_context(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    origins: Mapping[str, _MockOrigin],
    mutations: _ChildMutations,
    provenance: ResourceProvenance,
    origin_names: frozenset[str],
) -> _AssertedContext:
    has_mocker_fixture = _has_unshadowed_mocker_fixture(fn)
    introspected = _introspected_paths(fn)
    if has_mocker_fixture and _has_mocker_bulk_reset(fn):
        introspected.update(name for name, origin in origins.items() if _is_mocker_origin(origin))
    last_effect = _last_effectful_line(fn, origin_names)
    strict_last_effect = _strict_last_effectful_line(fn, origin_names)
    return _AssertedContext(
        fn=fn,
        origins=origins,
        mutations=mutations,
        provenance=provenance,
        has_mocker_fixture=has_mocker_fixture,
        loaded_configs=_loaded_config_paths(fn),
        introspected=introspected,
        effect_limits={
            name: strict_last_effect
            if _requires_strict_terminal_check(origin, fn, provenance, has_mocker_fixture=has_mocker_fixture)
            else last_effect
            for name, origin in origins.items()
        },
        strict_last_effect=strict_last_effect,
    )


def _has_mocker_bulk_reset(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == _MOCKER
        and node.func.attr in _MOCKER_BULK_RESET_ATTRS
        for node in _owned_nodes(fn)
    )


def _is_mocker_origin(origin: _MockOrigin) -> bool:
    path = _dotted(origin.call.func)
    return path is not None and path.startswith(f"{_MOCKER}.")


def _unused_block_statement_setups(
    stmt: ast.stmt, ctx: _AssertedContext, not_called: dict[str, int]
) -> Iterator[_Finding]:
    if isinstance(stmt, ast.With | ast.AsyncWith):
        yield from _unused_with_item_setups(stmt, ctx, not_called)
        return
    if (target := _config_target(stmt, ctx.origins, ctx.mutations, ctx.provenance)) is not None:
        yield from _unused_assign_target_setup(stmt, target, ctx, not_called)
        return
    if (configured_mock := _configure_mock_entries(stmt, ctx.origins, ctx.mutations, ctx.provenance)) is not None:
        yield from _unused_configure_mock_setups(stmt, configured_mock, ctx, not_called)
        return
    for origin in _statement_constructor_origins(stmt, ctx.origins):
        yield from _unused_call_keyword_setups(stmt, origin, ctx, not_called=not_called, min_assert_line=stmt.lineno)


def _unused_assign_target_setup(
    stmt: ast.stmt, target: str, ctx: _AssertedContext, not_called: dict[str, int]
) -> Iterator[_Finding]:
    configured, attr = target.rsplit(".", 1)
    origin = ctx.origins[configured.partition(".")[0]]
    value = stmt.value if isinstance(stmt, ast.Assign) else None
    if (
        value is None
        or target in ctx.loaded_configs
        or _is_exempt_asserted_value(attr, value, ctx.provenance)
        or _receiver_escapes(configured, origin, ctx.provenance)
        or any(_touches(configured, other) for other in ctx.introspected)
    ):
        return
    yield from _unused_asserted_setup(
        stmt,
        target,
        configured,
        not_called,
        ctx.effect_limits[origin.name],
        strict_within_end=_with_end_line(origin),
        strict_last_effect=ctx.strict_last_effect,
        patched=_is_patched_origin(origin, ctx),
    )


def _unused_configure_mock_setups(
    stmt: ast.stmt, configured_mock: _ConfigureMockConfig, ctx: _AssertedContext, not_called: dict[str, int]
) -> Iterator[_Finding]:
    for entry in configured_mock.entries:
        configured = entry.target.rsplit(".", 1)[0]
        origin = ctx.origins[configured.partition(".")[0]]
        if (
            entry.target in ctx.loaded_configs
            or _is_exempt_asserted_value(entry.attr, entry.value, ctx.provenance)
            or _receiver_escapes(configured, origin, ctx.provenance)
            or any(_touches(configured, other) for other in ctx.introspected)
        ):
            continue
        yield from _unused_asserted_setup(
            stmt,
            entry.target,
            configured,
            not_called,
            ctx.effect_limits[origin.name],
            strict_within_end=_with_end_line(origin),
            strict_last_effect=ctx.strict_last_effect,
            patched=_is_patched_origin(origin, ctx),
        )


def _with_end_line(origin: _MockOrigin) -> int | None:
    if isinstance(origin.owner, ast.With | ast.AsyncWith):
        return origin.owner.end_lineno or origin.owner.lineno
    return None


def _is_patched_origin(origin: _MockOrigin, ctx: _AssertedContext) -> bool:
    return (
        origin.owner is ctx.fn
        or isinstance(origin.owner, ast.With | ast.AsyncWith)
        or _is_patch_call(origin.call, ctx.provenance, has_mocker_fixture=ctx.has_mocker_fixture)
    )


def _requires_strict_terminal_check(
    origin: _MockOrigin,
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    provenance: ResourceProvenance,
    *,
    has_mocker_fixture: bool,
) -> bool:
    if origin.owner is fn or _is_mocker_patch_call(origin.call, has_mocker_fixture=has_mocker_fixture):
        return True
    return not isinstance(origin.owner, ast.With | ast.AsyncWith) and _is_patch_call(
        origin.call, provenance, has_mocker_fixture=has_mocker_fixture
    )


def _is_mocker_patch_call(call: ast.Call, *, has_mocker_fixture: bool) -> bool:
    if not has_mocker_fixture or not isinstance(call.func, ast.Attribute):
        return False
    func = call.func
    if isinstance(func.value, ast.Name) and func.value.id == _MOCKER and func.attr == "patch":
        return True
    return (
        func.attr == "object"
        and isinstance(func.value, ast.Attribute)
        and func.value.attr == "patch"
        and isinstance(func.value.value, ast.Name)
        and func.value.value.id == _MOCKER
    )


def _statement_constructor_origins(stmt: ast.stmt, origins: Mapping[str, _MockOrigin]) -> tuple[_MockOrigin, ...]:
    match stmt:
        case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call()):
            pass
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.Call()):
            pass
        case _:
            return ()
    origin = origins.get(name)
    return (origin,) if origin is not None and origin.owner is stmt else ()


def _unused_with_item_setups(
    stmt: ast.With | ast.AsyncWith, ctx: _AssertedContext, not_called: dict[str, int]
) -> Iterator[_Finding]:
    origin_names = frozenset(ctx.origins)
    inner_not_called = (
        {}
        if _inside_post_exit_block(stmt, stmt.body, ctx.fn, ctx.provenance, has_mocker_fixture=ctx.has_mocker_fixture)
        else _not_called_in_patch_with_descendants(
            stmt, origin_names, ctx.provenance, has_mocker_fixture=ctx.has_mocker_fixture
        )
    )
    combined = dict(not_called)
    _merge_not_called(combined, inner_not_called)
    for item in stmt.items:
        match item:
            case ast.withitem(context_expr=ast.Call() as call, optional_vars=ast.Name(id=name)):
                pass
            case _:
                continue
        origin = ctx.origins.get(name)
        if origin is None or origin.owner is not stmt or origin.call is not call:
            continue
        yield from _unused_call_keyword_setups(
            call,
            origin,
            ctx,
            not_called=combined,
            min_assert_line=call.lineno,
            strict_within_end=_with_end_line(origin),
            strict_last_effect=ctx.strict_last_effect,
        )


def _unused_call_keyword_setups(
    report_node: ast.stmt | ast.expr,
    origin: _MockOrigin,
    ctx: _AssertedContext,
    *,
    not_called: dict[str, int],
    min_assert_line: int,
    strict_within_end: int | None = None,
    strict_last_effect: int | None = None,
) -> Iterator[_Finding]:
    configured = origin.name
    if any(_touches(configured, other) for other in ctx.introspected) or _receiver_escapes(
        configured, origin, ctx.provenance
    ):
        return
    for keyword in origin.call.keywords:
        if keyword.arg not in _CONFIG_ATTRS:
            continue
        target = f"{configured}.{keyword.arg}"
        if target in ctx.loaded_configs or _is_exempt_asserted_value(keyword.arg, keyword.value, ctx.provenance):
            continue
        yield from _unused_asserted_setup(
            report_node,
            target,
            configured,
            not_called,
            ctx.effect_limits[origin.name],
            min_line=min_assert_line,
            strict_within_end=strict_within_end,
            strict_last_effect=strict_last_effect,
            patched=_is_patched_origin(origin, ctx),
        )


def _receiver_escapes(configured: str, origin: _MockOrigin, provenance: ResourceProvenance) -> bool:
    root = origin.name
    for read in provenance.reads.get(root, ()):
        if provenance.binding(root, read) is not origin.binding:
            continue
        if _read_escapes(read, configured, provenance):
            return True
    return False


def _is_plain_configure_mock_call(call: ast.Call) -> bool:
    return (
        not call.args
        and bool(call.keywords)
        and all(keyword.arg is not None and keyword.arg not in _EXCLUDED_MOCK_KEYWORDS for keyword in call.keywords)
    )


def _read_escapes(read: ast.Name, configured: str, provenance: ResourceProvenance) -> bool:
    parents = provenance.context.parents
    parent = parents.get(read)
    if not isinstance(parent, ast.Attribute) or parent.value is not read:
        return True
    outer: ast.Attribute = parent
    while isinstance((next_parent := parents.get(outer)), ast.Attribute) and next_parent.value is outer:
        outer = next_parent
    if isinstance(outer.ctx, ast.Store) and outer.attr in _CONFIG_ATTRS:
        return False
    outer_parent = parents.get(outer)
    if isinstance(outer_parent, ast.Call) and outer_parent.func is outer:
        if outer.attr in _NOT_CALLED_ASSERTIONS:
            return False
        owner_path = _dotted(outer.value)
        if (
            outer.attr == "configure_mock" and owner_path == configured and _is_plain_configure_mock_call(outer_parent)
        ) or (owner_path is not None and not _touches(configured, owner_path)):
            return False
    if outer.attr in _INTROSPECTION_ATTRS:
        owner_path = _dotted(outer.value)
        if owner_path is not None and not _touches(configured, owner_path):
            return False
    return True


def _is_fixture(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        (isinstance(decorator, ast.Name) and decorator.id == "fixture")
        or (isinstance(decorator, ast.Attribute) and decorator.attr == "fixture")
        or (
            isinstance(decorator, ast.Call)
            and isinstance(decorator.func, (ast.Name, ast.Attribute))
            and (decorator.func.id if isinstance(decorator.func, ast.Name) else decorator.func.attr) == "fixture"
        )
        for decorator in fn.decorator_list
    )


def _loop_statement_ids(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[int]:
    found: set[int] = set()
    for node in _owned_nodes(fn):
        if not isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            continue
        for child in (*node.body, *node.orelse):
            found.update(id(descendant) for descendant in _owned_nodes(child) if isinstance(descendant, ast.stmt))
    return found


def _loaded_config_paths(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    found: set[str] = set()
    for node in _owned_nodes(fn):
        if not isinstance(node, ast.Attribute) or not isinstance(node.ctx, ast.Load) or node.attr not in _CONFIG_ATTRS:
            continue
        path = _dotted(node)
        if path is not None:
            found.add(path)
    return found


def _blocks_with_owners(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[_BlockWithOwner]:
    stack: list[ast.AST] = [fn]
    while stack:
        node = stack.pop()
        for block in _child_blocks(node):
            yield _BlockWithOwner(node, block)
            stack.extend(stmt for stmt in block if not isinstance(stmt, _NESTED_SCOPES))


def _child_blocks(node: ast.AST) -> list[list[ast.stmt]]:
    blocks: list[list[ast.stmt]] = []
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            blocks.append(node.body)
        case ast.If() | ast.For() | ast.AsyncFor() | ast.While():
            blocks.extend((node.body, node.orelse))
        case ast.With() | ast.AsyncWith() | ast.ExceptHandler():
            blocks.append(node.body)
        case ast.Try() | ast.TryStar():
            blocks.extend((node.body, node.orelse, node.finalbody))
            blocks.extend(handler.body for handler in node.handlers)
        case ast.Match():
            blocks.extend(case.body for case in node.cases)
        case _:
            pass
    return [block for block in blocks if block]


def _origin_active_at(origin: _MockOrigin, at: ast.stmt, provenance: ResourceProvenance) -> bool:
    owner = origin.owner
    if isinstance(owner, _FUNC_NODES):
        return True
    if isinstance(owner, ast.Assign | ast.AnnAssign):
        return at.lineno > owner.lineno
    if isinstance(owner, ast.With | ast.AsyncWith):
        if provenance.contains(owner, at):
            return not any(at is item or provenance.contains(item, at) for item in owner.items)
        return at.lineno > (owner.end_lineno or owner.lineno) and _owner_dominates(owner, at, provenance)
    return False


def _owner_dominates(owner: ast.stmt, at: ast.AST, provenance: ResourceProvenance) -> bool:
    if (owner_parent := provenance.parents.get(owner)) is None:
        return False
    current: ast.AST | None = at
    while current is not None:
        parent = provenance.parents.get(current)
        if parent is owner_parent:
            return any(owner in block and current in block for block in _child_blocks(owner_parent))
        current = parent
    return False


def _valid_auto_child(parts: list[str], origin: _MockOrigin, mutations: _ChildMutations) -> bool:
    intermediates = parts[1:]
    if intermediates[0] in origin.explicit_attrs or parts[0] in mutations.dynamic_roots:
        return False
    prefix = parts[0]
    for attr in intermediates:
        if attr in _CHILD_EXCLUDED_ATTRS or (attr.startswith("__") and attr.endswith("__")):
            return False
        prefix = f"{prefix}.{attr}"
        if prefix in mutations.assigned or prefix in mutations.dynamic_roots:
            return False
    return True


def _config_target(
    stmt: ast.stmt,
    origins: Mapping[str, _MockOrigin],
    mutations: _ChildMutations,
    provenance: ResourceProvenance,
) -> str | None:
    if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
        return None
    target = stmt.targets[0]
    if (
        not isinstance(target, ast.Attribute)
        or target.attr not in _CONFIG_ATTRS
        or (path := _dotted(target.value)) is None
    ):
        return None
    parts = path.split(".")
    root = parts[0]
    origin = origins.get(root)
    if (
        origin is None
        or provenance.binding(root, stmt) is not origin.binding
        or not _origin_active_at(origin, stmt, provenance)
        or (len(parts) > 1 and not _valid_auto_child(parts, origin, mutations))
    ):
        return None
    return f"{path}.{target.attr}"


def _is_exempt_asserted_value(attr: str, value: ast.expr, provenance: ResourceProvenance) -> bool:
    return (attr == "side_effect" and _is_fail_fast_guard(value, provenance)) or not _is_safe_value(value, provenance)


def _is_fail_fast_guard(value: ast.expr, provenance: ResourceProvenance) -> bool:
    match value:
        case ast.Name(id=name):
            return (
                name in _EXCEPTION_TYPES
                and provenance.binding(name, value) is None
                and provenance.context.imports.builtin_is_unshadowed(name)
            )
        case ast.Call(func=ast.Name(id=name)):
            return (
                name in _EXCEPTION_TYPES
                and provenance.binding(name, value.func) is None
                and provenance.context.imports.builtin_is_unshadowed(name)
            )
        case ast.List(elts=elts) | ast.Tuple(elts=elts):
            return bool(elts) and all(_is_fail_fast_guard(element, provenance) for element in elts)
        case _:
            return False


def _is_safe_frozenset_call(node: ast.Call, args: list[ast.expr], provenance: ResourceProvenance) -> bool:
    if (
        provenance.binding("frozenset", node.func) is not None
        or not provenance.context.imports.builtin_is_unshadowed("frozenset")
        or len(args) > 1
    ):
        return False
    if not args:
        return True
    arg = args[0]
    return isinstance(arg, ast.Set | ast.List | ast.Tuple) and all(
        _is_safe_value(element, provenance, hash_key=True) for element in arg.elts
    )


def _is_safe_value(node: ast.expr, provenance: ResourceProvenance, *, hash_key: bool = False) -> bool:
    match node:
        case (
            ast.Constant()
            | ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=ast.Constant(value=int() | float()))
            | ast.UnaryOp(op=ast.Invert(), operand=ast.Constant(value=int()))
        ):
            return True
        case ast.Name():
            binding = provenance.binding(node.id, node)
            if binding is None:
                return node.id in _EXCEPTION_TYPES and provenance.context.imports.builtin_is_unshadowed(node.id)
            if not isinstance(binding, ast.Name) or provenance.scope(binding) is not provenance.scope(node):
                return False
            return isinstance(provenance.assignment_value(binding, node), ast.Constant)
        case ast.List() | ast.Tuple():
            return (not hash_key or isinstance(node, ast.Tuple)) and all(
                _is_safe_value(element, provenance, hash_key=hash_key) for element in node.elts
            )
        case ast.Set():
            return not hash_key and all(_is_safe_value(element, provenance, hash_key=True) for element in node.elts)
        case ast.Dict():
            return (
                not hash_key
                and all(key is not None and _is_safe_value(key, provenance, hash_key=True) for key in node.keys)
                and all(_is_safe_value(value, provenance) for value in node.values)
            )
        case ast.Call(func=ast.Name(id="frozenset"), args=args, keywords=[]):
            return _is_safe_frozenset_call(node, args, provenance)
        case _:
            return False


def _inert_configuration(stmt: ast.stmt, target: str, provenance: ResourceProvenance) -> bool:
    if not isinstance(stmt, ast.Assign | ast.AnnAssign):
        return False
    value = stmt.value
    assigned = stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target
    if isinstance(assigned, ast.Name) and isinstance(value, ast.Call):
        attribute = target.rsplit(".", 1)[1]
        value = next((keyword.value for keyword in value.keywords if keyword.arg == attribute), None)
    return value is not None and _is_safe_value(value, provenance)


def _is_pure_patch_with(
    stmt: ast.With | ast.AsyncWith, provenance: ResourceProvenance, *, has_mocker_fixture: bool
) -> bool:
    return bool(stmt.items) and all(
        isinstance(item.context_expr, ast.Call)
        and _is_patch_call(item.context_expr, provenance, has_mocker_fixture=has_mocker_fixture)
        for item in stmt.items
    )


def _not_called_in_patch_with_descendants(
    stmt: ast.With | ast.AsyncWith,
    origins: frozenset[str],
    provenance: ResourceProvenance,
    *,
    has_mocker_fixture: bool,
) -> dict[str, int]:
    if not _is_pure_patch_with(stmt, provenance, has_mocker_fixture=has_mocker_fixture):
        return {}
    found = _not_called_assertions(stmt.body, origins)
    for child in stmt.body:
        if isinstance(child, ast.With | ast.AsyncWith):
            for asserted, line in _not_called_in_patch_with_descendants(
                child, origins, provenance, has_mocker_fixture=has_mocker_fixture
            ).items():
                found[asserted] = max(found.get(asserted, 0), line)
    return found


def _inside_post_exit_block(
    owner: ast.AST,
    block: list[ast.stmt],
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    provenance: ResourceProvenance,
    *,
    has_mocker_fixture: bool,
) -> bool:
    if isinstance(owner, ast.Try | ast.TryStar) and owner.finalbody and block is not owner.finalbody:
        return True
    current: ast.AST | None = owner
    while current is not None and current is not fn:
        if isinstance(current, ast.With | ast.AsyncWith) and not _is_pure_patch_with(
            current, provenance, has_mocker_fixture=has_mocker_fixture
        ):
            return True
        parent = provenance.parents.get(current)
        if isinstance(parent, ast.Try | ast.TryStar) and parent.finalbody and current not in parent.finalbody:
            return True
        current = parent
    return False


def _merge_not_called(target: dict[str, int], source: Mapping[str, int], *, after_line: int = 0) -> None:
    for asserted, line in source.items():
        if line > after_line:
            target[asserted] = max(target.get(asserted, 0), line)


def _reachable_not_called(
    owner: ast.AST,
    block: list[ast.stmt],
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    origins: frozenset[str],
    provenance: ResourceProvenance,
    *,
    has_mocker_fixture: bool,
) -> dict[str, int]:
    found: dict[str, int] = {}
    if not _inside_post_exit_block(owner, block, fn, provenance, has_mocker_fixture=has_mocker_fixture):
        found = _not_called_assertions(block, origins)
        for stmt in block:
            if isinstance(stmt, ast.With | ast.AsyncWith):
                _merge_not_called(
                    found,
                    _not_called_in_patch_with_descendants(
                        stmt, origins, provenance, has_mocker_fixture=has_mocker_fixture
                    ),
                )
    _merge_enclosing_with_not_called(found, owner, fn, origins, provenance, has_mocker_fixture=has_mocker_fixture)
    return found


def _merge_enclosing_with_not_called(
    found: dict[str, int],
    owner: ast.AST,
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    origins: frozenset[str],
    provenance: ResourceProvenance,
    *,
    has_mocker_fixture: bool,
) -> None:
    current = owner
    while isinstance(current, ast.With | ast.AsyncWith):
        with_end = current.end_lineno or current.lineno
        if (parent := provenance.parents.get(current)) is None:
            break
        parent_block = next((candidate for candidate in _child_blocks(parent) if current in candidate), None)
        if parent_block is not None and not _inside_post_exit_block(
            parent, parent_block, fn, provenance, has_mocker_fixture=has_mocker_fixture
        ):
            _merge_not_called(found, _not_called_assertions(parent_block, origins), after_line=with_end)
        current = parent


def _not_called_assertions(statements: list[ast.stmt], origins: frozenset[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for stmt in statements:
        if not isinstance(stmt, ast.Expr):
            continue
        node = stmt.value
        if (
            not isinstance(node, ast.Call)
            or not isinstance(node.func, ast.Attribute)
            or node.func.attr not in _NOT_CALLED_ASSERTIONS
        ):
            continue
        asserted = _dotted(node.func.value)
        if asserted is not None and any(_is_prefix(origin, asserted) for origin in origins):
            found[asserted] = max(found.get(asserted, 0), node.lineno)
    return found


def _introspected_paths(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    found: set[str] = set()
    for node in walk(fn):
        if not isinstance(node, ast.Attribute) or not _is_introspection(node.attr):
            continue
        path = _dotted(node.value)
        if path is not None:
            found.add(path)
    return found


def _is_introspection(attr: str) -> bool:
    if attr in _NOT_CALLED_ASSERTIONS:
        return False
    return attr in _INTROSPECTION_ATTRS or attr.startswith(_ASSERT_PREFIX)


def _last_effectful_line(fn: ast.FunctionDef | ast.AsyncFunctionDef, origins: frozenset[str]) -> int:
    last = 0
    for node in walk(fn):
        if isinstance(node, ast.Await) or (isinstance(node, ast.Call) and not _is_assertion_call(node, origins)):
            last = max(last, node.lineno)
    return last


def _strict_last_effectful_line(fn: ast.FunctionDef | ast.AsyncFunctionDef, origins: frozenset[str]) -> int:
    last = 0
    stack: list[ast.AST] = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPES) or (isinstance(node, ast.Call) and _is_assertion_call(node, origins)):
            continue
        if (
            isinstance(node, _STRICT_EFFECT_NODES)
            or (isinstance(node, ast.Assert) and not isinstance(node.test, ast.Constant))
            or (isinstance(node, ast.Assign) and not all(isinstance(target, ast.Name) for target in node.targets))
        ):
            last = max(last, node.lineno)
        stack.extend(children(node))
    return last


def _is_assertion_call(node: ast.Call, origins: frozenset[str]) -> bool:
    if not isinstance(node.func, ast.Attribute) or not node.func.attr.startswith(_ASSERT_PREFIX):
        return False
    asserted = _dotted(node.func.value)
    return (
        asserted is not None
        and any(_is_prefix(origin, asserted) for origin in origins)
        and not any(isinstance(child, ast.Call) for arg in (*node.args, *node.keywords) for child in walk(arg))
    )


def _is_prefix(prefix: str, path: str) -> bool:
    return path == prefix or path.startswith(f"{prefix}.")


def _touches(path: str, other: str) -> bool:
    return _is_prefix(path, other) or _is_prefix(other, path)


def _with_item_initial_pending(
    stmt: ast.With | ast.AsyncWith,
    origins: Mapping[str, _MockOrigin],
    provenance: ResourceProvenance,
    *,
    has_mocker_fixture: bool,
) -> dict[str, ast.stmt | ast.expr]:
    pending: dict[str, ast.stmt | ast.expr] = {}
    for item in stmt.items:
        pending = _update_pending_from_with_item(
            item, stmt, origins, pending, provenance, has_mocker_fixture=has_mocker_fixture
        )
    return pending


def _update_pending_from_with_item(
    item: ast.withitem,
    stmt: ast.With | ast.AsyncWith,
    origins: Mapping[str, _MockOrigin],
    pending: dict[str, ast.stmt | ast.expr],
    provenance: ResourceProvenance,
    *,
    has_mocker_fixture: bool,
) -> dict[str, ast.stmt | ast.expr]:
    call = item.context_expr
    if not isinstance(call, ast.Call) or not _is_patch_call(call, provenance, has_mocker_fixture=has_mocker_fixture):
        pending.clear()
        return pending
    if _call_observes_pending(call, pending, provenance):
        pending.clear()
    if not isinstance(item.optional_vars, ast.Name):
        return pending
    name = item.optional_vars.id
    origin = origins.get(name)
    if origin is None or origin.owner is not stmt or origin.call is not call:
        return pending
    updated = {target: setup for target, setup in pending.items() if not target.startswith(f"{name}.")}
    for keyword in call.keywords:
        if keyword.arg in _CONFIG_ATTRS and _is_safe_value(keyword.value, provenance):
            updated[f"{name}.{keyword.arg}"] = call
    return updated


def _configure_mock_entries(
    stmt: ast.stmt,
    origins: Mapping[str, _MockOrigin],
    mutations: _ChildMutations,
    provenance: ResourceProvenance,
) -> _ConfigureMockConfig | None:
    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
        return None
    call = stmt.value
    if (
        not isinstance(call.func, ast.Attribute)
        or call.func.attr != "configure_mock"
        or not _is_plain_configure_mock_call(call)
        or (path := _dotted(call.func.value)) is None
    ):
        return None
    parts = path.split(".")
    root = parts[0]
    origin = origins.get(root)
    if (
        origin is None
        or provenance.binding(root, stmt) is not origin.binding
        or not _origin_active_at(origin, stmt, provenance)
        or (len(parts) > 1 and not _valid_auto_child(parts, origin, mutations))
    ):
        return None
    entries = tuple(
        _ConfigureMockEntry(f"{path}.{keyword.arg}", keyword.arg, keyword.value)
        for keyword in call.keywords
        if keyword.arg in _CONFIG_ATTRS
    )
    return _ConfigureMockConfig(call, entries) if entries else None


def _overwritten_block_setups(
    block: list[ast.stmt],
    origins: Mapping[str, _MockOrigin],
    mutations: _ChildMutations,
    provenance: ResourceProvenance,
    *,
    has_mocker_fixture: bool,
    initial_pending: dict[str, ast.stmt | ast.expr] | None = None,
) -> Iterator[_Finding]:
    pending: dict[str, ast.stmt | ast.expr] = dict(initial_pending) if initial_pending else {}
    for stmt in block:
        target = _config_target(stmt, origins, mutations, provenance)
        if target is None:
            if (configured := _configure_mock_entries(stmt, origins, mutations, provenance)) is not None:
                yield from _apply_configure_mock_pending(stmt, configured, pending, provenance)
                continue
            pending = _pending_after_statement(
                stmt, origins, pending, provenance, has_mocker_fixture=has_mocker_fixture
            )
            continue
        if not _inert_configuration(stmt, target, provenance):
            pending.clear()
            continue
        if _statement_observes_pending(stmt, pending, provenance):
            pending.clear()
        previous = pending.get(target)
        if previous is not None:
            yield _overwritten_finding(previous, target, stmt)
        pending[target] = stmt


def _apply_configure_mock_pending(
    stmt: ast.stmt,
    configured: _ConfigureMockConfig,
    pending: dict[str, ast.stmt | ast.expr],
    provenance: ResourceProvenance,
) -> Iterator[_Finding]:
    if _call_observes_pending(configured.call, pending, provenance):
        pending.clear()
    for entry in configured.entries:
        if not _is_safe_value(entry.value, provenance):
            pending.pop(entry.target, None)
            continue
        previous = pending.get(entry.target)
        if previous is not None:
            yield _overwritten_finding(previous, entry.target, stmt)
        pending[entry.target] = stmt


def _overwritten_finding(previous: ast.stmt | ast.expr, target: str, overwrite: ast.stmt) -> _Finding:
    is_constructor_keyword = isinstance(previous, ast.Call) or (
        isinstance(previous, ast.Assign | ast.AnnAssign) and isinstance(previous.value, ast.Call)
    )
    return _Finding(
        previous,
        (
            f"`{target}` is set here and overwritten on line {overwrite.lineno} with nothing in "
            "between that could call the mock, so this value is never used. "
            + (
                "Remove the overwritten constructor keyword, retaining the mock constructor and binding"
                if is_constructor_keyword
                else "Delete the dead setup, or move the code under test between the two configurations"
            )
        ),
        overwrite,
    )


def _statement_observes_pending(
    stmt: ast.stmt, pending: dict[str, ast.stmt | ast.expr], provenance: ResourceProvenance
) -> bool:
    if not pending:
        return False
    value = stmt.value if isinstance(stmt, (ast.Assign, ast.AnnAssign)) else None
    if value is None:
        return False
    for node in walk(value):
        if not isinstance(node, (ast.Name, ast.Attribute)) or not isinstance(node.ctx, ast.Load):
            continue
        path = _dotted(node)
        if path is not None and any(_touches(path, target.rsplit(".", 1)[0]) for target in pending):
            return True
    return not _is_safe_value(value, provenance)


def _unused_asserted_setup(
    node: ast.stmt | ast.expr,
    target: str,
    configured: str,
    not_called: dict[str, int],
    last_effect: int,
    *,
    min_line: int | None = None,
    strict_within_end: int | None = None,
    strict_last_effect: int | None = None,
    patched: bool = False,
) -> Iterator[_Finding]:
    threshold = node.lineno if min_line is None else min_line
    for asserted, line in not_called.items():
        effective_last = (
            strict_last_effect
            if strict_within_end is not None and strict_last_effect is not None and line <= strict_within_end
            else last_effect
        )
        if line > threshold and asserted == configured and effective_last <= line:
            yield _Finding(
                node,
                (
                    f"`{target}` is configured here, but the test ends by proving `{asserted}` was never "
                    "called, so its behavior cannot affect the test. Delete this inert configuration; retain the mock constructor and binding"
                ),
                patched=patched,
            )
            break


def _pending_after_statement(
    stmt: ast.stmt,
    origins: Mapping[str, _MockOrigin],
    pending: dict[str, ast.stmt | ast.expr],
    provenance: ResourceProvenance,
    *,
    has_mocker_fixture: bool,
) -> dict[str, ast.stmt | ast.expr]:
    initial = _initial_mock_configs(stmt, provenance, has_mocker_fixture=has_mocker_fixture)
    if initial and initial[0].partition(".")[0] in origins:
        if _constructor_observes_pending(stmt, pending, provenance):
            pending.clear()
        configured_name = initial[0].partition(".")[0]
        pending = {target: setup for target, setup in pending.items() if not target.startswith(f"{configured_name}.")}
        pending.update(
            (configured, stmt) for configured in initial if _inert_configuration(stmt, configured, provenance)
        )
        return pending
    if not _is_inert(stmt, provenance):
        pending.clear()
    return pending


def _call_observes_pending(
    call: ast.Call, pending: dict[str, ast.stmt | ast.expr], provenance: ResourceProvenance
) -> bool:
    if not pending:
        return False
    expressions = (*call.args, *(keyword.value for keyword in call.keywords))
    return any(
        not _is_safe_value(expression, provenance)
        or any(
            isinstance(node, (ast.Name, ast.Attribute))
            and isinstance(node.ctx, ast.Load)
            and (path := _dotted(node)) is not None
            and any(_touches(path, target.rsplit(".", 1)[0]) for target in pending)
            for node in walk(expression)
        )
        for expression in expressions
    )


def _constructor_observes_pending(
    stmt: ast.stmt, pending: dict[str, ast.stmt | ast.expr], provenance: ResourceProvenance
) -> bool:
    value = stmt.value if isinstance(stmt, (ast.Assign, ast.AnnAssign)) else None
    if not isinstance(value, ast.Call):
        return True
    return _call_observes_pending(value, pending, provenance)


def _is_inert(stmt: ast.stmt, provenance: ResourceProvenance) -> bool:
    match stmt:
        case ast.Pass() | ast.Import() | ast.ImportFrom():
            return True
        case ast.Expr():
            return isinstance(stmt.value, ast.Constant)
        case _:
            pass
    if not isinstance(stmt, ast.Assign) or not all(isinstance(target, ast.Name) for target in stmt.targets):
        return False
    return _is_safe_value(stmt.value, provenance)


def _initial_mock_configs(
    stmt: ast.stmt, provenance: ResourceProvenance, *, has_mocker_fixture: bool
) -> tuple[str, ...]:
    match stmt:
        case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as call):
            pass
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as call):
            pass
        case _:
            return ()
    if not _is_mock_configurator(call, provenance, has_mocker_fixture=has_mocker_fixture):
        return ()
    return tuple(f"{name}.{keyword.arg}" for keyword in call.keywords if keyword.arg in _CONFIG_ATTRS)
