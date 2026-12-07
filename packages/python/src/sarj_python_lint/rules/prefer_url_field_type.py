from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredContracts
from sarj_python_lint.rules._scalar_aliases import scalar_members


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_URL_TOKENS = frozenset({"url", "uri"})
_EXEMPT_SUFFIXES = ("redirect_uri", "redirect_url", "database_url", "sql_uri", "_dsn")
_MESSAGE = (
    "Declare this URL field with HttpUrl, AnyWebsocketUrl for ws(s), AnyUrl or a project alias for other schemes, "
    "or a NewType such as ApiPath for a relative path; pass str(value) where a client needs text."
)
_BAD = "from pydantic import BaseModel\nclass JobAccepted(BaseModel):\n    job_id: str\n    status_url: str\n"
_GOOD = (
    "from typing import NewType\nfrom pydantic import BaseModel\nApiPath = NewType('ApiPath', str)\n"
    "class JobAccepted(BaseModel):\n    job_id: str\n    status_url: ApiPath\n"
)


@final
class PreferUrlFieldType(ProjectRule):
    id = "prefer-url-field-type"
    code = "SARJ643"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Declare URL-named model fields with a Pydantic URL type instead of str.",
        rationale="A str field named url accepts any text, so a malformed or wrong-scheme address is only found when a client uses it. A URL type rejects it where the model is validated and documents the scheme.",
        remediation="Use HttpUrl for http(s), AnyWebsocketUrl for ws(s), and AnyUrl or a named project alias for other absolute schemes such as sip: or gs:. Give a relative path a NewType such as ApiPath rather than a URL type. Callers then construct HttpUrl(...) and pass str(value) to clients.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks source-proven Pydantic BaseModel and BaseSettings fields, local inheritance included, named url, uri, *_url or *_uri whose annotation is str through Optional, Annotated and unions. A named alias over str is treated as the project's URL type and accepted.",
            "Database DSNs (*database_url, *sql_uri, *_dsn) are exempt: PostgresDsn rejects the Cloud SQL socket form and their credentials belong to SecretStr. OAuth *redirect_uri and *redirect_url fields are exempt because providers compare them as exact strings and URL normalization can change them.",
            "Dataclasses, NamedTuples and TypedDicts are not checked because nothing validates them.",
            "There is no autofix. Pydantic adds a trailing slash to a bare host, so an f-string join of a base URL can produce a double slash; the value is a Url object, so equality with str and + concatenation change; type checkers reject str arguments at constructor calls. Under strict model config a Python str input is still accepted.",
        ),
        examples=(
            RuleExample(
                example_id="str-url-field",
                title="A URL field accepts any text",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/models.py", _BAD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="typed-url-field",
                title="A relative status path has a named path type",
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
        if context.tree is None or context.generated or ("url" not in context.source and "uri" not in context.source):
            return []
        contracts = DeclaredContracts(context)
        facts = AnnotationOrigins(context)
        findings: list[Diagnostic] = []
        for model in context.tree.body:
            if not isinstance(model, ast.ClassDef):
                continue
            resolved = contracts.class_type(ast.Name(id=model.name))
            if resolved is None or not contracts.inherits(resolved, MODEL_BASES | SETTINGS_BASES):
                continue
            findings.extend(
                Diagnostic(
                    context.path, field.lineno, field.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING
                )
                for name, field in contracts.model_fields(resolved).items()
                if _url_name(name)
                and _plain_str(field.annotation, facts, contracts)
                and not context.suppressions.is_suppressed(field.lineno, self.code)
            )
        return findings


def _url_name(name: str) -> bool:
    lowered = name.lower()
    return lowered.rsplit("_", 1)[-1] in _URL_TOKENS and not lowered.endswith(_EXEMPT_SUFFIXES)


def _plain_str(annotation: ast.expr, facts: AnnotationOrigins, contracts: DeclaredContracts) -> bool:
    members = scalar_members(annotation, contracts.unit, contracts.project)
    return (
        len(members) == 1
        and (member := members[0]) is not None
        and member.primitive == "str"
        and member.alias is None
        and facts.builtin(member.node, "str", annotation)
    )
