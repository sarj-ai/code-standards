import ast
from collections.abc import Sequence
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
from sarj_python_lint.rules._closed_helpers import call_matches, closed_references, direct_call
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


@final
class NoUnusedPrivateDefault(ProjectRule):
    id = "no-unused-private-default"
    code = "SARJ807"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Leave out the default of a private function's parameter when every call passes a value.",
        rationale=(
            "A default says that some callers leave the argument out, so a reader looks for the call that does and for "
            "what happens then. When there is none, the default only hides mistakes: a new call that forgets the "
            "argument passes the type check and runs with a value nobody chose."
        ),
        remediation=(
            "Delete the default and keep the annotation. The type checker then reports any call that leaves the "
            "argument out."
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
            (function, options)
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if (options := _unused_defaults(function, context))
        ]
        if not found:
            return []
        shared = self._names_with_other_uses(context, tuple(function.name for function, _ in found))
        return [
            Diagnostic(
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
            for function, options in found
            if function.name not in shared
        ]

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


def _unused_defaults(function: Function, context: PythonFileContext) -> list[UnusedDefault]:
    positional = [*function.args.posonlyargs, *function.args.args]
    required = len(positional) - len(function.args.defaults)
    optional = list(map(UnusedDefault, positional[required:], function.args.defaults, strict=True))
    keyword_only = [
        UnusedDefault(parameter, default)
        for parameter, default in zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True)
        if default is not None
    ]
    if not function.name.startswith("_") or not (optional or keyword_only):
        return []
    always_passed = _names_always_passed(function, positional, context)
    removable = [
        *takewhile(lambda option: option.parameter.arg in always_passed, optional),
        *(option for option in keyword_only if option.parameter.arg in always_passed),
    ]
    return removable if removable and closed_references(context, function, context.resource_provenance) else []


def _names_always_passed(
    function: Function, positional: Sequence[ast.arg], context: PythonFileContext
) -> frozenset[str]:
    passed: list[frozenset[str]] = []
    for reference in context.nodes(ast.Name):
        if reference.id != function.name:
            continue
        call = direct_call(reference, context)
        if call is None or not call_matches(function, call):
            return frozenset()
        by_position = (parameter.arg for parameter in positional[: len(call.args)])
        by_name = (keyword.arg for keyword in call.keywords if keyword.arg is not None)
        passed.append(frozenset((*by_position, *by_name)))
    return passed[0].intersection(*passed) if passed else frozenset()


def _listed(options: Sequence[UnusedDefault]) -> str:
    return ", ".join(f"`{option.parameter.arg}`" for option in options)
