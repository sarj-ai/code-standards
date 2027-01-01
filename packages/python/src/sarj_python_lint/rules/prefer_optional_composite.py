from __future__ import annotations

import ast
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, bit_or_members, scope_bound_names
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._postgres import parse_postgres
from sarj_python_lint.rules._pydantic_field_contract import unique_members
from sarj_python_lint.rules._store_sql import (
    StoreQuery,
    query_owner,
    relation_key,
    sql_child,
    sql_children,
    store_queries,
)
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import psycopg_execution_calls


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


_MIN_GROUP = 2
_TYPING = ("typing", "typing_extensions")
_EXCLUSIVE_SOURCES = (
    "from typing import Self\n\nfrom pydantic import BaseModel, model_validator\n\n"
    "class RunInboundTestMessage(BaseModel):\n    scenario_id: str\n"
    "    audio_filename: str | None = None\n    audio_scenario_id: str | None = None\n\n"
    "    @model_validator(mode='after')\n    def _one_audio_source(self) -> Self:\n"
    "        if self.audio_filename is not None and self.audio_scenario_id is not None:\n"
    "            raise ValueError('audio_filename and audio_scenario_id are mutually exclusive')\n        return self\n"
)
_ONE_SOURCE = (
    "from typing import Annotated, Literal\n\nfrom pydantic import BaseModel, Field\n\n"
    "class AudioFile(BaseModel):\n    kind: Literal['file'] = 'file'\n    filename: str\n\n"
    "class AudioScenario(BaseModel):\n    kind: Literal['scenario'] = 'scenario'\n    scenario_id: str\n\n"
    "class RunInboundTestMessage(BaseModel):\n    scenario_id: str\n"
    "    audio: Annotated[AudioFile | AudioScenario, Field(discriminator='kind')] | None = None\n"
)
_MAX_ALIAS_DEPTH = 32
_MAX_ROW_BINDINGS = 8
_MAX_SQL_FRAGMENTS = 16
_PYDANTIC_BASES = frozenset({"pydantic.BaseModel", "pydantic.main.BaseModel"})
_ANNOTATION_NAMES = frozenset({"__annotations__", "__annotate__", "__annotate_func__"})


@final
class PreferOptionalComposite(Rule):
    id = "prefer-optional-composite"
    code = "SARJ541"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Review related optional fields as one optional composite value.",
        rationale=(
            "Several nullable fields used together can scatter one optional value across "
            "a larger model, requiring repeated presence checks and obscuring which partial states are intentional. "
            "A nested value can give that concept one boundary while retaining independently nullable children."
        ),
        remediation=(
            "Review whether the fields represent one value and, if so, introduce a typed composite with one optional "
            "outer field. Preserve valid partial states, omitted-key behavior, defaults, aliases, validation and "
            "wire/storage compatibility. Keep independent optional children nullable. A shared prefix does not "
            "prove that all fields must be present together."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Requires an underscore-delimited prefix and source evidence that the nullable fields participate in one operation in the declaring module. Evidence includes construction from one guarded input, a joint predicate on a known instance, or reading the fields as inputs to one operation. A resolved SQL projection can show fields of one joined record, including one read through psycopg's `class_row`. Bulk forwarding and independent presence checks do not establish correlation.",
            "Checks stable direct module-level source-declared Pydantic BaseModels, plain direct dataclasses and TypedDicts. This advisory relationship follows unshadowed runtime model imports and explicit namespace writes, without proving the runtime effects of unrelated callbacks. PEP 604, Optional, Union, Annotated, quoted annotations and bounded module type aliases are recognized; container-element nullability alone is not field nullability. Runtime ClassVar metadata and dataclass InitVar/KW_ONLY metadata are excluded; dataclasses retain Annotated metadata wrappers and PEP 695 metadata aliases as fields. A required or unresolved same-prefix sibling prevents grouping that broader prefix.",
            "Larger overlapping groups take precedence, with the longest common prefix for the same field set. Each field belongs to at most one finding. Inherited/generic models, unknown decorators or namespaces, replaced annotation providers, rebound owners, tests, generated and vendor code are excluded.",
            "The rule leaves valid partial states and wire/storage compatibility to the model owner. SARJ510 owns proven tag-dependent variant payloads.",
        ),
        examples={
            "scattered-optional-value": RuleExample(
                title="Review a usage value split across nullable fields",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\nclass State(BaseModel):\n"
                    "    in_use_by: str | None\n    in_use_by_name: str | None\n    in_use_since: str | None\n"
                    "\ndef from_usage(usage: dict[str, str] | None) -> State:\n"
                    "    return State(\n"
                    "        in_use_by=usage['id'] if usage is not None else None,\n"
                    "        in_use_by_name=usage.get('name') if usage is not None else None,\n"
                    "        in_use_since=usage['since'] if usage is not None else None,\n"
                    "    )\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "one-optional-composite": RuleExample(
                title="A present usage value can still have an unavailable actor name",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\nclass Usage(BaseModel):\n"
                    "    actor_id: str\n    actor_name: str | None\n    since: str\n"
                    "class State(BaseModel):\n    in_use: Usage | None\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "mutually-exclusive-sources": RuleExample(
                title="Two audio sources are kept mutually exclusive by a validator",
                outcome=ExampleOutcome.MATCH,
                files={"app/messages.py": _EXCLUSIVE_SOURCES},
                focus_path="app/messages.py",
                expected_count=1,
            ),
            "one-optional-source-union": RuleExample(
                title="One optional field holds either audio source, so both cannot be set",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/messages.py": _ONE_SOURCE},
                focus_path="app/messages.py",
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        if not {"vendor", "vendored", "third_party"}.isdisjoint(context.path.parts):
            return []
        provenance = context.static_resource_provenance
        if provenance.wildcard or provenance.dynamic_namespace:
            return []
        findings: list[Diagnostic] = []
        pydantic_imports_stable = _pydantic_imports_stable(context, provenance)
        for model in context.tree.body:
            if (
                not isinstance(model, ast.ClassDef)
                or provenance.binding(model.name, model) is not model
                or model.name in provenance.mutated
                or not _ANNOTATION_NAMES.isdisjoint(scope_bound_names(model.body))
            ):
                continue
            if not (pydantic_imports_stable and _pydantic_record(model, context, provenance)) and not _plain_record(
                model, context, provenance
            ):
                continue
            findings.extend(_model_diagnostics(model, context, self.code))
        return findings


def _model_diagnostics(model: ast.ClassDef, context: PythonFileContext, code: str) -> list[Diagnostic]:
    fields = _optional_fields(model, context)
    candidates = _field_groups(fields, _required_names(model, fields, context))
    if not candidates:
        return []
    names = {name for group in candidates.values() for name in group}
    evidence = tuple(_correlated_fields(model, context, names))
    groups = sorted(_supported_groups(candidates, evidence), key=lambda item: (-len(item[1]), -len(item[0]), item[0]))
    consumed: set[ast.AnnAssign] = set()
    findings: list[Diagnostic] = []
    for prefix, group in groups:
        if not consumed.isdisjoint(group):
            continue
        consumed.update(group)
        anchor = group[0]
        if context.suppressions.is_suppressed(anchor.lineno, code):
            continue
        names_text = ", ".join(f"`{field.target.id}`" for field in group if isinstance(field.target, ast.Name))
        findings.append(
            Diagnostic(
                context.path,
                anchor.lineno,
                anchor.col_offset + 1,
                code,
                f"Review {model.name}'s correlated nullable {prefix}_ fields ({names_text}) as one optional composite. "
                "When the fields travel together, nest them in one model held by a single optional field; when at "
                "most one may be set, hold one optional field typed as a union of one variant per source. "
                "Preserve independent child nullability, valid partial states and wire/storage compatibility.",
                severity=Severity.ERROR,
            )
        )
    return sorted(findings, key=lambda finding: finding.line)


def _supported_groups(
    candidates: Mapping[str, dict[str, ast.AnnAssign]], evidence: tuple[set[str], ...]
) -> Iterator[tuple[str, list[ast.AnnAssign]]]:
    for prefix, fields in candidates.items():
        for correlated in evidence:
            names = correlated.intersection(fields)
            if len(names) >= _MIN_GROUP:
                yield (
                    prefix,
                    sorted((fields[name] for name in names), key=lambda field: (field.lineno, field.col_offset)),
                )


def _correlated_fields(model: ast.ClassDef, context: PythonFileContext, names: set[str]) -> Iterator[set[str]]:
    provenance = context.static_resource_provenance
    for call in context.nodes(ast.Call):
        if not call.keywords:
            continue
        match call.func:
            case ast.Name(id=name) if provenance.runtime_binding(name, call.func) is model:
                yield from _guarded_arguments(call, context, names)
            case _:
                yield from _keyword_reads(call, model, context, names)
    for predicate in context.nodes(ast.BoolOp):
        if isinstance(predicate.op, ast.And):
            yield from _comparison_reads(predicate, model, context, names)
    yield from _sql_correlations(model, context, names)


def _guarded_arguments(call: ast.Call, context: PythonFileContext, names: AbstractSet[str]) -> Iterator[set[str]]:
    sources: dict[ast.AST, set[str]] = defaultdict(set)
    for keyword in call.keywords:
        if keyword.arg is None or keyword.arg not in names:
            continue
        if (source := _guarded_source(keyword.value, context)) is not None:
            sources[source].add(keyword.arg)
    yield from sources.values()


def _keyword_reads(
    call: ast.Call, model: ast.ClassDef, context: PythonFileContext, names: set[str]
) -> Iterator[set[str]]:
    sources: dict[ast.AST, set[str]] = defaultdict(set)
    for keyword in call.keywords:
        value = keyword.value
        match value:
            case ast.Call(args=[argument], keywords=[]):
                value = argument
            case _:
                pass
        field = _instance_field(value, model, context, names)
        if field is not None and keyword.arg is not None and keyword.arg != field.name:
            sources[field.receiver].add(field.name)
    yield from sources.values()


def _comparison_reads(
    predicate: ast.BoolOp, model: ast.ClassDef, context: PythonFileContext, names: set[str]
) -> Iterator[set[str]]:
    grouped: dict[ast.AST, dict[ast.AST | None, set[str]]] = defaultdict(lambda: defaultdict(set))
    provenance = context.static_resource_provenance
    for clause in predicate.values:
        match clause:
            case ast.Compare(left=left, ops=[operation], comparators=[other]):
                field = _instance_field(left, model, context, names)
            case _:
                continue
        if field is None:
            continue
        match operation, other:
            case ast.IsNot(), ast.Constant(value=None):
                grouped[field.receiver][None].add(field.name)
            case ast.Eq(), ast.Attribute(value=ast.Name(id=name) as reference):
                binding = provenance.runtime_binding(name, reference)
                if binding is not None and binding is not field.receiver:
                    grouped[field.receiver][binding].add(field.name)
            case _:
                pass
    for comparisons in grouped.values():
        yield from comparisons.values()


def _bound_value(value: ast.expr, context: PythonFileContext) -> ast.expr:
    match value:
        case ast.Name(id=name):
            provenance = context.static_resource_provenance
            binding = provenance.runtime_binding(name, value)
            if isinstance(binding, ast.Name) and (assigned := provenance.assignment_value(binding, value)) is not None:
                return assigned
        case _:
            pass
    return value


def _guarded_source(expression: ast.expr, context: PythonFileContext) -> ast.AST | None:
    match _bound_value(expression, context):
        case ast.IfExp(test=test, body=body, orelse=ast.Constant(value=None)):
            pass
        case _:
            return None
    match test:
        case ast.Compare(left=left, ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]):
            test = left
        case _:
            pass
    if not isinstance(test, ast.Name):
        return None
    provenance = context.static_resource_provenance
    source = provenance.runtime_binding(test.id, test)
    if source is not None and any(
        isinstance(part, ast.Name) and part.id == test.id and provenance.runtime_binding(part.id, part) is source
        for part in walk_ast(body)
    ):
        return source
    return None


@final
@dataclass(frozen=True, slots=True)
class _FieldRead:
    receiver: ast.AST
    name: str


def _instance_field(
    value: ast.expr, model: ast.ClassDef, context: PythonFileContext, names: AbstractSet[str]
) -> _FieldRead | None:
    match value:
        case ast.Attribute(value=ast.Name() as receiver, attr=name):
            pass
        case ast.Subscript(value=ast.Name() as receiver, slice=ast.Constant(value=str() as name)):
            pass
        case _:
            return None
    if name not in names:
        return None
    provenance = context.static_resource_provenance
    binding = provenance.runtime_binding(receiver.id, receiver)
    match binding:
        case ast.arg() if _model_parameter(binding, model, context):
            return _FieldRead(binding, name)
        case ast.Name():
            match provenance.assignment_value(binding, receiver):
                case ast.Call(func=ast.Name(id=owner) as target) if provenance.runtime_binding(owner, target) is model:
                    return _FieldRead(binding, name)
                case _:
                    pass
        case _:
            pass
    return None


def _model_parameter(parameter: ast.arg, model: ast.ClassDef, context: PythonFileContext) -> bool:
    parameters = context.parents.get(parameter)
    method = context.parents.get(parameters) if parameters is not None else None
    if method is None:
        return False
    annotation = AnnotationSemantics.parse(parameter.annotation)
    if isinstance(annotation, ast.Name) and context.static_resource_provenance.binding(annotation.id, method) is model:
        return True
    if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) or context.parents.get(method) is not model:
        return False
    positional = (*method.args.posonlyargs, *method.args.args)
    return (
        bool(positional)
        and positional[0] is parameter
        and all(_after_model_validator(decorator, context) for decorator in method.decorator_list)
    )


def _after_model_validator(decorator: ast.expr, context: PythonFileContext) -> bool:
    match decorator:
        case ast.Call(func=target, keywords=keywords):
            return _stable_qualified_name(target, context) == "pydantic.model_validator" and any(
                isinstance(keyword.value, ast.Constant) and keyword.arg == "mode" and keyword.value.value == "after"
                for keyword in keywords
            )
        case _:
            return False


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


def _sql_correlations(model: ast.ClassDef, context: PythonFileContext, names: set[str]) -> Iterator[set[str]]:
    readers = _model_readers(model, context)
    if not readers:
        return
    native = tuple(store_queries(context))
    composable = tuple(_composable_selects(context))
    if not native and not composable:
        return
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    updates = _written_columns(native)
    selects: dict[_Function, list[StoreQuery]] = defaultdict(list)
    for query in (*native, *composable):
        if query.method is not None and query.method in readers and isinstance(query.statement, exp.Select):
            selects[query.method].append(query)
    for method, queries in selects.items():
        if len(queries) != 1:
            continue
        [query] = queries
        if not isinstance(query.statement, exp.Select):
            continue
        for fields in _joined_projections(query.statement, names, updates):
            if any(_reads_projection(call, query.execution, fields, model, context) for call in readers[method]):
                yield fields


def _model_readers(model: ast.ClassDef, context: PythonFileContext) -> dict[_Function, list[ast.Call]]:
    provenance = context.static_resource_provenance
    readers: dict[_Function, list[ast.Call]] = defaultdict(list)
    for call in context.nodes(ast.Call):
        match _row_class(call, context) or call.func:
            case ast.Attribute(value=ast.Name() as target, attr="model_validate") | (ast.Name() as target):
                pass
            case _:
                continue
        if provenance.binding(target.id, target) is not model:
            continue
        owner = query_owner(call, context).method
        if owner is None:
            continue
        readers[owner].append(call)
        for caller in _forwarding_readers(owner, call, context):
            if (caller_owner := query_owner(caller, context).method) is not None:
                readers[caller_owner].append(caller)
    return readers


def _row_class(call: ast.Call, context: PythonFileContext) -> ast.Name | None:
    match call:
        case ast.Call(args=[ast.Name() as row], keywords=[]) if (
            context.static_resource_provenance.runtime_import_name(call.func) == "psycopg.rows.class_row"
        ):
            return row
        case _:
            return None


def _forwarding_readers(owner: _Function, call: ast.Call, context: PythonFileContext) -> Iterator[ast.Call]:
    match owner.body, call.args:
        case [ast.Return(value=value)], [ast.Name(id=name) as argument] if value is call:
            pass
        case _:
            return
    provenance = context.static_resource_provenance
    if not isinstance(provenance.binding(name, argument), ast.arg):
        return
    for read in provenance.binding_reads(owner.name, owner):
        match context.parents.get(read):
            case ast.Call(func=target) as caller if target is read:
                yield caller
            case _:
                pass


def _written_columns(queries: tuple[StoreQuery, ...]) -> dict[tuple[str, ...], list[set[str]]]:
    if not queries:
        return {}
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    updates: dict[tuple[str, ...], list[set[str]]] = defaultdict(list)
    for query in queries:
        if (
            not isinstance(query.statement, exp.Update)
            or (relation := relation_key(sql_child(query.statement, "this"))) is None
        ):
            continue
        columns = {
            column.name
            for assignment in sql_children(query.statement, "expressions")
            if isinstance(assignment, exp.EQ) and isinstance(column := sql_child(assignment, "this"), exp.Column)
        }
        if len(columns) >= _MIN_GROUP:
            updates[relation].append(columns)
    return updates


def _reads_projection(
    reader: ast.Call, execution: ast.Call, fields: set[str], model: ast.ClassDef, context: PythonFileContext
) -> bool:
    if _row_class(reader, context) is not None:
        return _runs_on_cursor(execution, reader, context)
    if isinstance(reader.func, ast.Name) and reader.func.id == model.name:
        values = {keyword.arg: keyword.value for keyword in reader.keywords if keyword.arg in fields}
        return fields <= values.keys() and all(_reads_query(value, execution, context) for value in values.values())
    if reader.args:
        return _reads_query(reader.args[0], execution, context)
    if isinstance(reader.func, ast.Attribute) and reader.func.attr == "model_validate":
        return any(
            keyword.arg == "obj" and _reads_query(keyword.value, execution, context) for keyword in reader.keywords
        )
    return False


def _runs_on_cursor(execution: ast.Call, row_factory: ast.Call, context: PythonFileContext) -> bool:
    match execution.func:
        case ast.Attribute(value=ast.Name(id=name) as receiver, attr="execute"):
            binding = context.static_resource_provenance.binding(name, receiver)
        case _:
            return False
    match context.parents.get(binding) if binding is not None else None:
        case ast.withitem(context_expr=cursor) | ast.Assign(value=cursor):
            return any(node is row_factory for node in walk_ast(cursor))
        case _:
            return False


def _reads_query(expression: ast.expr, execution: ast.Call, context: PythonFileContext) -> bool:
    active = deque([(expression, 0)])
    seen: set[ast.expr] = set()
    while active:
        value, depth = active.popleft()
        if value in seen or depth >= _MAX_ROW_BINDINGS:
            continue
        seen.add(value)
        if any(
            node is execution or (isinstance(node, ast.Call) and _fetches_result(node, execution, context))
            for node in walk_ast(value)
        ):
            return True
        active.extend((source, depth + 1) for source in _expression_inputs(value, context))
    return False


def _expression_inputs(expression: ast.expr, context: PythonFileContext) -> Iterator[ast.expr]:
    provenance = context.static_resource_provenance
    for node in walk_ast(expression):
        match node:
            case ast.Name(id=name, ctx=ast.Load()):
                binding = provenance.binding(name, node)
            case _:
                continue
        if binding is None:
            continue
        match context.parents.get(binding):
            case ast.Assign(value=source) | ast.NamedExpr(value=source) | ast.AnnAssign(value=ast.expr() as source):
                yield source
            case ast.comprehension(target=target, iter=source) if target is binding:
                yield source
            case _:
                pass


def _fetches_result(fetch: ast.Call, execution: ast.Call, context: PythonFileContext) -> bool:
    if (
        not isinstance(fetch.func, ast.Attribute)
        or not isinstance(execution.func, ast.Attribute)
        or fetch.func.attr not in {"fetchone", "fetchall", "fetchmany"}
        or execution.func.attr != "execute"
        or fetch.lineno <= execution.lineno
    ):
        return False
    owner = query_owner(execution, context).method
    if owner is None or query_owner(fetch, context).method is not owner:
        return False
    left, right = fetch.func.value, execution.func.value
    while isinstance(left, ast.Attribute) and isinstance(right, ast.Attribute) and left.attr == right.attr:
        left, right = left.value, right.value
    if not isinstance(left, ast.Name) or not isinstance(right, ast.Name):
        return False
    provenance = context.static_resource_provenance
    binding = provenance.binding(left.id, left)
    return binding is not None and binding is provenance.binding(right.id, right)


def _composable_selects(context: PythonFileContext) -> Iterator[StoreQuery]:
    for execution in psycopg_execution_calls(context, include_injected=True, include_probes=False):
        if not execution.args:
            continue
        query = _bound_value(execution.args[0], context)
        if (sql := _composable_sql(query, context)) is None:
            continue
        from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.
        from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- paired with the lazy parser.

        try:
            statements = parse_postgres(sql)
        except SqlglotError, RecursionError:
            continue
        scope = query_owner(execution, context)
        for statement in statements:
            if isinstance(statement, exp.Select):
                yield StoreQuery(query, scope.owner, scope.method, sql, statement, execution)


def _composable_sql(query: ast.expr, context: PythonFileContext) -> str | None:
    match query:
        case ast.Call(
            func=ast.Attribute(attr="join", value=separator),
            args=[ast.List(elts=parts) | ast.Tuple(elts=parts)],
            keywords=[],
        ):
            pass
        case _:
            return None
    delimiter = _sql_fragment(separator, context)
    if delimiter is None or delimiter or not 1 <= len(parts) <= _MAX_SQL_FRAGMENTS:
        return None
    fragments = [_sql_fragment(part, context) for part in parts]
    if any(fragment is None for fragment in fragments):
        return None
    return "".join(fragment for fragment in fragments if fragment is not None)


def _sql_fragment(node: ast.expr, context: PythonFileContext) -> str | None:
    match node:
        case ast.Call(func=target, args=[argument], keywords=[]):
            pass
        case _:
            return None
    if context.static_resource_provenance.runtime_import_name(target) != "psycopg.sql.SQL":
        return None
    match _bound_value(argument, context):
        case ast.Constant(value=str() as result):
            return result
        case _:
            return None


def _joined_projections(
    statement: exp.Select, names: set[str], updates: Mapping[tuple[str, ...], list[set[str]]]
) -> Iterator[set[str]]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    columns = _projected_columns(statement, names)
    for join in sql_children(statement, "joins"):
        if not isinstance(join, exp.Join) or join.side != "LEFT" or (joined := sql_child(join, "this")) is None:
            continue
        alias = joined.alias_or_name
        fields = {name for name, column in columns.items() if column.table == alias}
        if not fields:
            continue
        yield from _joined_write_fields(statement, _outer_join_keys(join, alias), columns, fields, updates)
        if len(fields) >= _MIN_GROUP:
            yield fields


def _projected_columns(statement: exp.Select, names: AbstractSet[str]) -> dict[str, exp.Column]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    columns: dict[str, exp.Column] = {}
    for projection in statement.selects:
        name = projection.alias_or_name
        value = projection.unalias()
        if isinstance(value, exp.Cast):
            value = sql_child(value, "this")
        if name in names and isinstance(value, exp.Column) and value.table:
            columns[name] = value
    return columns


def _joined_write_fields(
    statement: exp.Select,
    keys: Iterator[exp.Column],
    columns: Mapping[str, exp.Column],
    fields: set[str],
    updates: Mapping[tuple[str, ...], list[set[str]]],
) -> Iterator[set[str]]:
    for key in keys:
        anchors = {name for name, column in columns.items() if column.table == key.table and column.name == key.name}
        fields.update(anchors)
        if anchors:
            yield from _written_with_join_key(statement, key, columns, fields, updates)


def _outer_join_keys(join: exp.Join, alias: str) -> Iterator[exp.Column]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    condition = sql_child(join, "on")
    clauses = condition.flatten() if isinstance(condition, exp.And) else (condition,)
    for clause in clauses:
        if not isinstance(clause, exp.EQ):
            continue
        left, right = sql_child(clause, "this"), sql_child(clause, "expression")
        if not isinstance(left, exp.Column) or not isinstance(right, exp.Column):
            continue
        if (left.table == alias) != (right.table == alias):
            yield right if left.table == alias else left


def _written_with_join_key(
    statement: exp.Select,
    outer: exp.Column,
    projections: Mapping[str, exp.Column],
    fields: set[str],
    updates: Mapping[tuple[str, ...], list[set[str]]],
) -> Iterator[set[str]]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    source = sql_child(statement, "from_")
    table = sql_child(source, "this") if source is not None else None
    if (
        not isinstance(table, exp.Table)
        or table.alias_or_name != outer.table
        or (relation := relation_key(table)) is None
    ):
        return
    for updated in updates.get(relation, []):
        if outer.name in updated:
            yield fields | {
                name for name, column in projections.items() if column.table == outer.table and column.name in updated
            }


def _pydantic_record(model: ast.ClassDef, context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    return (
        not model.type_params
        and not model.decorator_list
        and not model.keywords
        and len(model.bases) == 1
        and (
            context.module_imports.shares_model_config(model.bases[0])
            or _pydantic_base(model.bases[0], context, provenance)
        )
        and all(
            isinstance(member, ast.AnnAssign | ast.Assign | ast.FunctionDef | ast.AsyncFunctionDef | ast.Pass)
            or _plain_member(member)
            for member in model.body
        )
    )


def _pydantic_base(base: ast.expr, context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    root = base
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or root.id in provenance.mutated:
        return False
    binding = provenance.runtime_binding(root.id, base)
    statement = provenance.parents.get(binding) if isinstance(binding, ast.alias) else None
    return (
        isinstance(statement, ast.Import | ast.ImportFrom)
        and provenance.parents.get(statement) is context.tree
        and _stable_qualified_name(base, context) in _PYDANTIC_BASES
    )


def _pydantic_imports_stable(context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    tree = context.tree
    if tree is None or not tree.body:
        return False
    for name, target in context.module_imports.bindings.items():
        qualified = f"{target.module}.{target.symbol}" if target.symbol is not None else target.module
        if qualified not in _PYDANTIC_BASES | {"pydantic", "pydantic.main"} or name not in provenance.reads:
            continue
        binding = provenance.runtime_binding(name, tree.body[0])
        if not isinstance(binding, ast.alias):
            return False
        for read in provenance.reads.get(name, ()):
            resolved = provenance.runtime_binding(name, read)
            lexical = provenance.binding(name, read)
            uncertain_class_capture = (
                resolved is None and lexical is not None and isinstance(provenance.scope(lexical), ast.ClassDef)
            )
            if (
                resolved is binding or (resolved is None and lexical is binding) or uncertain_class_capture
            ) and not _pydantic_import_read(read, context):
                return False
    return True


def _pydantic_import_read(read: ast.Name, context: PythonFileContext) -> bool:
    reference: ast.expr = read
    parent = context.parents.get(reference)
    while isinstance(parent, ast.Attribute) and parent.value is reference:
        reference, parent = parent, context.parents.get(parent)
    qualified = context.module_imports.resolved_qualified_name(reference)
    if qualified is not None and not any(
        qualified == base or qualified.startswith(f"{base}.") for base in _PYDANTIC_BASES
    ):
        return True
    if (isinstance(parent, ast.Call) and parent.func is reference) or (
        isinstance(parent, ast.ClassDef) and reference in parent.bases
    ):
        return True
    while isinstance(parent, ast.expr) and not isinstance(parent, ast.Call):
        reference, parent = parent, context.parents.get(parent)
    return (isinstance(parent, ast.AnnAssign | ast.arg) and parent.annotation is reference) or (
        isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef) and parent.returns is reference
    )


def _plain_record(model: ast.ClassDef, context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    if model.type_params or any(not _plain_member(member) for member in model.body):
        return False
    if len(model.decorator_list) == 1 and not model.bases and not model.keywords:
        decorator = model.decorator_list[0]
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        return _stable_qualified_name(target, context) == "dataclasses.dataclass" and provenance.imported(
            target, "dataclasses.dataclass"
        )
    return (
        not model.decorator_list
        and len(model.bases) == 1
        and any(provenance.imported(model.bases[0], f"{module}.TypedDict") for module in _TYPING)
        and all(
            keyword.arg == "total" and isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, bool)
            for keyword in model.keywords
        )
    )


def _plain_member(member: ast.stmt) -> bool:
    return isinstance(member, ast.AnnAssign | ast.Pass) or (
        isinstance(member, ast.Expr) and isinstance(member.value, ast.Constant) and isinstance(member.value.value, str)
    )


def _optional_fields(model: ast.ClassDef, context: PythonFileContext) -> list[ast.AnnAssign]:
    unique = unique_members(model)
    class_names = scope_bound_names(model.body)
    fields: list[ast.AnnAssign] = []
    for member in model.body:
        if not isinstance(member, ast.AnnAssign) or not isinstance(member.target, ast.Name):
            continue
        name = member.target.id
        if name.startswith("_") or name not in unique or "_" not in name:
            continue
        if _optional_annotation(member.annotation, class_names, context, dataclass=bool(model.decorator_list)):
            fields.append(member)
    return fields


def _optional_annotation(
    annotation: ast.expr, class_names: set[str], context: PythonFileContext, *, dataclass: bool
) -> bool:
    parsed = _unshadowed_annotation(annotation, class_names)
    return (
        parsed is not None
        and not _metadata_annotation(parsed, context, dataclass=dataclass)
        and _nullable(parsed, context)
    )


def _unshadowed_annotation(annotation: ast.expr, class_names: AbstractSet[str]) -> ast.expr | None:
    parsed = AnnotationSemantics.parse(annotation)
    if parsed is None or any(isinstance(node, ast.Name) and node.id in class_names for node in walk_ast(parsed)):
        return None
    return parsed


def _stable_qualified_name(expression: ast.expr, context: PythonFileContext) -> str | None:
    qualified = context.module_imports.resolved_qualified_name(expression)
    if qualified is None:
        return None
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    tree = context.tree
    if (
        not isinstance(root, ast.Name)
        or tree is None
        or not tree.body
        or not isinstance(context.static_resource_provenance.runtime_binding(root.id, tree.body[0]), ast.alias)
    ):
        return None
    owner = qualified.partition(".")[0]
    for name in context.static_resource_provenance.mutated:
        binding = context.module_imports.bindings.get(name)
        if binding is not None and binding.module.partition(".")[0] == owner:
            return None
    return qualified


def _nullable(annotation: ast.expr, context: PythonFileContext, *, seen: frozenset[str] = frozenset()) -> bool:
    if len(seen) >= _MAX_ALIAS_DEPTH:
        return False
    parsed = AnnotationSemantics.parse(annotation)
    if parsed is None:
        return False
    if isinstance(parsed, ast.Name) and parsed.id in context.annotation_semantics.aliases:
        if parsed.id in seen:
            return False
        return _nullable(context.annotation_semantics.aliases[parsed.id], context, seen=seen | {parsed.id})
    if isinstance(parsed, ast.BinOp) and isinstance(parsed.op, ast.BitOr):
        return _nullable_union(bit_or_members(parsed), context, seen)
    if not isinstance(parsed, ast.Subscript):
        return False
    qualified = _stable_qualified_name(parsed.value, context)
    wrapper = (
        qualified.rpartition(".")[2] if qualified is not None and qualified.rpartition(".")[0] in _TYPING else None
    )
    if wrapper == "Optional":
        return True
    members = parsed.slice.elts if isinstance(parsed.slice, ast.Tuple) else [parsed.slice]
    if wrapper == "Union":
        return _nullable_union(members, context, seen)
    return (
        wrapper in {"Annotated", "Required", "NotRequired", "ReadOnly"}
        and bool(members)
        and _nullable(members[0], context, seen=seen)
    )


def _nullable_union(members: Sequence[ast.expr], context: PythonFileContext, seen: frozenset[str]) -> bool:
    return any(
        (isinstance(member, ast.Constant) and member.value is None) or _nullable(member, context, seen=seen)
        for member in members
    )


def _required_names(
    model: ast.ClassDef, optional: Sequence[ast.AnnAssign], context: PythonFileContext
) -> frozenset[str]:
    optional_nodes = {id(member) for member in optional}
    class_names = scope_bound_names(model.body)
    required: set[str] = set()
    for member in model.body:
        if (
            not isinstance(member, ast.AnnAssign)
            or not isinstance(member.target, ast.Name)
            or id(member) in optional_nodes
            or member.target.id.startswith("_")
        ):
            continue
        parsed = _unshadowed_annotation(member.annotation, class_names)
        if parsed is None or not _metadata_annotation(parsed, context, dataclass=bool(model.decorator_list)):
            required.add(member.target.id)
    return frozenset(required)


def _metadata_annotation(
    annotation: ast.expr,
    context: PythonFileContext,
    *,
    dataclass: bool,
    seen: frozenset[str] = frozenset(),
) -> bool:
    if len(seen) >= _MAX_ALIAS_DEPTH:
        return False
    resolved = AnnotationSemantics.parse(annotation)
    if isinstance(resolved, ast.Name) and resolved.id in context.annotation_semantics.aliases:
        bindings = context.static_resource_provenance.bindings.get(context.tree, {}).get(resolved.id, ())
        if resolved.id in seen or len(bindings) != 1 or not isinstance(context.parents.get(bindings[0]), ast.AnnAssign):
            return False
        return _metadata_annotation(
            context.annotation_semantics.aliases[resolved.id],
            context,
            dataclass=dataclass,
            seen=seen | {resolved.id},
        )
    if resolved is None:
        return False
    target = resolved.value if isinstance(resolved, ast.Subscript) else resolved
    qualified = _stable_qualified_name(target, context)
    if qualified in {f"{module}.ClassVar" for module in _TYPING} or (
        dataclass
        and (
            qualified == "dataclasses.InitVar"
            or (qualified == "dataclasses.KW_ONLY" and not isinstance(resolved, ast.Subscript))
        )
    ):
        return True
    if (
        not dataclass
        and isinstance(resolved, ast.Subscript)
        and qualified in {f"{module}.Annotated" for module in _TYPING}
    ):
        first = (
            resolved.slice.elts[0] if isinstance(resolved.slice, ast.Tuple) and resolved.slice.elts else resolved.slice
        )
        return _metadata_annotation(first, context, dataclass=dataclass, seen=seen)
    return False


def _field_groups(fields: Sequence[ast.AnnAssign], required: frozenset[str]) -> dict[str, dict[str, ast.AnnAssign]]:
    candidates: dict[str, dict[str, ast.AnnAssign]] = defaultdict(dict)
    for field in fields:
        if not isinstance(field.target, ast.Name):
            continue
        parts = field.target.id.split("_")
        for size in range(1, len(parts)):
            if all(parts[:size]):
                candidates["_".join(parts[:size])][field.target.id] = field
    return {
        prefix: group
        for prefix, group in candidates.items()
        if len(group) >= _MIN_GROUP and not any(name.startswith(f"{prefix}_") for name in required)
    }
