from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._model_scope import (
    field_call,
    field_default,
    field_statements,
    pydantic_models,
    unwrap_annotation,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_IDENTITY_TOKENS: Final = frozenset(
    {
        "code",
        "domain",
        "email",
        "hash",
        "host",
        "id",
        "key",
        "model",
        "name",
        "password",
        "path",
        "phone",
        "provider",
        "region",
        "secret",
        "sid",
        "slug",
        "token",
        "uri",
        "url",
        "username",
        "version",
    }
)
_MESSAGE = (
    "Field `{name}` is a `str` that defaults to an empty string, so unset and empty look the same. Declare it "
    "`str | None = None` (or required) and test `is None`, or give it a real default."
)
_BAD = "from pydantic import BaseModel\nclass Account(BaseModel):\n    customer_id: str = ''\n"
_GOOD = "from pydantic import BaseModel\nclass Account(BaseModel):\n    customer_id: str | None = None\n"


@final
class NoEmptyStringDefault(Rule):
    id = "no-empty-string-default"
    code = "SARJ681"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A str model field must not use an empty string as its unset default.",
        rationale=(
            "An empty string default makes 'not provided' and 'provided but empty' the same value. Callers and "
            "readers then test `== ''` or `x or DEFAULT`, which also replaces a deliberately empty value."
        ),
        remediation=(
            "Make the field required, or type it `str | None = None` and test `is None`. Use a non-empty default when "
            "the field has a real fallback value."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Fields are annotated public attributes of same-file Pydantic models and settings and standard-library "
                "dataclasses whose type is exactly `str` (also inside `Annotated`) and whose default is `''`, "
                "`Field(default='')`, `dataclasses.field(default='')` or `default_factory=str`."
            ),
            (
                "Function parameters are not inspected: a `str` parameter that defaults to an empty string is a common "
                "and valid way to say 'no text'."
            ),
            (
                "Only identifier and configuration-like names are inspected: a name with a token such as id, key, "
                "token, secret, url, uri, host, name, email, phone, username, password, slug, sid, hash, code, path, "
                "domain, region, provider, model or version. Free-text fields, where an empty value is valid text, are "
                "not reported."
            ),
            "Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="empty-string-field-default",
                title="A model field uses an empty string as unset",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/models.py", _BAD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="optional-field-default",
                title="The field is optional and tested with is None",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/models.py", _GOOD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        findings: list[Diagnostic] = []
        for node in _candidates(context):
            if context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    _MESSAGE.format(name=ast.unparse(node.target)),
                    severity=Severity.WARNING,
                )
            )
        return sorted(findings, key=lambda item: item.line)


def _candidates(context: PythonFileContext) -> Iterator[ast.AnnAssign]:
    models = pydantic_models(context)
    classes = [model.node for model in models.values()]
    classes.extend(
        node for node in context.nodes(ast.ClassDef) if node.name not in models and _is_dataclass(context, node)
    )
    for cls in classes:
        for field in field_statements(cls):
            if (
                _is_plain_str(field.annotation)
                and _empty_default(field.value)
                and _identity_name(ast.unparse(field.target))
            ):
                yield field


def _identity_name(name: str) -> bool:
    return not _IDENTITY_TOKENS.isdisjoint(name.lower().split("_"))


def _is_dataclass(context: PythonFileContext, node: ast.ClassDef) -> bool:
    return any(
        context.module_imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        == "dataclasses.dataclass"
        for decorator in node.decorator_list
    )


def _is_plain_str(annotation: ast.expr) -> bool:
    unwrapped = unwrap_annotation(annotation)
    return not unwrapped.optional and isinstance(unwrapped.core, ast.Name) and unwrapped.core.id == "str"


def _empty_default(value: ast.expr | None) -> bool:
    call = field_call(value)
    if call is not None and any(
        keyword.arg == "default_factory" and terminal_name(keyword.value) == "str" for keyword in call.keywords
    ):
        return True
    return _is_empty_literal(field_default(value))


def _is_empty_literal(value: ast.expr | None) -> bool:
    return isinstance(value, ast.Constant) and isinstance(value.value, str) and not value.value
