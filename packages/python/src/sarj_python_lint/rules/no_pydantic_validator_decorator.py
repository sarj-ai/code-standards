from __future__ import annotations

import ast
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from itertools import chain, pairwise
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
from sarj_python_lint.rules._ast_names import dotted_parts, is_none as _is_none
from sarj_python_lint.rules._collection_relations import only_judges_members_together
from sarj_python_lint.rules._text_rebuilding_aliases import text_rebuilding_aliases
from sarj_python_lint.rules._validator_hook_shapes import (
    ModelShape,
    helpers,
    only_refuses_empty_update,
    raises,
    reads_clock,
    rewrites,
    self_root,
    single_assignments,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_rule_contracts import DiagnosticSeverity

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._validator_hook_shapes import Hook


_SOURCES = frozenset({"pydantic", "pydantic.functional_validators", "pydantic.class_validators", "pydantic.v1"})
_CROSS_FIELD = "Model validators encode cross-field invariants; split the states into variant models joined by a discriminated union."
_PRESENCE = "This model validator only checks which optional fields are set together; make each allowed combination its own model with those fields required and accept their union, or group fields that travel together into one optional nested model."
_COERCION = "Before and plain validators coerce loosely typed input; parse it at the boundary into a named Annotated type or an input model."
_FIELD = (
    "Field validators reject values the field type admits; use Literal, Enum, Field bounds or a named constrained type."
)
_INLINE = "Inline validator metadata is an anonymous hook; name the refined type once at module level and reuse it."
_DERIVED = "This model validator checks a stored field against a value the model already holds or can compute; drop the stored copy and expose it as a plain property so the two cannot disagree (a computed_field is rejected on re-validation under extra='forbid')."
_UNIQUE = "This validator rejects duplicates; name the unique collection once as a module-level Annotated type and reuse it, or key the items in a mapping when one attribute identifies them (a frozenset field drops duplicates silently and loses order)."
_SELECTION = "This model validator allows an optional field only for some values of another field; declare it required on the variant model for that value and accept the discriminated union."
_STRICT = "This before validator rebuilds an enum, UUID or similar value from a string; strict models already accept those strings from JSON, so validate wire data with model_validate_json, or convert where the raw value is read, and drop the hook."
_NON_BLANK = (
    "This field validator rejects blank text. For a shared alias that preserves str.strip() whitespace, "
    "use StringConstraints(pattern=re.compile(r'\\S')). Add strip_whitespace=True only when trimming is intended."
)
_BOUND = "This validator checks a numeric or length bound on one field; use PositiveInt, NonNegativeInt, Field(ge=..., le=...) or StringConstraints(min_length=..., max_length=...) so the schema states the bound."
_CLOSED = "This field validator admits a fixed set of values; type the field as a Literal or a StrEnum instead."
_REWRITE = "This model validator rewrites fields instead of rejecting input, so the model holds something other than what it was given; normalize where the raw value is read, or expose the computed value as a plain property."
_NAMED = "This field validator checks or rewrites one value through custom code; name that refined type once at module level as `Annotated[T, AfterValidator(check)]` and use it as the field's type."
_ORDERING = "This model validator orders two fields, such as start before end. Represent the distance as a constrained field, for example `duration: Annotated[timedelta, Field(gt=timedelta(0))]`. When both endpoints belong in the schema, define a named interval type and reuse it."
_AWARE = "This check rejects or skips a datetime that has no UTC offset; type the field, or one shared alias, as AwareDatetime so Pydantic rejects naive input and the schema says so."
_LAX_TEXT = "This alias only builds a string enum or UUID from its text, which Pydantic does itself; write `Annotated[T, Field(strict=False)]`, or use T directly where no strict setting applies, and delete the function."
_COMPOUND = "This guard enforces an additional invariant in the same validator. "
_COMPOUND_VARIANTS = "Model the allowed combinations with a nested type or variant models. Move a narrower bound or required field onto the relevant variant."
_SIZED = frozenset({"str", "list", "tuple", "set", "frozenset", "dict", "Sequence", "Mapping", "AbstractSet"})
_SELECTORS = ast.Is | ast.IsNot | ast.Eq | ast.NotEq | ast.In | ast.NotIn
_ORDERS = ast.Lt | ast.LtE | ast.Gt | ast.GtE
_HOOKS: Final[Mapping[str, str]] = {
    "field_validator": _FIELD,
    "validator": _FIELD,
    "model_validator": _CROSS_FIELD,
    "root_validator": _CROSS_FIELD,
}
_METADATA = frozenset({"AfterValidator", "BeforeValidator", "PlainValidator", "WrapValidator"})
type _HookFinding = tuple[ast.expr | ast.If, str, DiagnosticSeverity]


@dataclass(frozen=True, slots=True)
class _HookAdvice:
    message: str
    supplemental: tuple[_HookFinding, ...] = ()


_BAD = (
    "from typing import Annotated\n\nfrom pydantic import BaseModel, Field, field_validator\n\n"
    "class PostTurnMapping(BaseModel):\n    response: Annotated[str, Field(min_length=1, max_length=500)]\n\n"
    "    @field_validator('response')\n    @classmethod\n"
    "    def validate_response(cls, response: str) -> str:\n"
    "        if not response.strip():\n            raise ValueError('A response is required')\n        return response\n"
)
_GOOD = (
    "import re\nfrom typing import Annotated\n\nfrom pydantic import BaseModel, Field, StringConstraints\n\n"
    "NonEmptyStr = Annotated[str, StringConstraints(pattern=re.compile(r'\\S'))]\n\n"
    "class PostTurnMapping(BaseModel):\n    response: Annotated[NonEmptyStr, Field(max_length=500)]\n"
)
_BOUND_BAD = (
    "from pydantic import BaseModel, field_validator\n\n\n"
    "class TestCase(BaseModel):\n    name: str\n    tags: frozenset[str]\n\n"
    "    @field_validator('tags')\n    @classmethod\n"
    "    def _tags_non_empty(cls, tags: frozenset[str]) -> frozenset[str]:\n"
    "        if not tags:\n            msg = 'tags must be non-empty'\n            raise ValueError(msg)\n        return tags\n"
)
_UNIQUE_BAD = (
    "from typing import Self\n\nfrom pydantic import BaseModel, model_validator\n\n"
    "class BatchTestRow(BaseModel):\n    phone_number: str\n\n"
    "class RunBatchTestMessage(BaseModel):\n    phone_number: str\n    additional_rows: tuple[BatchTestRow, ...] = ()\n\n"
    "    @model_validator(mode='after')\n    def _unique_phone_numbers(self) -> Self:\n"
    "        phone_numbers = (self.phone_number, *(row.phone_number for row in self.additional_rows))\n"
    "        if len(phone_numbers) != len(set(phone_numbers)):\n"
    "            raise ValueError('batch test phone numbers must be unique')\n        return self\n"
)
_UNIQUE_GOOD = (
    "from collections.abc import Mapping\nfrom typing import Annotated\n\nfrom pydantic import BaseModel, Field\n\n"
    "class BatchTestRow(BaseModel):\n    variables: Mapping[str, str] | None = None\n\n"
    "class RunBatchTestMessage(BaseModel):\n"
    "    rows_by_phone_number: Annotated[Mapping[str, BatchTestRow], Field(min_length=1, max_length=10)]\n"
)
_DASHBOARD_BAD = (
    "from datetime import timedelta\nfrom typing import Literal, Self\n"
    "from pydantic import AwareDatetime, BaseModel, model_validator\n"
    "MAX_WINDOW = timedelta(days=731)\nMAX_HOURLY_WINDOW = timedelta(days=7)\n"
    "class DashboardQuery(BaseModel):\n"
    "    start: AwareDatetime\n    end: AwareDatetime\n"
    "    granularity: Literal['hour', 'day'] = 'day'\n"
    "    version: str | None = None\n    compare_to: str | None = None\n"
    "    @model_validator(mode='after')\n    def _bounded(self) -> Self:\n"
    "        window = self.end - self.start\n"
    "        if window <= timedelta():\n            raise ValueError('end must be after start')\n"
    "        if window > MAX_WINDOW:\n            raise ValueError('window exceeds 731 days')\n"
    "        if self.granularity == 'hour' and window > MAX_HOURLY_WINDOW:\n"
    "            raise ValueError('hourly buckets need a window of at most 7 days')\n"
    "        if self.compare_to is not None and self.version in {None, 'unknown', self.compare_to}:\n"
    "            raise ValueError('compare_to needs a different recorded version')\n"
    "        return self\n"
)
_DASHBOARD_GOOD = (
    "from datetime import timedelta\nfrom typing import Annotated, Literal\n"
    "from pydantic import AfterValidator, AwareDatetime, BaseModel, Field\n"
    "from app.versions import RecordedVersionId\n"
    "class DashboardWindow(BaseModel):\n    start: AwareDatetime\n"
    "    duration: Annotated[timedelta, Field(gt=timedelta(0), le=timedelta(days=731))]\n"
    "class HourlyWindow(DashboardWindow):\n"
    "    duration: Annotated[timedelta, Field(gt=timedelta(0), le=timedelta(days=7))]\n"
    "class Comparison(BaseModel):\n    baseline: RecordedVersionId\n    candidate: RecordedVersionId\n"
    "def distinct(comparison: Comparison) -> Comparison:\n"
    "    if comparison.baseline == comparison.candidate:\n"
    "        raise ValueError('comparison needs different versions')\n    return comparison\n"
    "type DistinctComparison = Annotated[Comparison, AfterValidator(distinct)]\n"
    "class AllVersions(BaseModel):\n    kind: Literal['all']\n"
    "class OneVersion(BaseModel):\n    kind: Literal['one']\n    version: RecordedVersionId\n"
    "class CompareVersions(BaseModel):\n    kind: Literal['compare']\n    comparison: DistinctComparison\n"
    "type DashboardVersions = Annotated[AllVersions | OneVersion | CompareVersions, Field(discriminator='kind')]\n"
    "class DailyQuery(BaseModel):\n    granularity: Literal['day']\n"
    "    window: DashboardWindow\n    versions: DashboardVersions\n"
    "class HourlyQuery(BaseModel):\n    granularity: Literal['hour']\n"
    "    window: HourlyWindow\n    versions: DashboardVersions\n"
    "type DashboardQuery = Annotated[DailyQuery | HourlyQuery, Field(discriminator='granularity')]\n"
)
_OFFSET_BAD = (
    "from datetime import datetime\nfrom typing import Annotated\n\nfrom pydantic import AfterValidator, BaseModel\n\n\n"
    "def _require_offset(value: datetime) -> datetime:\n    if value.tzinfo is None:\n"
    "        raise ValueError('start time must include a UTC offset')\n    return value\n\n\n"
    "StartTime = Annotated[datetime, AfterValidator(_require_offset)]\n\n\n"
    "class Booking(BaseModel):\n    starts_at: StartTime\n"
)
_OFFSET_GOOD = (
    "from pydantic import AwareDatetime, BaseModel\n\n\nclass Booking(BaseModel):\n    starts_at: AwareDatetime\n"
)
_TEXT_BAD = (
    "from enum import StrEnum\nfrom typing import Annotated\n\nfrom pydantic import BaseModel, BeforeValidator, ConfigDict\n\n\n"
    "class Colour(StrEnum):\n    RED = 'red'\n    BLUE = 'blue'\n\n\n"
    "def _read_colour(value: object) -> object:\n    return Colour(value) if isinstance(value, str) else value\n\n\n"
    "StoredColour = Annotated[Colour, BeforeValidator(_read_colour)]\n\n\n"
    "class PaintRow(BaseModel):\n    model_config = ConfigDict(strict=True)\n\n    colour: StoredColour\n"
)
_TEXT_GOOD = (
    "from enum import StrEnum\nfrom typing import Annotated\n\nfrom pydantic import BaseModel, ConfigDict, Field\n\n\n"
    "class Colour(StrEnum):\n    RED = 'red'\n    BLUE = 'blue'\n\n\n"
    "StoredColour = Annotated[Colour, Field(strict=False)]\n\n\n"
    "class PaintRow(BaseModel):\n    model_config = ConfigDict(strict=True)\n\n    colour: StoredColour\n"
)
_RELATION = (
    "from typing import Self\n\nfrom pydantic import BaseModel, model_validator\n\n\n"
    "class Skill(BaseModel):\n    wording: str\n    enabled: bool\n\n\n"
    "class Agent(BaseModel):\n    tasks: tuple[str, ...]\n    skills: tuple[Skill, ...]\n\n"
    "    @model_validator(mode='after')\n    def _skills_fit_the_tasks(self) -> Self:\n"
)
_RELATION_GOOD = _RELATION + (
    "        for skill in self.skills:\n"
    "            if any(task.count(skill.wording) != 1 for task in self.tasks):\n"
    "                raise ValueError('each task must hold the wording once')\n        return self\n"
)
_RELATION_BAD = _RELATION + (
    "        if self.tasks and any(not skill.enabled for skill in self.skills):\n"
    "            raise ValueError('an agent with tasks needs enabled skills')\n        return self\n"
)


@final
class NoPydanticValidatorDecorator(ProjectRule):
    id = "no-pydantic-validator-decorator"
    code = "SARJ618"
    documentation = RuleDocumentation(
        aliases=("prefer-pydantic-field-bounds",),
        default_level=Severity.ERROR,
        summary="Encode Pydantic invariants in field types instead of validator hooks.",
        rationale="A validator hook means the declared types admit values the model rejects; the invariant lives in imperative code that readers, type checkers and schemas cannot see.",
        remediation="Use Literal, Enum, constrained or Annotated types, Field bounds, nested models or discriminated unions to encode valid values. Check the published schema, validation error details and evaluation timing before replacing a hook.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports import-proven field_validator, model_validator, validator and root_validator decorators, and validator metadata written inline in a class field annotation.",
            "Named module-level Annotated aliases are not reported, except for a naive-datetime guard and for a BeforeValidator that only builds the alias's own type from text. Serializers and generated sources are not reported.",
            "A module-level alias `Annotated[T, BeforeValidator(read)]` gets a warning when `read` is a function in the same module that only returns `T(value)` for text and the value itself otherwise, and T is uuid.UUID or a proven string enum; for an enum, an unconditional `T(value)` counts too. So does `read(T)` when `read` only defines and returns such a function for the type it is given. Fallbacks, custom errors, retired values, other types and imported functions are left alone. Field(strict=False) also accepts bytes that hold a valid value, and an invalid value is reported as `enum` or `uuid_parsing` instead of `value_error`. A `type` statement over an enum is not reported, because the replacement removes the enum's own entry from the JSON schema definitions.",
            "A hook with a ValidationInfo parameter that reads its context, or passes it to a call, depends on caller-supplied validation context that no field type can carry, and is not reported. Nor is a hook that reads the clock (datetime.now, utcnow or today), directly or through one called helper.",
            "A model validator is not reported when every raising guard calls a predicate on members of two different collection fields together, such as how often a skill's wording occurs in a task's text: no field type or variant model can state the result. The guard tests the call itself or compares it with a non-zero constant. Direct membership, inclusion, difference and equality tests between collections are still reported, and so are helpers given a set, list or mapping built from a collection, since a flag on the member, one mapping or a list of pairs often states those.",
            'An after model validator is not reported when all it does is raise if no field was given, tested as `all(value is MISSING for value in dict[str, object](self).values())` or through an empty `model_fields_set`. Stating that in types needs one model per field, and `json_schema_extra={"minProperties": 1}` puts it in the schema. A test on `model_dump()` is still reported: it runs serializers, misses excluded fields and counts computed ones.',
            "Advice follows one level of called helpers in the same module, the same class or a resolved project module, so a hook that delegates a duplicate, clock or bound check is classified by the helper's body.",
            "Ordering advice recognizes field pairs in direct or chained comparisons, including a single local assignment to a field or field difference. When top-level raising guards in a model hook cover several recognized concerns, each additional concern gets a warning at its guard. Nested guards and conditions joined in one guard are not split.",
            "A check that a datetime has no UTC offset (`.tzinfo is None` or `.utcoffset() is None`) is reported as AwareDatetime advice: in a raising guard of a field or model validator, of a module function passed to AfterValidator or a sibling, or in a non-validator method of a direct BaseModel subclass that tests a field annotated as plain datetime. A method that converts naive values with replace(tzinfo=...) or astimezone is left alone, since assuming a zone for legacy input is a deliberate choice.",
            "Replacing a hook with Field constraints can change the published JSON schema and validation error type, message and context. Calls and global lookups in bounds can also move from validation time to class definition.",
        ),
        examples={
            "validator-hook": RuleExample(
                title="A validator rejects blank text the field type accepts",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _BAD},
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "precise-type": RuleExample(
                title="A shared non-blank alias states the invariant in the type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/models.py": _GOOD},
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "bound-hook": RuleExample(
                title="An empty-collection hook supplies a custom validation error",
                outcome=ExampleOutcome.MATCH,
                files={"app/corpus.py": _BOUND_BAD},
                focus_path="app/corpus.py",
                expected_count=1,
            ),
            "unique-validator": RuleExample(
                title="A validator rejects duplicate phone numbers across a primary field and a tuple of rows",
                outcome=ExampleOutcome.MATCH,
                files={"app/messages.py": _UNIQUE_BAD},
                focus_path="app/messages.py",
                expected_count=1,
            ),
            "rows-keyed-by-unique-field": RuleExample(
                title="One ordered mapping keyed by phone number holds every row, primary first, so duplicates cannot be written",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/messages.py": _UNIQUE_GOOD},
                focus_path="app/messages.py",
                expected_count=0,
            ),
            "compound-dashboard-validator": RuleExample(
                scenario="dashboard-query",
                title="The dashboard hook checks window ordering, limits and comparison choices",
                outcome=ExampleOutcome.MATCH,
                files={"app/dashboard.py": _DASHBOARD_BAD},
                focus_path="app/dashboard.py",
                expected_count=2,
            ),
            "dashboard-interval-and-variants": RuleExample(
                scenario="dashboard-query",
                title="The domain query declares a bounded duration and typed variants",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/dashboard.py": _DASHBOARD_GOOD},
                focus_path="app/dashboard.py",
                expected_count=0,
            ),
            "members-of-two-collections": RuleExample(
                scenario="agent-skills",
                title="Each task must hold every skill's wording once, which no field type can state",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/agents.py": _RELATION_GOOD},
                focus_path="app/agents.py",
                expected_count=0,
                public=True,
            ),
            "members-of-one-collection": RuleExample(
                scenario="agent-skills",
                title="A rule about one collection belongs in the type of its members",
                outcome=ExampleOutcome.MATCH,
                files={"app/agents.py": _RELATION_BAD},
                focus_path="app/agents.py",
                expected_count=1,
                public=True,
            ),
            "offset-guard-alias": RuleExample(
                title="A named alias hand-checks that a start time carries a UTC offset",
                outcome=ExampleOutcome.MATCH,
                files={"app/bookings.py": _OFFSET_BAD},
                focus_path="app/bookings.py",
                expected_count=1,
            ),
            "text-rebuilding-alias": RuleExample(
                scenario="stored-colour",
                title="A named alias converts stored text to a string enum by hand",
                outcome=ExampleOutcome.MATCH,
                files={"app/paint.py": _TEXT_BAD},
                focus_path="app/paint.py",
                expected_count=1,
            ),
            "lax-text-alias": RuleExample(
                scenario="stored-colour",
                title="Pydantic reads the stored text for this one field type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/paint.py": _TEXT_GOOD},
                focus_path="app/paint.py",
                expected_count=0,
            ),
            "aware-datetime-field": RuleExample(
                title="AwareDatetime rejects a naive start time and states it in the schema",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/bookings.py": _OFFSET_GOOD},
                focus_path="app/bookings.py",
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "pydantic" not in context.symbol_source or context.generated or context.tree is None:
            return []
        hooks = (
            Diagnostic(
                path=context.path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                severity=severity,
                message=message,
            )
            for node, message, severity in chain(_hooks(context, self.code), _inline_metadata(context))
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        )
        offsets = (
            Diagnostic(
                path=context.path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=_AWARE,
            )
            for node in chain(_metadata_offset_guards(context), _model_offset_checks(context))
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        )
        rebuilds = (
            Diagnostic(
                path=context.path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=_LAX_TEXT,
            )
            for node in text_rebuilding_aliases(context)
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        )
        return sorted(chain(hooks, offsets, rebuilds), key=lambda finding: (finding.line, finding.col))


def _hooks(context: PythonFileContext, code: str) -> Iterator[_HookFinding]:
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        decorators = [
            (decorator, advice)
            for decorator in function.decorator_list
            if (advice := _advice(decorator, context)) is not None
        ]
        if not decorators or _reads_context(function) or only_refuses_empty_update(function, context):
            continue
        bodies = (function, *helpers(function, context))
        if reads_clock(bodies):
            continue
        yield from _diagnosed_hook(function, decorators, bodies, context, code)


def _diagnosed_hook(
    function: Hook,
    decorators: Sequence[tuple[ast.expr, str]],
    bodies: tuple[Hook, ...],
    context: PythonFileContext,
    code: str,
) -> Iterator[_HookFinding]:
    active = [
        decorator for decorator, _ in decorators if not context.suppressions.is_suppressed(decorator.lineno, code)
    ]
    if not active:
        return
    finding = _hook_advice(function, decorators[0][1], bodies, context)
    if finding.message is _CROSS_FIELD and not finding.supplemental and only_judges_members_together(function):
        return
    for decorator in active:
        yield decorator, finding.message, Severity.ERROR
    yield from finding.supplemental


def _hook_advice(function: Hook, advice: str, bodies: tuple[Hook, ...], context: PythonFileContext) -> _HookAdvice:
    message = _body_advice(function, advice, bodies, context)
    if advice is not _CROSS_FIELD:
        return _HookAdvice(message)
    values = _ordering_locals(function)
    supplemental = tuple(_compound_findings(function, message, values))
    if (
        not supplemental
        and message in {_CROSS_FIELD, _DERIVED, _SELECTION}
        and any(_orders_fields(node, values) for test in _raise_tests(function) for node in walk_ast(test))
    ):
        message = _ORDERING
    return _HookAdvice(message, supplemental)


def _compound_findings(function: Hook, primary: str, values: Mapping[str, ast.expr]) -> Iterator[_HookFinding]:
    families: dict[str, tuple[ast.If, str]] = {}
    for statement in function.body:
        if not isinstance(statement, ast.If) or not isinstance(statement.body[-1], ast.Raise):
            continue
        if (message := _guard_advice(statement.test, values)) is not None:
            families.setdefault(_guard_family(message), (statement, message))
    if len(families) <= 1:
        return
    primary_family = _guard_family(primary)
    for family, (node, message) in families.items():
        if family != primary_family:
            advice = _COMPOUND_VARIANTS if family is _SELECTION else message
            yield node, _COMPOUND + advice, Severity.WARNING


def _guard_family(message: str) -> str:
    return _SELECTION if message is _PRESENCE else message


def _guard_advice(test: ast.expr, values: Mapping[str, ast.expr]) -> str | None:
    nodes = tuple(walk_ast(test))
    if any(map(_unique_check, nodes)):
        return _UNIQUE
    if any(_orders_fields(node, values) for node in nodes):
        return _ORDERING
    if (message := _model_test(test)) is _SELECTION:
        return message
    if _guard_presence(test):
        return _PRESENCE
    if message is not None:
        return message
    if any(map(_naive_field, nodes)):
        return _AWARE
    return _BOUND if any(_bound_test(node, "self") for node in nodes) else None


def _guard_presence(test: ast.expr) -> bool:
    if _presence_test(test):
        return True
    match test:
        case ast.BoolOp(values=values):
            return any(map(_guard_presence, values))
        case ast.UnaryOp(op=ast.Not(), operand=ast.Attribute() as field) | (ast.Attribute() as field):
            return self_root(field) is not None
        case ast.Compare(left=left, ops=[ast.Eq() | ast.NotEq()], comparators=[right]):
            return _presence_test(left) or _presence_test(right)
        case _:
            return False


def _reads_context(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    names = {
        argument.arg
        for argument in function.args.args[1:]
        if argument.annotation is not None
        and (parts := dotted_parts(argument.annotation))
        and parts[-1] == "ValidationInfo"
    }
    return any(
        (isinstance(node, ast.Attribute) and node.attr == "context" and _named(node.value, names))
        or (isinstance(node, ast.Call) and any(_named(argument, names) for argument in node.args))
        for node in walk_ast(function)
    )


def _named(node: ast.expr, names: Collection[str]) -> bool:
    return isinstance(node, ast.Name) and node.id in names


def _body_advice(function: Hook, advice: str, bodies: tuple[Hook, ...], context: PythonFileContext) -> str:
    if any(_unique_check(node) for body in bodies for node in walk_ast(body)) or any(map(_counts_repeats, bodies)):
        return _UNIQUE
    if advice is _COERCION and _strict_returns(function):
        return _STRICT
    if _checks_offset(function, advice):
        return _AWARE
    if advice is _FIELD:
        return _field_advice(function, bodies) or advice
    if advice is not _CROSS_FIELD:
        return advice
    return _cross_field_advice(function, bodies, context) or advice


def _cross_field_advice(function: Hook, bodies: tuple[Hook, ...], context: PythonFileContext) -> str | None:
    messages = {_model_test(node.test) for node in walk_ast(function) if isinstance(node, ast.If)}
    if found := next((message for message in (_DERIVED, _SELECTION) if message in messages), None):
        return found
    guards = [node for test in _raise_tests(function) for node in walk_ast(test)]
    if any(map(_directly_orders_fields, guards)):
        return _ORDERING
    if _presence_only(function):
        return _PRESENCE
    if any(_bound_test(node, "self") for node in guards):
        return _BOUND
    shape = ModelShape(function, context)
    if shape.selection():
        return _SELECTION
    if not raises(bodies):
        return _REWRITE if rewrites(function) else None
    if shape.presence():
        return _PRESENCE
    return _DERIVED if shape.derived() else None


def _field_advice(function: Hook, bodies: tuple[Hook, ...]) -> str | None:
    if len(function.args.args) <= 1:
        return None
    parameter = function.args.args[1]
    value = parameter.arg
    tests = _raise_tests(function)
    sized = _sized(parameter.annotation)
    for advice, check in ((_NON_BLANK, _blank_test), (_CLOSED, _closed_test), (_BOUND, _bound_test)):
        if any(
            check(node, value) or (advice is _BOUND and sized and _empty_test(node, value))
            for test in tests
            for node in walk_ast(test)
        ):
            return advice
    if any(isinstance(node, _ORDERS) for body in (*tests, *bodies[1:]) for node in walk_ast(body)):
        return None
    if raises(bodies):
        return _NAMED if _returns_unchanged(function, value) else None
    return _NAMED if _returns_converted(function, value) and not _returns_unchanged(function, value) else None


def _sized(annotation: ast.expr | None) -> bool:
    head = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    parts = dotted_parts(head) if head is not None else None
    return parts is not None and parts[-1] in _SIZED


def _empty_test(node: ast.AST, value: str) -> bool:
    match node:
        case ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=name)):
            return name == value
        case _:
            return False


def _returns_converted(function: Hook, value: str) -> bool:
    returned = [node.value for node in walk_ast(function) if isinstance(node, ast.Return)]
    return bool(returned) and all(_converts(node, value) for node in returned)


def _converts(node: ast.expr | None, value: str) -> bool:
    match node:
        case ast.Name(id=name):
            return name == value
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name))) if name == value:
            return True
        case ast.Call(args=[ast.Name(id=name), *_]):
            return name == value
        case _:
            return False


def _returns_unchanged(function: Hook, value: str) -> bool:
    return all(
        isinstance(node.value, ast.Name) and node.value.id == value
        for node in walk_ast(function)
        if isinstance(node, ast.Return)
    )


def _raise_tests(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.expr]:
    return [
        node.test
        for node in walk_ast(function)
        if isinstance(node, ast.If) and any(isinstance(statement, ast.Raise) for statement in node.body)
    ]


def _blank_test(node: ast.AST, value: str) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="strip")):
            return name == value
        case _:
            return False


def _closed_test(node: ast.AST, value: str) -> bool:
    match node:
        case ast.Compare(
            left=ast.Name(id=name),
            ops=[ast.NotIn()],
            comparators=[ast.Set(elts=items) | ast.Tuple(elts=items) | ast.List(elts=items)],
        ):
            return name == value and all(
                isinstance(item, ast.Constant) and isinstance(item.value, str) for item in items
            )
        case ast.Compare(
            left=ast.Name(id=name),
            ops=[ast.NotIn()],
            comparators=[ast.Name(id=domain) | ast.Call(func=ast.Name(id=domain))],
        ):
            return name == value and (domain.lstrip("_").isupper() or domain.startswith("get_"))
        case ast.BinOp(left=ast.Call(func=ast.Name(id="set" | "frozenset"), args=[ast.Name(id=name)]), op=ast.Sub()):
            return name == value
        case _:
            return False


def _bound_test(node: ast.AST, value: str) -> bool:
    match node:
        case ast.Compare(left=left, ops=ops, comparators=rights) if all(isinstance(op, _ORDERS) for op in ops):
            return any(_measured(side, value) for side in (left, *rights)) and any(map(_bound, (left, *rights)))
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="len")) as left, ops=[ast.Eq() | ast.NotEq()], comparators=[right]
        ):
            return _measured(left, value) and _bound(right)
        case _:
            return False


def _measured(node: ast.expr, value: str) -> bool:
    match node:
        case ast.Call(func=ast.Name(id="len"), args=[measured], keywords=[]) if value == "self":
            return self_root(measured) is not None
        case _ if value == "self":
            return self_root(node) is not None
        case ast.Name(id=name) | ast.Call(func=ast.Name(id="len"), args=[ast.Name(id=name)], keywords=[]):
            return name == value
        case _:
            return False


def _bound(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=int() | float() as number):
            return not isinstance(number, bool)
        case ast.Name(id=name):
            return name.isupper()
        case ast.Call(func=ast.Name(), args=args, keywords=[]):
            return all(isinstance(arg, ast.Constant) for arg in args)
        case _:
            return False


def _unique_check(node: ast.AST) -> bool:
    match node:
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="len"), args=[left], keywords=[]),
            ops=[_],
            comparators=[ast.Call(func=ast.Name(id="len"), args=[right], keywords=[])],
        ):
            return any(
                isinstance(arg, ast.SetComp)
                or (
                    isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id in {"set", "frozenset"}
                )
                for arg in (left, right)
            )
        case _:
            return False


def _counts_repeats(body: Hook) -> bool:
    nodes = list(walk_ast(body))
    counted = any(
        isinstance(node, ast.Call) and (parts := dotted_parts(node.func)) is not None and parts[-1] == "Counter"
        for node in nodes
    )
    return counted and any(
        isinstance(node, ast.Compare)
        and isinstance(node.ops[0], ast.Gt)
        and isinstance(node.comparators[0], ast.Constant)
        and node.comparators[0].value == 1
        for node in nodes
    )


def _strict_returns(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if len(function.args.args) <= 1:
        return False
    parameter = function.args.args[1].arg
    values = [node.value for node in walk_ast(function) if isinstance(node, ast.Return)]
    rebuilds = False
    while values:
        match values.pop():
            case ast.IfExp(body=body, orelse=otherwise):
                values.extend((body, otherwise))
            case ast.Name(id=name) if name == parameter:
                pass
            case ast.Call(func=func, args=[ast.Name(id=name)], keywords=[]) if (
                name == parameter and (parts := dotted_parts(func)) and parts[-1][0].isupper()
            ):
                rebuilds = True
            case _:
                return False
    return rebuilds


def _model_test(test: ast.expr) -> str | None:
    compares = [node for node in walk_ast(test) if isinstance(node, ast.Compare) and len(node.ops) == 1]
    guarded = {field for node in compares if _is_none(node.comparators[0]) and (field := self_root(node.left))}
    for node in compares:
        sides, op = (node.left, node.comparators[0]), node.ops[0]
        if any(map(_is_none, sides)):
            continue
        left, right = (set(filter(None, map(self_root, walk_ast(side)))) for side in sides)
        both_fields = bool(left and right)
        if guarded and isinstance(op, _SELECTORS) and not both_fields and (left | right) - guarded:
            return _SELECTION
        unequal = isinstance(op, ast.NotEq | ast.IsNot)
        if unequal and not guarded and both_fields and any(map(self_root, sides)) and not ast.compare(*sides):
            return _DERIVED
    return None


def _ordering_locals(function: Hook) -> dict[str, ast.expr]:
    values = single_assignments(function)
    return {
        target.id: statement.value
        for statement in function.body
        if isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(target := statement.targets[0], ast.Name)
        and target.id in values
    }


def _orders_fields(node: ast.AST, values: Mapping[str, ast.expr]) -> bool:
    if not isinstance(node, ast.Compare) or not all(isinstance(op, _ORDERS) for op in node.ops):
        return False
    sides = (
        value
        if isinstance(side, ast.Name) and (value := values.get(side.id)) is not None and value.lineno < side.lineno
        else side
        for side in (node.left, *node.comparators)
    )
    return any(
        _distinct_fields(left, right)
        or (_field_difference(left) and _bound(right))
        or (_field_difference(right) and _bound(left))
        for left, right in pairwise(sides)
    )


def _directly_orders_fields(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Compare)
        and len(node.ops) == 1
        and isinstance(node.ops[0], _ORDERS)
        and _distinct_fields(node.left, node.comparators[0])
    )


def _distinct_fields(left: ast.expr, right: ast.expr) -> bool:
    return self_root(left) is not None and self_root(right) is not None and dotted_parts(left) != dotted_parts(right)


def _field_difference(node: ast.expr) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=value, attr="total_seconds"), args=[], keywords=[]):
            node = value
        case _:
            pass
    return isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub) and _distinct_fields(node.left, node.right)


def _presence_only(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    checks = [statement for statement in function.body if not isinstance(statement, ast.Return | ast.Expr)]
    return bool(checks) and all(
        isinstance(check, ast.If) and isinstance(check.body[-1], ast.Raise) and _presence_test(check.test)
        for check in checks
    )


def _presence_test(test: ast.expr) -> bool:
    match test:
        case ast.BoolOp(values=values):
            return all(map(_presence_test, values))
        case ast.Compare(
            left=ast.Attribute(value=ast.Name()), ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)]
        ):
            return True
        case _:
            return False


def _inline_metadata(context: PythonFileContext) -> Iterator[_HookFinding]:
    for model in context.nodes(ast.ClassDef):
        for field in model.body:
            if not isinstance(field, ast.AnnAssign):
                continue
            metadata = (
                node
                for node in walk_ast(field.annotation)
                if isinstance(node, ast.Call)
                and context.imports.resolved_symbol(node.func, sources=_SOURCES) in _METADATA
            )
            if node := next(metadata, None):
                yield node, _INLINE, Severity.ERROR


def _advice(decorator: ast.expr, context: PythonFileContext) -> str | None:
    match decorator:
        case ast.Call(func=func, keywords=keywords):
            advice = _HOOKS.get(context.imports.resolved_symbol(func, sources=_SOURCES) or "")
            return _COERCION if advice and any(map(_coerces, keywords)) else advice
        case _:
            return _HOOKS.get(context.imports.resolved_symbol(decorator, sources=_SOURCES) or "")


def _coerces(keyword: ast.keyword) -> bool:
    match keyword:
        case (
            ast.keyword(arg="mode", value=ast.Constant(value="before" | "plain"))
            | ast.keyword(arg="pre", value=ast.Constant(value=True))
        ):
            return True
        case _:
            return False


def _naive_field(node: ast.AST) -> str | None:
    match node:
        case ast.Compare(
            left=(
                ast.Attribute(value=ast.Attribute(value=ast.Name(id="self"), attr=field), attr="tzinfo")
                | ast.Call(
                    func=ast.Attribute(value=ast.Attribute(value=ast.Name(id="self"), attr=field), attr="utcoffset"),
                    args=[],
                    keywords=[],
                )
            ),
            ops=[ast.Is() | ast.IsNot()],
            comparators=[ast.Constant(value=None)],
        ):
            return field
        case _:
            return None


def _checks_offset(function: Hook, advice: str) -> bool:
    tests = _raise_tests(function)
    if advice is _CROSS_FIELD:
        return bool(tests) and all(any(map(_naive_field, walk_ast(test))) for test in tests)
    parameters = function.args.args
    return advice is _FIELD and len(parameters) > 1 and any(_guards_offset(test, parameters[1].arg) for test in tests)


def _guards_offset(test: ast.expr, value: str) -> bool:
    return any(_naive_subject(node, value) for node in walk_ast(test))


def _naive_subject(node: ast.AST, value: str) -> bool:
    match node:
        case ast.Compare(
            left=(
                ast.Attribute(value=ast.Name(id=name), attr="tzinfo")
                | ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="utcoffset"), args=[], keywords=[])
            ),
            ops=[ast.Is() | ast.IsNot()],
            comparators=[ast.Constant(value=None)],
        ):
            return name == value
        case _:
            return False


def _metadata_offset_guards(context: PythonFileContext) -> Iterator[ast.If]:
    for function in _metadata_functions(context):
        if not function.args.args:
            continue
        value = function.args.args[0].arg
        yield from (
            guard
            for guard in walk_ast(function)
            if isinstance(guard, ast.If)
            and any(isinstance(statement, ast.Raise) for statement in guard.body)
            and _guards_offset(guard.test, value)
        )


def _metadata_functions(context: PythonFileContext) -> list[ast.FunctionDef]:
    tree = context.tree
    if tree is None:
        return []
    named = {
        first.id
        for node in context.nodes(ast.Call)
        if node.args
        and isinstance(first := node.args[0], ast.Name)
        and context.imports.resolved_symbol(node.func, sources=_SOURCES) in _METADATA
    }
    return [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in named]


def _model_offset_checks(context: PythonFileContext) -> Iterator[ast.Compare]:
    for model in context.nodes(ast.ClassDef):
        instants = _plain_datetime_fields(model, context)
        for method in model.body:
            if (
                instants
                and isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
                and _plain_method(method, context)
            ):
                yield from (
                    node
                    for node in walk_ast(method)
                    if isinstance(node, ast.Compare) and _naive_field(node) in instants
                )


def _plain_datetime_fields(model: ast.ClassDef, context: PythonFileContext) -> frozenset[str]:
    if not any(context.imports.resolved_symbol(base, sources=_SOURCES) == "BaseModel" for base in model.bases):
        return frozenset()
    return frozenset(
        statement.target.id
        for statement in model.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and _plain_datetime(statement.annotation)
    )


def _plain_method(method: Hook, context: PythonFileContext) -> bool:
    return not _converts_offset(method) and all(
        _advice(decorator, context) is None for decorator in method.decorator_list
    )


def _converts_offset(function: Hook) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and (node.func.attr == "astimezone" or any(keyword.arg == "tzinfo" for keyword in node.keywords))
        for node in walk_ast(function)
    )


def _plain_datetime(annotation: ast.expr) -> bool:
    pending = [annotation]
    while pending:
        match pending.pop():
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                pending.extend((left, right))
            case ast.Subscript(value=head, slice=inner) if (parts := dotted_parts(head)) and parts[-1] == "Optional":
                pending.append(inner)
            case node if (parts := dotted_parts(node)) and parts[-1] == "datetime":
                return True
            case _:
                pass
    return False
