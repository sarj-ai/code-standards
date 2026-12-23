import ast
import builtins
from dataclasses import dataclass
import re
import sys
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._first_party import is_first_party_module
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_PAIR: Final = 2
_FULL_CALLER_SCAN_THRESHOLD: Final = 32
_BUILTINS: Final = frozenset(dir(builtins))
_LOG_METHODS: Final = frozenset(
    {"bind", "critical", "debug", "error", "exception", "info", "log", "opt", "trace", "warn", "warning"}
)
_TRANSITION_ENUM_SUFFIXES: Final = ("Status", "State", "Phase", "Stage")
_NEGATED: Final[Mapping[type[ast.cmpop], ast.cmpop]] = {ast.IsNot: ast.Is(), ast.NotEq: ast.Eq(), ast.NotIn: ast.In()}

_MATCH = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class RefundRequest:
    order_id: str
    reason: str | None
    notify_customer: bool


@dataclass(frozen=True)
class ReceiptRequest:
    order_id: str


@dataclass(frozen=True)
class LedgerJob:
    order_id: str
    reason: str | None = None
    notify_customer: bool = True


def plan(request: RefundRequest | ReceiptRequest) -> LedgerJob:
    return LedgerJob(
        order_id=request.order_id,
        reason=request.reason if isinstance(request, RefundRequest) else None,
        notify_customer=request.notify_customer if isinstance(request, RefundRequest) else True,
    )
"""

_NO_MATCH = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class RefundRequest:
    order_id: str
    reason: str | None
    notify_customer: bool


@dataclass(frozen=True)
class ReceiptRequest:
    order_id: str


@dataclass(frozen=True)
class LedgerJob:
    order_id: str
    refund: RefundRequest | None = None


def plan(request: RefundRequest | ReceiptRequest) -> LedgerJob:
    return LedgerJob(
        order_id=request.order_id,
        refund=request if isinstance(request, RefundRequest) else None,
    )
"""


class _Switch(NamedTuple):
    test: ast.expr
    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Call:
    target: str
    passed: frozenset[str]


@dataclass(frozen=True, slots=True)
class _Binding:
    name: str
    target: str


@dataclass(frozen=True, slots=True)
class _Callers:
    project: ProjectIndexSet
    keywords: Mapping[str, tuple[frozenset[str], ...]]


@final
class NoCorrelatedConditionalArguments(ProjectRule):
    id = "no-correlated-conditional-arguments"
    code = "SARJ778"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary=(
            "Pass the value two arguments come from instead of choosing each of them on the same condition with a "
            "placeholder in the other branch."
        ),
        rationale=(
            "A call such as `f(reason=r.reason if isinstance(r, Refund) else None, notify=r.notify if "
            "isinstance(r, Refund) else True)` spreads one optional value, or one variant, across separate "
            "parameters or fields. The callee then accepts every combination of them, including the ones this call "
            "never makes, such as a reason without the variant that carries it, and the placeholder (`None`, "
            "`True`, `''`) in the other branch reads like a real value. Readers repeat the condition or trust the "
            "placeholder."
        ),
        remediation=(
            "Pass the value the arguments come from as one parameter or field: the variant itself (`refund: Refund "
            "| None`), one optional composite of the correlated values, or a call per branch that gets only its "
            "own arguments. Read the values from that object where they are used."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a call with at least two keyword arguments that are conditional expressions on the same "
                "test (ignoring `not`, `is not` and `!=` negation) whose other branch is a `None`, `bool` or `str` "
                "literal; numeric fallbacks are ignored because `0` is often the real count. A conditional that picks "
                "between two `str` literals or two upper-case members of one enum, such as `direction=Direction.OUT "
                "if callee else Direction.IN`, is a tag and joins a group that has a `None` placeholder argument; "
                "`*Status`, `*State`, `*Phase` and `*Stage` enums are left to `prefer-named-state-transition`."
            ),
            (
                "Skips builtins, callees imported from the standard library or third-party packages, logging methods, "
                "conditionals whose branches are both literals, and calls of a class declared in the same module "
                "whose switched keywords share one underscore prefix (`prefer-optional-composite` owns those)."
            ),
            (
                "A group whose placeholders are all `bool` literals is ignored: two flags that default to `False` "
                "are usually independent facts. A method called on a parameter annotated with an imported "
                "third-party type counts as a third-party callee."
            ),
            (
                "A default-or-copy construction is ignored: the call builds the type that the tested parameter is "
                "annotated with (`Manifest(...)` switched on `current: Manifest | None`), so each argument is either a "
                "default or the current record's own value. So is a call of a project function that another call "
                "in the project gives only some of the switched keywords: the arguments are independent in the "
                "callee's contract and correlated only at this call site."
            ),
            "Positional arguments are not inspected; tests and generated files are skipped.",
        ),
        examples={
            "spread-variant": RuleExample(
                scenario="correlated-conditional-arguments",
                title="A call spreads one variant's fields across arguments with placeholders",
                outcome=ExampleOutcome.MATCH,
                files={"app/ledger.py": _MATCH},
                focus_path="app/ledger.py",
                expected_count=1,
                public=True,
            ),
            "pass-the-variant": RuleExample(
                scenario="correlated-conditional-arguments",
                title="The call passes the variant as one optional value",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/ledger.py": _NO_MATCH},
                focus_path="app/ledger.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._callers: _Callers | None = None
        self._scoped_project: ProjectIndexSet | None = None
        self._scoped_keywords: dict[str, tuple[frozenset[str], ...]] = {}

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._callers = None
        self._scoped_project = None
        self._scoped_keywords.clear()

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        diagnostics: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            switch = _correlated_switch(call)
            if (
                switch is None
                or _skipped_callee(call, switch, context)
                or _copies_tested_record(call, switch, context)
                or self._independent_elsewhere(call, switch, context)
                or context.suppressions.is_suppressed(call.lineno, self.code)
            ):
                continue
            names = ", ".join(f"`{name}`" for name in switch.names)
            diagnostics.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    f"`{_callee(call)}` gets {names} from one condition (`{ast.unparse(switch.test)}`) with a placeholder in the "
                    "other branch, so it also accepts the combinations this call never makes. Pass the value they "
                    "come from as one argument (the variant or an optional composite) instead.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics

    def _independent_elsewhere(self, call: ast.Call, switch: _Switch, context: PythonFileContext) -> bool:
        project = self.project_indexes
        if project is None or context.tree is None:
            return False
        unit = project.unit(context.path)
        if unit is None or unit.module is None:
            return False
        target = _qualified(call.func, unit.module, _aliases(unit.module, context.tree, package=_is_package(unit)))
        if target is None or not _project_function(project, target):
            return False
        names = frozenset(switch.names)
        return any(passed & names and not names <= passed for passed in self._target_keywords(project, target))

    def _target_keywords(self, project: ProjectIndexSet, target: str) -> tuple[frozenset[str], ...]:
        if self._callers is not None and self._callers.project is project:
            return self._callers.keywords.get(target, ())
        if self._scoped_project is not project:
            self._scoped_project = project
            self._scoped_keywords.clear()
        if (cached := self._scoped_keywords.get(target)) is not None:
            return cached
        if len(self._scoped_keywords) >= _FULL_CALLER_SCAN_THRESHOLD:
            self._callers = _Callers(project, _call_keywords(project.source_units))
            return self._callers.keywords.get(target, ())
        passed_sets = _scoped_target_keywords(project, target)
        self._scoped_keywords[target] = passed_sets
        return passed_sets


def _copies_tested_record(call: ast.Call, switch: _Switch, context: PythonFileContext) -> bool:
    match switch.test:
        case ast.Name(id=subject) | ast.Compare(left=ast.Name(id=subject), comparators=[ast.Constant(value=None)]):
            pass
        case _:
            return False
    annotation = _parameter_annotation(call, subject, context)
    callee = terminal_name(call.func)
    return (
        annotation is not None
        and callee is not None
        and any(terminal_name(member) == callee for member in _members(annotation))
    )


def _members(annotation: ast.expr) -> Iterator[ast.expr]:
    match annotation:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            yield from _members(left)
            yield from _members(right)
        case ast.Subscript(value=ast.Name(id="Optional") | ast.Attribute(attr="Optional"), slice=inner):
            yield inner
        case _:
            yield annotation


def _scoped_target_keywords(project: ProjectIndexSet, target: str) -> tuple[frozenset[str], ...]:
    module, _, func_name = target.rpartition(".")
    mod_leaf = module.rpartition(".")[2]
    module_prefix = f"{module}."
    base_tokens = (func_name, "=", "(")
    cross_tokens = (func_name, mod_leaf, "=", "(") if mod_leaf else base_tokens
    name_re = re.compile(rf"\b{re.escape(func_name)}\b")
    name_bytes_re = re.compile(rf"\b{re.escape(func_name)}\b".encode("ascii")) if func_name.isascii() else None
    found: list[frozenset[str]] = []
    for unit in project.source_units:
        if unit.module is None:
            continue
        tokens = base_tokens if unit.module == module or unit.module.startswith(module_prefix) else cross_tokens
        if not project.unit_may_contain_all(unit, tokens) or (
            name_bytes_re is not None and not project.unit_may_match_regex(unit, name_bytes_re, name_re)
        ):
            continue
        found.extend(call.passed for call in _unit_calls(unit) if call.target == target)
    return tuple(found)


def _call_keywords(units: Iterable[SourceUnit]) -> Mapping[str, tuple[frozenset[str], ...]]:
    found: dict[str, list[frozenset[str]]] = {}
    for unit in units:
        for call in _unit_calls(unit):
            found.setdefault(call.target, []).append(call.passed)
    return {target: tuple(passed) for target, passed in found.items()}


def _unit_calls(unit: SourceUnit) -> Iterator[_Call]:
    if unit.tree is None or unit.module is None:
        return
    aliases = _aliases(unit.module, unit.tree, package=_is_package(unit))
    for node in walk_ast(unit.tree):
        if isinstance(node, ast.Call) and node.keywords:
            target = _qualified(node.func, unit.module, aliases)
            if target is not None:
                yield _Call(target, frozenset(keyword.arg for keyword in node.keywords if keyword.arg is not None))


def _is_package(unit: SourceUnit) -> bool:
    return unit.path.name == "__init__.py"


def _aliases(module: str, tree: ast.Module, *, package: bool) -> Mapping[str, str]:
    parts = module.split(".") if package else module.split(".")[:-1]
    return {
        binding.name: binding.target
        for node in walk_ast(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for binding in _import_bindings(node, parts)
    }


def _import_bindings(node: ast.Import | ast.ImportFrom, parts: Sequence[str]) -> Iterator[_Binding]:
    if isinstance(node, ast.Import):
        for alias in node.names:
            bound = alias.name if alias.asname else alias.name.partition(".")[0]
            yield _Binding(alias.asname or bound, bound)
        return
    if node.level > len(parts) + 1:
        return
    base = [*parts[: len(parts) + 1 - node.level], node.module or ""] if node.level else [node.module or ""]
    for alias in node.names:
        yield _Binding(alias.asname or alias.name, ".".join(part for part in (*base, alias.name) if part))


def _qualified(function: ast.expr, module: str, aliases: Mapping[str, str]) -> str | None:
    attributes: list[str] = []
    while isinstance(function, ast.Attribute):
        attributes.append(function.attr)
        function = function.value
    if not isinstance(function, ast.Name):
        return None
    if (root := aliases.get(function.id)) is None:
        return None if attributes else f"{module}.{function.id}"
    return ".".join((root, *reversed(attributes)))


def _project_function(project: ProjectIndexSet, target: str) -> bool:
    module, _, name = target.rpartition(".")
    unit = project.source_unit(module)
    return (
        unit is not None
        and unit.tree is not None
        and any(
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name for node in unit.tree.body
        )
    )


def _correlated_switch(call: ast.Call) -> _Switch | None:
    groups: dict[str, list[str]] = {}
    placeholders: dict[str, list[ast.Constant]] = {}
    for keyword in call.keywords:
        if keyword.arg is None or not isinstance(keyword.value, ast.IfExp):
            continue
        key = ast.dump(_positive(keyword.value.test))
        if (placeholder := _switch_placeholder(keyword.value)) is not None:
            placeholders.setdefault(key, []).append(placeholder)
        elif not _tag_switch(keyword.value):
            continue
        groups.setdefault(key, []).append(keyword.arg)
    for keyword in call.keywords:
        if not isinstance(keyword.value, ast.IfExp):
            continue
        key = ast.dump(_positive(keyword.value.test))
        names, found = groups.get(key, []), placeholders.get(key, [])
        values = [constant.value for constant in found]
        if (len(found) >= _PAIR and not all(isinstance(value, bool) for value in values)) or (
            len(names) > len(found) and None in values
        ):
            return _Switch(_positive(keyword.value.test), tuple(names))
    return None


def _tag_switch(switch: ast.IfExp) -> bool:
    match switch.body, switch.orelse:
        case ast.Constant(value=str() as body), ast.Constant(value=str() as orelse):
            return body != orelse
        case ast.Attribute(value=owner, attr=body), ast.Attribute(value=other, attr=orelse):
            return (
                body != orelse
                and body.isupper()
                and orelse.isupper()
                and ast.dump(owner) == ast.dump(other)
                and not ast.unparse(owner).endswith(_TRANSITION_ENUM_SUFFIXES)
            )
        case _:
            return False


def _switch_placeholder(switch: ast.IfExp) -> ast.Constant | None:
    match switch.body, switch.orelse:
        case ast.Constant() as constant, other if _placeholder(constant) and not _placeholder(other):
            return constant
        case other, ast.Constant() as constant if _placeholder(constant) and not _placeholder(other):
            return constant
        case _:
            return None


def _placeholder(expression: ast.expr) -> bool:
    match expression:
        case ast.Constant(value=None | bool() | str()):
            return True
        case _:
            return False


def _positive(test: ast.expr) -> ast.expr:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _positive(operand)
        case ast.Compare(left=left, ops=[operator], comparators=[right]) if type(operator) in _NEGATED:
            return ast.Compare(left=left, ops=[_NEGATED[type(operator)]], comparators=[right])
        case _:
            return test


def _skipped_callee(call: ast.Call, switch: _Switch, context: PythonFileContext) -> bool:
    if terminal_name(call.func) in _LOG_METHODS:
        return True
    root = call.func
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name):
        return False
    if root is call.func and root.id in _BUILTINS and context.imports.builtin_is_unshadowed(root.id):
        return True
    if (target := context.imports.bindings.get(root.id)) is not None:
        return _foreign_module(target.module, context)
    if (annotation := _parameter_annotation(call, root.id, context)) is not None:
        return _foreign_annotation(annotation, context)
    return isinstance(call.func, ast.Name) and _local_prefixed_record(call.func.id, switch.names, context)


def _parameter_annotation(call: ast.Call, name: str, context: PythonFileContext) -> ast.expr | None:
    node: ast.AST | None = context.parents.get(call)
    while node is not None and not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        node = context.parents.get(node)
    if node is None:
        return None
    arguments = node.args
    for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
        if argument.arg == name:
            return argument.annotation
    return None


def _foreign_annotation(annotation: ast.expr, context: PythonFileContext) -> bool:
    root = annotation
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or (target := context.annotation_imports.bindings.get(root.id)) is None:
        return False
    return _foreign_module(target.module, context)


def _foreign_module(module: str, context: PythonFileContext) -> bool:
    if module.startswith("."):
        return False
    top = module.partition(".")[0]
    if top in sys.stdlib_module_names:
        return True
    facts = context.session.first_party
    root = facts.project_root(context.path)
    return (
        root is not None
        and top not in context.path.resolve().relative_to(root).parts
        and not is_first_party_module(module, context.path, facts=facts)
    )


def _local_prefixed_record(name: str, keywords: tuple[str, ...], context: PythonFileContext) -> bool:
    tree = context.tree
    if tree is None or not any(isinstance(node, ast.ClassDef) and node.name == name for node in tree.body):
        return False
    prefixes = {keyword.partition("_")[0] for keyword in keywords if "_" in keyword}
    return len(prefixes) == 1 and all("_" in keyword for keyword in keywords)


def _callee(call: ast.Call) -> str:
    match call.func:
        case ast.Attribute(attr=attribute):
            return attribute
        case function:
            return ast.unparse(function)
