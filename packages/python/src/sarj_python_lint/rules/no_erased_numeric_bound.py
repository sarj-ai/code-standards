import ast
import re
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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, bit_or_members
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._binding_inventory import enclosing_scope, mutated_namespace
from sarj_python_lint.rules._declared_contracts import DeclaredAnnotation, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._scalar_aliases import declares_bound, scalar_members
from sarj_python_lint.rules._value_models import value_model


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit


_NUMERIC: Final = frozenset({"int", "float"})
_PYDANTIC_MODULES: Final = ("pydantic.", "pydantic.types.")
_BOUNDED_TYPES: Final = frozenset(
    {
        "PositiveInt",
        "NonNegativeInt",
        "NegativeInt",
        "NonPositiveInt",
        "PositiveFloat",
        "NonNegativeFloat",
        "NegativeFloat",
        "NonPositiveFloat",
    }
)
_BOUNDED_FACTORIES: Final = frozenset({"conint", "confloat"})
_FIELD_PROVIDERS: Final = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_ANNOTATED_BOUNDS: Final = frozenset(f"annotated_types.{name}" for name in ("Gt", "Ge", "Lt", "Le", "Interval"))
_BOUND_KEYWORDS: Final = frozenset({"gt", "ge", "lt", "le"})
_LOOKUPS: Final = frozenset({"get", "pop", "setdefault"})
_VIEWS: Final = frozenset({"values"})
_MAPPINGS: Final = frozenset({"dict", "Mapping", "MutableMapping", "OrderedDict", "defaultdict"})
_SEQUENCES: Final = frozenset({"list", "Sequence", "MutableSequence", "set", "frozenset", "AbstractSet", "Iterable"})
_MAX_DEPTH: Final = 8
_BUILTIN_CONTAINERS: Final = frozenset({"dict", "list", "set", "frozenset", "tuple"})
_SQL_QUERY: Final = re.compile(r"\b(?:SELECT|RETURNING)\b", re.IGNORECASE)
_SQL_PROJECTION: Final = re.compile(r'"?\b\w+"?\."?(?P<column>\w+)"?\s+AS\s+"?(?P<alias>\w+)\b"?', re.IGNORECASE)

_BAD = """\
from dataclasses import dataclass

from pydantic import BaseModel, Field, NonNegativeFloat, NonNegativeInt


class _Reading(BaseModel):
    gauge: str
    level: NonNegativeFloat = Field(le=1)
    skipped_rows: NonNegativeInt


class _Batch(BaseModel):
    readings: dict[str, _Reading]


@dataclass(frozen=True)
class Level:
    gauge: str
    level: float
    skipped_rows: int


def levels(batch: _Batch) -> list[Level]:
    found: list[Level] = []
    for name in batch.readings:
        reading = batch.readings.get(name)
        if reading is not None:
            found.append(Level(gauge=reading.gauge, level=reading.level, skipped_rows=reading.skipped_rows))
    return found
"""

_GOOD = """\
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, Field, NonNegativeFloat, NonNegativeInt

type Fraction = Annotated[NonNegativeFloat, Field(le=1)]


class _Reading(BaseModel):
    gauge: str
    level: Fraction
    skipped_rows: NonNegativeInt
    offset: int


@dataclass(frozen=True)
class Level:
    gauge: str
    level: Fraction
    skipped_rows: NonNegativeInt
    offset: int


def level(reading: _Reading) -> Level:
    return Level(gauge=reading.gauge, level=reading.level, skipped_rows=reading.skipped_rows, offset=reading.offset)
"""

_BARE_SOURCE = """\
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, Field

type Share = Annotated[float, Field(ge=0, le=1)]


@dataclass(frozen=True)
class Tally:
    share: float


class Report(BaseModel):
    share: Share


def report(tally: Tally) -> Report:
    return Report(share=tally.share)
"""


@final
class NoErasedNumericBound(ProjectRule):
    id = "no-erased-numeric-bound"
    code = "SARJ604"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Keep a numeric field's bounds when its value is copied between models or filled from a `len()` count or an HTTP status.",
        rationale=(
            "When a parsed model declares `NonNegativeInt`, `Field(ge=0, le=1)` or a bounded alias and its value is "
            "copied into a record whose field is a bare `int` or `float`, or the field is filled from `len()` or an HTTP "
            "response's `status_code`, the record forgets a domain the code already proved. Readers of the record re-check the range or trust a comment, other producers can store values the "
            "source would reject, and the JSON schema or annotation no longer documents the unit interval or count. "
            "In the other direction, a bare field copied into a bounded one lets its producer build values the "
            "receiver rejects, so the bound belongs on the source too."
        ),
        remediation=(
            "Declare both fields with the same bounded type, preferably one named alias shared by both "
            "models, so the bound is written once and travels with the value."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks keyword arguments of calls that construct an import-proven dataclass, Pydantic model, NamedTuple or TypedDict whose field is a bare `int` or `float` (optionally `| None`) without bound metadata, when the argument reads the same-typed field of a bounded source, is a call to the builtin `len()`, or reads a `status_code` attribute (directly, through `int(...)`, or through a local whose every assignment in the function is such a read, a `status_code=` match capture or `None`). Differences such as `len(a) - len(b)` and arithmetic on a status are not proven bounded and are ignored.",
            "A source is bounded when its field uses a Pydantic `PositiveInt`/`NonNegativeInt`/`PositiveFloat`/`NonNegativeFloat` family type, `conint`/`confloat`, `Annotated` bound metadata (`Field(ge=...)`, `annotated_types.Ge`, ...), a local or imported alias of those, or a `Field(...)` default with bound keywords.",
            "The source object's class is resolved from parameter annotations, `self`, local assignments whose name has no attribute store in the same scope, constructor and `model_validate` calls, annotated results of methods and of local or imported functions, and element reads (`.get()`, subscripts, `for` loops, `.values()`) of a resolved field, annotated parameter or annotated local typed as a mapping or sequence of models. Other receivers, positional arguments, string bounds and tests are out of scope.",
            "The reverse copy, an unchanged read of a bare `int` or `float` field of a resolved first-party dataclass, Pydantic model, NamedTuple or TypedDict passed into a bounded field, is reported at warning level. Transformed values such as `min(...)` or arithmetic, plain classes and third-party sources are ignored.",
            "Within one module, a bare `int` or `float` field of a value model is reported at warning level when a `SELECT` or `RETURNING` string literal renames a column into it (`alias.column AS field`) and a value model of the module declares that column's name as a bounded field. Columns whose name is also a bare field of the module are ambiguous and ignored; SQL built outside string literals is out of scope.",
        ),
        examples={
            "bounded-reading-copied": RuleExample(
                title="A parsed reading's bounds are dropped by the record built from it",
                outcome=ExampleOutcome.MATCH,
                files={"app/levels.py": _BAD},
                focus_path="app/levels.py",
                expected_count=2,
                public=True,
            ),
            "bare-source-copied": RuleExample(
                title="A bare measurement is copied into a bounded report field",
                outcome=ExampleOutcome.MATCH,
                files={"app/report.py": _BARE_SOURCE},
                focus_path="app/report.py",
                expected_count=1,
                public=False,
            ),
            "bounded-reading-kept": RuleExample(
                title="The record reuses the reading's bounded types; an unbounded source stays int",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/levels.py": _GOOD},
                focus_path="app/levels.py",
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
        receivers = _Receivers(context, DeclaredContracts(context))
        checker = _Checker(context, receivers, AnnotationOrigins(context), self.code)
        findings = [finding for call in context.nodes(ast.Call) for finding in checker.call_findings(call)]
        return [
            finding
            for finding in (*findings, *checker.projection_findings())
            if not context.suppressions.is_suppressed(finding.line, self.code)
        ]


@final
class _Checker:
    def __init__(self, context: PythonFileContext, receivers: _Receivers, facts: AnnotationOrigins, code: str) -> None:
        self.context = context
        self.receivers = receivers
        self.contracts = receivers.contracts
        self.facts = facts
        self.code = code

    def call_findings(self, call: ast.Call) -> list[Diagnostic]:
        unit = self.contracts.unit
        target = self.receivers.declared(call.func, unit, call) if unit is not None else None
        if target is None or not value_model(
            target, self.contracts, include_settings=True, include_typing_records=True
        ):
            return []
        fields = self.contracts.model_fields(target, inherited=True)
        return [
            finding
            for keyword in call.keywords
            if keyword.arg is not None
            and (field := fields.get(keyword.arg)) is not None
            and (finding := self._keyword_finding(target, field, keyword.arg, keyword.value)) is not None
        ]

    def _keyword_finding(
        self, target: DeclaredClass, field: ast.AnnAssign, name: str, value: ast.expr
    ) -> Diagnostic | None:
        if _bare_number(field, target, self.contracts, self.facts):
            return self._finding(target, name, value)
        if isinstance(value, ast.Attribute) and _bounded_field(field, target.unit, self.contracts):
            return self._unbacked(target, name, value)
        return None

    def _finding(self, target: DeclaredClass, name: str, value: ast.expr) -> Diagnostic | None:
        if isinstance(value, ast.Attribute) and (erased := self._erased(target, name, value)) is not None:
            return erased
        if self._http_status(value):
            return Diagnostic(
                self.context.path,
                value.lineno,
                value.col_offset + 1,
                self.code,
                f"`{target.declaration.name}.{name}` is a bare number but receives an HTTP `status_code`; declare it "
                "with one shared status alias such as `Annotated[int, Field(ge=100, le=599)]` (a wider upper bound for "
                "third-party servers) so the record keeps the status domain.",
                severity=Severity.ERROR,
            )
        if isinstance(value, ast.Call) and self.facts.builtin(value.func, "len", value):
            return Diagnostic(
                self.context.path,
                value.lineno,
                value.col_offset + 1,
                self.code,
                f"`{target.declaration.name}.{name}` is a bare number but receives a `len()` count; declare it "
                "`NonNegativeInt` so the record keeps the count's domain.",
                severity=Severity.ERROR,
            )
        return None

    def _http_status(self, value: ast.expr) -> bool:
        match value:
            case ast.Attribute(attr="status_code"):
                return True
            case ast.Call(func=function, args=[ast.Attribute(attr="status_code")], keywords=[]):
                return self.facts.builtin(function, "int", value)
            case ast.Name(id=name):
                sources = self._assigned_sources(value, name)
                return bool(sources) and all(is_none(source) or self._http_status(source) for source in sources)
            case _:
                return False

    def _assigned_sources(self, use: ast.Name, name: str) -> list[ast.expr]:
        scope = enclosing_scope(self.context.parents, use)
        if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) or name in _parameters(scope):
            return []
        bindings = [_binding_sources(node, name, self.context.parents.get(node)) for node in ast.walk(scope)]
        if any(sources is None for sources in bindings):
            return []
        return [source for sources in bindings if sources is not None for source in sources]

    def _unbacked(self, target: DeclaredClass, name: str, value: ast.Attribute) -> Diagnostic | None:
        source = self.receivers.resolve(value.value, value)
        if source is None or not value_model(
            source, self.contracts, include_settings=True, include_typing_records=True
        ):
            return None
        origin = self.contracts.model_fields(source, inherited=True).get(value.attr)
        if origin is None or not _bare_number(origin, source, self.contracts, self.facts):
            return None
        return Diagnostic(
            self.context.path,
            value.lineno,
            value.col_offset + 1,
            self.code,
            f"`{source.declaration.name}.{value.attr}` is a bare number but is copied into the bounded "
            f"`{target.declaration.name}.{name}`; declare the source field with the same bounded type "
            "(ideally one shared alias) so the record that produces the value states its domain.",
            severity=Severity.WARNING,
        )

    def _erased(self, target: DeclaredClass, name: str, value: ast.Attribute) -> Diagnostic | None:
        if (source := self.receivers.resolve(value.value, value)) is None:
            return None
        origin = self.contracts.model_fields(source, inherited=True).get(value.attr)
        if origin is None or not _bounded_field(origin, source.unit, self.contracts):
            return None
        return Diagnostic(
            self.context.path,
            value.lineno,
            value.col_offset + 1,
            self.code,
            f"`{target.declaration.name}.{name}` is a bare number but receives the bounded "
            f"`{source.declaration.name}.{value.attr}`; declare it with the same bounded type "
            "(ideally one shared alias) so the domain survives the copy.",
            severity=Severity.ERROR,
        )

    def projection_findings(self) -> list[Diagnostic]:
        unit = self.contracts.unit
        if unit is None or self.context.tree is None:
            return []
        models = self._module_models(unit)
        bounded = self._bounded_columns(models, unit)
        bare = self._bare_fields(models)
        ambiguous = {_field_name(field) for field in bare}
        findings: list[Diagnostic] = []
        for alias, column in _projections(self.context.tree).items():
            if column not in bounded or column in ambiguous:
                continue
            findings.extend(
                self._projection(field, column, bounded[column]) for field in bare if _field_name(field) == alias
            )
        return findings

    def _module_models(self, unit: SourceUnit) -> list[DeclaredClass]:
        tree = self.context.tree
        declarations = [node for node in tree.body if isinstance(node, ast.ClassDef)] if tree is not None else []
        models = [DeclaredClass(unit, declaration) for declaration in declarations]
        return [
            model
            for model in models
            if value_model(model, self.contracts, include_settings=True, include_typing_records=True)
        ]

    def _bounded_columns(self, models: list[DeclaredClass], unit: SourceUnit) -> dict[str, str]:
        columns: dict[str, str] = {}
        for model in models:
            for name, field in self.contracts.model_fields(model).items():
                if _bounded_field(field, unit, self.contracts):
                    columns.setdefault(name, model.declaration.name)
        return columns

    def _bare_fields(self, models: list[DeclaredClass]) -> list[ast.AnnAssign]:
        return [
            field
            for model in models
            for field in self.contracts.model_fields(model).values()
            if _bare_number(field, model, self.contracts, self.facts)
        ]

    def _projection(self, field: ast.AnnAssign, column: str, source: str) -> Diagnostic:
        owner = self.context.parents.get(field)
        model = owner.name if isinstance(owner, ast.ClassDef) else "?"
        return Diagnostic(
            self.context.path,
            field.lineno,
            field.col_offset + 1,
            self.code,
            f"`{model}.{_field_name(field)}` is a bare number but this module's SQL fills it from `{column}`, "
            f"which `{source}.{column}` bounds; declare it with the same bounded type (ideally one shared alias) "
            "so every projection of the column keeps its domain.",
            severity=Severity.WARNING,
        )


def _field_name(field: ast.AnnAssign) -> str:
    return field.target.id if isinstance(field.target, ast.Name) else ""


def _projections(tree: ast.Module) -> dict[str, str]:
    renamed: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL_QUERY.search(node.value):
            for match in _SQL_PROJECTION.finditer(node.value):
                column, alias = match.group("column"), match.group("alias")
                if column != alias:
                    renamed.setdefault(alias, column)
    return renamed


def _bare_number(
    field: ast.AnnAssign, owner: DeclaredClass, contracts: DeclaredContracts, facts: AnnotationOrigins
) -> bool:
    if _bounded_default(field.value, contracts.imports_for(owner.unit)):
        return False
    members = scalar_members(field.annotation, owner.unit, contracts.project)
    return bool(members) and all(
        member is not None
        and member.primitive in _NUMERIC
        and member.alias is None
        and not member.metadata
        and (
            not member.local or owner.unit is not contracts.unit or facts.builtin(member.node, member.primitive, field)
        )
        for member in members
    )


def _bounded_field(field: ast.AnnAssign, unit: SourceUnit, contracts: DeclaredContracts) -> bool:
    return (
        _bounded_default(field.value, contracts.imports_for(unit))
        or any(
            member is not None and declares_bound(member)
            for member in scalar_members(field.annotation, unit, contracts.project)
        )
        or _bounded_annotation(field.annotation, unit, contracts, 0)
    )


def _bounded_annotation(
    annotation: ast.expr | None, unit: SourceUnit, contracts: DeclaredContracts, depth: int
) -> bool:
    node = AnnotationSemantics.parse(annotation)
    if node is None or depth > _MAX_DEPTH:
        return False
    imports = contracts.imports_for(unit)
    match node:
        case ast.BinOp(op=ast.BitOr()):
            members = [member for member in bit_or_members(node) if not is_none(member)]
            return bool(members) and all(_bounded_annotation(member, unit, contracts, depth + 1) for member in members)
        case ast.Subscript():
            return _bounded_subscript(node, unit, contracts, depth)
        case ast.Call():
            return _bounded_factory(node, imports)
        case ast.Name() | ast.Attribute() if _bounded_type(node, imports):
            return True
        case ast.Name() | ast.Attribute():
            alias = contracts.alias_value(node, unit)
            return alias is not None and _bounded_annotation(alias.expression, alias.unit, contracts, depth + 1)
        case _:
            return False


def _bounded_subscript(node: ast.Subscript, unit: SourceUnit, contracts: DeclaredContracts, depth: int) -> bool:
    imports = contracts.imports_for(unit)
    elements = _subscript_items(node)
    match imports.resolved_symbol(node.value, sources=TYPING_SOURCES), elements:
        case "Annotated", [base, *metadata]:
            return any(_bound_metadata(item, imports) for item in metadata) or _bounded_annotation(
                base, unit, contracts, depth + 1
            )
        case "Optional", [member]:
            return _bounded_annotation(member, unit, contracts, depth + 1)
        case _:
            return False


def _subscript_items(node: ast.Subscript) -> list[ast.expr]:
    match node.slice:
        case ast.Tuple(elts=items):
            return list(items)
        case item:
            return [item]


def _bounded_type(node: ast.expr, imports: ImportIndex) -> bool:
    qualified = imports.resolved_qualified_name(node) or ""
    return any(qualified == f"{module}{name}" for module in _PYDANTIC_MODULES for name in _BOUNDED_TYPES)


def _bounded_factory(call: ast.Call, imports: ImportIndex) -> bool:
    qualified = imports.resolved_qualified_name(call.func) or ""
    return any(qualified == f"{module}{name}" for module in _PYDANTIC_MODULES for name in _BOUNDED_FACTORIES) and any(
        keyword.arg in _BOUND_KEYWORDS for keyword in call.keywords
    )


def _bound_metadata(item: ast.expr, imports: ImportIndex) -> bool:
    match item:
        case ast.Call(func=provider_node, keywords=keywords):
            provider = imports.resolved_qualified_name(provider_node)
            return provider in _ANNOTATED_BOUNDS or (
                provider in _FIELD_PROVIDERS and any(keyword.arg in _BOUND_KEYWORDS for keyword in keywords)
            )
        case _:
            return False


def _bounded_default(value: ast.expr | None, imports: ImportIndex) -> bool:
    return value is not None and _bound_metadata(value, imports)


@final
class _Receivers:
    def __init__(self, context: PythonFileContext, contracts: DeclaredContracts) -> None:
        self.context = context
        self.contracts = contracts

    def resolve(self, node: ast.expr, at: ast.AST, depth: int = 0) -> DeclaredClass | None:
        unit = self.contracts.unit
        if depth > _MAX_DEPTH or unit is None:
            return None
        match node:
            case ast.Await(value=value):
                return self.resolve(value, at, depth + 1)
            case ast.Name():
                return self._name(node, unit, at, depth)
            case ast.Attribute(value=owner, attr=attribute):
                return self._field_model(owner, attribute, at, depth)
            case ast.Subscript(value=container):
                return self._element(container, at, depth)
            case ast.Call(func=ast.Attribute(value=container, attr=method)) if method in _LOOKUPS:
                return self._element(container, at, depth)
            case ast.Call(func=ast.Attribute(value=model, attr=method)) if method.startswith("model_validate"):
                return self.declared(model, unit, at)
            case ast.Call(func=ast.Attribute(value=owner, attr=method)):
                return self._method(owner, method, at, depth)
            case ast.Call(func=function):
                return (
                    self.declared(function, unit, at)
                    or self.contracts.value(node)
                    or self._imported_result(function, unit, at)
                )
            case _:
                return None

    def declared(self, expression: ast.expr, unit: SourceUnit, at: ast.AST) -> DeclaredClass | None:
        if unit is self.contracts.unit and not self._stable_root(expression, at):
            return None
        summary = self.contracts.project.class_for(unit, expression)
        source = self.contracts.project.source_unit(summary.symbol.module) if summary is not None else None
        if summary is None or source is None or source.tree is None:
            return None
        found = [
            node for node in source.tree.body if isinstance(node, ast.ClassDef) and node.name == summary.symbol.name
        ]
        return DeclaredClass(source, found[0]) if len(found) == 1 else None

    def annotation(self, annotation: ast.expr, unit: SourceUnit, at: ast.AST) -> DeclaredClass | None:
        semantics = self.contracts.semantics_for(unit)
        members = [member for member in semantics.transparent_members(annotation) if not is_none(member)]
        return self.declared(members[0], unit, at) if len(members) == 1 else None

    def _stable_root(self, expression: ast.expr, at: ast.AST) -> bool:
        root = expression
        while isinstance(root, ast.Attribute):
            root = root.value
        match root:
            case ast.Name(id=name) if at in self.context.parents:
                provenance = self.context.static_resource_provenance
                return (
                    isinstance(provenance.binding(name, at), ast.alias | ast.ClassDef)
                    and name not in provenance.mutated
                )
            case ast.Name():
                return True
            case _:
                return False

    def _name(self, node: ast.Name, unit: SourceUnit, at: ast.AST, depth: int) -> DeclaredClass | None:
        binding = self.context.static_resource_provenance.binding(node.id, at)
        match binding:
            case ast.arg(annotation=ast.expr() as annotation):
                return self.annotation(annotation, unit, at)
            case ast.arg():
                return self._self_class(binding, unit)
            case ast.Name() if not self._attribute_stored(binding, node.id):
                return self._assigned(binding, unit, at, depth)
            case _:
                return None

    def _attribute_stored(self, binding: ast.Name, name: str) -> bool:
        scope = enclosing_scope(self.context.parents, binding) or self.context.tree
        return scope is None or any(mutated_namespace(node) == name for node in ast.walk(scope))

    def _assigned(self, binding: ast.Name, unit: SourceUnit, at: ast.AST, depth: int) -> DeclaredClass | None:
        statement = self.context.parents.get(binding)
        match statement:
            case ast.AnnAssign(annotation=annotation):
                return self.annotation(annotation, unit, at)
            case ast.Assign(targets=[ast.Name()], value=value):
                return self.resolve(value, statement, depth + 1)
            case ast.For(target=ast.Name(), iter=iterable) | ast.comprehension(target=ast.Name(), iter=iterable):
                return self._element(iterable, statement, depth)
            case _:
                return None

    def _self_class(self, argument: ast.arg, unit: SourceUnit) -> DeclaredClass | None:
        arguments = self.context.parents.get(argument)
        function = self.context.parents.get(arguments) if arguments is not None else None
        owner = (
            self.context.parents.get(function)
            if function is not None and _first_parameter(function, argument)
            else None
        )
        return DeclaredClass(unit, owner) if isinstance(owner, ast.ClassDef) else None

    def _method(self, owner: ast.expr, method: str, at: ast.AST, depth: int) -> DeclaredClass | None:
        if (model := self.resolve(owner, at, depth + 1)) is None:
            return None
        found = [
            node
            for node in model.declaration.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == method
        ]
        match found:
            case [ast.FunctionDef(returns=ast.expr() as returns, decorator_list=[])] | [
                ast.AsyncFunctionDef(returns=ast.expr() as returns, decorator_list=[])
            ]:
                return self.annotation(returns, model.unit, at)
            case _:
                return None

    def _imported_result(self, function: ast.expr, unit: SourceUnit, at: ast.AST) -> DeclaredClass | None:
        symbol = self.contracts.project.resolve(unit, function)
        source = self.contracts.project.source_unit(symbol.module) if symbol is not None else None
        if symbol is None or source is None or source is unit or source.tree is None:
            return None
        found = [
            node
            for node in source.tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == symbol.name
        ]
        match found:
            case [ast.FunctionDef(returns=ast.expr() as returns, decorator_list=[])] | [
                ast.AsyncFunctionDef(returns=ast.expr() as returns, decorator_list=[])
            ]:
                return self.annotation(returns, source, at)
            case _:
                return None

    def _element(self, container: ast.expr, at: ast.AST, depth: int) -> DeclaredClass | None:
        match container:
            case ast.Call(func=ast.Attribute(value=inner, attr=view), args=[]) if view in _VIEWS:
                return self._element(inner, at, depth + 1)
            case ast.Attribute(value=owner, attr=attribute):
                return self._element_model(owner, attribute, at, depth)
            case ast.Name():
                return self._declared_element(container, at)
            case _:
                return None

    def _declared_element(self, container: ast.Name, at: ast.AST) -> DeclaredClass | None:
        unit = self.contracts.unit
        annotation = self._declared_annotation(container, at)
        if unit is None or annotation is None:
            return None
        element = _element_annotation(annotation, self.contracts.imports_for(unit))
        return self.annotation(element, unit, at) if element is not None else None

    def _declared_annotation(self, name: ast.Name, at: ast.AST) -> ast.expr | None:
        binding = self.context.static_resource_provenance.binding(name.id, at)
        match binding:
            case ast.arg(annotation=ast.expr() as annotation):
                return annotation
            case ast.Name():
                match self.context.parents.get(binding):
                    case ast.AnnAssign(annotation=annotation):
                        return annotation
                    case _:
                        return None
            case _:
                return None

    def _field(self, owner: ast.expr, attribute: str, at: ast.AST, depth: int) -> DeclaredAnnotation | None:
        model = self.resolve(owner, at, depth + 1)
        field = self.contracts.model_fields(model, inherited=True).get(attribute) if model is not None else None
        return DeclaredAnnotation(model.unit, field.annotation) if model is not None and field is not None else None

    def _field_model(self, owner: ast.expr, attribute: str, at: ast.AST, depth: int) -> DeclaredClass | None:
        if (field := self._field(owner, attribute, at, depth)) is None:
            return None
        return self.annotation(field.expression, field.unit, at)

    def _element_model(self, owner: ast.expr, attribute: str, at: ast.AST, depth: int) -> DeclaredClass | None:
        if (field := self._field(owner, attribute, at, depth)) is None:
            return None
        element = _element_annotation(field.expression, self.contracts.imports_for(field.unit))
        return self.annotation(element, field.unit, at) if element is not None else None


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    arguments = function.args
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
    return frozenset(argument.arg for argument in every if argument is not None)


def _binding_sources(node: ast.AST, name: str, parent: ast.AST | None) -> tuple[ast.expr, ...] | None:
    match node:
        case ast.Name(id=bound, ctx=ast.Store()) if bound == name:
            match parent:
                case ast.Assign(targets=[ast.Name()], value=source) | ast.AnnAssign(value=ast.expr() as source):
                    return (source,)
                case _:
                    return None
        case ast.MatchClass(kwd_attrs=attributes, kwd_patterns=patterns):
            return tuple(
                ast.Attribute(value=ast.Name(id=name, ctx=ast.Load()), attr=attribute, ctx=ast.Load())
                for attribute, pattern in zip(attributes, patterns, strict=True)
                if isinstance(pattern, ast.MatchAs) and pattern.name == name
            )
        case ast.MatchAs(name=bound) | ast.MatchStar(name=bound) if bound == name:
            return () if _keyword_capture(node, parent) else None
        case _:
            return ()


def _keyword_capture(pattern: ast.pattern, parent: ast.AST | None) -> bool:
    return isinstance(parent, ast.MatchClass) and pattern in parent.kwd_patterns


def _first_parameter(function: ast.AST | None, argument: ast.arg) -> bool:
    match function:
        case (
            ast.FunctionDef(args=ast.arguments(args=[first, *_]), decorator_list=[])
            | ast.AsyncFunctionDef(args=ast.arguments(args=[first, *_]), decorator_list=[])
        ):
            return first is argument
        case _:
            return False


def _element_annotation(annotation: ast.expr, imports: ImportIndex) -> ast.expr | None:
    match AnnotationSemantics.parse(annotation):
        case ast.Subscript() as node:
            container = _container_name(node.value, imports)
            items = _subscript_items(node)
        case _:
            return None
    match items:
        case [_, value] if container in _MAPPINGS:
            return value
        case [item] if container in _SEQUENCES:
            return item
        case [item, ast.Constant(value=value)] if container == "tuple" and value is Ellipsis:
            return item
        case _:
            return None


def _container_name(node: ast.expr, imports: ImportIndex) -> str:
    match node:
        case ast.Name(id=builtin) if builtin in _BUILTIN_CONTAINERS and imports.builtin_is_unshadowed(builtin):
            return builtin
        case _:
            return (imports.resolved_qualified_name(node) or "").rpartition(".")[2]
