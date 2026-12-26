import ast
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import takewhile
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._closed_helpers import call_matches, closed_references, direct_call
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._private_default_edits import (
    Function,
    UnusedDefault,
    build_fix,
    names_reached,
    names_used_in_repository,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PATH: Final = "app/reminders.py"
_CALLERS: Final = """\
def _reminder(name: str, language: str{default}) -> str:
    return f"{{name}} ({{language}})"


def first_reminder(name: str, language: str) -> str:
    return _reminder(name, language)


def last_reminder(name: str) -> str:
    return _reminder(name{argument})
"""
_UNUSED: Final = _CALLERS.format(default=' = "en"', argument=', language="ar"')
_REQUIRED: Final = _CALLERS.format(default="", argument=', language="ar"')
_USED: Final = _CALLERS.format(default=' = "en"', argument="")
_NEVER_PASSED: Final = _USED.replace("(name, language)", "(name)")
_FIXED_LANGUAGE: Final = """\
def _reminder(name: str) -> str:
    return f"{name} (en)"


def first_reminder(name: str) -> str:
    return _reminder(name)


def last_reminder(name: str) -> str:
    return _reminder(name)
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class _UnusedDefaults:
    always_passed: tuple[UnusedDefault, ...]
    never_passed: tuple[UnusedDefault, ...]


@final
class NoUnusedPrivateDefault(ProjectRule):
    id = "no-unused-private-default"
    code = "SARJ807"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Give a private function's parameter a default only when some calls pass a value and others don't.",
        rationale=(
            "A default says that some callers leave the argument out, so a reader looks for the call that does and for "
            "what happens then. When there is none, the default only hides mistakes: a new call that forgets the "
            "argument passes the type check and runs with a value nobody chose. When no call passes a value, the "
            "parameter is an option nobody uses: a reader looks for the call that sets it, and the body handles "
            "values that never arrive."
        ),
        remediation=(
            "When every call passes a value, delete the default and keep the annotation. The type checker then reports "
            "any call that leaves the argument out. When no call does, delete the parameter, use the value in the "
            "body, and delete the branches that no longer run."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Checks undecorated module-level functions whose name starts with one underscore and that take no "
                "`*args` or `**kwargs`. Every use of the name in the file must be a direct call without unpacking."
            ),
            (
                "Silent when a Python file of the project imports the name, reads it as an attribute or names it in a "
                "string, and when the file uses `getattr`, `globals` or another dynamic lookup."
            ),
            (
                "The project index leaves out folders such as `build` and `vendor`, files over 500 KB and the rest of a "
                "very large repository. A call there is not seen, so run the type checker after an edit."
            ),
            (
                "Silent for a positional parameter that follows one whose default is still used, because Python "
                "requires that default. Methods, nested functions and generic functions are not checked."
            ),
            (
                "A parameter that no call passes is reported outside tests, when its default is a plain value: a "
                "literal, a constant named in capitals, or a tuple, `timedelta` or `Decimal` of those. A function "
                "such as `asyncio.sleep` is a dependency that a test may replace, a list, dictionary or set may hold "
                "state between calls, and SARJ485 asks for a parameter that sets how long a loop sleeps, so none of "
                "these is reported. There is no automatic edit."
            ),
            (
                "`--fix` searches every file that Git tracks or would add for the name, and applies the edit when no other "
                "file reaches the function and the defaults are literals of annotated parameters. It leaves the edit "
                "to you when a comment or docstring of the function explains the parameter, a default names something, "
                "`None` is missing from the annotation, or the file has accepted type errors or a file-wide `noqa`."
            ),
            (
                "`--fix` also leaves the edit to you outside a Git repository, in nested repositories, next to submodules, "
                "and when another file that has the name differs from its staged version. Ignored files, "
                "untracked repositories inside this one and names built at run time are not seen."
            ),
            (
                "No edit is offered for a default in parentheses, on a later line than the `=`, with a comment on its "
                "lines when it has several, or with a call other than `frozenset()` or `tuple()`."
            ),
        ),
        examples={
            "every-call-passes-it": RuleExample(
                title="Both calls pass the language",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _UNUSED},
                fixed_files={_PATH: _REQUIRED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "no-default": RuleExample(
                title="The parameter is required",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _REQUIRED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "no-call-passes-it": RuleExample(
                title="No call passes the language",
                scenario="never-passed",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _NEVER_PASSED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "value-in-the-body": RuleExample(
                title="The body uses the value",
                scenario="never-passed",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _FIXED_LANGUAGE},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "one-call-relies-on-it": RuleExample(
                title="One call relies on the default",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _USED},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.path.suffix == ".pyi" or context.generated or context.tree is None:
            return []
        found = [
            (function, unused)
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if (unused := _unused_defaults(function, context))
        ]
        if not found:
            return []
        shared = self._names_with_other_uses(context, tuple(function.name for function, _ in found))
        return [
            diagnostic
            for function, unused in found
            if function.name not in shared
            for diagnostic in self._diagnostics(function, unused, context)
        ]

    def _diagnostics(
        self, function: Function, unused: _UnusedDefaults, context: PythonFileContext
    ) -> Iterator[Diagnostic]:
        if options := unused.always_passed:
            yield Diagnostic(
                path=context.path,
                line=options[0].parameter.lineno,
                col=options[0].parameter.col_offset + 1,
                code=self.code,
                message=(
                    f"Every call of `{function.name}` passes {_listed(options)}; delete the "
                    f"default{'s' if len(options) > 1 else ''}, so that the type checker reports a call that forgets it"
                ),
                severity=Severity.WARNING,
                fixes=build_fix(function, options, context, proven=self.project_indexes is None),
            )
        if options := unused.never_passed:
            yield Diagnostic(
                path=context.path,
                line=options[0].parameter.lineno,
                col=options[0].parameter.col_offset + 1,
                code=self.code,
                message=(
                    f"No call of `{function.name}` passes {_listed(options)}; delete the "
                    f"parameter{'s' if len(options) > 1 else ''} and use the default in the body"
                ),
                severity=Severity.WARNING,
            )

    def _names_with_other_uses(self, context: PythonFileContext, names: tuple[str, ...]) -> frozenset[str]:
        project = self.project_indexes
        if project is None:
            return names_used_in_repository(context, names)
        wanted = frozenset(names)
        return names_reached(context.tree, wanted).union(
            *(
                names_reached(unit.tree, wanted)
                for unit in project.source_units
                if unit.path != context.path and project.unit_may_contain_any(unit, names)
            )
        )


def _unused_defaults(function: Function, context: PythonFileContext) -> _UnusedDefaults | None:
    positional = [*function.args.posonlyargs, *function.args.args]
    required = len(positional) - len(function.args.defaults)
    optional = list(map(UnusedDefault, positional[required:], function.args.defaults, strict=True))
    keyword_only = [
        UnusedDefault(parameter, default)
        for parameter, default in zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True)
        if default is not None
    ]
    if not function.name.startswith("_") or not (optional or keyword_only):
        return None
    calls = _names_passed_by_each_call(function, positional, context)
    if not calls:
        return None
    by_every_call = calls[0].intersection(*calls)
    by_some_call = calls[0].union(*calls)
    unused = _UnusedDefaults(
        always_passed=(
            *takewhile(lambda option: option.parameter.arg in by_every_call, optional),
            *(option for option in keyword_only if option.parameter.arg in by_every_call),
        ),
        never_passed=()
        if is_test_path(context.path)
        else tuple(
            option
            for option in (*optional, *keyword_only)
            if option.parameter.arg not in by_some_call
            and _is_plain_value(option.default)
            and not _sets_a_sleep(function, option.parameter.arg)
        ),
    )
    return (
        unused
        if (unused.always_passed or unused.never_passed)
        and closed_references(context, function, context.resource_provenance)
        else None
    )


def _names_passed_by_each_call(
    function: Function, positional: Sequence[ast.arg], context: PythonFileContext
) -> list[frozenset[str]]:
    passed: list[frozenset[str]] = []
    for reference in context.nodes(ast.Name):
        if reference.id != function.name:
            continue
        call = direct_call(reference, context)
        if call is None or not call_matches(function, call):
            return []
        by_position = (parameter.arg for parameter in positional[: len(call.args)])
        by_name = (keyword.arg for keyword in call.keywords if keyword.arg is not None)
        passed.append(frozenset((*by_position, *by_name)))
    return passed


def _sets_a_sleep(function: Function, name: str) -> bool:
    return any(
        isinstance(node, ast.Name) and node.id == name
        for call in walk_ast(function)
        if isinstance(call, ast.Call)
        and (
            (isinstance(call.func, ast.Name) and call.func.id == "sleep")
            or (isinstance(call.func, ast.Attribute) and call.func.attr == "sleep")
        )
        for argument in (*call.args, *(keyword.value for keyword in call.keywords))
        for node in walk_ast(argument)
    )


def _is_plain_value(default: ast.expr) -> bool:
    match default:
        case ast.Constant():
            return True
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name.isupper()
        case ast.UnaryOp(operand=operand):
            return _is_plain_value(operand)
        case ast.BinOp(left=left, right=right):
            return _is_plain_value(left) and _is_plain_value(right)
        case ast.Tuple(elts=elements):
            return all(map(_is_plain_value, elements))
        case ast.Call(func=ast.Name(id="frozenset" | "tuple" | "timedelta" | "Decimal"), args=args, keywords=keywords):
            return all(map(_is_plain_value, (*args, *(keyword.value for keyword in keywords))))
        case _:
            return False


def _listed(options: Sequence[UnusedDefault]) -> str:
    return ", ".join(f"`{option.parameter.arg}`" for option in options)
