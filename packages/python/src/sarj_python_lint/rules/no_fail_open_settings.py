from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._declared_contracts import SETTINGS_BASES, DeclaredContracts
from sarj_python_lint.rules._nonempty_guards import module_constant_value
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_VALIDATION_ERRORS = frozenset({"pydantic", "pydantic_core", "pydantic.error_wrappers"})
_VALIDATION_ERROR_BASES = frozenset({"ValueError", "Exception", "BaseException"})
_FIELD_SOURCES = frozenset({"pydantic", "pydantic.fields"})
_PATH = "app/settings.py"
_SETTINGS = "from pydantic import Field, ValidationError\nfrom pydantic_settings import BaseSettings\n\n\nclass CrmSettings(BaseSettings):\n    client_secret: str = Field(alias='CRM_CLIENT_SECRET')\n"
_SWALLOWED = (
    _SETTINGS
    + "\n\ndef load_crm() -> CrmSettings | None:\n    try:\n        return CrmSettings()\n    except ValidationError:\n        return None\n"
)
_RAISED = _SETTINGS + "\n\ndef load_crm() -> CrmSettings:\n    return CrmSettings()\n"
_SWALLOW_MESSAGE = "This settings load turns a ValidationError into None, so a missing variable silently disables the feature; let it fail startup, or model the disabled state with an explicit setting."
_WILDCARD_MESSAGE = "This settings default allows every value when the variable is unset; remove the default so each deployment states its allow-list."


@final
class NoFailOpenSettings(ProjectRule):
    id = "no-fail-open-settings"
    code = "SARJ705"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A settings fallback must not fail open.",
        rationale="A deployment that forgets a variable should fail at startup. Settings loads that return None on a ValidationError, and wildcard allow-list defaults, instead start the service with a feature silently off or every origin allowed.",
        remediation="Let the settings ValidationError stop startup, or add an explicit enabled setting with a validator; declare allow-lists without a default.",
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports a try statement that constructs a source-resolved BaseSettings subclass and whose first handler for ValidationError returns None or assigns None. ValueError, Exception, BaseException and bare handlers catch ValidationError too. A handler that ends in raise is not reported.",
            "Reports a BaseSettings field whose default, or Field default or default_factory lambda, is a list, tuple or set literal containing '*', written in place or in a module constant of the same file.",
            "Production host or URL defaults and permissive boolean defaults are not reported: proving which value is permissive needs deployment and reader analysis.",
            "Tests and generated files are excluded.",
        ),
        examples={
            "swallowed-settings-error": RuleExample(
                scenario="swallowed-load",
                title="A missing variable disables the integration silently",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _SWALLOWED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "raised-settings-error": RuleExample(
                scenario="swallowed-load",
                title="A missing variable stops startup",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _RAISED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "wildcard-default": RuleExample(
                scenario="wildcard-default",
                title="An unset allow-list admits every origin",
                outcome=ExampleOutcome.MATCH,
                files={
                    _PATH: "from pydantic_settings import BaseSettings\n\n\nclass Settings(BaseSettings):\n    allowed_origins: list[str] = ['*']\n"
                },
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "required-allow-list": RuleExample(
                scenario="wildcard-default",
                title="Each deployment states its allow-list",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    _PATH: "from pydantic_settings import BaseSettings\n\n\nclass Settings(BaseSettings):\n    allowed_origins: list[str]\n"
                },
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            (tree := context.tree) is None
            or context.generated
            or is_test_path(context.path)
            or "Settings" not in context.source
        ):
            return []
        contracts = DeclaredContracts(context)
        findings = [
            Diagnostic(
                context.path, node.lineno, node.col_offset + 1, self.code, _SWALLOW_MESSAGE, severity=Severity.ERROR
            )
            for node in context.nodes(ast.Try)
            if _swallowed_load(node, contracts)
        ]
        findings.extend(
            Diagnostic(
                context.path,
                field.lineno,
                field.col_offset + 1,
                self.code,
                _WILDCARD_MESSAGE,
                severity=Severity.ERROR,
            )
            for field in _wildcard_defaults(tree, contracts)
        )
        return [finding for finding in findings if not context.suppressions.is_suppressed(finding.line, self.code)]


def _swallowed_load(statement: ast.Try, contracts: DeclaredContracts) -> bool:
    if not any(_settings_call(node, contracts) for body in statement.body for node in walk_ast(body)):
        return False
    handler = next((item for item in statement.handlers if _catches_validation_error(item, contracts.context)), None)
    return handler is not None and _yields_none(handler)


def _settings_call(node: ast.AST, contracts: DeclaredContracts) -> bool:
    match node:
        case ast.Call(func=func):
            model = contracts.class_type(func, at=node)
            return model is not None and contracts.inherits(model, SETTINGS_BASES)
        case _:
            return False


def _catches_validation_error(handler: ast.ExceptHandler, context: PythonFileContext) -> bool:
    match handler.type:
        case ast.Tuple(elts=caught):
            pass
        case None:
            return True
        case single:
            caught = [single]
    return any(
        context.module_imports.resolves(node, sources=_VALIDATION_ERRORS, symbol="ValidationError")
        or (
            isinstance(node, ast.Name)
            and node.id in _VALIDATION_ERROR_BASES
            and context.module_imports.builtin_is_unshadowed(node.id)
        )
        for node in caught
    )


def _yields_none(handler: ast.ExceptHandler) -> bool:
    if isinstance(handler.body[-1], ast.Raise):
        return False
    return any(_returns_or_assigns_none(node) for node in handler.body)


def _returns_or_assigns_none(node: ast.stmt) -> bool:
    match node:
        case (
            ast.Return(value=None | ast.Constant(value=None))
            | ast.Assign(value=ast.Constant(value=None))
            | ast.AnnAssign(value=ast.Constant(value=None))
        ):
            return True
        case _:
            return False


def _wildcard_defaults(tree: ast.Module, contracts: DeclaredContracts) -> Iterator[ast.AnnAssign]:
    for declaration in tree.body:
        match declaration:
            case ast.ClassDef(name=name):
                model = contracts.class_type(ast.Name(id=name))
            case _:
                continue
        if model is not None and contracts.inherits(model, SETTINGS_BASES):
            yield from (
                field
                for field in contracts.model_fields(model).values()
                if field.value is not None and _wildcard(_default(field.value, contracts), contracts.context)
            )


def _default(value: ast.expr, contracts: DeclaredContracts) -> ast.expr | None:
    match value:
        case ast.Call(func=func, keywords=keywords, args=args) if contracts.context.module_imports.resolves(
            func, sources=_FIELD_SOURCES, symbol="Field"
        ):
            pass
        case _:
            return value
    for keyword in keywords:
        match keyword:
            case (
                ast.keyword(arg="default", value=default)
                | ast.keyword(arg="default_factory", value=ast.Lambda(body=default))
            ):
                return default
            case _:
                continue
    return args[0] if args else None


def _wildcard(value: ast.expr | None, context: PythonFileContext) -> bool:
    match value:
        case ast.Name(id=name):
            return _wildcard_items(module_constant_value(name, value, context))
        case _:
            return _wildcard_items(value)


def _wildcard_items(value: ast.expr | None) -> bool:
    match value:
        case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items):
            return any(isinstance(item, ast.Constant) and item.value == "*" for item in items)
        case _:
            return False
