import ast
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext


class _ReadOnlyType(StrEnum):
    SEQUENCE = "Sequence"
    MAPPING = "Mapping"
    COLLECTION = "Collection"


@dataclass(frozen=True, slots=True)
class _Candidate:
    parameter: ast.arg
    kind: _ReadOnlyType


_READ_ONLY_TYPE: Final[Mapping[str, _ReadOnlyType]] = {
    "builtins.list": _ReadOnlyType.SEQUENCE,
    "typing.List": _ReadOnlyType.SEQUENCE,
    "builtins.dict": _ReadOnlyType.MAPPING,
    "typing.Dict": _ReadOnlyType.MAPPING,
    "builtins.set": _ReadOnlyType.COLLECTION,
    "typing.Set": _ReadOnlyType.COLLECTION,
}
_READ_METHODS: Final[Mapping[_ReadOnlyType, frozenset[str]]] = {
    _ReadOnlyType.SEQUENCE: frozenset({"count", "index"}),
    _ReadOnlyType.MAPPING: frozenset({"get", "items", "keys", "values"}),
    _ReadOnlyType.COLLECTION: frozenset(),
}
_READING_CALLS: Final = frozenset(
    {
        "builtins.all",
        "builtins.any",
        "builtins.dict",
        "builtins.enumerate",
        "builtins.filter",
        "builtins.frozenset",
        "builtins.iter",
        "builtins.len",
        "builtins.list",
        "builtins.map",
        "builtins.max",
        "builtins.min",
        "builtins.reversed",
        "builtins.set",
        "builtins.sorted",
        "builtins.sum",
        "builtins.tuple",
        "builtins.zip",
    }
)
_SIGNATURE_KEEPING_DECORATORS: Final = frozenset(
    {
        "builtins.classmethod",
        "builtins.staticmethod",
        "typing.final",
        "typing.override",
        "typing_extensions.final",
        "typing_extensions.override",
    }
)
_PROTOCOLS: Final = frozenset({"typing.Protocol", "typing_extensions.Protocol"})
_OPTIONAL: Final = frozenset({"typing.Optional", "typing_extensions.Optional"})

_BAD = """\
def last_caller_turn(turns: list[str]) -> str | None:
    return turns[-1] if turns else None
"""
_GOOD = """\
from collections.abc import Sequence


def last_caller_turn(turns: Sequence[str]) -> str | None:
    return turns[-1] if turns else None
"""


@final
class PreferReadOnlyContainerParameter(Rule):
    id = "prefer-read-only-container-parameter"
    code = "SARJ738"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Annotate a list, dict or set parameter that the function only reads as Sequence, Mapping or Collection.",
        rationale=(
            "A `list`, `dict` or `set` parameter tells callers the function may change the container they pass and "
            "lets a later edit append to, update or clear it without any type error. When the body only reads it, "
            "`Sequence`, `Mapping` or `Collection` states that contract: the type checker rejects writes and callers "
            "can pass tuples, read-only mappings or frozensets without copying."
        ),
        remediation=(
            "Annotate the parameter `Sequence[T]`, `Mapping[K, V]` or `Collection[T]` from `collections.abc`. Keep "
            "the concrete type when the function needs the mutable API or passes the container to code that does."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a parameter annotated `list[...]`, `dict[...]` or `set[...]` (or `typing.List`/`Dict`/`Set`, "
                "optionally `| None`) in production code when every load of it in the function, nested scopes "
                "included, is a read: iteration, an index or slice that is itself only read, a membership or identity "
                "test, truthiness, `*`/`**` unpacking, a read-only method (`get`/`items`/`keys`/`values`, "
                "`index`/`count`), an argument to a reading builtin (`len`, `sorted`, `any`, `tuple`, ...) or to "
                "`str.join`."
            ),
            (
                "Any other use keeps the rule silent: passing it to another function, returning or storing it, "
                "equality tests (a tuple never equals a list), formatting it, rebinding it, or an unused parameter. "
                "Functions with other decorators (routes, validators, tool registrations that read annotations), "
                "Protocol members, stubs, and parameters with a non-None default are skipped."
            ),
            (
                "A subclass override that needs the mutable type is not seen; widening the base parameter then "
                "makes the type checker report that override. Tests, test support and generated files are not "
                "reported. No autofix: the import must be added."
            ),
        ),
        examples={
            "read-only-list-parameter": RuleExample(
                title="A list parameter is only indexed and tested",
                outcome=ExampleOutcome.MATCH,
                files={"turns.py": _BAD},
                focus_path="turns.py",
                expected_count=1,
                public=True,
            ),
            "sequence-parameter": RuleExample(
                title="The parameter is declared as a read-only Sequence",
                outcome=ExampleOutcome.NO_MATCH,
                files={"turns.py": _GOOD},
                focus_path="turns.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or context.path.suffix == ".pyi"
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        names = RuntimeNames(context)
        parents = context.parents
        findings: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if (
                not _plain_body(function)
                or _protocol_member(function, parents, names)
                or not all(_keeps_signature(item, names) for item in function.decorator_list)
            ):
                continue
            for candidate in _container_parameters(function, names):
                parameter, kind = candidate.parameter, candidate.kind
                if not _only_read(function, parameter.arg, kind, parents, names) or context.suppressions.is_suppressed(
                    parameter.lineno, self.code
                ):
                    continue
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=parameter.lineno,
                        col=parameter.col_offset + 1,
                        code=self.code,
                        severity=Severity.WARNING,
                        message=(
                            f"`{function.name}` only reads `{parameter.arg}`; annotate it `{kind}[...]` instead of a "
                            "mutable container so the type checker rejects writes and callers can pass any "
                            f"{kind.lower()}."
                        ),
                    )
                )
        return findings


def _keeps_signature(decorator: ast.expr, names: RuntimeNames) -> bool:
    if isinstance(decorator, ast.Name) and names.builtin(decorator):
        return f"builtins.{decorator.id}" in _SIGNATURE_KEEPING_DECORATORS
    return names.qualified(decorator) in _SIGNATURE_KEEPING_DECORATORS


def _plain_body(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        not isinstance(statement, ast.Pass | ast.Raise)
        and not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
        for statement in function.body
    )


def _protocol_member(
    function: ast.FunctionDef | ast.AsyncFunctionDef, parents: Mapping[ast.AST, ast.AST], names: RuntimeNames
) -> bool:
    owner = parents.get(function)
    if not isinstance(owner, ast.ClassDef):
        return False
    return any(
        names.qualified(base.value if isinstance(base, ast.Subscript) else base) in _PROTOCOLS for base in owner.bases
    )


def _container_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef, names: RuntimeNames) -> list[_Candidate]:
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults = {
        parameter.arg: value
        for parameter, value in (
            *zip(positional[len(positional) - len(arguments.defaults) :], arguments.defaults, strict=True),
            *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
        )
        if value is not None
    }
    found: list[_Candidate] = []
    for parameter in (*positional, *arguments.kwonlyargs):
        default = defaults.get(parameter.arg)
        if default is not None and not (isinstance(default, ast.Constant) and default.value is None):
            continue
        kind = _container_kind(parameter.annotation, names) if parameter.annotation is not None else None
        if kind is not None:
            found.append(_Candidate(parameter, kind))
    return found


def _container_kind(annotation: ast.expr, names: RuntimeNames) -> _ReadOnlyType | None:
    match annotation:
        case (
            ast.BinOp(op=ast.BitOr(), left=left, right=ast.Constant(value=None))
            | ast.BinOp(op=ast.BitOr(), left=ast.Constant(value=None), right=left)
        ):
            return _container_kind(left, names)
        case ast.Subscript(value=head, slice=inner) if names.qualified(head) in _OPTIONAL:
            return _container_kind(inner, names)
        case ast.Subscript(value=head):
            qualified = names.qualified(head)
            return None if qualified is None else _READ_ONLY_TYPE.get(qualified)
        case _:
            return None


def _only_read(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    name: str,
    kind: _ReadOnlyType,
    parents: Mapping[ast.AST, ast.AST],
    names: RuntimeNames,
) -> bool:
    loads = 0
    for node in ast.walk(function):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() if node is not function and _binds(
                node.args, name
            ):
                return False
            case ast.Global(names=declared) | ast.Nonlocal(names=declared) if name in declared:
                return False
            case ast.Name(id=found, ctx=ast.Load()) if found == name:
                if not _read(node, kind, parents, names):
                    return False
                loads += 1
            case ast.Name(id=found) if found == name:
                return False
            case _:
                pass
    return loads > 0


def _binds(arguments: ast.arguments, name: str) -> bool:
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
    return any(parameter is not None and parameter.arg == name for parameter in every)


def _read(node: ast.expr, kind: _ReadOnlyType, parents: Mapping[ast.AST, ast.AST], names: RuntimeNames) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.Attribute(value=value) if value is node:
            return _read_method(parent, kind, parents)
        case ast.Subscript(value=value, slice=index, ctx=ast.Load()) if value is node:
            return not isinstance(index, ast.Slice) or _read(parent, kind, parents, names)
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable) if (
            iterable is node
        ):
            return True
        case ast.Compare():
            return _membership_or_identity(node, parent)
        case ast.Call(func=callee, args=arguments) if any(argument is node for argument in arguments):
            return _reading_call(callee, names)
        case ast.Starred() | ast.keyword(arg=None):
            return True
        case ast.Dict(keys=keys, values=values):
            return any(key is None and value is node for key, value in zip(keys, values, strict=True))
        case _:
            return _truth_test(node, parents)


def _read_method(attribute: ast.Attribute, kind: _ReadOnlyType, parents: Mapping[ast.AST, ast.AST]) -> bool:
    call = parents.get(attribute)
    return attribute.attr in _READ_METHODS[kind] and isinstance(call, ast.Call) and call.func is attribute


def _membership_or_identity(node: ast.expr, compare: ast.Compare) -> bool:
    if compare.left is node:
        return isinstance(compare.ops[0], ast.Is | ast.IsNot)
    return all(
        isinstance(operator, ast.In | ast.NotIn | ast.Is | ast.IsNot)
        for operand, operator in zip(compare.comparators, compare.ops, strict=True)
        if operand is node
    )


def _reading_call(callee: ast.expr, names: RuntimeNames) -> bool:
    match callee:
        case ast.Name(id=builtin) if names.builtin(callee):
            return f"builtins.{builtin}" in _READING_CALLS
        case ast.Attribute(value=ast.Constant(value=str()), attr="join"):
            return True
        case _:
            return names.qualified(callee) in _READING_CALLS


def _truth_test(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test):
            return test is node
        case ast.UnaryOp(op=ast.Not()):
            return True
        case ast.BoolOp():
            return _truth_test(parent, parents)
        case ast.comprehension(ifs=conditions):
            return any(condition is node for condition in conditions)
        case _:
            return False
