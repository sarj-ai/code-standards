import ast
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import takewhile
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import nodes, walk as walk_ast
from sarj_python_lint.rules._closed_helpers import call_matches, closed_references, direct_call
from sarj_python_lint.rules._comments import comment_line_numbers


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_WORD = re.compile(r"\w+")


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True, slots=True)
class _Option:
    parameter: ast.arg
    default: ast.expr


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
        autofix=AutofixPolicy.SUGGESTION,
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
                "The suggested edit is not applied automatically: the fixer reads one file, and only the check of the "
                "whole project knows that no other file calls the function. No edit is offered for a "
                "default in parentheses, on a later line than the `=`, with a comment on its lines when it has several, or "
                "with a call other than `frozenset()` or `tuple()`."
            ),
        ),
        examples={
            "every-call-passes-it": RuleExample(
                title="Both calls pass the language",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _UNUSED},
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
                fixes=_build_fix(options, context),
            )
            for function, options in found
            if function.name not in shared
        ]

    def _names_with_other_uses(self, context: PythonFileContext, names: tuple[str, ...]) -> frozenset[str]:
        project = self.project_indexes
        if project is None:
            return frozenset(names)
        wanted = frozenset(names)
        return _names_reached(context.tree, wanted).union(
            *(
                _names_reached(unit.tree, wanted)
                for unit in project.source_units
                if unit.path != context.path and project.unit_may_contain_any(unit, names)
            )
        )


def _names_reached(tree: ast.Module | None, names: frozenset[str]) -> frozenset[str]:
    if tree is None:
        return names
    reached: set[str] = set()
    for node in nodes(tree, ast.alias, ast.Attribute, ast.Constant):
        match node:
            case ast.alias(name=name) | ast.Attribute(attr=name):
                reached.add(name)
            case ast.Constant(value=str(text)):
                reached.update(_WORD.findall(text))
            case _:
                pass
    return names & reached


def _unused_defaults(function: _Function, context: PythonFileContext) -> list[_Option]:
    positional = [*function.args.posonlyargs, *function.args.args]
    required = len(positional) - len(function.args.defaults)
    optional = list(map(_Option, positional[required:], function.args.defaults, strict=True))
    keyword_only = [
        _Option(parameter, default)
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
    function: _Function, positional: Sequence[ast.arg], context: PythonFileContext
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


def _listed(options: Sequence[_Option]) -> str:
    return ", ".join(f"`{option.parameter.arg}`" for option in options)


def _build_fix(options: Sequence[_Option], context: PythonFileContext) -> tuple[Fix, ...]:
    edits = [_deletion(option.parameter, option.default, context) for option in options]
    if None in edits:
        return ()
    return (
        Fix(
            "Delete the default",
            AutofixPolicy.SUGGESTION,
            python_source_hash(context.source),
            tuple(edit for edit in edits if edit is not None),
        ),
    )


def _deletion(parameter: ast.arg, default: ast.expr, context: PythonFileContext) -> TextEdit | None:
    match parameter, default:
        case ast.arg(end_lineno=int() as line, end_col_offset=int() as start), ast.expr(
            end_lineno=int() as end_line, end_col_offset=int() as end
        ) if _effect_free(default) and line == default.lineno:
            pass
        case _:
            return None
    if context.source_lines[line - 1].encode()[start : default.col_offset].strip() != b"=" or (
        end_line > line and not comment_line_numbers(context.source).isdisjoint(range(line, end_line + 1))
    ):
        return None
    return TextEdit(line, start + 1, end_line, end + 1, "")


def _effect_free(default: ast.expr) -> bool:
    match default:
        case ast.Call(func=ast.Name(id="frozenset" | "tuple"), args=[], keywords=[]):
            return True
        case _:
            return not any(isinstance(node, ast.Call | ast.NamedExpr) for node in walk_ast(default))
