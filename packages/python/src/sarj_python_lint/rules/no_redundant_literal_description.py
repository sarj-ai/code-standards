from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    DiagnosticSeverity,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._comments import split_identifier, stem
from sarj_python_lint.rules._docstrings import WORD_RE, name_words, restates_words
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._inert_model_annotation import inert_direct_model_body
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


_PYDANTIC_BASE_MODEL_SOURCES = frozenset({"pydantic", "pydantic.main", "pydantic.v1", "pydantic.v1.main"})
_PYDANTIC_FIELD_SOURCES = frozenset({"pydantic", "pydantic.fields", "pydantic.v1", "pydantic.v1.fields"})
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_FASTAPI_PARAMETER_SOURCES = frozenset({"fastapi", "fastapi.param_functions", "fastapi.params"})
_FASTAPI_PARAMETER_MARKERS = frozenset({"Path", "Query", "Header", "Cookie", "Body", "Form", "File"})
_ENUM_SOURCES = frozenset({"enum"})
_DOMAIN_CLAUSE = re.compile(
    r"\b(?:this\s+)?(?:(?:must|should)(?:\s+only)?\s+be(?:\s+(?:either|one\s+of)"
    r"(?:\s+the\s+following\s+values?)?)?|(?:allowed|valid)\s+values?\s*:?)\s*:?[ ]*"
    r"(?P<body>.+?)\s*[.!]?\s*$",
    re.IGNORECASE,
)
_LISTED_DOMAIN = re.compile(r"\A|[,:(]|\bcan\s+be\b", re.IGNORECASE)
_QUOTED_VALUE = re.compile(r"(?P<quote>['\"`])(?P<value>.+?)(?P=quote)")
_IDENTIFIER_VALUE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_VALUE_SIGN = re.compile(r"[^\W_A-Za-z]|[%‰°$\u20a0-\u20cf\u00a2-\u00a5\ufdfc]")
_NAME_FILLER = frozenset({"a", "an", "at", "for", "of", "the"})
_GENERIC_MODEL_WORDS = frozenset(
    [
        "base",
        "create",
        "data",
        "detail",
        "dto",
        "entity",
        "id",
        "in",
        "info",
        "list",
        "model",
        "out",
        "payload",
        "read",
        "record",
        "request",
        "response",
        "result",
        "schema",
        "summary",
        "update",
        "v",
    ]
)


@final
class NoRedundantLiteralDescription(Rule):
    id = "no-restated-closed-domain-description"
    code = "SARJ423"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not restate names, or a string Literal or local string Enum domain, in a Pydantic field or FastAPI parameter description.",
        rationale=(
            "Pydantic and FastAPI already publish field and parameter names and literal and enum domains in JSON Schema; duplicate prose "
            "adds no meaning and must-be lists can contradict the generated contract after a value changes."
        ),
        remediation=(
            "Remove a description that only repeats names, or only the repeated value list. Preserve guidance about when to use each value, UX labels, "
            "examples, deprecation, or rationale not encoded by the field type."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        aliases=("no-redundant-literal-description",),
        limitations=(
            "Nothing is removed automatically, because the description is part of the JSON Schema that API clients and language models read.",
            "Only direct fields on classes with a direct BaseModel base are inspected, plus function parameters with a FastAPI Path, Query, Header, Cookie, Body, Form or File marker.",
            "A parameter description is a review-only warning when every word is in the public parameter name: the alias when the marker sets one, otherwise the Python name. A digit or a sign such as % or ? keeps it. A computed alias is skipped.",
            "Domains are resolved only from direct string Literals and static Literal aliases or string-valued Enums in the same module.",
            "Descriptions are reported only when a narrow clause repeats the complete domain without mapping or rationale.",
            "A bare list of the complete domain, on its own or after a comma, colon, parenthesis or 'can be', is a review-only warning.",
            "ERROR requires an inert direct model with no json_schema_extra options; custom construction, schema metadata, local aliases and Enum annotations retain WARNING with schema-ownership review guidance.",
            "Name restatement is a review-only warning: every word of a literal description, apart from articles and of/for/at, must match a field, model or annotation name part. A digit, a percent, degree or currency sign, or a non-ASCII letter keeps it.",
            "On a field called `id`, a description that names only part of the model name says whose ID it is, so it stays silent: 'ID of the payment method' in PaymentMethodTokenizationSuccess.",
            "Test and generated files are excluded.",
        ),
        examples={
            "closed-domain-restated": RuleExample(
                title="Closed domain repeated in prose",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from typing import Literal\nfrom pydantic import BaseModel, Field\n\n"
                    "class Request(BaseModel):\n"
                    "    mode: Literal['realtime', 'batch'] = Field(\n"
                    "        description=\"Must be 'realtime' or 'batch'.\"\n"
                    "    )\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "parameter-name-restated": RuleExample(
                scenario="fastapi-parameter",
                title="Path parameter name repeated in prose",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/routes.py": "from typing import Annotated\nfrom fastapi import APIRouter, Path\n\n"
                    "router = APIRouter()\n\n"
                    "@router.get('/roles/{role_id}')\n"
                    "async def get_role(role_id: Annotated[str, Path(description='Role id')]) -> str:\n"
                    "    return role_id\n"
                },
                focus_path="app/routes.py",
                expected_count=1,
                public=False,
            ),
            "parameter-constraint-described": RuleExample(
                scenario="fastapi-parameter",
                title="Path parameter description adds a constraint",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/routes.py": "from typing import Annotated\nfrom fastapi import APIRouter, Path\n\n"
                    "router = APIRouter()\n\n"
                    "@router.get('/roles/{role_id}')\n"
                    "async def get_role(role_id: Annotated[str, Path(description='Role id, unique within one tenant')]) -> str:\n"
                    "    return role_id\n"
                },
                focus_path="app/routes.py",
                expected_count=0,
                public=False,
            ),
            "closed-domain-behavior-described": RuleExample(
                title="Description adds behavior not present in the schema",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from typing import Literal\nfrom pydantic import BaseModel, Field\n\n"
                    "class Request(BaseModel):\n"
                    "    mode: Literal['realtime', 'batch'] = Field(\n"
                    "        description='Use batch mode for work expected to exceed the request timeout.'\n"
                    "    )\n"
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
        path = context.path
        if is_test_path(path) or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = _module_import_index(tree)
        local_domains = _local_closed_domains(tree, imports)
        diagnostics: list[Diagnostic] = []

        def collect_field_descriptions(
            statement: ast.AnnAssign, field_name: str, domain: frozenset[str], *, severity: DiagnosticSeverity
        ) -> None:
            for field_call in _field_calls(statement, imports):
                description = next(
                    (keyword.value for keyword in field_call.keywords if keyword.arg == "description"), None
                )
                if not (
                    isinstance(description, ast.Constant)
                    and isinstance(description.value, str)
                    and (
                        (required := _requires_domain(description.value, domain))
                        or _lists_domain(description.value, domain)
                    )
                ):
                    continue
                diagnostics.append(
                    Diagnostic(
                        path=path,
                        line=description.lineno,
                        col=description.col_offset + 1,
                        code=self.code,
                        message=(
                            f"`{field_name}` repeats its declared Literal or Enum domain; "
                            "remove the repeated list only after preserving required schema metadata and behavioral guidance."
                        ),
                        severity=severity if required else Severity.WARNING,
                    )
                )

        for model in context.nodes(ast.ClassDef):
            if not _is_direct_model(model, imports) or _has_custom_schema_hook(model):
                continue
            severity = _description_level(model, context)
            for statement in model.body:
                if not isinstance(statement, ast.AnnAssign) or not isinstance(statement.target, ast.Name):
                    continue
                diagnostics.extend(_name_diagnostics(path, statement, statement.target.id, model.name, imports))
                domain = _closed_domain(statement.annotation, imports, local_domains)
                if domain is None or _has_schema_override(statement.annotation, imports):
                    continue
                collect_field_descriptions(
                    statement,
                    statement.target.id,
                    domain,
                    severity=severity,
                )
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            diagnostics.extend(_parameter_diagnostics(path, function, imports))
        return diagnostics


def _name_diagnostics(
    path: Path, statement: ast.AnnAssign, field_name: str, model_name: str, imports: ImportIndex
) -> list[Diagnostic]:
    names = _declared_name_stems(statement, (field_name, model_name), imports)
    model_words = frozenset(
        stem(part) for part in split_identifier(model_name) if not part.isdigit() and part not in _GENERIC_MODEL_WORDS
    )
    return [
        Diagnostic(
            path=path,
            line=keyword.value.lineno,
            col=keyword.value.col_offset + 1,
            code=NoRedundantLiteralDescription.code,
            message=(
                f"`{field_name}` description only repeats its field, model or type names; "
                "remove it or state what the names cannot."
            ),
            severity=Severity.WARNING,
        )
        for field_call in _field_calls(statement, imports)
        for keyword in field_call.keywords
        if keyword.arg == "description"
        and isinstance(keyword.value, ast.Constant)
        and isinstance(keyword.value.value, str)
        and _restates_names(keyword.value.value, names)
        and not (field_name == "id" and _names_part_of_model(keyword.value.value, model_words))
    ]


def _parameter_diagnostics(
    path: Path, function: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex
) -> list[Diagnostic]:
    return [
        Diagnostic(
            path=path,
            line=description.lineno,
            col=description.col_offset + 1,
            code=NoRedundantLiteralDescription.code,
            message=(
                f"`{parameter.arg}` description only repeats its parameter name; remove it or state what the name cannot."
            ),
            severity=Severity.WARNING,
        )
        for parameter, default in _parameters_with_defaults(function.args)
        for marker in _annotated_calls(parameter.annotation, default, imports)
        if imports.resolved_symbol(marker.func, sources=_FASTAPI_PARAMETER_SOURCES) in _FASTAPI_PARAMETER_MARKERS
        and (public_name := _public_parameter_name(parameter.arg, marker)) is not None
        for keyword in marker.keywords
        if keyword.arg == "description"
        and isinstance(description := keyword.value, ast.Constant)
        and isinstance(description.value, str)
        and restates_words(description.value, name_words(public_name), filler=_NAME_FILLER)
    ]


def _parameters_with_defaults(arguments: ast.arguments) -> Iterable[tuple[ast.arg, ast.expr | None]]:
    positional = [*arguments.posonlyargs, *arguments.args]
    padding = [None] * (len(positional) - len(arguments.defaults))
    yield from zip(positional, [*padding, *arguments.defaults], strict=True)
    yield from zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)


def _public_parameter_name(name: str, marker: ast.Call) -> str | None:
    for keyword in marker.keywords:
        if keyword.arg in {"alias", "validation_alias"}:
            return (
                keyword.value.value
                if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str)
                else None
            )
    return name


def _declared_name_stems(statement: ast.AnnAssign, owners: tuple[str, ...], imports: ImportIndex) -> frozenset[str]:
    annotation = statement.annotation
    match annotation:
        case ast.Subscript(value=origin, slice=ast.Tuple(elts=[annotated, *_])) if imports.resolves(
            origin, sources=_TYPING_SOURCES, symbol="Annotated"
        ):
            annotation = annotated
        case _:
            pass
    names = list(owners)
    for node in walk_ast(annotation):
        match node:
            case ast.Name(id=name) | ast.Attribute(attr=name):
                names.append(name)
            case _:
                pass
    return frozenset(stem(part) for name in names for part in split_identifier(name))


def _restates_names(description: str, names: frozenset[str]) -> bool:
    if _VALUE_SIGN.search(description):
        return False
    words = [match.group(0).lower() for match in WORD_RE.finditer(description)]
    content = [word for word in words if word not in _NAME_FILLER]
    return bool(content) and all(stem(word) in names for word in content)


def _names_part_of_model(description: str, model_words: frozenset[str]) -> bool:
    named = model_words & {stem(match.group(0).lower()) for match in WORD_RE.finditer(description)}
    return bool(named) and named != model_words


def _description_level(model: ast.ClassDef, context: PythonFileContext) -> DiagnosticSeverity:
    return Severity.ERROR if _inert_description_model(model, context) else Severity.WARNING


def _inert_description_model(model: ast.ClassDef, context: PythonFileContext) -> bool:
    if context.dynamic_namespace or not inert_direct_model_body(model, context.imports):
        return False
    provenance = context.static_resource_provenance
    for node in walk_ast(model):
        if isinstance(node, ast.keyword) and node.arg == "json_schema_extra":
            return False
        if not _annotation_provider_proven(node, context, provenance):
            return False
        if isinstance(node, ast.Call) and not provenance.imported(
            node.func, context.imports.resolved_qualified_name(node.func) or "pydantic.Field"
        ):
            return False
    return any(
        provenance.imported(base, context.imports.resolved_qualified_name(base) or "pydantic.BaseModel")
        for base in model.bases
    )


def _annotation_provider_proven(node: ast.AST, context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    if isinstance(node, ast.AnnAssign) and isinstance(node.annotation, ast.Constant):
        return False
    if isinstance(node, ast.Subscript) and context.imports.resolved_qualified_name(node.value) in {
        "typing.Annotated",
        "typing_extensions.Annotated",
    }:
        argument = node.slice.elts[0] if isinstance(node.slice, ast.Tuple) and node.slice.elts else node.slice
        return not isinstance(argument, ast.Constant)
    if isinstance(node, ast.Name | ast.Attribute) and (qualified := context.imports.resolved_qualified_name(node)) in {
        "typing.Literal",
        "typing.Annotated",
        "typing_extensions.Literal",
        "typing_extensions.Annotated",
    }:
        return provenance.imported(node, qualified)
    return True


def _is_direct_model(node: ast.ClassDef, imports: ImportIndex) -> bool:
    return any(imports.resolves(base, sources=_PYDANTIC_BASE_MODEL_SOURCES, symbol="BaseModel") for base in node.bases)


def _local_closed_domains(tree: ast.Module, imports: ImportIndex) -> dict[str, frozenset[str]]:
    domains: dict[str, frozenset[str]] = {}
    for statement in tree.body:
        name = _bound_name(statement)
        if name is None:
            continue
        if isinstance(statement, ast.ClassDef):
            domain = _enum_domain(statement, imports)
        else:
            value = statement.value if isinstance(statement, (ast.Assign, ast.AnnAssign)) else None
            domain = _closed_domain(value, imports, domains) if isinstance(value, ast.expr) else None
        if domain is None:
            domains.pop(name, None)
        else:
            domains[name] = domain
    return domains


def _bound_name(statement: ast.stmt) -> str | None:
    match statement:
        case ast.ClassDef() | ast.FunctionDef() | ast.AsyncFunctionDef():
            return statement.name
        case ast.AnnAssign(target=ast.Name(id=name)) | ast.Assign(targets=[ast.Name(id=name)]):
            return name
        case _:
            return None


def _module_import_index(tree: ast.Module) -> ImportIndex:
    body: list[ast.stmt] = []
    for statement in tree.body:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            body.append(statement)
            continue
        name = _bound_name(statement)
        if name is not None:
            body.append(ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=ast.Constant(None)))
    return ImportIndex.from_tree(ast.Module(body=body, type_ignores=[])).with_shared_models_of(tree)


def _enum_domain(node: ast.ClassDef, imports: ImportIndex) -> frozenset[str] | None:
    if not any(
        imports.resolves(base, sources=_ENUM_SOURCES, symbol=symbol)
        for base in node.bases
        for symbol in ("Enum", "StrEnum")
    ):
        return None
    values: set[str] = set()
    for statement in node.body:
        value = statement.value if isinstance(statement, (ast.Assign, ast.AnnAssign)) else None
        if value is None:
            continue
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            return None
        values.add(value.value)
    return frozenset(values) if values else None


def _closed_domain(
    node: ast.expr | None, imports: ImportIndex, local_domains: Mapping[str, frozenset[str]]
) -> frozenset[str] | None:
    if isinstance(node, ast.Name):
        return local_domains.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _closed_union_domain(node, imports, local_domains)
    if not isinstance(node, ast.Subscript):
        return None
    if imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Literal"):
        return _literal_domain(node)
    if imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Annotated"):
        members = node.slice.elts if isinstance(node.slice, ast.Tuple) else (node.slice,)
        return _closed_domain(members[0], imports, local_domains) if members else None
    return None


def _closed_union_domain(
    node: ast.expr, imports: ImportIndex, local_domains: Mapping[str, frozenset[str]]
) -> frozenset[str] | None:
    values: set[str] = set()
    pending = [node]
    while pending:
        member = pending.pop()
        if isinstance(member, ast.BinOp) and isinstance(member.op, ast.BitOr):
            pending.extend((member.right, member.left))
            continue
        domain = _closed_domain(member, imports, local_domains)
        if domain is None:
            return None
        values.update(domain)
    return frozenset(values)


def _requires_domain(description: str, domain: frozenset[str]) -> bool:
    match = _DOMAIN_CLAUSE.search(description)
    return match is not None and _is_domain_list(match.group("body"), domain)


def _lists_domain(description: str, domain: frozenset[str]) -> bool:
    return len(domain) > 1 and any(
        _is_domain_list(description[match.end() :].rstrip().rstrip(".!"), domain)
        for match in _LISTED_DOMAIN.finditer(description)
    )


def _is_domain_list(body: str, domain: frozenset[str]) -> bool:
    quoted = tuple(item.group("value") for item in _QUOTED_VALUE.finditer(body))
    values = frozenset(quoted) if quoted else frozenset(_IDENTIFIER_VALUE.findall(body))
    if values - ({"and", "or"} - domain) != domain:
        return False
    residue = _QUOTED_VALUE.sub("", body) if quoted else _IDENTIFIER_VALUE.sub("", body)
    residue = re.sub(r"\b(?:and|or)\b|[\s,\[\](){}]", "", residue, flags=re.IGNORECASE)
    return not residue


def _has_custom_schema_hook(model: ast.ClassDef) -> bool:
    return any(
        isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
        and statement.name == "__get_pydantic_json_schema__"
        for statement in model.body
    )


def _has_schema_override(annotation: ast.expr, imports: ImportIndex) -> bool:
    return any(
        isinstance(node, ast.Call)
        and imports.resolves(
            node.func,
            sources=frozenset({"pydantic", "pydantic.json_schema"}),
            symbol="WithJsonSchema",
        )
        for node in walk_ast(annotation)
    )


def _field_calls(statement: ast.AnnAssign, imports: ImportIndex) -> tuple[ast.Call, ...]:
    return tuple(
        call
        for call in _annotated_calls(statement.annotation, statement.value, imports)
        if imports.resolves(call.func, sources=_PYDANTIC_FIELD_SOURCES, symbol="Field")
    )


def _annotated_calls(annotation: ast.expr | None, value: ast.expr | None, imports: ImportIndex) -> tuple[ast.Call, ...]:
    candidates = [] if value is None else [value]
    if isinstance(annotation, ast.Subscript) and imports.resolves(
        annotation.value, sources=_TYPING_SOURCES, symbol="Annotated"
    ):
        members = annotation.slice.elts if isinstance(annotation.slice, ast.Tuple) else (annotation.slice,)
        candidates.extend(members[1:])
    return tuple(candidate for candidate in candidates if isinstance(candidate, ast.Call))


def _literal_domain(node: ast.Subscript) -> frozenset[str] | None:
    members = node.slice.elts if isinstance(node.slice, ast.Tuple) else (node.slice,)
    values: set[str] = set()
    for member in members:
        if not isinstance(member, ast.Constant) or not isinstance(member.value, str):
            return None
        values.add(member.value)
    return frozenset(values)
