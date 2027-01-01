from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace
import re
from typing import TYPE_CHECKING, final, override
from urllib.parse import urlsplit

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
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._declared_contracts import (
    MODEL_BASES,
    SETTINGS_BASES,
    DeclaredContracts,
    ordinary_pytest_test,
)
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._project_index import SourceUnit
from sarj_python_lint.rules._scalar_aliases import ScalarMember, declares_bound, module_alias, scalar_members
from sarj_python_lint.rules._scalar_rewrites import ConstraintRewrite, annotation_fix, constraint_fix, import_edit


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_rule_contracts import DiagnosticSeverity

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import TextEdit
    from sarj_python_lint.rules._declared_contracts import DeclaredClass


_ENUM_BASES = frozenset({"enum.StrEnum", "enum.Enum", "enum.IntEnum"})
_FIELD_NAMES = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_FIELD_VALIDATOR_ARGUMENT_COUNT = 2
_INHERITED_ATTRIBUTES = frozenset(
    {
        "construct",
        "copy",
        "dict",
        "from_orm",
        "json",
        "mro",
        "parse_file",
        "parse_obj",
        "parse_raw",
        "register",
        "schema",
        "schema_json",
        "settings_customise_sources",
        "update_forward_refs",
        "validate",
    }
)
_PLAIN_CLASS_STATEMENTS = (ast.AnnAssign, ast.Assign, ast.AsyncFunctionDef, ast.Expr, ast.FunctionDef, ast.Pass)
_GUARD_AND_RETURN_STATEMENTS = 2
_NUMERIC_BOUNDS = frozenset({"gt", "ge", "lt", "le"})
_SCHEMA_CHANGING_OPTIONS = frozenset({"allow_inf_nan", "decimal_places", "max_digits"})
_COUNT_TOKENS = frozenset({"count", "length", "size", "attempt", "attempts", "page", "limit"})
_COUNT_DOMAIN_TOKENS = _COUNT_TOKENS | frozenset(
    {
        "bytes",
        "index",
        "num",
        "retries",
        "tokens",
        "total",
        "calls",
        "turns",
        "words",
        "characters",
        "chars",
        "samples",
        "frames",
        "replicas",
        "cases",
        "requests",
        "runs",
        "errors",
    }
)
_COUNT_SUFFIXES = frozenset(
    {"completed", "failed", "skipped", "passed", "succeeded", "matched", "processed", "dropped", "discarded", "number"}
)
_ZERO_DEFAULT_EXCLUSIONS = frozenset({"port", "status", "code", "version", "priority"})
_SIGNED_TOKENS = frozenset(
    {"adjustment", "balance", "change", "delta", "diff", "lag", "negative", "offset", "signed", "trend"}
)
_TEMPORAL_TOKENS = frozenset({"delay", "duration", "elapsed", "interval", "latency", "timeout", "ttl"})
_SETTINGS_ERROR_TOKENS = frozenset({"interval", "timeout", "ttl", "port", "retry", "retries", "limit"})
_MAGNITUDE_UNITS = frozenset({"ms", "milliseconds", "s", "seconds", "minutes", "hours", "days"})
_FINE_TIME_UNITS = frozenset({"us", "microseconds", "ns", "nanoseconds"})
_FUNCTION_BOUND_PROVIDERS = frozenset(
    f"{module}.{name}"
    for module in ("fastapi", "fastapi.param_functions", "fastapi.params")
    for name in ("Query", "Path", "Body", "Header", "Cookie", "Form", "File")
)
_FUNCTION_DURATION_TOKENS = frozenset(
    {
        "seconds",
        "secs",
        "ms",
        "millis",
        "milliseconds",
        "minutes",
        "hours",
        "days",
        "duration",
        "lifetime",
        "ttl",
        "timeout",
        "expires",
        "expiry",
        "expiration",
        "age",
        "delay",
    }
)
_FUNCTION_COUNT_TOKENS = frozenset({"retries", "attempts", "count", "limit", "size", "length"})
_COUNT_PREFIXES = frozenset({"n", "num"})
_INSTANT_TOKENS = frozenset(
    {
        "created",
        "updated",
        "expires",
        "expired",
        "deleted",
        "received",
        "sent",
        "timestamp",
        "at",
        "epoch",
        "time",
        "start",
        "end",
        "started",
        "ended",
        "deadline",
        "since",
        "until",
        "arrival",
        "now",
        "clock",
    }
)
_PYDANTIC_TYPES = ("pydantic", "pydantic.types")
_RECORD_COUNT_ADVICE = "Declare this record field with NonNegativeInt, or PositiveInt when zero is invalid. Outside Pydantic the annotation is not enforced at run time: it documents the domain and lets a later Pydantic boundary reuse it."
_RECORD_FLOAT_ADVICE = "Declare this measurement with NonNegativeFloat or a named project alias that preserves the unit. Outside Pydantic the annotation documents the domain."
_RECORD_CHOICE_SUFFIXES = frozenset(
    {
        "action",
        "category",
        "channel",
        "decision",
        "direction",
        "env",
        "environment",
        "format",
        "kind",
        "level",
        "mode",
        "outcome",
        "phase",
        "priority",
        "provider",
        "reason",
        "role",
        "scope",
        "severity",
        "stage",
        "state",
        "status",
        "strategy",
        "tier",
        "type",
        "verdict",
    }
)
_FIELD_VALIDATORS = frozenset({"pydantic.field_validator", "pydantic.functional_validators.field_validator"})
_LEGACY_FIELD_VALIDATORS = frozenset({"pydantic.validator", "pydantic.class_validators.validator"})
_MODEL_VALIDATORS = frozenset(
    {
        "pydantic.model_validator",
        "pydantic.functional_validators.model_validator",
        "pydantic.root_validator",
        "pydantic.class_validators.root_validator",
    }
)
_CONSTRUCTION_OVERRIDES = frozenset(
    {"__init__", "__new__", "model_post_init", "__get_pydantic_core_schema__", "__get_validators__"}
)
_TOKEN_DEFAULT = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_ALIAS_IMPORTS = "from typing import Annotated\nimport pydantic\ntype Label = Annotated[str, 'display label']\n"
_EXAMPLE = "from enum import StrEnum\nfrom pydantic import Field\nfrom pydantic_settings import BaseSettings\nclass Mode(StrEnum):\n    CLOUD = 'cloud'\nclass Settings(BaseSettings):\n"


@dataclass(frozen=True, slots=True)
class _FieldOptions:
    default: ast.expr | None
    options: Mapping[str, ast.expr]


@dataclass(frozen=True, slots=True)
class _Advice:
    domain: str
    severity: DiagnosticSeverity = Severity.WARNING
    bound: _ManualBound | None = None


@dataclass(frozen=True, slots=True)
class _ManualBound:
    preferred: str
    keyword: ast.keyword
    call: ast.Call
    scalar: ScalarMember


@dataclass(frozen=True, slots=True)
class _FieldValidator:
    method: ast.FunctionDef
    decorator: ast.Call


@dataclass(frozen=True, slots=True)
class _FindingEdit:
    finding_position: int
    edit: TextEdit


@final
class PreferTypedSettingsField(ProjectRule):
    id = "prefer-typed-settings-field"
    code = "SARJ530"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare numeric domains and use typed choices for token-valued defaults.",
        rationale="Bare model numbers omit their valid domain; raw token defaults hide a choice or identifier domain. A primitive annotation can also erase an enum, nominal identifier or URL contract demonstrated by its default.",
        remediation="Reuse the default's enum or NewType, use a Pydantic URL type with the accepted schemes, and prefer PositiveInt/NonNegativeInt or PositiveFloat/NonNegativeFloat for exact zero bounds. Keep units, aliases and source precedence explicit. Use SecretStr for secrets, existing domain identifiers, nested settings with default_factory, declarative bounds and pure computed properties where their contracts justify them. Validate textual environment values; do not enable blanket strict mode or change coercion, optionality or startup behavior without checking real environment inputs.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Errors cover standard zero lower bounds, the integer Field(ge=1) lower bound, module-level aliases of those standard zero bounds, and string defaults with an http, https, ws or wss URL. On a field reported by prefer-decimal-money, its Decimal advice takes precedence.",
            "An unbounded int is also an error in a model, dataclass, NamedTuple or TypedDict when its name denotes a count, ends in number or a count participle such as completed, has an unambiguous magnitude unit, or defaults to the integer literal 0. Signed and identifier names, duration roles, instant units, and negative defaults are excluded. Other numeric and token-default advice is a warning.",
            "An unbounded int or float on a BaseSettings class is an error when its name has an interval, timeout, ttl, port, retry, retries or limit token; interval, timeout and ttl names are also offered timedelta.",
            "An unbounded float on a dataclass, NamedTuple or TypedDict receives a warning for an unambiguous magnitude suffix such as ms or seconds. Names identifying an instant, a duration role or a signed value keep their existing treatment.",
            "Safe rewrites require a matching gt=0 or ge=0 bound and a reachable standard Pydantic type. When the type is not imported yet, the fix adds it to the first module-level `from pydantic import` above the field, unless that import holds a comment, the module has a wildcard import, or the module already uses the name. A field whose whole default would go is rewritten only when every base is BaseModel or BaseSettings itself, the class body holds only fields, assignments and methods and uses the name once, and neither Pydantic nor its metaclass defines it, because the field would otherwise take that attribute as its default. Reflection sees the new type: get_type_hints with include_extras=True, the signature, the order of model_fields metadata and the annotation of an optional field change. A float bound such as ge=0.0 stays, because the type writes 0 in the JSON Schema, and so does a Field on a union with a member other than None, because its bound also covers that member. Annotated[int | None, Field(ge=0)] and bounds beside allow_inf_nan, max_digits or decimal_places stay too. Integer Field(ge=1) stays reported for manual review because PositiveInt changes its JSON Schema keyword and validation error type. The fix preserves comments and a use of each affected import. Additional Annotated metadata or Field calls require manual review because their order can affect validation.",
            "On a module-level stdlib dataclass, NamedTuple or TypedDict the numeric advice carries a suggestion, never applied by a bulk fix, that names NonNegativeInt or NonNegativeFloat when the module imports Pydantic unconditionally above the record and has no wildcard import. The author confirms that the value is never negative and that no Pydantic model or adapter validates the record.",
            "Outside Pydantic a NonNegativeInt annotation is not enforced at run time: on a dataclass, NamedTuple or TypedDict it documents the domain and lets a later Pydantic boundary reuse it. Converting those records to Pydantic dataclasses is not suggested.",
            "Bare integer function parameters, returns and annotated attributes receive warning-only domain advice when name parts denote a duration, lifetime, expiry, timeout, retry count or size, or the name starts with n_ or num_. Duration names are offered timedelta; count and size names such as length are offered only an integer domain, not timedelta. Signed names such as delta, diff, change, adjustment or offset, and dunder methods, are excluded. Existing bounds (including native FastAPI parameter bounds), nominal types, protocol literals and negative parameter defaults are retained. Collected pytest test functions retain primitive annotations so invalid-value parametrizations remain expressible. Function annotations document the domain without adding runtime validation; no automatic fix selects a sign or unit.",
            "Source-proven BaseSettings and BaseModel fields are checked, including source-visible local inheritance and standard import aliases. Existing constrained types, explicit signed bounds, named aliases whose Annotated metadata declares a bound (Field gt/ge/lt/le or annotated_types bounds, resolved through local, imported, type-statement and plain-assignment aliases under Optional and unions), private attributes, model_config and ClassVar/Final metadata remain valid. Integer fields named as identifiers (an id token) receive no numeric-domain advice.",
            "Raw numeric fields request an explicit valid domain. Exact zero bounds prefer the matching standard constrained type; a stronger positive lower bound already declares the domain and is not reported. Count/length/size/attempt/page/limit name tokens together with an exact zero default suggest a nonnegative domain; a positive default alone never proves a strictly positive minimum. An unchanged guard-and-return synchronous after-validator with proven classmethod binding can refine that guidance only on a direct native model with no other field/model validators or class-construction/schema override; inherited or transformed contracts retain generic advice. This heuristic is warning-only and a signed domain remains a deliberate option.",
            "Source-proven stdlib dataclasses and NamedTuple classes also receive the token-default warning on fields with a choice-like final name segment.",
            "Nonempty short identifier-like string defaults request a StrEnum for closed choices or a nominal string type for an open vocabulary. Empty strings, prose, URL handling and existing enum/NewType contracts remain distinct. A default does not prove that every possible value is in a finite enum.",
            "Field providers and annotations use lexical scope, including generic shadowing; Optional and Annotated forms retain their original optionality. Dynamic Field keyword expansions abstain. No automatic rewrite changes coercion, aliases, environment parsing, signed sentinels, NaN/infinity or serialized contracts.",
        ),
        examples={
            "function-lifetime-domain-missing": RuleExample(
                scenario="function-lifetime-domain",
                title="A lifetime return leaves zero and seconds indistinguishable",
                outcome=ExampleOutcome.MATCH,
                files={"app/lifetime.py": "def _remaining_lifetime(key) -> int | None:\n    return 0\n"},
                focus_path="app/lifetime.py",
                expected_count=1,
                public=True,
            ),
            "function-lifetime-domain-declared": RuleExample(
                scenario="function-lifetime-domain",
                title="A lifetime declares positive seconds and an explicit refusal",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/lifetime.py": "from typing import Literal\nfrom pydantic import PositiveInt\ndef _remaining_lifetime(key) -> PositiveInt | None | Literal['refused']:\n    return 'refused'\n"
                },
                focus_path="app/lifetime.py",
                expected_count=0,
                public=True,
            ),
            "enum-default-erased": RuleExample(
                title="A primitive annotation erases an enum default",
                outcome=ExampleOutcome.MATCH,
                files={"app/settings.py": _EXAMPLE + "    mode: str = Field(default=Mode.CLOUD, alias='MODE')\n"},
                focus_path="app/settings.py",
                expected_count=1,
                public=True,
            ),
            "enum-field-preserved": RuleExample(
                title="The field retains its domain type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/settings.py": _EXAMPLE + "    mode: Mode = Field(default=Mode.CLOUD, alias='MODE')\n"},
                focus_path="app/settings.py",
                expected_count=0,
                public=True,
            ),
            "unbounded-model-measurement": RuleExample(
                scenario="numeric-model-domain",
                title="A measurement has no declared numeric domain",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\nclass Audio(BaseModel):\n    duration_seconds: float\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "positive-model-measurement": RuleExample(
                scenario="numeric-model-domain",
                title="The model declares a positive measurement",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel, PositiveFloat\nclass Audio(BaseModel):\n    duration_seconds: PositiveFloat\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "bare-record-count-and-magnitude": RuleExample(
                scenario="record-count-and-magnitude",
                title="A record leaves its counters and measurements unbounded",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/records.py": "from dataclasses import dataclass\n"
                    "@dataclass\nclass CallUsageAccumulator:\n"
                    "    eou_turns: int = 0\n    dial_ms: int | None = None\n"
                },
                focus_path="app/records.py",
                expected_count=2,
                public=True,
            ),
            "typed-record-count-and-magnitude": RuleExample(
                scenario="record-count-and-magnitude",
                title="The record declares the nonnegative domain",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/records.py": "from dataclasses import dataclass\nfrom pydantic import NonNegativeInt\n"
                    "@dataclass\nclass CallUsageAccumulator:\n"
                    "    eou_turns: NonNegativeInt = 0\n    dial_ms: NonNegativeInt | None = None\n"
                },
                focus_path="app/records.py",
                expected_count=0,
                public=True,
            ),
            "manual-positive-bound": RuleExample(
                scenario="manual-zero-bound",
                title="A positive limit is spelled as a Field lower bound",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from typing import Annotated\nimport pydantic\nMAX_CALL_LIMIT = 10\nclass CallRequest(pydantic.BaseModel):\n"
                    "    call_limit: Annotated[int, pydantic.Field(gt=0, le=MAX_CALL_LIMIT)] | None = None\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
                fixed_files={
                    "app/models.py": "from typing import Annotated\nimport pydantic\nMAX_CALL_LIMIT = 10\nclass CallRequest(pydantic.BaseModel):\n"
                    "    call_limit: Annotated[pydantic.PositiveInt, pydantic.Field(le=MAX_CALL_LIMIT)] | None = None\n"
                },
            ),
            "standard-positive-bound": RuleExample(
                scenario="manual-zero-bound",
                title="PositiveInt keeps the upper bound in Field",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from typing import Annotated\nimport pydantic\nMAX_CALL_LIMIT = 10\nclass CallRequest(pydantic.BaseModel):\n"
                    "    call_limit: Annotated[pydantic.PositiveInt, pydantic.Field(le=MAX_CALL_LIMIT)] | None = None\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "alias-manual-zero-bound": RuleExample(
                scenario="alias-zero-bound",
                title="A count alias spells NonNegativeInt as a Field bound",
                outcome=ExampleOutcome.MATCH,
                files={"app/types.py": _ALIAS_IMPORTS + "type Count = Annotated[int, pydantic.Field(ge=0)]\n"},
                focus_path="app/types.py",
                expected_count=1,
                public=True,
                fixed_files={"app/types.py": _ALIAS_IMPORTS + "type Count = pydantic.NonNegativeInt\n"},
            ),
            "alias-standard-zero-bound": RuleExample(
                scenario="alias-zero-bound",
                title="The alias names the standard type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/types.py": _ALIAS_IMPORTS + "type Count = pydantic.NonNegativeInt\n"},
                focus_path="app/types.py",
                expected_count=0,
                public=True,
            ),
            "record-count-unbounded": RuleExample(
                scenario="record-count-domain",
                title="A NamedTuple index has no declared domain",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/search.py": "from typing import NamedTuple\nclass ScoredDocument(NamedTuple):\n    document_index: int\n    score: float\n"
                },
                focus_path="app/search.py",
                expected_count=1,
                public=True,
            ),
            "record-count-declared": RuleExample(
                scenario="record-count-domain",
                title="The index declares a nonnegative domain",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/search.py": "from typing import NamedTuple\nfrom pydantic import NonNegativeInt\n"
                    "class ScoredDocument(NamedTuple):\n    document_index: NonNegativeInt\n    score: float\n"
                },
                focus_path="app/search.py",
                expected_count=0,
                public=True,
            ),
            "raw-token-default": RuleExample(
                scenario="token-default-domain",
                title="A raw token default does not declare its domain",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/settings.py": "from pydantic_settings import BaseSettings\nclass Settings(BaseSettings):\n    voice: str = 'voice_a'\n"
                },
                focus_path="app/settings.py",
                expected_count=1,
                public=True,
            ),
            "typed-token-default": RuleExample(
                scenario="token-default-domain",
                title="A closed token default retains its enum domain",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/settings.py": "from enum import StrEnum\nfrom pydantic_settings import BaseSettings\nclass Voice(StrEnum):\n    MAIN = 'voice_a'\nclass Settings(BaseSettings):\n    voice: Voice = Voice.MAIN\n"
                },
                focus_path="app/settings.py",
                expected_count=0,
                public=True,
            ),
            "raw-dataclass-token-default": RuleExample(
                scenario="raw-dataclass-token-default",
                title="A dataclass status default names a choice",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from dataclasses import dataclass\n@dataclass\nclass Session:\n    status: str = 'completed'\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "typed-dataclass-token-default": RuleExample(
                scenario="raw-dataclass-token-default",
                title="A dataclass status retains its named domain",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from dataclasses import dataclass\nfrom typing import Literal\n"
                    "type Status = Literal['queued', 'completed']\n"
                    "@dataclass\nclass Session:\n    status: Status = 'completed'\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated:
            return []
        contracts = DeclaredContracts(context)
        if contracts.unit is None:
            contracts.unit = SourceUnit(context.path, "__snippet__", context.source, context.tree, {})
            contracts.project = contracts.project.with_unit(contracts.unit)
        facts = AnnotationOrigins(context)
        findings = _record_diagnostics(context, contracts, self.code)
        findings.extend(_function_diagnostics(context, contracts, facts, self.code))
        findings.extend(_attribute_diagnostics(context, contracts, facts, self.code))
        for model in context.tree.body:
            if not isinstance(model, ast.ClassDef):
                continue
            resolved = contracts.class_type(ast.Name(id=model.name))
            if resolved is None or not contracts.inherits(resolved, MODEL_BASES | SETTINGS_BASES):
                continue
            findings.extend(_settings_fields(resolved, context, contracts, facts, self.code))
        if "Annotated" in context.source:
            findings.extend(_alias_bounds(context.tree, contracts, facts, self.code))
        return _preserve_import_uses(findings, facts)


def _function_diagnostics(
    context: PythonFileContext, contracts: DeclaredContracts, facts: AnnotationOrigins, code: str
) -> Iterator[Diagnostic]:
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if ordinary_pytest_test(function, context):
            continue
        positional = [*function.args.posonlyargs, *function.args.args]
        defaults = [None] * (len(positional) - len(function.args.defaults)) + list(function.args.defaults)
        parameters = [
            *zip(positional, defaults, strict=True),
            *zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True),
        ]
        parameters.extend(
            (parameter, None) for parameter in (function.args.vararg, function.args.kwarg) if parameter is not None
        )
        for parameter, default in parameters:
            if (
                parameter.annotation is not None
                and not _negative(default)
                and not (default is not None and _function_bound(default, facts))
            ):
                yield from _function_domain(
                    parameter.arg, parameter.annotation, parameter, contracts, facts=facts, code=code
                )
        if function.returns is not None:
            yield from _function_domain(function.name, function.returns, function, contracts, facts=facts, code=code)


def _attribute_diagnostics(
    context: PythonFileContext, contracts: DeclaredContracts, facts: AnnotationOrigins, code: str
) -> Iterator[Diagnostic]:
    for statement in context.nodes(ast.AnnAssign):
        if isinstance(target := statement.target, ast.Attribute) and isinstance(target.value, ast.Name):
            yield from _function_domain(target.attr, statement.annotation, statement, contracts, facts=facts, code=code)


def _function_domain(
    name: str,
    annotation: ast.expr,
    owner: ast.arg | ast.FunctionDef | ast.AsyncFunctionDef | ast.AnnAssign,
    contracts: DeclaredContracts,
    *,
    facts: AnnotationOrigins,
    code: str,
) -> Iterator[Diagnostic]:
    tokens = name.lower().split("_")
    duration = not _FUNCTION_DURATION_TOKENS.isdisjoint(tokens)
    if not _function_domain_name(name, tokens, duration=duration) or facts.context.suppressions.is_suppressed(
        owner.lineno, code
    ):
        return
    scalar = _primitive(annotation, facts, contracts)
    if (
        scalar is None
        or scalar.primitive != "int"
        or scalar.alias is not None
        or declares_bound(scalar)
        or _function_bound(annotation, facts)
    ):
        return
    yield Diagnostic(
        facts.context.path,
        owner.lineno,
        owner.col_offset + 1,
        code,
        f"Declare `{name}` with PositiveInt, NonNegativeInt or timedelta for a duration; retain an explicit signed domain when negatives are valid. Function annotations do not add runtime validation."
        if duration
        else f"Declare `{name}` with NonNegativeInt, or PositiveInt when zero is invalid; retain an explicit signed domain when negatives are valid. Function annotations do not add runtime validation.",
        severity=Severity.WARNING,
    )


def _function_domain_name(name: str, tokens: Sequence[str], *, duration: bool) -> bool:
    prefix, separator, _ = name.lower().lstrip("_").partition("_")
    named = duration or not _FUNCTION_COUNT_TOKENS.isdisjoint(tokens) or (bool(separator) and prefix in _COUNT_PREFIXES)
    dunder = name.startswith("__") and name.endswith("__")
    return named and not dunder and not _identifier_name(name) and _SIGNED_TOKENS.isdisjoint(tokens)


def _function_bound(expression: ast.expr, facts: AnnotationOrigins) -> bool:
    return any(
        isinstance(node, ast.Call)
        and facts.qualified(node.func, node) in _FUNCTION_BOUND_PROVIDERS
        and any(keyword.arg in _NUMERIC_BOUNDS for keyword in node.keywords)
        for node in walk_ast(expression)
    )


def _alias_bounds(
    tree: ast.Module, contracts: DeclaredContracts, facts: AnnotationOrigins, code: str
) -> Iterator[Diagnostic]:
    context = facts.context
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=ast.Subscript() as value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.Subscript() as value)
                | ast.TypeAlias(name=ast.Name(id=name), value=ast.Subscript() as value)
            ) if module_alias(tree, name) is value:
                bound = _alias_bound(value, contracts, facts)
            case _:
                continue
        if bound is not None and not context.suppressions.is_suppressed(statement.lineno, code):
            yield Diagnostic(
                context.path,
                statement.lineno,
                statement.col_offset + 1,
                code,
                f"Define this alias with {bound.preferred}; keep every other constraint in Field.",
                severity=Severity.ERROR,
                fixes=_bound_fix(statement, bound, facts),
            )


def _alias_bound(value: ast.expr, contracts: DeclaredContracts, facts: AnnotationOrigins) -> _ManualBound | None:
    members = scalar_members(value, contracts.unit, contracts.project)
    if len(members) != 1 or (scalar := members[0]) is None or scalar.primitive != "int":
        return None
    if not facts.builtin(scalar.node, "int", value):
        return None
    bound = _manual_bound(scalar, _annotated_field_calls(value, value, facts, facts.context))
    return bound if bound is not None and _numeric_literal(bound.keyword.value) == 0 else None


def _record_diagnostics(context: PythonFileContext, contracts: DeclaredContracts, code: str) -> list[Diagnostic]:
    if not any(marker in context.symbol_source for marker in ("dataclass", "NamedTuple", "TypedDict")):
        return []
    facts = AnnotationOrigins(context)
    return [
        diagnostic
        for model in context.nodes(ast.ClassDef)
        if _is_native_record(model, facts)
        for diagnostic in _record_fields(model, facts, contracts, code)
    ]


def _is_native_record(model: ast.ClassDef, facts: AnnotationOrigins) -> bool:
    decorators = (node.func if isinstance(node, ast.Call) else node for node in model.decorator_list)
    return any(
        facts.qualified(node, node) in {"dataclasses.dataclass", "pydantic.dataclasses.dataclass"}
        for node in decorators
    ) or any(
        facts.qualified(base, base)
        in {"typing.NamedTuple", "typing_extensions.NamedTuple", "typing.TypedDict", "typing_extensions.TypedDict"}
        for base in model.bases
    )


def _record_fields(
    model: ast.ClassDef, facts: AnnotationOrigins, contracts: DeclaredContracts, code: str
) -> Iterator[Diagnostic]:
    context = facts.context
    for field in model.body:
        if not isinstance(field, ast.AnnAssign) or not isinstance(field.target, ast.Name):
            continue
        name = field.target.id
        if name.startswith("_") or context.suppressions.is_suppressed(field.lineno, code):
            continue
        scalar = _primitive(field.annotation, facts, contracts)
        if scalar is None:
            continue
        options = _field_options(field, facts, context)
        if options is None:
            continue
        default = _record_default(options.default, facts)
        if (advice := _record_numeric_advice(scalar, name, default, options)) is not None:
            yield Diagnostic(
                context.path,
                field.lineno,
                field.col_offset + 1,
                code,
                advice.domain,
                severity=advice.severity,
                fixes=_record_fix(model, field, scalar, facts),
            )
            continue
        if name.lower().rsplit("_", 1)[-1] not in _RECORD_CHOICE_SUFFIXES:
            continue
        preferred = _token_domain(default)
        if preferred is not None and scalar.primitive == "str":
            yield Diagnostic(
                context.path,
                field.lineno,
                field.col_offset + 1,
                code,
                f"Declare this record field with {preferred}; preserve optionality and the accepted value domain.",
                severity=Severity.WARNING,
            )


def _record_fix(
    model: ast.ClassDef, field: ast.AnnAssign, scalar: ScalarMember, facts: AnnotationOrigins
) -> tuple[Fix, ...]:
    tree = facts.context.tree
    if tree is None or model not in tree.body or facts.context.binding_inventory.wildcard:
        return ()
    decorators = (node.func if isinstance(node, ast.Call) else node for node in model.decorator_list)
    if any(facts.qualified(node, node) == "pydantic.dataclasses.dataclass" for node in decorators) or all(
        node is not scalar.node for node in walk_ast(field.annotation)
    ):
        return ()
    preferred = "NonNegativeInt" if scalar.primitive == "int" else "NonNegativeFloat"
    title = f"Use {preferred} once you have confirmed the value is never negative"
    if (name := _importable_type(preferred, field, facts)) is not None:
        available = _imported_before(name.partition(".")[0], field, facts.context)
        return annotation_fix(scalar.node, name, (), facts.context, title) if available else ()
    if (edit := _pydantic_import_edit(preferred, field, facts.context)) is None:
        return ()
    return annotation_fix(scalar.node, preferred, (edit,), facts.context, title)


def _imported_before(name: str, owner: ast.stmt, context: PythonFileContext) -> bool:
    return not name.startswith("__") and any(
        isinstance(statement, ast.Import | ast.ImportFrom)
        and statement.lineno < owner.lineno
        and any((alias.asname or alias.name) == name for alias in statement.names)
        for statement in (() if context.tree is None else context.tree.body)
    )


def _pydantic_import_edit(preferred: str, owner: ast.stmt, context: PythonFileContext) -> TextEdit | None:
    if context.tree is None or context.binding_inventory.wildcard or preferred in context.symbol_source:
        return None
    statement = _pydantic_import(owner, context)
    return None if statement is None else import_edit(statement.names, preferred)


def _pydantic_import(owner: ast.stmt, context: PythonFileContext) -> ast.ImportFrom | None:
    for statement in () if context.tree is None else context.tree.body:
        match statement:
            case ast.ImportFrom(module="pydantic", level=0) if statement.lineno < owner.lineno:
                return statement
            case _:
                pass
    return None


def _record_default(value: ast.expr | None, facts: AnnotationOrigins) -> ast.expr | None:
    if not isinstance(value, ast.Call) or facts.qualified(value.func, value) != "dataclasses.field":
        return value
    if any(keyword.arg is None for keyword in value.keywords):
        return None
    return next((keyword.value for keyword in value.keywords if keyword.arg == "default"), None)


def _record_numeric_advice(
    scalar: ScalarMember, name: str, default: ast.expr | None, options: _FieldOptions
) -> _Advice | None:
    if not _NUMERIC_BOUNDS.isdisjoint(options.options) or declares_bound(scalar):
        return None
    if scalar.primitive == "int" and _count_domain(name, default):
        return _Advice(_RECORD_COUNT_ADVICE, Severity.ERROR)
    if scalar.primitive == "float" and not _negative(default):
        tokens = name.lower().split("_")
        if _unsigned_name(tokens) and _magnitude_name(tokens):
            return _Advice(_RECORD_FLOAT_ADVICE)
    return None


def _settings_fields(
    model: DeclaredClass, context: PythonFileContext, contracts: DeclaredContracts, facts: AnnotationOrigins, code: str
) -> Iterator[Diagnostic]:
    settings = contracts.inherits(model, SETTINGS_BASES)
    for field in contracts.model_fields(model).values():
        scalar = _primitive(field.annotation, facts, contracts)
        if scalar is None:
            continue
        advice = _preferred(field, scalar, facts, contracts, settings=settings)
        if advice is not None and not context.suppressions.is_suppressed(field.lineno, code):
            yield Diagnostic(
                context.path,
                field.lineno,
                field.col_offset + 1,
                code,
                f"Declare this model field with {advice.domain}; preserve aliases, optionality, environment parsing and the accepted value domain.",
                severity=advice.severity,
                fixes=_bound_fix(field, advice.bound, facts)
                if advice.bound is not None and _bounds_only_the_scalar(field, advice.bound, contracts)
                else (),
            )


def _primitive(annotation: ast.expr, facts: AnnotationOrigins, contracts: DeclaredContracts) -> ScalarMember | None:
    scalars = [
        member
        for member in scalar_members(annotation, contracts.unit, contracts.project)
        if member is not None and (not member.local or facts.builtin(member.node, member.primitive, annotation))
    ]
    if len(scalars) != 1 or (scalars[0].alias is not None and declares_bound(scalars[0])):
        return None
    return scalars[0]


def _preferred(
    field: ast.AnnAssign,
    scalar: ScalarMember,
    facts: AnnotationOrigins,
    contracts: DeclaredContracts,
    *,
    settings: bool,
) -> _Advice | None:
    default_contract = _field_options(field, facts, contracts.context)
    if default_contract is None:
        return None
    if (domain := _domain_type(default_contract.default, contracts)) is not None:
        return _Advice(domain)
    if scalar.primitive == "str":
        if (url := _url_type(default_contract.default)) is not None:
            return _Advice(url, Severity.ERROR)
        token = _token_domain(default_contract.default)
        return _Advice(token) if token is not None else None
    if (bound := _manual_bound(scalar, _field_calls(field, facts, facts.context))) is not None:
        return _Advice(bound.preferred, Severity.ERROR, bound)
    numeric = _numeric_type(
        scalar.primitive, default_contract.options, field=field, default=default_contract.default, facts=facts
    )
    if numeric is None or not isinstance(field.target, ast.Name) or _identifier_name(field.target.id):
        return None
    tokens = field.target.id.lower().split("_")
    counted = (
        scalar.primitive == "int"
        and not declares_bound(scalar)
        and _count_domain(field.target.id, default_contract.default)
    ) or (settings and not _SETTINGS_ERROR_TOKENS.isdisjoint(tokens))
    if settings and not (_TEMPORAL_TOKENS & _SETTINGS_ERROR_TOKENS).isdisjoint(tokens):
        numeric = f"timedelta, or {numeric}"
    return _Advice(
        numeric,
        Severity.ERROR if counted and _NUMERIC_BOUNDS.isdisjoint(default_contract.options) else Severity.WARNING,
    )


def _identifier_name(name: str) -> bool:
    return "id" in name.lower().split("_")


def _count_domain(name: str, default: ast.expr | None) -> bool:
    tokens = name.lower().split("_")
    if not _unsigned_name(tokens) or _negative(default):
        return False
    suffix = tokens[-1]
    if suffix in _MAGNITUDE_UNITS:
        return _magnitude_name(tokens)
    if suffix in _FINE_TIME_UNITS:
        return False
    return (
        not _COUNT_DOMAIN_TOKENS.isdisjoint(tokens)
        or suffix in _COUNT_SUFFIXES
        or (
            suffix not in _ZERO_DEFAULT_EXCLUSIONS
            and isinstance(default, ast.Constant)
            and type(default.value) is int
            and default.value == 0
        )
    )


def _unsigned_name(tokens: Sequence[str]) -> bool:
    return "id" not in tokens and _SIGNED_TOKENS.isdisjoint(tokens) and _TEMPORAL_TOKENS.isdisjoint(tokens)


def _magnitude_name(tokens: Sequence[str]) -> bool:
    return tokens[-1] in _MAGNITUDE_UNITS and _INSTANT_TOKENS.isdisjoint(tokens[:-1])


def _negative(expression: ast.expr | None) -> bool:
    if isinstance(expression, ast.UnaryOp) and isinstance(expression.op, ast.USub):
        return True
    value = _numeric_literal(expression)
    return value is not None and value < 0


def _manual_bound(scalar: ScalarMember, calls: Iterator[ast.Call]) -> _ManualBound | None:
    if not scalar.local or scalar.alias is not None:
        return None
    suffix = "Int" if scalar.primitive == "int" else "Float"
    for call in calls:
        lower = [keyword for keyword in call.keywords if keyword.arg in {"gt", "ge"}]
        if len(lower) == 1 and (preferred := _lower_bound_type(lower[0], suffix)) is not None:
            return _ManualBound(preferred, lower[0], call, scalar)
    return None


def _lower_bound_type(keyword: ast.keyword, suffix: str) -> str | None:
    match keyword.arg, keyword.value:
        case "gt", ast.Constant(value=0 | 0.0):
            return f"Positive{suffix}"
        case "ge", ast.Constant(value=0 | 0.0):
            return f"NonNegative{suffix}"
        case "ge", ast.Constant(value=int() as value) if suffix == "Int" and value == 1 and type(value) is int:
            return "PositiveInt"
        case _:
            return None


def _bound_fix(owner: ast.stmt, bound: _ManualBound, facts: AnnotationOrigins) -> tuple[Fix, ...]:
    context = facts.context
    if (
        not _is_integer_zero(bound.keyword.value)
        or any(item.expression is not bound.call for item in bound.scalar.metadata)
        or any(keyword.arg in _SCHEMA_CHANGING_OPTIONS for keyword in bound.call.keywords)
    ):
        return ()
    if isinstance(owner, ast.AnnAssign) and any(call is not bound.call for call in _field_calls(owner, facts, context)):
        return ()
    if (
        isinstance(owner, ast.AnnAssign)
        and owner.value is bound.call
        and len(bound.call.keywords) == 1
        and not bound.call.args
        and not (
            _plain_field_default(owner.annotation, bound.call, context.source_lines)
            and _has_no_other_default(owner, facts)
        )
    ):
        return ()
    if (reference := _type_reference(bound.preferred, owner, facts)) is None:
        return ()
    rewrite = ConstraintRewrite(bound.scalar.node, bound.keyword, bound.call, reference.imports)
    fixes = constraint_fix(rewrite, reference.name, owner, context, f"Use {bound.preferred}")
    return () if fixes and _touches_a_comment(fixes, owner, context) else fixes


@dataclass(frozen=True, slots=True)
class _TypeReference:
    name: str
    imports: tuple[TextEdit, ...] = ()


def _type_reference(preferred: str, owner: ast.stmt, facts: AnnotationOrigins) -> _TypeReference | None:
    if (name := _importable_type(preferred, owner, facts)) is not None:
        return _TypeReference(name) if _imported_before(name.partition(".")[0], owner, facts.context) else None
    edit = _pydantic_import_edit(preferred, owner, facts.context)
    return None if edit is None else _TypeReference(preferred, (edit,))


def _touches_a_comment(fixes: Sequence[Fix], owner: ast.stmt, context: PythonFileContext) -> bool:
    comments = comment_line_numbers(context.source)
    statement = _pydantic_import(owner, context)
    imported = (
        frozenset[int]()
        if statement is None
        else frozenset(range(statement.lineno, (statement.end_lineno or statement.lineno) + 1))
    )
    for fix in fixes:
        for edit in fix.edits:
            lines = frozenset(range(edit.start_line, edit.end_line + 1))
            if comments.intersection(lines | imported if lines & imported else lines):
                return True
    return False


def _is_integer_zero(value: ast.expr) -> bool:
    return isinstance(value, ast.Constant) and type(value.value) is int and value.value == 0


def _bounds_only_the_scalar(field: ast.AnnAssign, bound: _ManualBound, contracts: DeclaredContracts) -> bool:
    container = contracts.context.parents.get(bound.call)
    return (isinstance(container, ast.Tuple) and container.elts[0] is bound.scalar.node) or len(
        scalar_members(field.annotation, contracts.unit, contracts.project)
    ) == 1


def _has_no_other_default(field: ast.AnnAssign, facts: AnnotationOrigins) -> bool:
    model = facts.context.parents.get(field)
    match field.target:
        case ast.Name(id=name) if isinstance(model, ast.ClassDef):
            return (
                name not in _INHERITED_ATTRIBUTES
                and not name.startswith("model_")
                and all(facts.qualified(base, base) in MODEL_BASES | SETTINGS_BASES for base in model.bases)
                and all(isinstance(statement, _PLAIN_CLASS_STATEMENTS) for statement in model.body)
                and [node for node in walk_ast(model) if _mentions(node, name)] == [field.target]
            )
        case _:
            return False


def _mentions(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Name(id=found) | ast.FunctionDef(name=found) | ast.AsyncFunctionDef(name=found):
            return found == name
        case _:
            return False


def _plain_field_default(annotation: ast.expr, call: ast.Call, lines: Sequence[str]) -> bool:
    if annotation.end_lineno != call.lineno or annotation.end_col_offset is None:
        return False
    return lines[call.lineno - 1].encode("utf-8")[annotation.end_col_offset : call.col_offset].strip() == b"="


def _preserve_import_uses(findings: list[Diagnostic], facts: AnnotationOrigins) -> list[Diagnostic]:
    edits_by_line = _fix_edits_by_line(findings)
    if not edits_by_line:
        return findings

    retained_imports: set[ast.alias] = set()
    first_removed_use: dict[ast.alias, set[int]] = {}
    for node in facts.context.nodes(ast.Name):
        if not isinstance(node.ctx, ast.Load) or not isinstance(binding := facts.binding(node.id, node), ast.alias):
            continue
        removals = _fixes_removing_load(node, edits_by_line.get(node.lineno, ()))
        if removals:
            first_removed_use.setdefault(binding, removals)
        else:
            retained_imports.add(binding)
    blocked = {
        index for binding, indices in first_removed_use.items() if binding not in retained_imports for index in indices
    }
    return [replace(finding, fixes=()) if index in blocked else finding for index, finding in enumerate(findings)]


def _fix_edits_by_line(findings: Sequence[Diagnostic]) -> dict[int, list[_FindingEdit]]:
    edits_by_line: dict[int, list[_FindingEdit]] = defaultdict(list)
    for index, finding in enumerate(findings):
        for fix in finding.fixes:
            for edit in fix.edits:
                entry = _FindingEdit(index, edit)
                for line in range(edit.start_line, edit.end_line + 1):
                    edits_by_line[line].append(entry)
    return edits_by_line


def _fixes_removing_load(node: ast.Name, edits: Sequence[_FindingEdit]) -> set[int]:
    position = (node.lineno, node.col_offset + 1)
    return {
        entry.finding_position
        for entry in edits
        if (entry.edit.start_line, entry.edit.start_col) <= position < (entry.edit.end_line, entry.edit.end_col)
        and entry.edit.replacement.partition(".")[0] != node.id
    }


def _importable_type(preferred: str, owner: ast.stmt, facts: AnnotationOrigins) -> str | None:
    qualified = {f"{module}.{preferred}" for module in _PYDANTIC_TYPES}
    if facts.qualified(ast.Name(id=preferred), owner) in qualified:
        return preferred
    for statement in facts.context.tree.body if facts.context.tree is not None else ():
        if not isinstance(statement, ast.Import):
            continue
        for alias in statement.names:
            local = alias.asname or alias.name
            if (
                alias.name == "pydantic"
                and facts.qualified(ast.Attribute(ast.Name(id=local), preferred), owner) in qualified
            ):
                return f"{local}.{preferred}"
    return None


def _field_options(field: ast.AnnAssign, facts: AnnotationOrigins, context: PythonFileContext) -> _FieldOptions | None:
    options: dict[str, ast.expr] = {}
    for call in _field_calls(field, facts, context):
        if any(keyword.arg is None for keyword in call.keywords):
            return None
        options.update({keyword.arg: keyword.value for keyword in call.keywords if keyword.arg is not None})
    default = field.value
    if isinstance(default, ast.Call) and facts.qualified(default.func, default) in _FIELD_NAMES:
        default = options.get("default") or (default.args[0] if default.args else None)
    return _FieldOptions(default, options)


def _field_calls(field: ast.AnnAssign, facts: AnnotationOrigins, context: PythonFileContext) -> Iterator[ast.Call]:
    yield from _annotated_field_calls(field.annotation, field.annotation, facts, context)
    default = field.value
    if isinstance(default, ast.Call) and facts.qualified(default.func, default) in _FIELD_NAMES:
        yield default


def _annotated_field_calls(
    annotation: ast.expr, at: ast.expr, facts: AnnotationOrigins, context: PythonFileContext
) -> Iterator[ast.Call]:
    current = context.annotation_semantics.parse(annotation)
    if isinstance(current, ast.BinOp) and isinstance(current.op, ast.BitOr):
        yield from _annotated_field_calls(current.left, at, facts, context)
        yield from _annotated_field_calls(current.right, at, facts, context)
    if not isinstance(current, ast.Subscript):
        return
    origin = facts.qualified(current.value, at)
    members = current.slice.elts if isinstance(current.slice, ast.Tuple) else [current.slice]
    if origin in {"typing.Annotated", "typing_extensions.Annotated"} and len(members) > 1:
        base, *metadata = members
        yield from _annotated_field_calls(base, at, facts, context)
        yield from (
            item for item in metadata if isinstance(item, ast.Call) and facts.qualified(item.func, at) in _FIELD_NAMES
        )
    elif origin in {"typing.Optional", "typing.Union", "typing_extensions.Optional", "typing_extensions.Union"}:
        for member in members:
            yield from _annotated_field_calls(member, at, facts, context)


def _token_domain(default: ast.expr | None) -> str | None:
    if isinstance(default, ast.Constant) and isinstance(default.value, str) and _TOKEN_DEFAULT.fullmatch(default.value):
        return (
            "a StrEnum for a closed choice, or an explicit nominal string type for an intentionally open token domain"
        )
    return None


def _domain_type(default: ast.expr | None, contracts: DeclaredContracts) -> str | None:
    if (
        isinstance(default, ast.Attribute)
        and (enum := contracts.class_type(default.value)) is not None
        and contracts.inherits(enum, _ENUM_BASES)
    ):
        return f"{enum.declaration.name} when it covers all allowed values, or a nominal identifier type for an open vocabulary"
    if isinstance(default, ast.Call) and (nominal := _nominal(default.func, contracts)) is not None:
        return nominal
    return None


def _url_type(default: ast.expr | None) -> str | None:
    if not isinstance(default, ast.Constant) or not isinstance(default.value, str):
        return None
    try:
        url = urlsplit(default.value)
    except ValueError:
        return None
    if url.scheme in {"http", "https", "ws", "wss"} and url.netloc:
        return "a Pydantic URL type with the required scheme constraints"
    return None


def _numeric_type(
    primitive: str,
    options: Mapping[str, ast.expr],
    *,
    field: ast.AnnAssign,
    default: ast.expr | None,
    facts: AnnotationOrigins,
) -> str | None:
    suffix = "Int" if primitive == "int" else "Float"
    if not _NUMERIC_BOUNDS.isdisjoint(options):
        return _bounded_numeric_type(options, suffix)
    if (count_domain := _count_numeric_type(field, default, facts, suffix)) is not None:
        return count_domain
    return f"an explicit numeric domain such as Positive{suffix} or NonNegative{suffix}, or a constrained signed type when negatives are valid"


def _numeric_literal(expression: ast.expr | None) -> int | float | None:
    if (
        isinstance(expression, ast.Constant)
        and isinstance(expression.value, int | float)
        and not isinstance(expression.value, bool)
    ):
        return expression.value
    return None


def _bounded_numeric_type(options: Mapping[str, ast.expr], suffix: str) -> str | None:
    for key, prefix in (("gt", "Positive"), ("ge", "NonNegative")):
        if _numeric_literal(options.get(key)) == 0 and not ({"gt", "ge"} - {key}).intersection(options):
            return prefix + suffix
    return None


def _count_numeric_type(
    field: ast.AnnAssign, default: ast.expr | None, facts: AnnotationOrigins, suffix: str
) -> str | None:
    if not isinstance(field.target, ast.Name) or _COUNT_TOKENS.isdisjoint(field.target.id.lower().split("_")):
        return None
    if (guard := _numeric_guard(field, facts)) is not None:
        return f"{guard}{suffix} while retaining the existing validator and every other constraint"
    if _numeric_literal(default) == 0:
        return f"NonNegative{suffix} when zero is valid; retain a signed domain if negative sentinels are accepted"
    return None


def _nominal(expression: ast.expr, contracts: DeclaredContracts) -> str | None:
    if contracts.unit is None:
        return None
    symbol = contracts.project.resolve(contracts.unit, expression)
    unit = contracts.project.source_unit(symbol.module) if symbol is not None else None
    if unit is None or unit.tree is None or symbol is None or symbol.name in module_rebindings(unit.tree):
        return None
    imports = ImportIndex.from_tree(unit.tree, module_scope_only=True)
    for node in unit.tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        if (
            isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == symbol.name
            and isinstance(node.value, ast.Call)
            and imports.resolves(node.value.func, sources=frozenset({"typing", "typing_extensions"}), symbol="NewType")
        ):
            return symbol.name
    return None


def _numeric_guard(field: ast.AnnAssign, facts: AnnotationOrigins) -> str | None:
    if not isinstance(field.target, ast.Name) or (model := _guard_model(field, facts)) is None:
        return None
    candidate = _single_native_field_validator(model, facts)
    if candidate is None:
        return None
    if not _unchanged_after_validator(candidate.method, candidate.decorator, field.target.id, facts):
        return None
    return _returned_guard_domain(candidate.method)


def _guard_model(field: ast.AnnAssign, facts: AnnotationOrigins) -> ast.ClassDef | None:
    model = facts.context.parents.get(field)
    if not isinstance(model, ast.ClassDef):
        return None
    if (
        len(model.bases) != 1
        or facts.qualified(model.bases[0], model.bases[0]) not in MODEL_BASES | SETTINGS_BASES
        or model.decorator_list
        or model.keywords
    ):
        return None
    return model


def _single_native_field_validator(model: ast.ClassDef, facts: AnnotationOrigins) -> _FieldValidator | None:
    candidates: list[_FieldValidator] = []
    for method in model.body:
        if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if method.name in _CONSTRUCTION_OVERRIDES:
            return None
        decorators = _native_field_validator_calls(method, facts)
        if decorators is None:
            return None
        if isinstance(method, ast.AsyncFunctionDef):
            if decorators:
                return None
            continue
        candidates.extend(_FieldValidator(method, decorator) for decorator in decorators)
    if len(candidates) != 1:
        return None
    candidate = candidates[0]
    return candidate if facts.qualified(candidate.decorator.func, candidate.decorator) in _FIELD_VALIDATORS else None


def _native_field_validator_calls(
    method: ast.FunctionDef | ast.AsyncFunctionDef, facts: AnnotationOrigins
) -> list[ast.Call] | None:
    decorators: list[ast.Call] = []
    for decorator in method.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        provider = facts.qualified(decorator.func, decorator)
        if provider in _MODEL_VALIDATORS:
            return None
        if provider in _FIELD_VALIDATORS | _LEGACY_FIELD_VALIDATORS:
            decorators.append(decorator)
    return decorators


def _unchanged_after_validator(
    method: ast.FunctionDef, decorator: ast.Call, field_name: str, facts: AnnotationOrigins
) -> bool:
    targets_field = any(isinstance(arg, ast.Constant) and arg.value == field_name for arg in decorator.args)
    after_mode = all(
        keyword.arg == "mode" and isinstance(keyword.value, ast.Constant) and keyword.value.value == "after"
        for keyword in decorator.keywords
    )
    identity_decorators = all(
        node is decorator or facts.builtin(node, "classmethod", node) for node in method.decorator_list
    )
    return targets_field and after_mode and identity_decorators and _native_classmethod_binding(method, facts)


def _native_classmethod_binding(method: ast.FunctionDef, facts: AnnotationOrigins) -> bool:
    if any(facts.builtin(node, "classmethod", node) for node in method.decorator_list):
        return True
    args = [*method.args.posonlyargs, *method.args.args]
    return bool(args) and args[0].arg == "cls"


def _returned_guard_domain(method: ast.FunctionDef) -> str | None:
    args = [*method.args.posonlyargs, *method.args.args]
    if len(args) != _FIELD_VALIDATOR_ARGUMENT_COUNT or len(method.body) != _GUARD_AND_RETURN_STATEMENTS:
        return None
    statement, returned = method.body
    if (
        not isinstance(returned, ast.Return)
        or not isinstance(returned.value, ast.Name)
        or returned.value.id != args[1].arg
    ):
        return None
    comparison = _raising_comparison(statement)
    return _zero_guard_domain(comparison, args[1].arg) if comparison is not None else None


def _raising_comparison(statement: ast.stmt) -> ast.Compare | None:
    if (
        not isinstance(statement, ast.If)
        or statement.orelse
        or len(statement.body) != 1
        or not isinstance(statement.body[0], ast.Raise)
        or statement.body[0].exc is None
    ):
        return None
    test = statement.test
    return test if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1 else None


def _zero_guard_domain(comparison: ast.Compare, value_name: str) -> str | None:
    if (
        not isinstance(comparison.left, ast.Name)
        or comparison.left.id != value_name
        or _numeric_literal(comparison.comparators[0]) != 0
    ):
        return None
    if isinstance(comparison.ops[0], ast.Lt):
        return "NonNegative"
    if isinstance(comparison.ops[0], ast.LtE):
        return "Positive"
    return None
