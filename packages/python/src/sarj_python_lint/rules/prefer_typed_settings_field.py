from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override
from urllib.parse import urlsplit

from sarj_rule_contracts import DiagnosticSeverity

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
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
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredContracts
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._scalar_aliases import ScalarMember, declares_bound, module_alias, scalar_members
from sarj_python_lint.rules._scalar_rewrites import ConstraintRewrite, constraint_fix


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._declared_contracts import DeclaredClass


_ENUM_BASES = frozenset({"enum.StrEnum", "enum.Enum", "enum.IntEnum"})
_FIELD_NAMES = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_FIELD_VALIDATOR_ARGUMENT_COUNT = 2
_GUARD_AND_RETURN_STATEMENTS = 2
_NUMERIC_BOUNDS = frozenset({"gt", "ge", "lt", "le"})
_COUNT_TOKENS = frozenset({"count", "length", "size", "attempt", "attempts", "page", "limit"})
_COUNT_DOMAIN_TOKENS = _COUNT_TOKENS | frozenset({"bytes", "index", "num", "retries", "tokens", "total"})
_SIGNED_TOKENS = frozenset(
    {"adjustment", "balance", "change", "delta", "diff", "lag", "negative", "offset", "signed", "trend"}
)
_TEMPORAL_TOKENS = frozenset({"delay", "duration", "elapsed", "interval", "latency", "timeout", "ttl"})
_UNIT_TOKENS = frozenset(
    {"ms", "milliseconds", "us", "microseconds", "ns", "nanoseconds", "s", "seconds", "minutes", "hours"}
)
_PYDANTIC_TYPES = ("pydantic", "pydantic.types")
_RECORD_COUNT_ADVICE = "Declare this record field with NonNegativeInt, or PositiveInt when zero is invalid. Outside Pydantic the annotation is not enforced at run time: it documents the domain and lets a later Pydantic boundary reuse it."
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
_ALIAS_IMPORTS = "from typing import Annotated\nimport pydantic\n"
_EXAMPLE = "from enum import StrEnum\nfrom pydantic import Field\nfrom pydantic_settings import BaseSettings\nclass Mode(StrEnum):\n    CLOUD = 'cloud'\nclass Settings(BaseSettings):\n"


@dataclass(frozen=True, slots=True)
class _FieldOptions:
    default: ast.expr | None
    options: dict[str, ast.expr]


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


@final
class PreferTypedSettingsField(ProjectRule):
    id = "prefer-typed-settings-field"
    code = "SARJ530"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare numeric model domains and use typed choices for token-valued defaults.",
        rationale="Bare model numbers omit their valid domain; raw token defaults hide a choice or identifier domain. A primitive annotation can also erase an enum, nominal identifier or URL contract demonstrated by its default.",
        remediation="Reuse the default's enum or NewType, use a Pydantic URL type with the accepted schemes, and prefer PositiveInt/NonNegativeInt or PositiveFloat/NonNegativeFloat for exact zero bounds. Keep units, aliases and source precedence explicit. Use SecretStr for secrets, existing domain identifiers, nested settings with default_factory, declarative bounds and pure computed properties where their contracts justify them. Validate textual environment values; do not enable blanket strict mode or change coercion, optionality or startup behavior without checking real environment inputs.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Errors: a model field whose only lower bound is Field(ge=0), Field(gt=0) or, for int, Field(ge=1) (use NonNegativeInt, PositiveInt, NonNegativeFloat or PositiveFloat and keep every other constraint in Field; on a field prefer-decimal-money reports, its Decimal advice takes precedence), a module-level alias spelled Annotated[int, Field(ge=0)] or Annotated[int, Field(gt=0)] (use NonNegativeInt or PositiveInt), a str field whose default is an http, https, ws or wss URL, and a plain int field whose name has a count, size, bytes, index, attempt, retries, page, length, limit, total, tokens or num token, in a model, dataclass, NamedTuple or TypedDict. Names with a signed token (offset, delta, lag, negative, diff, change, trend, balance, adjustment), a temporal token or unit suffix, or an id token, and negative defaults, stay out of the error tier. Every other numeric and token-default finding is a warning.",
            "The bound rewrite is a safe autofix when the standard type is already imported from pydantic or the module imports pydantic itself; it edits the primitive and removes only the replaced bound keyword, which keeps validation and the JSON schema. Otherwise the finding has no fix. An alias with Field(ge=1) is not rewritten, because PositiveInt publishes exclusiveMinimum 0 instead of minimum 1.",
            "Outside Pydantic a NonNegativeInt annotation is not enforced at run time: on a dataclass, NamedTuple or TypedDict it documents the domain and lets a later Pydantic boundary reuse it. Converting those records to Pydantic dataclasses is not suggested.",
            "Function parameters are not checked: platform had 299 count-like int parameters in 98 files at dev 132ee92, where an annotation has no run-time effect.",
            "Source-proven BaseSettings and BaseModel fields are checked, including source-visible local inheritance and standard import aliases. Existing constrained types, explicit signed bounds, named aliases whose Annotated metadata declares a bound (Field gt/ge/lt/le or annotated_types bounds, resolved through local, imported, type-statement and plain-assignment aliases under Optional and unions), private attributes, model_config and ClassVar/Final metadata remain valid. Integer fields named as identifiers (an id token) receive no numeric-domain advice.",
            "Raw numeric fields request an explicit valid domain. Exact zero bounds prefer the matching standard constrained type; a stronger positive lower bound already declares the domain and is not reported. Count/length/size/attempt/page/limit name tokens together with an exact zero default suggest a nonnegative domain; a positive default alone never proves a strictly positive minimum. An unchanged guard-and-return synchronous after-validator with proven classmethod binding can refine that guidance only on a direct native model with no other field/model validators or class-construction/schema override; inherited or transformed contracts retain generic advice. This heuristic is warning-only and a signed domain remains a deliberate option.",
            "Source-proven stdlib dataclasses and NamedTuple classes also receive the token-default warning on fields with a choice-like final name segment.",
            "Nonempty short identifier-like string defaults request a StrEnum for closed choices or a nominal string type for an open vocabulary. Empty strings, prose, URL handling and existing enum/NewType contracts remain distinct. A default does not prove that every possible value is in a finite enum.",
            "Field providers and annotations use lexical scope, including generic shadowing; Optional and Annotated forms retain their original optionality. Dynamic Field keyword expansions abstain. No automatic rewrite changes coercion, aliases, environment parsing, signed sentinels, NaN/infinity or serialized contracts.",
        ),
        examples=(
            RuleExample(
                example_id="enum-default-erased",
                title="A primitive annotation erases an enum default",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/settings.py", _EXAMPLE + "    mode: str = Field(default=Mode.CLOUD, alias='MODE')\n"
                    ),
                ),
                focus_path=PurePosixPath("app/settings.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="enum-field-preserved",
                title="The field retains its domain type",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/settings.py", _EXAMPLE + "    mode: Mode = Field(default=Mode.CLOUD, alias='MODE')\n"
                    ),
                ),
                focus_path=PurePosixPath("app/settings.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="unbounded-model-measurement",
                scenario="numeric-model-domain",
                title="A measurement has no declared numeric domain",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/models.py",
                        "from pydantic import BaseModel\nclass Audio(BaseModel):\n    duration_seconds: float\n",
                    ),
                ),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="positive-model-measurement",
                scenario="numeric-model-domain",
                title="The model declares a positive measurement",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/models.py",
                        "from pydantic import BaseModel, PositiveFloat\nclass Audio(BaseModel):\n    duration_seconds: PositiveFloat\n",
                    ),
                ),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="manual-positive-bound",
                scenario="manual-zero-bound",
                title="A positive limit is spelled as a Field lower bound",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/models.py",
                        "from typing import Annotated\nimport pydantic\nMAX_CALL_LIMIT = 10\nclass CallRequest(pydantic.BaseModel):\n"
                        "    call_limit: Annotated[int, pydantic.Field(ge=1, le=MAX_CALL_LIMIT)] | None = None\n",
                    ),
                ),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
                fixed_files=(
                    ExampleFile.python(
                        "app/models.py",
                        "from typing import Annotated\nimport pydantic\nMAX_CALL_LIMIT = 10\nclass CallRequest(pydantic.BaseModel):\n"
                        "    call_limit: Annotated[pydantic.PositiveInt, pydantic.Field(le=MAX_CALL_LIMIT)] | None = None\n",
                    ),
                ),
            ),
            RuleExample(
                example_id="standard-positive-bound",
                scenario="manual-zero-bound",
                title="PositiveInt keeps the upper bound in Field",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/models.py",
                        "from typing import Annotated\nimport pydantic\nMAX_CALL_LIMIT = 10\nclass CallRequest(pydantic.BaseModel):\n"
                        "    call_limit: Annotated[pydantic.PositiveInt, pydantic.Field(le=MAX_CALL_LIMIT)] | None = None\n",
                    ),
                ),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="alias-manual-zero-bound",
                scenario="alias-zero-bound",
                title="A count alias spells NonNegativeInt as a Field bound",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/types.py", _ALIAS_IMPORTS + "type Count = Annotated[int, pydantic.Field(ge=0)]\n"
                    ),
                ),
                focus_path=PurePosixPath("app/types.py"),
                expected_count=1,
                public=True,
                fixed_files=(
                    ExampleFile.python("app/types.py", _ALIAS_IMPORTS + "type Count = pydantic.NonNegativeInt\n"),
                ),
            ),
            RuleExample(
                example_id="alias-standard-zero-bound",
                scenario="alias-zero-bound",
                title="The alias names the standard type",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/types.py", _ALIAS_IMPORTS + "type Count = pydantic.NonNegativeInt\n"),),
                focus_path=PurePosixPath("app/types.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="record-count-unbounded",
                scenario="record-count-domain",
                title="A NamedTuple index has no declared domain",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/search.py",
                        "from typing import NamedTuple\nclass ScoredDocument(NamedTuple):\n    document_index: int\n    score: float\n",
                    ),
                ),
                focus_path=PurePosixPath("app/search.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="record-count-declared",
                scenario="record-count-domain",
                title="The index declares a nonnegative domain",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/search.py",
                        "from typing import NamedTuple\nfrom pydantic import NonNegativeInt\n"
                        "class ScoredDocument(NamedTuple):\n    document_index: NonNegativeInt\n    score: float\n",
                    ),
                ),
                focus_path=PurePosixPath("app/search.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="raw-token-default",
                scenario="token-default-domain",
                title="A raw token default does not declare its domain",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/settings.py",
                        "from pydantic_settings import BaseSettings\nclass Settings(BaseSettings):\n    voice: str = 'voice_a'\n",
                    ),
                ),
                focus_path=PurePosixPath("app/settings.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="typed-token-default",
                scenario="token-default-domain",
                title="A closed token default retains its enum domain",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/settings.py",
                        "from enum import StrEnum\nfrom pydantic_settings import BaseSettings\nclass Voice(StrEnum):\n    MAIN = 'voice_a'\nclass Settings(BaseSettings):\n    voice: Voice = Voice.MAIN\n",
                    ),
                ),
                focus_path=PurePosixPath("app/settings.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="raw-dataclass-token-default",
                scenario="raw-dataclass-token-default",
                title="A dataclass status default names a choice",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/models.py",
                        "from dataclasses import dataclass\n@dataclass\nclass Session:\n    status: str = 'completed'\n",
                    ),
                ),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="typed-dataclass-token-default",
                scenario="raw-dataclass-token-default",
                title="A dataclass status retains its named domain",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/models.py",
                        "from dataclasses import dataclass\nfrom typing import Literal\n"
                        "type Status = Literal['queued', 'completed']\n"
                        "@dataclass\nclass Session:\n    status: Status = 'completed'\n",
                    ),
                ),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated:
            return []
        contracts = DeclaredContracts(context)
        facts: AnnotationOrigins | None = None
        findings = _record_diagnostics(context, contracts, self.code)
        for model in context.tree.body:
            if not isinstance(model, ast.ClassDef):
                continue
            resolved = contracts.class_type(ast.Name(id=model.name))
            if resolved is None or not contracts.inherits(resolved, MODEL_BASES | SETTINGS_BASES):
                continue
            if facts is None:
                facts = AnnotationOrigins(context)
            findings.extend(_settings_fields(resolved, context, contracts, facts, self.code))
        if "Annotated" in context.source:
            findings.extend(_alias_bounds(context.tree, contracts, facts or AnnotationOrigins(context), self.code))
        return findings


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
    return any(facts.qualified(node, node) == "dataclasses.dataclass" for node in decorators) or any(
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
        default = _record_default(field.value, facts)
        if scalar.primitive == "int" and _count_domain_name(name) and not _negative(default):
            yield Diagnostic(
                context.path, field.lineno, field.col_offset + 1, code, _RECORD_COUNT_ADVICE, severity=Severity.ERROR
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


def _record_default(value: ast.expr | None, facts: AnnotationOrigins) -> ast.expr | None:
    if not isinstance(value, ast.Call) or facts.qualified(value.func, value) != "dataclasses.field":
        return value
    if any(keyword.arg is None for keyword in value.keywords):
        return None
    return next((keyword.value for keyword in value.keywords if keyword.arg == "default"), None)


def _settings_fields(
    model: DeclaredClass, context: PythonFileContext, contracts: DeclaredContracts, facts: AnnotationOrigins, code: str
) -> Iterator[Diagnostic]:
    for field in contracts.model_fields(model).values():
        scalar = _primitive(field.annotation, facts, contracts)
        if scalar is None:
            continue
        advice = _preferred(field, scalar, facts, contracts)
        if advice is not None and not context.suppressions.is_suppressed(field.lineno, code):
            yield Diagnostic(
                context.path,
                field.lineno,
                field.col_offset + 1,
                code,
                f"Declare this model field with {advice.domain}; preserve aliases, optionality, environment parsing and the accepted value domain.",
                severity=advice.severity,
                fixes=_bound_fix(field, advice.bound, facts) if advice.bound is not None else (),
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
    field: ast.AnnAssign, scalar: ScalarMember, facts: AnnotationOrigins, contracts: DeclaredContracts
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
    counted = (
        scalar.primitive == "int" and _count_domain_name(field.target.id) and not _negative(default_contract.default)
    )
    return _Advice(
        numeric,
        Severity.ERROR if counted and _NUMERIC_BOUNDS.isdisjoint(default_contract.options) else Severity.WARNING,
    )


def _identifier_name(name: str) -> bool:
    return "id" in name.lower().split("_")


def _count_domain_name(name: str) -> bool:
    tokens = name.lower().split("_")
    return (
        not _COUNT_DOMAIN_TOKENS.isdisjoint(tokens)
        and _SIGNED_TOKENS.isdisjoint(tokens)
        and _TEMPORAL_TOKENS.isdisjoint(tokens)
        and tokens[-1] not in _UNIT_TOKENS
        and "id" not in tokens
    )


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
    if (name := _importable_type(bound.preferred, owner, facts)) is None:
        return ()
    rewrite = ConstraintRewrite(bound.scalar.node, bound.keyword, bound.call)
    return constraint_fix(rewrite, name, owner, facts.context, f"Use {bound.preferred}")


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
    options: dict[str, ast.expr],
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


def _bounded_numeric_type(options: dict[str, ast.expr], suffix: str) -> str | None:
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
