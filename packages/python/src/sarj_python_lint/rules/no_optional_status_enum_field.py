from __future__ import annotations

import ast
import re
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
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._model_scope import (
    field_default,
    field_statements,
    is_none,
    pydantic_models,
    unwrap_annotation,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_ENUM_BASES: Final = frozenset({"Enum", "StrEnum", "IntEnum", "Flag", "IntFlag", "ReprEnum"})
_ENUM_SOURCES: Final = frozenset({"enum"})
_FIELD_NAME: Final = re.compile(r"^(?:status|state)$")
_TYPE_NAME: Final = re.compile(r"Status$")
_PARTIAL_MODEL: Final = re.compile(
    r"Update|Patch|Filter|Query|Search|Params|Args|Input|Upsert|Create|Override|Evidence|Failure|Issue|Assertion|Observation|Outcome"
)
_MESSAGE = (
    "Field `{name}` holds a status enum but is optional or defaults to None, so 'no status' is a hidden extra state. "
    "Add an explicit member such as UNKNOWN or PENDING, or make the field required."
)
_BAD = (
    "from enum import StrEnum\n"
    "from pydantic import BaseModel\n"
    "class JobStatus(StrEnum):\n"
    "    ACTIVE = 'active'\n"
    "    ENDED = 'ended'\n"
    "class Job(BaseModel):\n"
    "    status: JobStatus | None = None\n"
)
_GOOD = (
    "from enum import StrEnum\n"
    "from pydantic import BaseModel\n"
    "class JobStatus(StrEnum):\n"
    "    PENDING = 'pending'\n"
    "    ACTIVE = 'active'\n"
    "    ENDED = 'ended'\n"
    "class Job(BaseModel):\n"
    "    status: JobStatus = JobStatus.PENDING\n"
)


@final
class NoOptionalStatusEnumField(Rule):
    id = "no-optional-status-enum-field"
    code = "SARJ682"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A status or state field typed as an enum must not be optional or default to None.",
        rationale=(
            "None next to a closed set of statuses is an undeclared extra state that every consumer must remember to "
            "handle, and a missing status cannot be told apart from a status that was never loaded."
        ),
        remediation=(
            "Make the field required, or give it a default member and model the starting state explicitly, for "
            "example PENDING or UNKNOWN."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Fields are annotated public attributes of same-file Pydantic models and settings, standard-library "
                "dataclasses and `NamedTuple` records whose name is exactly `status` or `state`; prefixed names such as `task_status` are not inspected."
            ),
            (
                "Classes whose name contains Update, Patch, Filter, Query, Search, Params, Args, Input, Upsert, "
                "Create or Override, or the word List as a whole CamelCase word (`PlaylistItem` is inspected), are skipped, since None there means 'leave unchanged' or 'any status'; so are "
                "Evidence, Failure, Issue, Assertion, Observation and Outcome records, where None means 'not observed'."
            ),
            (
                "The type must be an enum: a same-file `enum` subclass, or an imported name ending in `Status`, because "
                "the engine cannot see enums defined in other modules; imported `*State` names are not guessed to be enums, and "
                "same-file names bound by assignment or `type` (a `dict` or `Literal` alias) are not enums. A field is "
                "reported when it is optional (`X | None`, `Optional[X]`) or defaults to None."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "optional-status-enum": RuleExample(
                title="An optional status enum adds a hidden state",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _BAD},
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "explicit-initial-status": RuleExample(
                title="The initial state is an explicit member",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/models.py": _GOOD},
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        enums = _local_enums(context)
        local_names = _local_names(context)
        findings: list[Diagnostic] = []
        for field in _fields(context):
            name = ast.unparse(field.target)
            if not _FIELD_NAME.match(name) or not _optional_enum(context, field, enums, local_names):
                continue
            if context.suppressions.is_suppressed(field.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    field.lineno,
                    field.col_offset + 1,
                    self.code,
                    _MESSAGE.format(name=name),
                    severity=Severity.ERROR,
                )
            )
        return sorted(findings, key=lambda item: item.line)


def _fields(context: PythonFileContext) -> Iterator[ast.AnnAssign]:
    models = pydantic_models(context)
    classes = [model.node for model in models.values()]
    classes.extend(
        node
        for node in context.nodes(ast.ClassDef)
        if node.name not in models
        and (
            any(context.module_imports.resolved_qualified_name(base) == "typing.NamedTuple" for base in node.bases)
            or any(
                context.module_imports.resolved_qualified_name(
                    decorator.func if isinstance(decorator, ast.Call) else decorator
                )
                == "dataclasses.dataclass"
                for decorator in node.decorator_list
            )
        )
    )
    for cls in classes:
        if not _PARTIAL_MODEL.search(cls.name) and "List" not in _name_words(cls.name):
            yield from field_statements(cls)


def _name_words(name: str) -> list[str]:
    return re.findall(r"[A-Z][a-z0-9]*|[a-z0-9]+", name)


def _local_enums(context: PythonFileContext) -> frozenset[str]:
    tree = context.tree
    if tree is None:
        return frozenset()
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    names: set[str] = set()
    changed = True
    while changed:
        changed = False
        for node in classes:
            if node.name in names:
                continue
            if any(
                (isinstance(base, ast.Name) and base.id in names)
                or context.module_imports.resolved_symbol(base, sources=_ENUM_SOURCES) in _ENUM_BASES
                for base in node.bases
            ):
                names.add(node.name)
                changed = True
    return frozenset(names)


def _optional_enum(
    context: PythonFileContext, field: ast.AnnAssign, enums: frozenset[str], local_names: frozenset[str]
) -> bool:
    unwrapped = unwrap_annotation(field.annotation)
    if unwrapped.core is None or (name := terminal_name(unwrapped.core)) is None:
        return False
    resolved = context.module_imports.resolved_qualified_name(unwrapped.core)
    imported_symbol = resolved.rsplit(".", 1)[-1] if resolved is not None else name
    if not (name in enums or (name not in local_names and _TYPE_NAME.search(imported_symbol))):
        return False
    default = field_default(field.value)
    return unwrapped.optional or (default is not None and is_none(default))


def _local_names(context: PythonFileContext) -> frozenset[str]:
    tree = context.tree
    if tree is None:
        return frozenset()
    names: set[str] = set()
    for node in tree.body:
        match node:
            case ast.ClassDef(name=name) | ast.TypeAlias(name=ast.Name(id=name)):
                names.add(name)
            case ast.Assign(targets=targets):
                names.update(target.id for target in targets if isinstance(target, ast.Name))
            case ast.AnnAssign(target=ast.Name(id=name)):
                names.add(name)
            case _:
                continue
    return frozenset(names)
