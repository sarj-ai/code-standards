import ast
from typing import TYPE_CHECKING, Final, NamedTuple, TypeIs, final, override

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
from sarj_python_lint.rules._model_scope import field_statements, parse_annotation, pydantic_models
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_MIN_SHARED: Final = 6
_MAX_DIFFERENT: Final = 3
_EVERY_RECORD: Final = frozenset({"id", "created_at", "updated_at"})
_PATH: Final = "app/ticket.py"
_COPIED: Final = """\
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class NewTicket(BaseModel):
    model_config = ConfigDict(frozen=True)

    title: str
    body: str
    team: str
    priority: int
    due_at: datetime | None
    is_private: bool = False


class Ticket(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    body: str
    team: str
    priority: int
    due_at: datetime | None
    is_private: bool = False
    created_at: datetime
"""
_SHARED: Final = _COPIED.partition("class Ticket(")[0] + (
    "class Ticket(NewTicket):\n    id: str\n    created_at: datetime\n"
)
_SMALL: Final = """\
from pydantic import BaseModel, ConfigDict


class NewLabel(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    color: str


class Label(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    color: str
"""


class _Field(NamedTuple):
    annotation: str
    default: str


class _Model(NamedTuple):
    node: ast.ClassDef
    bases: tuple[str, ...]
    fields: Mapping[str, _Field]


class _Copy(NamedTuple):
    original: str
    shared: int
    different: tuple[str, ...]


@final
class NoNearlyCopiedModel(Rule):
    id = "no-nearly-copied-model"
    code = "SARJ837"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Declare the fields that two models of one module share once, in a base model.",
        rationale=(
            "A new record and its stored form, or a row and the model built from it, often repeat a long field list "
            "and differ in one to three fields. Each new field then has to be added to every copy, and nothing "
            "reports the copy that was missed."
        ),
        remediation=(
            "Let the larger model inherit from the smaller one, or move the shared fields to a base model that both "
            "inherit from. Use a base without the secret when one of the two is a public view of a private record. "
            "Inherited fields come first when a model is serialized, so check readers that depend on the order. If the "
            "copies must be free to change apart, such as two versions of a wire format, suppress the finding and say "
            "so."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Compares module-level Pydantic models of one module that are written with the same base classes. The "
                "later model is reported when at least six fields have the same name, annotation and default in both, "
                "and at most three field names are missing from one of them or have another annotation."
            ),
            (
                "`id`, `created_at` and `updated_at` do not count as shared fields, because most stored records have "
                "them. A field that differs only in its default counts neither as shared nor as different."
            ),
            "Each model is reported once, against the earlier model it shares the most fields with.",
            (
                "Copies in different modules, generic models, dataclasses, TypedDicts, tests and generated files are "
                "not checked. SARJ623 reports an exact copy of an imported model."
            ),
            "Only the text is compared, so two spellings of one type count as a difference.",
        ),
        examples={
            "stored-form-repeats-new-record": RuleExample(
                title="The stored ticket repeats every field of the new ticket",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _COPIED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "stored-form-extends-new-record": RuleExample(
                title="The stored ticket adds its own fields to the new ticket",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _SHARED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "small-models": RuleExample(
                title="Two small models that share two fields",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _SMALL},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if context.generated or is_test_path(path) or is_test_support_path(path):
            return []
        findings: list[Diagnostic] = []
        earlier: list[_Model] = []
        for model in _comparable_models(context):
            copy = _closest_copy(model, earlier)
            earlier.append(model)
            if copy is None or context.suppressions.is_suppressed(model.node.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path,
                    model.node.lineno,
                    model.node.col_offset + 1,
                    self.code,
                    _message(model.node.name, copy),
                    severity=Severity.WARNING,
                )
            )
        return findings


def _comparable_models(context: PythonFileContext) -> list[_Model]:
    candidates = [
        (model.node, fields)
        for model in pydantic_models(context).values()
        if not model.node.type_params and len(fields := list(field_statements(model.node))) >= _MIN_SHARED
    ]
    return [
        _Model(
            node,
            tuple(_written(base) for base in node.bases),
            {field.target.id: _written_field(field) for field in fields if isinstance(field.target, ast.Name)},
        )
        for node, fields in candidates
    ]


def _written_field(field: ast.AnnAssign) -> _Field:
    annotation = parse_annotation(field.annotation) or field.annotation
    return _Field(_written(annotation), _written(field.value))


def _written(node: ast.expr | None) -> str:
    # ast.dump recurses, so a union of a few thousand members would exceed the recursion limit.
    parts: list[str] = []
    pending: list[object] = [node]
    while pending:
        value = pending.pop()
        if isinstance(value, ast.AST):
            parts.append(type(value).__name__)
            fields: dict[str, object] = dict(ast.iter_fields(value))
            pending.extend(reversed(fields.values()))
        elif _is_list(value):
            parts.append(f"[{len(value)}]")
            pending.extend(reversed(value))
        else:
            parts.append(repr(value))
    return " ".join(parts)


def _is_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _closest_copy(model: _Model, earlier: Sequence[_Model]) -> _Copy | None:
    copies = [_compare(model, other) for other in earlier if other.bases == model.bases]
    return max((copy for copy in copies if copy is not None), key=lambda copy: copy.shared, default=None)


def _compare(model: _Model, other: _Model) -> _Copy | None:
    names = dict.fromkeys((*model.fields, *other.fields))
    different = tuple(name for name in names if _annotation(model, name) != _annotation(other, name))
    if len(different) > _MAX_DIFFERENT:
        return None
    shared = sum(model.fields[name] == other.fields.get(name) for name in model.fields if name not in _EVERY_RECORD)
    return _Copy(other.node.name, shared, different) if shared >= _MIN_SHARED else None


def _annotation(model: _Model, name: str) -> str | None:
    field = model.fields.get(name)
    return None if field is None else field.annotation


def _message(name: str, copy: _Copy) -> str:
    difference = f" The two differ in {', '.join(f'`{field}`' for field in copy.different)}." if copy.different else ""
    return (
        f"`{name}` declares {copy.shared} fields exactly as `{copy.original}` does.{difference} Declare the shared "
        "fields once, in a model that both inherit from."
    )
