import ast
from dataclasses import dataclass, field
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override
from weakref import WeakKeyDictionary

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
from sarj_python_lint.rules._ast_index import has_own_yield, walk
from sarj_python_lint.rules._ast_names import argument_names, unqualified_name
from sarj_python_lint.rules._repeated_statements import is_reusable_module


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_ALLOWED_COPIES: Final = 2
_GUARD: Final = re.compile(r"\bif\s+not\s+[\w.]+\(\s*\)\s*:")
_GUARD_BYTES: Final = re.compile(_GUARD.pattern.encode("ascii"))
_CATCH_ALL: Final = frozenset({"BaseException", "Exception"})
_PROJECT: Final = '[project]\nname = "library"\nversion = "1"\n'
_USAGE: Final = """\
from app.log import logger
from app.settings import is_usage_enabled


async def report_usage(event, work):
    if not is_usage_enabled():
        return
    try:
        await work()
    except Exception:
        logger.exception("Could not report usage", usage_event=event)
"""
_COPIED: Final = """\
from app.log import logger
from app.settings import is_usage_enabled


async def report_loan(loan, readers, usage):
    if not is_usage_enabled():
        return
    try:
        usage.loan_started(loan, await readers.get(loan.reader_id))
    except Exception:
        logger.exception("Could not report the loan", loan_id=loan.id)
"""
_PASSED: Final = """\
from app.usage import report_usage


async def report_loan(loan, readers, usage):
    async def send():
        usage.loan_started(loan, await readers.get(loan.reader_id))

    await report_usage("loan_started", send)
"""
_REPORT: Final = """\
async def report_{name}({name}, readers, usage):
    if not is_usage_enabled():
        return
    try:
        usage.{name}_changed({name}, await readers.get({name}.reader_id))
    except Exception:
        logger.exception("Could not report a change", changed="{name}")
"""
_IMPORTS: Final = "from app.log import logger\nfrom app.settings import is_usage_enabled\n\n\n"


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


class _Check(NamedTuple):
    name: str
    asynchronous: bool


class _GuardedTry(NamedTuple):
    function: _Function
    check: _Check
    takes_work: bool


class _Runner(NamedTuple):
    unit: SourceUnit
    name: str


@dataclass(slots=True)
class _Uses:
    runners: list[_Runner] = field(default_factory=list)
    copies: list[Path] = field(default_factory=list)


_USES: Final[WeakKeyDictionary[ProjectIndexSet, Mapping[_Check, _Uses]]] = WeakKeyDictionary()


@final
class NoCopiedGuardedTry(ProjectRule):
    id = "no-copied-guarded-try"
    code = "SARJ841"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Write a check and its catch-all once, in a function that takes the work.",
        rationale=(
            "Optional work, such as usage reporting, often starts with the same check and ends with the same "
            "`except Exception`. When every function writes both, a later decision, such as a time limit or a quieter "
            "log for a timeout, reaches only the copies someone remembers, and the others keep the old behaviour."
        ),
        remediation=(
            "Pass the work to one function that checks, runs it and catches. Keep a step that must not be cut short, "
            "such as a write, outside that function when it sets a time limit."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A function counts when its whole body is `if not check(): return` followed by one `try` that catches "
                "`Exception` and never raises. `check` must take no arguments and be imported, called on an imported "
                "module, or defined in the same module."
            ),
            (
                "When a public module-level function with that body runs a function it is given, every other one with the "
                "same check is reported. Without such a function, all are reported once there are three."
            ),
            (
                "Running the work means that calling the given function, directly or in `wait_for`, is a statement of its "
                "own or gives the returned value. A function that only reads a value from one, such as an injected clock, "
                "is a copy."
            ),
            (
                "The `except` blocks are not compared, so copies that log different text, or return different values, "
                "are reported too. Check that the shared function's log and time limit suit the work."
            ),
            "Asynchronous and ordinary functions are counted apart, because one cannot run the other's work.",
            "Generators, tests, scripts, migrations and generated files are not checked.",
        ),
        examples={
            "copies-the-shared-function": RuleExample(
                title="A function writes the check and the catch-all that a shared one already has",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _PROJECT, "app/usage.py": _USAGE, "app/loans.py": _COPIED},
                focus_path="app/loans.py",
                expected_count=1,
                public=True,
                scenario="shared",
            ),
            "passes-the-work": RuleExample(
                title="The function passes its work to the shared one",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _PROJECT, "app/usage.py": _USAGE, "app/loans.py": _PASSED},
                focus_path="app/loans.py",
                expected_count=0,
                public=True,
                scenario="shared",
            ),
            "three-copies": RuleExample(
                title="Three functions repeat the same check and catch-all",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pyproject.toml": _PROJECT,
                    "app/loans.py": _IMPORTS
                    + "\n\n".join(_REPORT.format(name=name) for name in ("loan", "hold", "renewal")),
                },
                focus_path="app/loans.py",
                expected_count=3,
                public=False,
                scenario="copies",
            ),
            "two-copies": RuleExample(
                title="Two functions share a check, and no function takes the work",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "pyproject.toml": _PROJECT,
                    "app/loans.py": _IMPORTS + "\n\n".join(_REPORT.format(name=name) for name in ("loan", "renewal")),
                },
                focus_path="app/loans.py",
                expected_count=0,
                public=False,
                scenario="copies",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if project is None or context.tree is None or context.generated or not is_reusable_module(context.path):
            return []
        unit = project.unit(context.path)
        if unit is None or _GUARD.search(context.source) is None:
            return []
        return [
            Diagnostic(
                context.path,
                found.function.lineno,
                found.function.col_offset + 1,
                self.code,
                advice,
                severity=Severity.WARNING,
            )
            for found in _guarded_tries(context.tree, unit)
            if not found.takes_work
            and (uses := _project_uses(project).get(found.check)) is not None
            and (advice := _advice(found, uses, context, project)) is not None
            and not context.suppressions.is_suppressed(found.function.lineno, self.code)
        ]


def _advice(found: _GuardedTry, uses: _Uses, context: PythonFileContext, project: ProjectIndexSet) -> str | None:
    name = found.function.name
    if (runner := next((item for item in uses.runners if _can_import(context, item)), None)) is not None:
        return (
            f"`{name}` repeats the check and the catch-all of `{runner.name}` in `{runner.unit.module}`; "
            "pass the work to it instead."
        )
    session = context.session
    copies = sum(
        not session.nominal_project.proves_unlinked(context.path, path, session.first_party, project)
        for path in uses.copies
    )
    if copies <= _ALLOWED_COPIES:
        return None
    return (
        f"`{name}` checks `{found.check.name.rpartition('.')[2]}` and catches every error the way other functions do; "
        "write both once, in a function that takes the work."
    )


def _can_import(context: PythonFileContext, runner: _Runner) -> bool:
    session = context.session
    return context.path.resolve() == runner.unit.path.resolve() or session.nominal_project.owns_source(
        context.path, runner.unit.path, session.first_party
    )


def _project_uses(project: ProjectIndexSet) -> Mapping[_Check, _Uses]:
    if (cached := _USES.get(project)) is not None:
        return cached
    uses: dict[_Check, _Uses] = {}
    for unit in project.source_units:
        if (
            not is_reusable_module(unit.path)
            or not project.unit_may_match_regex(unit, _GUARD_BYTES, _GUARD)
            or project.is_generated_unit(unit)
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        for found in _guarded_tries(tree, unit):
            use = uses.setdefault(found.check, _Uses())
            if not found.takes_work:
                use.copies.append(unit.path)
            elif found.function in tree.body and not found.function.name.startswith("_"):
                use.runners.append(_Runner(unit, found.function.name))
    _USES[project] = uses
    return uses


def _guarded_tries(tree: ast.Module, unit: SourceUnit) -> Iterator[_GuardedTry]:
    local = frozenset(node.name for node in tree.body if isinstance(node, ast.FunctionDef))
    for function in walk(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        body = function.body[1:] if ast.get_docstring(function, clean=False) is not None else function.body
        match body:
            case [
                ast.If(
                    test=ast.UnaryOp(op=ast.Not(), operand=ast.Call(func=check, args=[], keywords=[])),
                    body=[ast.Return()],
                    orelse=[],
                ),
                ast.Try(body=work, handlers=handlers, orelse=[], finalbody=[]),
            ] if _catches_every_error(handlers) and not has_own_yield(function):
                parameters = argument_names(function.args)
                if (name := _check_name(check, local, unit, parameters)) is not None:
                    asynchronous = isinstance(function, ast.AsyncFunctionDef)
                    yield _GuardedTry(function, _Check(name, asynchronous), _runs_a_parameter(work, parameters))
            case _:
                pass


def _catches_every_error(handlers: Sequence[ast.ExceptHandler]) -> bool:
    return any(
        handler.type is None or unqualified_name(handler.type) in _CATCH_ALL for handler in handlers
    ) and not any(isinstance(node, ast.Raise) for handler in handlers for node in walk(handler))


def _check_name(check: ast.expr, local: frozenset[str], unit: SourceUnit, parameters: Collection[str]) -> str | None:
    match check:
        case ast.Name(id=name) if name not in parameters:
            if (symbol := unit.imports.get(name)) is not None:
                return f"{symbol.module}.{symbol.name}"
            return f"{unit.module}.{name}" if name in local and unit.module is not None else None
        case ast.Attribute(value=ast.Name(id=owner), attr=name) if (
            owner not in parameters and (symbol := unit.imports.get(owner)) is not None
        ):
            return f"{symbol.module}.{symbol.name}".rstrip(".") + f".{name}"
        case _:
            return None


def _runs_a_parameter(work: Sequence[ast.stmt], parameters: Collection[str]) -> bool:
    nodes = [node for statement in work for node in walk(statement)]
    returned = {node.value.id for node in nodes if isinstance(node, ast.Return) and isinstance(node.value, ast.Name)}
    return any(_calls_a_parameter(_step(node, returned), parameters) for node in nodes)


def _step(node: ast.AST, returned: Collection[str]) -> ast.expr | None:
    match node:
        case ast.Expr(value=value) | ast.Return(value=value):
            return value
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=value) | ast.AnnAssign(target=ast.Name(id=name), value=value)
        ) if name in returned:
            return value
        case _:
            return None


def _calls_a_parameter(step: ast.expr | None, parameters: Collection[str]) -> bool:
    match step.value if isinstance(step, ast.Await) else step:
        case ast.Call(func=ast.Name(id=name)) if name in parameters:
            return True
        case ast.Call(func=wrapper, args=[work, *_]) if unqualified_name(wrapper) == "wait_for":
            return _calls_a_parameter(work, parameters)
        case _:
            return False
