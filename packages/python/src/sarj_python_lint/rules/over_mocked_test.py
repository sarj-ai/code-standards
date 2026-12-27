from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, ClassVar, Final, Literal, NamedTuple, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_name as _dotted
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_THRESHOLD = 5

_MOCK_MODULE = "unittest.mock"
_MOCK_BACKPORT = "mock"

_MOCK_FACTORIES = frozenset(
    {"Mock", "MagicMock", "AsyncMock", "NonCallableMock", "NonCallableMagicMock", "create_autospec"}
)

type _PatchSubform = Literal["patch", "object", "multiple", "dict"]

_PATCH: Final = "patch"

_PATCH_SUBFORMS: Final[frozenset[_PatchSubform]] = frozenset({"object", "multiple", "dict"})

_PATCH_CONFIG_KWARGS = frozenset(
    {"target", "spec", "spec_set", "autospec", "new_callable", "create", "instance", "unsafe"}
)

_PATCH_REPLACEMENT_ARITY = 2
_PATCH_OBJECT_REPLACEMENT_ARITY = 3

_SETATTR_SPLIT_ARITY = 3

_MOCKER = "mocker"

_MONKEYPATCH = "monkeypatch"

_PYTEST = "pytest"

_PARAMETRIZE = "parametrize"

_MONKEYPATCH_SUBSTITUTION = "setattr"

_FUNC_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)

_TEST_PREFIX = "test"

_TEST_CASE_RECEIVERS = frozenset({"self", "cls"})

_TEST_CASE_DEPTH = 2


class _MockReceiver(NamedTuple):
    target: str
    owner: str


class _SubstitutionKey(NamedTuple):
    target: str
    owner: str


class _OverMockedFunction(NamedTuple):
    function: ast.FunctionDef | ast.AsyncFunctionDef
    substitution_count: int


_INFRA_TOKENS = frozenset(
    {
        "argv",
        "backoff",
        "cfg",
        "clock",
        "conf",
        "config",
        "configs",
        "cwd",
        "date",
        "datetime",
        "delay",
        "delays",
        "env",
        "environ",
        "environment",
        "envs",
        "freeze",
        "getenv",
        "interval",
        "intervals",
        "log",
        "logger",
        "logging",
        "logs",
        "monotonic",
        "now",
        "poll",
        "random",
        "retries",
        "retry",
        "seed",
        "setenv",
        "setting",
        "settings",
        "sleep",
        "stderr",
        "stdout",
        "time",
        "timeout",
        "timeouts",
        "timezone",
        "today",
        "tz",
        "utcnow",
        "uuid",
        "uuid4",
        "uuid7",
    }
)

_SEAM_TOKENS = frozenset(
    {
        "bootstrap",
        "container",
        "containers",
        "di",
        "lifespan",
        "smoke",
        "startup",
        "wiring",
    }
)

_DOCUMENTATION_HARNESS_TOKENS = frozenset({"docs", "examples"})

_TOKEN_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+")


class OverMockedTest(Rule):
    id: str = "over-mocked-test"
    code: str = "SARJ062"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Tests should not use more than five independently rooted test doubles or collaborator substitutions.",
        rationale="Broad double setup obscures the behavior under test and often couples tests to implementation wiring.",
        remediation=(
            "Prefer real in-process dependencies, a component harness, or purpose-built fakes; keep mocks at true "
            "external boundaries."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only maintained, collected tests are analyzed; generated files and nested lexical scopes are excluded.",
            "The rule counts independently rooted doubles and inferred collaborator owners, including mock-named fixtures.",
            (
                "Class-level patches, configuration and process-state knobs, and identified composition-root or "
                "documentation harnesses are excluded."
            ),
        ),
        examples={
            "six-patched-collaborators": RuleExample(
                title="Test patches six collaborators",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_service.py": 'from unittest.mock import patch\n\n@patch("shop.inventory.reserve")\n@patch("shop.payments.charge")\n@patch("shop.shipping.quote")\n@patch("shop.tax.calculate")\n@patch("shop.email.send_receipt")\n@patch("shop.risk.approve")\ndef test_checkout(risk, email, tax, shipping, payments, inventory):\n    assert checkout() == "confirmed"\n'
                },
                focus_path="tests/test_service.py",
                expected_count=1,
                public=True,
            ),
            "external-boundary-only": RuleExample(
                title="Component test keeps one external boundary",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_service.py": 'from unittest.mock import patch\n\n@patch("shop.payment_gateway.charge")\ndef test_checkout(gateway, test_database, inventory_service):\n    result = checkout(test_database, inventory_service)\n    assert result.status == "confirmed"\n'
                },
                focus_path="tests/test_service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_test_path(path) or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []

        diags = [
            Diagnostic(
                path=path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                message=(
                    f"`{node.name}` uses {count} independently rooted test doubles or substitutions. "
                    "Consider real in-process dependencies, a component harness, or purpose-built fakes, keeping "
                    "mocks at true external boundaries."
                ),
                severity=Severity.ERROR,
            )
            for node, count in _over_mocked_tests(context, tree)
        ]
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


def _over_mocked_tests(
    context: PythonFileContext, tree: ast.Module, threshold: int = _THRESHOLD
) -> list[_OverMockedFunction]:
    names = _MockNames.from_tree(tree)
    path_tokens = _seam_path_tokens(context.path)
    hits: list[_OverMockedFunction] = []
    for owner, func in _test_functions(tree):
        if _is_seam_test(func, owner, path_tokens):
            continue
        count = len(_substitutions(func, owner, names, context, threshold))
        if count > threshold:
            hits.append(_OverMockedFunction(func, count))
    return hits


def _test_functions(
    tree: ast.Module,
) -> Iterator[tuple[ast.ClassDef | None, ast.FunctionDef | ast.AsyncFunctionDef]]:
    for stmt in tree.body:
        if isinstance(stmt, _FUNC_NODES) and stmt.name.startswith(_TEST_PREFIX):
            yield None, stmt
        elif isinstance(stmt, ast.ClassDef):
            for inner in stmt.body:
                if isinstance(inner, _FUNC_NODES) and inner.name.startswith(_TEST_PREFIX):
                    yield stmt, inner


def _tokens(text: str) -> frozenset[str]:
    return frozenset(word[0].lower() for word in _TOKEN_RE.finditer(text))


class _BindingVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.names: set[str] = set()

    @override
    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Store):
            self.names.add(node.id)

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.names.add(node.name)

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.names.add(node.name)

    @override
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.names.add(node.name)

    @override
    def visit_Lambda(self, node: ast.Lambda) -> None:
        return None

    @override
    def visit_Import(self, node: ast.Import) -> None:
        self.names.update(alias.asname or alias.name.partition(".")[0] for alias in node.names)

    @override
    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.names.update(alias.asname or alias.name for alias in node.names)


def _bound_names(statements: Iterable[ast.stmt]) -> frozenset[str]:
    visitor = _BindingVisitor()
    for statement in statements:
        visitor.visit(statement)
    return frozenset(visitor.names)


def _parameter_names(func: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    args = func.args
    names = {
        *(arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)),
        *((args.vararg.arg,) if args.vararg is not None else ()),
        *((args.kwarg.arg,) if args.kwarg is not None else ()),
    }
    return frozenset(names)


_TEST_ROOT_NAMES = frozenset({"t", "test", "tests"})


def _seam_path_tokens(path: Path) -> frozenset[str]:
    parts = path.parts
    start = next((i for i, part in enumerate(parts) if part in _TEST_ROOT_NAMES), len(parts) - 1)
    tokens: set[str] = set()
    for part in parts[start:]:
        tokens |= _tokens(part)
    return frozenset(tokens)


def _is_seam_test(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    owner: ast.ClassDef | None,
    path_tokens: frozenset[str],
) -> bool:
    own = _tokens(func.name) | path_tokens
    if owner is not None:
        own |= _tokens(owner.name)
    return bool(own & _SEAM_TOKENS) or own >= _DOCUMENTATION_HARNESS_TOKENS


class _MockNames:
    def __init__(self) -> None:
        self.modules: set[str] = set()
        self.symbols: dict[str, str] = {}
        self.qualified: dict[str, str] = {}
        self.pytest_modules: set[str] = set()
        self.pytest_parametrize: set[str] = set()
        self.fixture_handles: set[str] = set()

    @classmethod
    def from_tree(cls, tree: ast.Module) -> _MockNames:
        found = cls()
        for stmt in tree.body:
            match stmt:
                case ast.Import():
                    found._add_plain_import(stmt)
                case ast.ImportFrom():
                    found._add_from_import(stmt)
                case _:
                    found._remove_bound_names(_bound_names((stmt,)))
        return found

    def _add_plain_import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name == _MOCK_MODULE:
                self.modules.add(alias.asname or "unittest")
            elif alias.name == _MOCK_BACKPORT:
                self.modules.add(alias.asname or _MOCK_BACKPORT)
            elif alias.name == _PYTEST:
                self.pytest_modules.add(alias.asname or _PYTEST)
            if alias.asname is not None:
                self.qualified[alias.asname] = alias.name

    def _add_from_import(self, node: ast.ImportFrom) -> None:
        self._add_mock_symbols(node)
        if node.module is not None and node.level == 0:
            for alias in node.names:
                self.qualified[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    def _add_mock_symbols(self, node: ast.ImportFrom) -> None:
        if node.module == "unittest":
            for alias in node.names:
                if alias.name == _MOCK_BACKPORT:
                    self.modules.add(alias.asname or _MOCK_BACKPORT)
        elif node.module in {_MOCK_MODULE, _MOCK_BACKPORT}:
            self._add_mock_factories(node)
        elif node.module == "pytest.mark":
            for alias in node.names:
                if alias.name == _PARAMETRIZE:
                    self.pytest_parametrize.add(alias.asname or alias.name)

    def _add_mock_factories(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name == _PATCH or alias.name in _MOCK_FACTORIES:
                self.symbols[alias.asname or alias.name] = alias.name

    def _remove_bound_names(self, bound: frozenset[str]) -> None:
        self.modules.difference_update(bound)
        self.pytest_modules.difference_update(bound)
        self.pytest_parametrize.difference_update(bound)
        for name in bound:
            self.symbols.pop(name, None)
            self.qualified.pop(name, None)

    def scoped(
        self,
        blocked: frozenset[str],
        *,
        allow_mocker: bool,
        allow_monkeypatch: bool,
    ) -> _MockNames:
        scoped = _MockNames()
        scoped.modules = self.modules - blocked
        if allow_mocker:
            scoped.modules.add(_MOCKER)
        scoped.symbols = {name: symbol for name, symbol in self.symbols.items() if name not in blocked}
        scoped.qualified = {name: source for name, source in self.qualified.items() if name not in blocked}
        scoped.pytest_modules = self.pytest_modules - blocked
        scoped.pytest_parametrize = self.pytest_parametrize - blocked
        if allow_mocker:
            scoped.fixture_handles.add(_MOCKER)
        if allow_monkeypatch:
            scoped.fixture_handles.add(_MONKEYPATCH)
        return scoped

    def qualify(self, owner: str) -> str:
        head, dot, rest = owner.partition(".")
        full = self.qualified.get(head)
        if full is None:
            return owner
        return f"{full}.{rest}" if dot else full

    def is_mock_module(self, node: ast.expr) -> bool:
        match node:
            case ast.Name():
                return node.id in self.modules
            case ast.Attribute() if node.attr == _MOCK_BACKPORT:
                return isinstance(node.value, ast.Name) and node.value.id in self.modules
            case _:
                return False

    def patch_subform(self, func: ast.expr) -> _PatchSubform | None:
        if isinstance(func, ast.Name):
            return _PATCH if self.symbols.get(func.id) == _PATCH else None
        if not isinstance(func, ast.Attribute):
            return None
        if func.attr in _PATCH_SUBFORMS:
            return func.attr if self._is_patch_ref(func.value) else None
        if func.attr == _PATCH:
            return _PATCH if self.is_mock_module(func.value) else None
        return None

    def _is_patch_ref(self, node: ast.expr) -> bool:
        if isinstance(node, ast.Name):
            return self.symbols.get(node.id) == _PATCH
        return isinstance(node, ast.Attribute) and node.attr == _PATCH and self.is_mock_module(node.value)

    def factory(self, func: ast.expr) -> str | None:
        match func:
            case ast.Name():
                symbol = self.symbols.get(func.id)
                return symbol if symbol in _MOCK_FACTORIES else None
            case ast.Attribute() if func.attr in _MOCK_FACTORIES and self.is_mock_module(func.value):
                return func.attr
            case _:
                pass
        return None

    def is_parametrize(self, func: ast.expr) -> bool:
        if isinstance(func, ast.Name):
            return func.id in self.pytest_parametrize
        return (
            isinstance(func, ast.Attribute)
            and func.attr == _PARAMETRIZE
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "mark"
            and isinstance(func.value.value, ast.Name)
            and func.value.value.id in self.pytest_modules
        )

    def is_fixture_handle(self, node: ast.expr, name: str) -> bool:
        return isinstance(node, ast.Name) and node.id == name and name in self.fixture_handles


class _BodyScan(NamedTuple):
    subs: set[_SubstitutionKey]
    facets: dict[str, str]
    factory_results: dict[str, str]


def _substitutions(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    owner: ast.ClassDef | None,
    names: _MockNames,
    context: PythonFileContext,
    threshold: int,
) -> frozenset[str]:
    subs: set[_SubstitutionKey] = set()
    injected: list[str | None] = []
    for dec in reversed(func.decorator_list):
        if isinstance(dec, ast.Call) and (subform := names.patch_subform(dec.func)) is not None:
            subs.update(_patch_keys(dec, subform, names))
            injected += _injected_owners(dec, subform, names)
    patches = len(injected)
    injected += _class_injected_owners(owner, names)
    scan = _body_substitutions(func, names)
    subs |= scan.subs
    parametrized = _parametrized_arguments(func, names)
    fixtures = _mock_parameters(func, len(injected), parametrized)
    width = 0
    if patches and len(subs) + len(fixtures) > threshold:
        width = _expanded_width(func, context, patches)
        injected[:0] = [None] * width
    handles = _injected_facets(func, injected)
    if width and any(key.target != key.owner and key.owner in handles for key in subs):
        handles = _injected_facets(func, injected[width:])
    elif width:
        fixtures = _mock_parameters(func, len(injected), parametrized)
    subs.update(_SubstitutionKey(name, name) for name in fixtures)
    return _root_owners(scan, subs, names, handles)


def _root_owners(
    scan: _BodyScan,
    subs: set[_SubstitutionKey],
    names: _MockNames,
    handles: dict[str, str],
) -> frozenset[str]:
    facets = scan.facets | handles
    for stub, factory in scan.factory_results.items():
        if _resolve(factory, facets) != stub and not any(key.owner == stub and key.target != stub for key in subs):
            facets.setdefault(stub, factory)
    return frozenset(names.qualify(_resolve(owning, facets)) for target, owning in subs if not _is_infra_target(target))


def _expanded_width(func: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext, patches: int) -> int:
    match func.decorator_list:
        case [ast.Call(func=ast.Attribute(attr="expand")) as expand, *rest]:
            pass
        case _:
            return 0
    positional = [*func.args.posonlyargs, *func.args.args]
    if isinstance(context.parents[func], ast.ClassDef) and (not positional or positional.pop(0).arg != "self"):
        return 0
    width = _row_width(expand, positional, patches, context)
    if (
        not width
        or len(positional) < width + patches
        or any(arg.arg in _TEST_CASE_RECEIVERS for arg in positional)
        or any(not _is_mock_fixture(arg.arg) for arg in positional[width + patches :])
        or any(_is_mock_fixture(arg.arg) for arg in positional[:width])
    ):
        return 0
    bindings = context.binding_inventory.bindings.get(func, {})
    if any(len(bindings.get(arg.arg, ())) != 1 for arg in positional[width:]):
        return 0
    provenance = context.static_resource_provenance
    if provenance.runtime_import_name(expand.func) != "parameterized.parameterized.expand":
        return 0
    return width if all(_known_patch_wrapper(decorator, context) for decorator in rest) else 0


def _row_width(expand: ast.Call, positional: list[ast.arg], patches: int, context: PythonFileContext) -> int:
    table = _call_argument(expand, 0, "input")
    if not isinstance(table, ast.List | ast.Tuple) or not table.elts:
        return 0
    widths: set[int] = set()
    dynamic: set[int] = set()
    for row in table.elts:
        if not isinstance(row, ast.Tuple | ast.List) or any(isinstance(item, ast.Starred) for item in row.elts):
            return 0
        dynamic.update(index for index, item in enumerate(row.elts) if not isinstance(item, ast.Constant))
        widths.add(len(row.elts))
    if len(widths) != 1:
        return 0
    width = widths.pop()
    if width > len(positional):
        return 0
    handles = {arg.arg for arg in positional[width : width + patches]}
    return width if all(_only_return_value(positional[index], handles, context) for index in dynamic) else 0


def _only_return_value(arg: ast.arg, handles: set[str], context: PythonFileContext) -> bool:
    scope = context.binding_inventory.scope(arg)
    if not isinstance(scope, _FUNC_NODES):
        return False
    found = False
    for read in walk_ast(scope):
        if not isinstance(read, ast.Name) or read.id != arg.arg:
            continue
        match context.parents[read]:
            case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=name), attr="return_value")]) as assignment if (
                name in handles and assignment in scope.body
            ):
                found = True
            case _:
                return False
    return found


def _known_patch_wrapper(decorator: ast.expr, context: PythonFileContext) -> bool:
    if not isinstance(decorator, ast.Call):
        return False
    match context.static_resource_provenance.runtime_import_name(decorator.func):
        case "django.test.override_settings":
            return True
        case ("unittest.mock.patch" | "unittest.mock.patch.object") as target:
            return (
                not _has_replacement(decorator, _PATCH if target == "unittest.mock.patch" else "object")
                and not any(isinstance(arg, ast.Starred) for arg in decorator.args)
                and all(kw.arg is not None for kw in decorator.keywords)
            )
        case _:
            return False


def _is_infra_target(key: str) -> bool:
    return bool(_tokens(key) & _INFRA_TOKENS)


def _resolve(name: str, facets: Mapping[str, str]) -> str:
    seen = {name}
    while (nxt := facets.get(name)) is not None and nxt not in seen:
        seen.add(nxt)
        name = nxt
    return name


def _class_injected_owners(owner: ast.ClassDef | None, names: _MockNames) -> list[str | None]:
    if owner is None:
        return []
    injected: list[str | None] = []
    for dec in reversed(owner.decorator_list):
        if isinstance(dec, ast.Call):
            subform = names.patch_subform(dec.func)
            if subform is not None:
                injected += _injected_owners(dec, subform, names)
    return injected


def _injected_owners(call: ast.Call, subform: _PatchSubform, names: _MockNames) -> list[str | None]:
    if subform in {_PATCH, "object"}:
        if _has_replacement(call, subform):
            return []
        keys = _patch_keys(call, subform, names)
        return [keys[0][1] if len(keys) == 1 else None]
    if subform == "multiple":
        return [None] * len(_replaced_attributes(call))
    return []


def _has_replacement(call: ast.Call, subform: _PatchSubform) -> bool:
    positional = _PATCH_REPLACEMENT_ARITY if subform == _PATCH else _PATCH_OBJECT_REPLACEMENT_ARITY
    return len(call.args) >= positional or any(kw.arg == "new" for kw in call.keywords)


def _injected_facets(func: ast.FunctionDef | ast.AsyncFunctionDef, injected: list[str | None]) -> dict[str, str]:
    positional = [
        name for arg in (*func.args.posonlyargs, *func.args.args) if (name := arg.arg) not in _TEST_CASE_RECEIVERS
    ]
    return {param: owning for param, owning in zip(positional, injected, strict=False) if owning is not None}


def _body_substitutions(func: ast.FunctionDef | ast.AsyncFunctionDef, names: _MockNames) -> _BodyScan:
    local_bindings = _bound_names(func.body)
    parameters = _parameter_names(func)
    scoped_names = names.scoped(
        local_bindings | parameters,
        allow_mocker=_MOCKER in parameters and _MOCKER not in local_bindings,
        allow_monkeypatch=_MONKEYPATCH in parameters and _MONKEYPATCH not in local_bindings,
    )
    scan = _BodyScan(subs=set(), facets={}, factory_results={})
    for node in _lexical_body_nodes(func):
        match node:
            case ast.Call():
                scan.subs.update(_call_substitutions(node, scoped_names))
            case ast.Assign():
                for target in node.targets:
                    scan.subs.update(_binding_keys(target, node.value, scoped_names))
                _record_facets(node.targets, node.value, scoped_names, scan.facets)
            case ast.AnnAssign() if node.value is not None:
                scan.subs.update(_binding_keys(node.target, node.value, scoped_names))
                _record_facets([node.target], node.value, scoped_names, scan.facets)
            case ast.withitem():
                if node.optional_vars is not None:
                    scan.subs.update(_binding_keys(node.optional_vars, node.context_expr, scoped_names))
                    _record_handle_facet([node.optional_vars], node.context_expr, scoped_names, scan.facets)
                _record_factory_result(func, node.context_expr, scoped_names, scan.factory_results)
            case _:
                pass
    return scan


def _record_factory_result(
    func: ast.FunctionDef | ast.AsyncFunctionDef, expression: ast.expr, names: _MockNames, results: dict[str, str]
) -> None:
    match expression:
        case ast.Call(keywords=[ast.keyword(arg="return_value", value=ast.Name() as stub)]):
            pass
        case _:
            return
    subform = names.patch_subform(expression.func)
    if subform not in {_PATCH, "object"} or _has_replacement(expression, subform):
        return
    keys = _patch_keys(expression, subform, names)
    if len(keys) != 1 or _is_infra_target(keys[0].target) or "?" in keys[0].target:
        return
    if _unshared_local_mock(func, stub, names):
        results[stub.id] = keys[0].owner


def _unshared_local_mock(func: ast.FunctionDef | ast.AsyncFunctionDef, stub: ast.Name, names: _MockNames) -> bool:
    for statement in func.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as value) if name == stub.id:
                if statement.lineno >= stub.lineno or names.factory(value.func) is None:
                    return False
                break
            case _:
                pass
    else:
        return False
    bindings = 0
    for node in walk_ast(func):
        bindings += stub.id in binding_names(node)
        if not isinstance(node, ast.Attribute) and any(
            isinstance(child, ast.Name)
            and child.id == stub.id
            and isinstance(child.ctx, ast.Load)
            and child is not stub
            for child in child_nodes(node)
        ):
            return False
    return bindings == 1


def _lexical_body_nodes(func: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(reversed(func.body))
    while pending:
        node = pending.pop()
        yield node
        if isinstance(node, (*_FUNC_NODES, ast.ClassDef, ast.Lambda)):
            continue
        pending.extend(reversed(list(child_nodes(node))))


def _record_facets(targets: list[ast.expr], value: ast.expr, names: _MockNames, facets: dict[str, str]) -> None:
    roots = list(
        dict.fromkeys(
            root for target in targets if isinstance(target, ast.Attribute) and (root := _object_of(target, names))
        )
    )
    if roots:
        sources = [*_assigned_names(value), *(t.id for t in targets if isinstance(t, ast.Name))]
        for root in roots:
            for source in sources:
                if source != root:
                    facets.setdefault(source, root)
    _record_handle_facet(targets, value, names, facets)


def _assigned_names(value: ast.expr) -> list[str]:
    match value:
        case ast.Name(id=name):
            return [name]
        case ast.List() | ast.Tuple():
            return [element.id for element in value.elts if isinstance(element, ast.Name)]
        case ast.Call(args=args, keywords=keywords):
            return [
                *(arg.id for arg in args if isinstance(arg, ast.Name)),
                *(item.id for keyword in keywords if isinstance(item := keyword.value, ast.Name)),
            ]
        case _:
            return []


def _record_handle_facet(targets: list[ast.expr], value: ast.expr, names: _MockNames, facets: dict[str, str]) -> None:
    if not isinstance(value, ast.Call):
        return
    subform = names.patch_subform(value.func)
    if subform is None:
        return
    keys = _patch_keys(value, subform, names)
    if len(keys) != 1:
        return
    owning = keys[0][1]
    for target in targets:
        if isinstance(target, ast.Name) and target.id != owning:
            facets.setdefault(target.id, owning)


def _call_substitutions(node: ast.Call, names: _MockNames) -> list[_SubstitutionKey]:
    subform = names.patch_subform(node.func)
    if subform is not None:
        return _patch_keys(node, subform, names)
    return _monkeypatch_keys(node, names)


def _binding_keys(target: ast.expr, value: ast.expr, names: _MockNames) -> list[_SubstitutionKey]:
    if not isinstance(value, ast.Call) or names.factory(value.func) is None:
        return []
    bound = _bound_name(target, names)
    return [_SubstitutionKey(bound, bound)] if bound is not None else []


def _bound_name(target: ast.expr, names: _MockNames) -> str | None:
    if isinstance(target, ast.Name):
        return target.id
    return _object_of(target, names) if isinstance(target, ast.Attribute) else None


def _object_of(node: ast.expr, names: _MockNames) -> str | None:
    root = _collaborator_of(node)
    return None if root is None else names.qualify(root)


def _collaborator_of(node: ast.expr) -> str | None:
    dotted = _dotted(node)
    if dotted is None:
        return None
    parts = dotted.split(".")
    if parts[0] in _TEST_CASE_RECEIVERS:
        return ".".join(parts[:_TEST_CASE_DEPTH])
    return parts[0]


def _patch_keys(call: ast.Call, subform: _PatchSubform, names: _MockNames) -> list[_SubstitutionKey]:
    if subform == "dict":
        return []
    if subform in {"object", "multiple"}:
        target = _call_argument(call, 0, "target")
        if target is None:
            return []
        receiver = _receiver(target, names)
        attribute = _call_argument(call, 1, "attribute")
        if subform == "object":
            attrs = [] if attribute is None else [_target_text(attribute)]
        else:
            attrs = _replaced_attributes(call)
        return (
            [_SubstitutionKey(f"{receiver.target}.{attr}", receiver.owner) for attr in attrs]
            if attrs
            else [_SubstitutionKey(receiver.target, receiver.owner)]
        )
    target = _call_argument(call, 0, "target")
    if target is None:
        return []
    target_text = _target_text(target)
    return [_SubstitutionKey(target_text, _owner_of(target_text))]


def _call_argument(call: ast.Call, position: int, name: str) -> ast.expr | None:
    if len(call.args) > position:
        return call.args[position]
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def _receiver(node: ast.expr, names: _MockNames) -> _MockReceiver:
    text = _target_text(node)
    if isinstance(node, ast.Constant):
        return _MockReceiver(text, _owner_of(text))
    return _MockReceiver(text, _object_of(node, names) or text)


def _owner_of(target: str) -> str:
    head, dot, _ = target.rpartition(".")
    return head if dot else target


def _replaced_attributes(call: ast.Call) -> list[str]:
    return [arg for kw in call.keywords if (arg := kw.arg) is not None and arg not in _PATCH_CONFIG_KWARGS]


def _monkeypatch_keys(call: ast.Call, names: _MockNames) -> list[_SubstitutionKey]:
    func = call.func
    if (
        not isinstance(func, ast.Attribute)
        or func.attr != _MONKEYPATCH_SUBSTITUTION
        or not names.is_fixture_handle(func.value, _MONKEYPATCH)
        or not call.args
    ):
        return []
    receiver = _receiver(call.args[0], names)
    if len(call.args) >= _SETATTR_SPLIT_ARITY:
        return [_SubstitutionKey(f"{receiver.target}.{_target_text(call.args[1])}", receiver.owner)]
    return [_SubstitutionKey(receiver.target, _owner_of(receiver.target))]


def _parametrized_arguments(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    names: _MockNames,
) -> frozenset[str]:
    parametrized: set[str] = set()
    for decorator in func.decorator_list:
        if not isinstance(decorator, ast.Call) or not names.is_parametrize(decorator.func):
            continue
        argnames = _call_argument(decorator, 0, "argnames")
        _collect_parametrized_names(argnames, parametrized)
    return frozenset(parametrized)


def _mock_parameters(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    injected: int,
    parametrized: frozenset[str],
) -> list[str]:
    args = func.args
    positional = [name for arg in (*args.posonlyargs, *args.args) if (name := arg.arg) not in _TEST_CASE_RECEIVERS]
    candidates = [*positional[injected:], *(arg.arg for arg in args.kwonlyargs)]
    return [name for name in candidates if name not in parametrized and _is_mock_fixture(name)]


def _is_mock_fixture(name: str) -> bool:
    return name.startswith("mock_") or name.endswith(("_mock", "_mocks"))


def _target_text(node: ast.expr) -> str:
    match node:
        case ast.Constant() if isinstance(node.value, str):
            return node.value
        case ast.JoinedStr():
            return _joined_text(node)
        case _:
            pass
    return _dotted(node) or "?"


def _joined_text(node: ast.JoinedStr) -> str:
    parts: list[str] = []
    for value in node.values:
        match value:
            case ast.Constant() if isinstance(value.value, str):
                parts.append(value.value)
            case ast.FormattedValue():
                parts.append(_dotted(value.value) or "?")
            case _:
                pass
    return "".join(parts)


def _collect_parametrized_names(argnames: ast.expr | None, parametrized: set[str]) -> None:
    match argnames:
        case ast.Constant() if isinstance(argnames.value, str):
            parametrized.update(stripped_name for name in argnames.value.split(",") if (stripped_name := name.strip()))
        case ast.List() | ast.Tuple():
            parametrized.update(
                element.value
                for element in argnames.elts
                if isinstance(element, ast.Constant) and isinstance(element.value, str)
            )
        case _:
            pass
