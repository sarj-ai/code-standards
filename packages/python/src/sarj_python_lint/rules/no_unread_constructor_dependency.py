import ast
from collections import Counter
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import self_field, unqualified_name
from sarj_python_lint.rules._class_uses import sources_naming
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._plain_writes import plain_writes
from sarj_python_lint.rules._unread_fields import unread_fields


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_CONSTRUCTOR: Final = "__init__"
_NAMESPACE: Final = "__dict__"
_ABSTRACT: Final = frozenset({"ABC", "Protocol"})
_PATH: Final = "app/routers/loans.py"
_ROUTER: Final = """\
from fastapi import APIRouter

from app.stores import BookStore, LoanStore


class LoanRouter:
    def __init__(self, loans: LoanStore{parameter}) -> None:
        self.loans = loans{assignment}

    def build(self) -> APIRouter:
        router = APIRouter(prefix="/loans")

        @router.get("/{{loan_id}}", response_model=Loan)
        async def get_loan(loan_id: str) -> Loan:
            return await self.loans.get(loan_id)

        return router
"""
_CLOCK: Final = """\
class LoanReminders:
    def __init__(self, loans: LoanStore, clock: Clock) -> None:
        self._loans = loans
        self._clock = clock

    async def due(self) -> list[Loan]:
        return await self._loans.due_before({now})
"""
_COUNTER: Final = """\
import time


class LoanCache:
    def __init__(self) -> None:
        self._loans: dict[str, Loan] = {{}}
        self._refreshed_at = 0.0

    def refresh(self, loans: dict[str, Loan]) -> None:
        self._loans = loans
        self._refreshed_at = time.monotonic()

    def get(self, loan_id: str) -> Loan | None:
        return {result}
"""
_SUMMARY: Final = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class LoanSummary:
    title: str
    due: str
{field}

def summarize(loan: Loan) -> LoanSummary:
    return LoanSummary(title=loan.book.title, due=loan.due.isoformat(){argument})


def describe(loan: Loan) -> str:
    summary = summarize(loan)
    return f"{{summary.title}}, due {{summary.due}}"
"""


class _StoredParameter(NamedTuple):
    parameter: ast.arg
    field: str
    target: ast.expr


class _WrittenAttribute(NamedTuple):
    target: ast.Attribute
    field: str


@final
class NoUnreadConstructorDependency(Rule):
    id = "no-unread-constructor-dependency"
    code = "SARJ840"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not ask a constructor for a value that the class never reads.",
        rationale=(
            "Every caller and every test must build and pass the value, and the constructor says the class depends on "
            "something it does not use. These parameters stay for years after the last method that read them is gone, "
            "because storing the value hides it from checks for unused arguments. A dataclass field that nothing reads "
            "has the same cost."
        ),
        remediation=(
            "Remove the parameter and the attribute, or the dataclass field, and stop passing the value where the class "
            "is created. If the value was meant to be used, use it."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a constructor parameter whose only use is an assignment to an attribute that nothing reads. "
                "In a class that builds a FastAPI router and has no base class, any attribute counts. In other classes "
                "only attributes with a leading underscore count, because other modules may read public ones."
            ),
            (
                "A class with a base class from another module and an abstract class stay silent, because the other class may "
                "read the attribute. So does a class when another file in the repository extends it, or for a private "
                "attribute names it, and also contains the attribute's name."
            ),
            (
                "Silent when the class passes on `self` as a whole, or when the module holds the attribute's name as "
                "text."
            ),
            (
                "Three kinds of parameter are reported although they have a purpose: one that lets several classes be "
                "created with the same arguments, one that is stored only to keep an object alive, such as the owner of a "
                "native handle, and one added ahead of the code that will read it."
            ),
            (
                "Reports a field of a standard library dataclass when no code outside the tests reads an attribute with "
                "that name. The search covers the Python files, scripts and HTML templates of the Git checkout, not SQL, "
                "Markdown or configuration files. It does not follow types, so a field stays silent when anything else "
                "with the same name is read. Without a Git checkout, fields are not checked."
            ),
            (
                "Fields stay silent when the rule sees a use of the record as a whole: `asdict`, a comparison, a dictionary "
                "key, a call to a library or logger, a Pydantic model that holds it, a subclass. It does not find every "
                "such use. A function without type annotations and a field typed `Any` can hide one. A field read only by code outside the "
                "repository is reported."
            ),
            (
                "Also reports a private attribute that methods only write, when every value written is a constant, a "
                "clock reading or a parameter with a plain type such as `str`. Any other value, such as a task or an "
                "open connection, may be stored to keep it alive, so it stays silent. So does a class that another "
                "module extends. An attribute that a library looks up on any object is reported."
            ),
            "Tests, test support and generated files are not checked.",
        ),
        examples={
            "router-does-not-use-a-store": RuleExample(
                title="No route uses the second store",
                outcome=ExampleOutcome.MATCH,
                files={
                    _PATH: _ROUTER.format(parameter=", books: BookStore", assignment="\n        self.books = books")
                },
                focus_path=_PATH,
                expected_count=1,
                public=True,
                scenario="router",
            ),
            "router-uses-every-store": RuleExample(
                title="The router takes only what its routes use",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _ROUTER.format(parameter="", assignment="")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
                scenario="router",
            ),
            "private-attribute-not-read": RuleExample(
                title="A private attribute that no method reads",
                outcome=ExampleOutcome.MATCH,
                files={"app/reminders.py": _CLOCK.format(now="datetime.now(UTC)")},
                focus_path="app/reminders.py",
                expected_count=1,
                public=True,
                scenario="private-attribute",
            ),
            "private-attribute-read": RuleExample(
                title="A method reads the private attribute",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/reminders.py": _CLOCK.format(now="self._clock.now()")},
                focus_path="app/reminders.py",
                expected_count=0,
                public=True,
                scenario="private-attribute",
            ),
            "written-attribute-not-read": RuleExample(
                title="Methods write a private attribute and none reads it",
                outcome=ExampleOutcome.MATCH,
                files={"app/cache.py": _COUNTER.format(result="self._loans.get(loan_id)")},
                focus_path="app/cache.py",
                expected_count=1,
                public=True,
                scenario="written-attribute",
            ),
            "written-attribute-read": RuleExample(
                title="A method reads the attribute",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/cache.py": _COUNTER.format(
                        result="self._loans.get(loan_id) if time.monotonic() - self._refreshed_at < 60 else None"
                    )
                },
                focus_path="app/cache.py",
                expected_count=0,
                public=True,
                scenario="written-attribute",
            ),
            "dataclass-field-not-read": RuleExample(
                title="No code reads one field of a dataclass",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/summaries.py": _SUMMARY.format(
                        field="    branch_code: str\n", argument=", branch_code=loan.branch.code"
                    )
                },
                focus_path="app/summaries.py",
                expected_count=1,
                public=True,
                scenario="dataclass-field",
            ),
            "dataclass-fields-read": RuleExample(
                title="Code reads every field",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/summaries.py": _SUMMARY.format(field="", argument="")},
                focus_path="app/summaries.py",
                expected_count=0,
                public=True,
                scenario="dataclass-field",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if context.generated or context.tree is None or is_test_path(path) or is_test_support_path(path):
            return []
        return (
            [
                Diagnostic(
                    path,
                    stored.parameter.lineno,
                    stored.parameter.col_offset + 1,
                    self.code,
                    (
                        f"{owner.name} stores `{stored.parameter.arg}` in `self.{stored.field}` and never reads it; "
                        "remove the parameter and stop passing it"
                    ),
                    severity=Severity.WARNING,
                )
                for owner in context.nodes(ast.ClassDef)
                for stored in _unread_parameters(owner, context)
            ]
            + [
                Diagnostic(
                    path,
                    written.target.lineno,
                    written.target.col_offset + 1,
                    self.code,
                    f"{owner.name} writes `self.{written.field}` and never reads it; delete the attribute and every write",
                    severity=Severity.WARNING,
                )
                for owner in context.nodes(ast.ClassDef)
                for written in _unread_attributes(owner, context)
            ]
            + [
                Diagnostic(
                    path,
                    unread.declaration.lineno,
                    unread.declaration.col_offset + 1,
                    self.code,
                    (
                        f"no code outside the tests reads `{unread.name}` of {unread.owner.name}; "
                        "delete the field and stop passing it, or use it"
                    ),
                    severity=Severity.WARNING,
                )
                for unread in unread_fields(context)
            ]
        )


def _unread_parameters(owner: ast.ClassDef, context: PythonFileContext) -> list[_StoredParameter]:
    is_router = not owner.bases and _builds_a_router(owner, context)
    stored = [item for item in _stored_parameters(owner) if is_router or item.field.startswith("_")]
    if not stored or (family := _family(owner, context)) is None:
        return []
    unread = [item for item in stored if not _is_read(item, family, context)]
    if not unread or _passes_itself_on(family, context):
        return []
    return [item for item in unread if not _is_read_elsewhere(item, owner, context)]


def _stored_parameters(owner: ast.ClassDef) -> Iterator[_StoredParameter]:
    match [item for item in owner.body if isinstance(item, ast.FunctionDef) and item.name == _CONSTRUCTOR]:
        case [ast.FunctionDef(decorator_list=[]) as constructor]:
            pass
        case _:
            return
    arguments = constructor.args
    parameters = {item.arg: item for item in (*[*arguments.posonlyargs, *arguments.args][1:], *arguments.kwonlyargs)}
    uses = Counter(node.id for node in walk(constructor) if isinstance(node, ast.Name))
    for statement in constructor.body:
        match statement:
            case (
                ast.Assign(targets=[target], value=ast.Name(id=name))
                | ast.AnnAssign(target=target, value=ast.Name(id=name))
            ):
                field = self_field(target)
                if field is not None and name in parameters and uses[name] == 1:
                    yield _StoredParameter(parameters[name], field, target)
            case _:
                pass


def _unread_attributes(owner: ast.ClassDef, context: PythonFileContext) -> list[_WrittenAttribute]:
    stored = {item.field for item in _stored_parameters(owner)}
    writes = {field: nodes for field, nodes in plain_writes(owner, context).items() if field not in stored}
    if not writes or (family := _family(owner, context)) is None:
        return []
    unread = [
        _WrittenAttribute(nodes[0], field)
        for field, nodes in writes.items()
        if not _is_named(field, len(nodes), context)
    ]
    if not unread or _passes_itself_on(family, context):
        return []
    return [item for item in unread if not _is_named_elsewhere(item.field, owner, context)]


def _is_named(field: str, writes: int, context: PythonFileContext) -> bool:
    return (
        sum(node.attr == field for node in context.nodes(ast.Attribute)) > writes
        or any(node.name == field for node in context.nodes(ast.FunctionDef))
        or any(
            isinstance(node.value, str) and re.search(rf"\b{re.escape(field)}\b", node.value)
            for node in context.nodes(ast.Constant)
        )
    )


def _is_named_elsewhere(field: str, owner: ast.ClassDef, context: PythonFileContext) -> bool:
    extends_owner = rf"^\s*class\s+\w+[^(:\n]*\([^)]*\b{re.escape(owner.name)}\b"
    return any(
        re.search(rf"\b{re.escape(field)}\b", source) or re.search(extends_owner, source, re.MULTILINE)
        for source in sources_naming([owner.name], context) or ()
    )


def _family(owner: ast.ClassDef, context: PythonFileContext) -> Sequence[ast.ClassDef] | None:
    if (
        owner.keywords
        or any(unqualified_name(item) != "final" for item in owner.decorator_list)
        or any(unqualified_name(node) == "abstractmethod" for item in owner.body for node in _decorators(item))
    ):
        return None
    classes = {node.name: node for node in context.nodes(ast.ClassDef)}
    family: dict[str, ast.ClassDef] = {}
    pending = [owner]
    while pending:
        current = pending.pop()
        if current.name in family:
            continue
        family[current.name] = current
        for base in map(_base_name, current.bases):
            if _is_typing_base(base, context, is_owner=current is owner):
                continue
            if not isinstance(base, ast.Name) or (parent := classes.get(base.id)) is None:
                return None
            pending.append(parent)
    return tuple(family.values())


def _is_typing_base(base: ast.expr, context: PythonFileContext, *, is_owner: bool) -> bool:
    symbols = ("Generic",) if is_owner else ("Generic", *_ABSTRACT)
    return any(
        context.imports.resolves(base, sources=TYPING_SOURCES | {"abc"}, symbol=symbol) for symbol in symbols
    ) or (isinstance(base, ast.Name) and base.id == "object")


def _decorators(statement: ast.stmt) -> list[ast.expr]:
    return statement.decorator_list if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) else []


def _is_read(stored: _StoredParameter, family: Sequence[ast.ClassDef], context: PythonFileContext) -> bool:
    return (
        any(
            self_field(node) == stored.field and node is not stored.target for member in family for node in walk(member)
        )
        or any(node.value == stored.field for node in context.nodes(ast.Constant))
        or (
            stored.field.startswith("_")
            and any(node.attr == stored.field and self_field(node) is None for node in context.nodes(ast.Attribute))
        )
    )


def _passes_itself_on(family: Sequence[ast.ClassDef], context: PythonFileContext) -> bool:
    return any(
        isinstance(node, ast.Name)
        and node.id == "self"
        and not (isinstance(parent := context.parents.get(node), ast.Attribute) and parent.attr != _NAMESPACE)
        for member in family
        for node in walk(member)
    )


def _builds_a_router(owner: ast.ClassDef, context: PythonFileContext) -> bool:
    return any(
        isinstance(node, ast.Call) and context.fastapi.constructor_kind(node) == "APIRouter" for node in walk(owner)
    )


def _is_read_elsewhere(stored: _StoredParameter, owner: ast.ClassDef, context: PythonFileContext) -> bool:
    if any(
        unqualified_name(_base_name(base)) == owner.name for node in context.nodes(ast.ClassDef) for base in node.bases
    ) and any(self_field(node) == stored.field and node is not stored.target for node in context.nodes(ast.Attribute)):
        return True
    uses_owner = (
        rf"\b{re.escape(owner.name)}\b"
        if stored.field.startswith("_")
        else rf"^\s*class\s+\w+[^(:\n]*\([^)]*\b{re.escape(owner.name)}\b"
    )
    reads_field = rf"\b{re.escape(stored.field)}\b"
    return any(
        re.search(uses_owner, source, re.MULTILINE) and re.search(reads_field, source)
        for source in sources_naming([owner.name], context) or ()
    )


def _base_name(base: ast.expr) -> ast.expr:
    return base.value if isinstance(base, ast.Subscript) else base
