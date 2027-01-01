import ast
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
from sarj_python_lint.rules._fastapi import ScopedType, base_model_ancestry, module_alias
from sarj_python_lint.rules._model_scope import (
    SPREAD,
    config_entries,
    field_default,
    field_statements,
    has_default_factory,
    module_config_constants,
    parent_model_nodes,
    parse_annotation,
    pydantic_models,
    union_members,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity
    from sarj_python_lint.rules._fastapi import ScopedClass
    from sarj_python_lint.rules._model_scope import ModelClass


_BODY_METHODS: Final = frozenset({"post", "put", "patch"})
_FASTAPI_SOURCES: Final = frozenset({"fastapi", "fastapi.params"})
_NON_BODY_MARKERS: Final = frozenset({"Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security"})
_BATCH_CONTAINERS: Final = frozenset({"list", "List", "Sequence", "tuple", "Tuple"})
_PATH = "app/routes.py"
_BAD = (
    "from fastapi import APIRouter\nfrom pydantic import BaseModel\n\nrouter = APIRouter()\n\n\n"
    "class UserUpdate(BaseModel):\n    name: str | None = None\n    role: str | None = None\n\n\n"
    '@router.put("/users/{user_id}")\nasync def update_user(user_id: str, body: UserUpdate) -> None: ...\n'
)


def _forbid_extra(source: str) -> str:
    return source.replace("(BaseModel):\n", '(BaseModel):\n    model_config = ConfigDict(extra="forbid")\n').replace(
        "import BaseModel", "import BaseModel, ConfigDict"
    )


_GOOD = _forbid_extra(_BAD)
_IMPORTING_ROUTE = (
    "from fastapi import APIRouter\n\nfrom app.models import UserUpdate\n\nrouter = APIRouter()\n\n\n"
    '@router.put("/users/{user_id}")\nasync def update_user(user_id: str, body: UserUpdate) -> None: ...\n'
)
_IMPORTED_MODEL = (
    "from pydantic import BaseModel\n\n\n"
    "class UserUpdate(BaseModel):\n    name: str | None = None\n    role: str | None = None\n"
)


@final
class NoPermissivePydanticInputConfig(Rule):
    id = "no-permissive-pydantic-input-config"
    code = "SARJ708"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Forbid unknown keys on first-party input models and keep settings and enum fields exact.",
        rationale=(
            "With the default `extra='ignore'`, a misspelt or unsupported key in a request body or LLM tool "
            "argument is dropped and the field's default is used, so the call succeeds and does something else. "
            "`extra='allow'` on settings keeps every unrelated dotenv key on the object; process environment keys are "
            "read only when a field names them. `use_enum_values=True` turns supplied enum values into plain values "
            "while unvalidated defaults stay members. This is about unknown keys, not lax coercion, which the retired "
            "strict-model rule covered."
        ),
        remediation=(
            "Set `model_config = ConfigDict(extra='forbid')` on request bodies and tool-argument models, "
            "`extra='ignore'` on settings, and keep enum members (dump with `mode='json'` at the wire). First check "
            "what deployed callers send, because forbidding makes an unlisted key a 422 or a failed tool call. Where "
            "released apps or third parties send keys you cannot change, keep ignoring them and suppress this rule "
            "with that reason."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Input models are module-level Pydantic models used, in the same module, as the body parameter of "
                "a FastAPI POST, PUT or PATCH route, or as a function-tool schema through "
                "`parameters=Model.model_json_schema()` or `pydantic_function_tool(Model)`. They are reported when "
                "a field has a default and the configuration resolved through same-module bases leaves `extra` "
                "unset or `ignore`."
            ),
            (
                "A route body model imported from another file, or built on an imported base, gets a warning at the "
                "route parameter when no class in its chain sets `extra`. The import must lead to one file of the same "
                "checkout, in this project or a neighbouring project of the workspace. An explicit `extra='ignore'` "
                "there counts as a decision, and an unknown base or unpacked configuration is not judged. Imported "
                "tool-argument models and query parameter models are not checked."
            ),
            (
                "Reports `extra='allow'` on a BaseSettings model and `use_enum_values=True` on any first-party "
                "model. Configuration built from an unpacked mapping is not judged."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "ignored-body-key": RuleExample(
                title="A request body drops unknown keys",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "imported-body-model": RuleExample(
                title="A request body model from another file drops unknown keys",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _IMPORTING_ROUTE, "app/models.py": _IMPORTED_MODEL},
                focus_path=_PATH,
                expected_count=1,
                public=True,
                scenario="imported-model",
            ),
            "imported-strict-body-model": RuleExample(
                title="A request body model from another file rejects unknown keys",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _IMPORTING_ROUTE, "app/models.py": _forbid_extra(_IMPORTED_MODEL)},
                focus_path=_PATH,
                expected_count=0,
                public=True,
                scenario="imported-model",
            ),
            "forbidden-body-key": RuleExample(
                title="A request body rejects unknown keys",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or ("pydantic" not in context.source and "fastapi" not in context.source)
        ):
            return []
        models = pydantic_models(context)
        module_configs = module_config_constants(context.tree)
        inputs = _input_models(context, models)
        findings = [
            *(_config_findings(context.tree, models, module_configs) if "pydantic" in context.source else ()),
            *(
                (
                    model.node,
                    (
                        f"`{name}` parses caller input but drops unknown keys and falls back to defaults; set "
                        "`model_config = ConfigDict(extra='forbid')`. First check what deployed callers send: an "
                        "unlisted key will be rejected."
                    ),
                )
                for name, model in models.items()
                if name in inputs and _ignores_extra(model, models, module_configs)
            ),
        ]
        judged = frozenset(name for name in inputs if _resolved(models[name].node, models))
        warnings = _imported_model_findings(context, context.tree, judged)
        return [
            *self._diagnostics(context, findings, Severity.ERROR),
            *self._diagnostics(context, warnings, Severity.WARNING),
        ]

    def _diagnostics(
        self,
        context: PythonFileContext,
        findings: Iterable[tuple[ast.expr | ast.stmt | ast.arg, str]],
        severity: DiagnosticSeverity,
    ) -> Iterator[Diagnostic]:
        return (
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, message, severity=severity)
            for node, message in findings
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        )


def _config_findings(
    tree: ast.Module,
    models: Mapping[str, ModelClass],
    module_configs: Mapping[str, ast.expr],
) -> Iterator[tuple[ast.expr | ast.stmt, str]]:
    for declaration in tree.body:
        if not isinstance(declaration, ast.ClassDef):
            continue
        model = models.get(declaration.name)
        config = config_entries(declaration, {}, module_configs=module_configs)
        enum_values = config.get("use_enum_values")
        if model is not None and _true(enum_values):
            yield (
                _config_finding_node(declaration, config["use_enum_values"]),
                (
                    f"`{declaration.name}` sets `use_enum_values=True`, which stores enum fields as plain strings; keep "
                    "the members and dump with `mode='json'` at the wire."
                ),
            )
        settings = (model is not None and model.settings) or _settings_config(declaration)
        if settings and _text(config.get("extra")) == "allow":
            yield (
                _config_finding_node(declaration, config["extra"]),
                (
                    f"`{declaration.name}` is settings with `extra='allow'`, so every unrelated dotenv key is kept on "
                    "it; use `extra='ignore'`."
                ),
            )


def _config_finding_node(declaration: ast.ClassDef, value: ast.expr) -> ast.expr | ast.stmt:
    end_line = declaration.end_lineno or declaration.lineno
    return value if declaration.lineno <= value.lineno <= end_line else declaration


def _settings_config(declaration: ast.ClassDef) -> bool:
    return any(
        isinstance(statement, ast.Assign | ast.AnnAssign)
        and isinstance(statement.value, ast.Call)
        and terminal_name(statement.value.func) == "SettingsConfigDict"
        for statement in declaration.body
    )


def _ignores_extra(
    model: ModelClass,
    models: Mapping[str, ModelClass],
    module_configs: Mapping[str, ast.expr],
) -> bool:
    entries = config_entries(model.node, models, module_configs=module_configs)
    if model.settings or SPREAD in entries or not _resolved(model.node, models):
        return False
    return ("extra" not in entries or _text(entries["extra"]) == "ignore") and _defaulted(model.node, models)


def _resolved(model: ast.ClassDef, models: Mapping[str, ModelClass]) -> bool:
    for written_base in model.bases:
        base = written_base.value if isinstance(written_base, ast.Subscript) else written_base
        if not (
            (isinstance(base, ast.Name) and base.id in models)
            or terminal_name(base) in {"BaseModel", "BaseSettings", "Generic"}
        ):
            return False
    return True


def _defaulted(model: ast.ClassDef, models: Mapping[str, ModelClass]) -> bool:
    pending, seen = [model], set[str]()
    while pending:
        current = pending.pop()
        if current.name in seen:
            continue
        seen.add(current.name)
        if any(map(_has_default, field_statements(current))):
            return True
        pending.extend(reversed(tuple(parent_model_nodes(current, models))))
    return False


def _input_models(context: PythonFileContext, models: Mapping[str, ModelClass]) -> frozenset[str]:
    bodies = (node.id for _, node in _route_bodies(context) if isinstance(node, ast.Name))
    return frozenset(name for name in (*bodies, *_tool_schemas(context)) if name in models)


def _imported_model_findings(
    context: PythonFileContext, tree: ast.Module, judged: frozenset[str]
) -> Iterator[tuple[ast.arg, str]]:
    seen = set(judged)
    modules: dict[Path, ast.Module | None] = {}
    for parameter, node in _route_bodies(context):
        name = ast.unparse(node)
        if name in seen:
            continue
        seen.add(name)
        if _leaves_extra_unset(base_model_ancestry(ScopedType(context.path, tree, node), modules)):
            yield (
                parameter,
                (
                    f"`{name}` parses this request body but drops unknown keys and falls back to defaults; set "
                    "`model_config = ConfigDict(extra='forbid')` on the model. First check what deployed callers "
                    "send: an unlisted key will be rejected."
                ),
            )


def _leaves_extra_unset(ancestry: tuple[ScopedClass, ...]) -> bool:
    entries: set[str] = set()
    fields: dict[str, ast.AnnAssign] = {}
    for declared in ancestry:
        if _inherits_configuration(declared.node):
            return False
        entries.update(config_entries(declared.node, {}, module_configs=module_config_constants(declared.tree)))
        for field in field_statements(declared.node):
            fields.setdefault(ast.unparse(field.target), field)
    return entries.isdisjoint({"extra", SPREAD}) and any(map(_has_default, fields.values()))


def _inherits_configuration(model: ast.ClassDef) -> bool:
    return any(keyword.arg is None for keyword in model.keywords) or any(
        isinstance(statement, ast.ClassDef) and statement.name == "Config" and statement.bases
        for statement in model.body
    )


def _has_default(field: ast.AnnAssign) -> bool:
    return field.value is not None and (field_default(field.value) is not None or has_default_factory(field.value))


def _route_bodies(context: PythonFileContext) -> Iterator[tuple[ast.arg, ast.Name | ast.Attribute]]:
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if not any(route.method in _BODY_METHODS for route in context.fastapi.routes(function)):
            continue
        positional = [*function.args.posonlyargs, *function.args.args]
        defaults = (None,) * (len(positional) - len(function.args.defaults)) + tuple(function.args.defaults)
        for argument, default in (
            *zip(positional, defaults, strict=True),
            *zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True),
        ):
            if default is not None and _is_non_body_marker(default, context):
                continue
            if argument.annotation is not None:
                yield from ((argument, node) for node in _body_annotations(argument.annotation, context))


def _body_annotations(annotation: ast.expr, context: PythonFileContext) -> Iterator[ast.Name | ast.Attribute]:
    pending: list[ast.expr] = [annotation]
    while pending:
        current = parse_annotation(pending.pop())
        match current:
            case ast.Name() | ast.Attribute():
                yield current
            case ast.BinOp(op=ast.BitOr()):
                pending.extend(union_members(current))
            case ast.Subscript(value=wrapper, slice=inner):
                pending.extend(_unwrap_body_subscript(current, wrapper, inner, context))
            case _:
                continue


def _unwrap_body_subscript(
    node: ast.Subscript, wrapper: ast.expr, inner: ast.expr, context: PythonFileContext
) -> tuple[ast.expr, ...]:
    name = terminal_name(wrapper)
    if name in {"Optional", "Union"}:
        return tuple(union_members(node))
    if name == "Annotated":
        match inner:
            case ast.Tuple(elts=[target, *metadata]) if not any(
                _is_non_body_marker(item, context) for item in metadata
            ):
                return (target,)
            case _:
                return ()
    if name in _BATCH_CONTAINERS:
        match inner:
            case ast.Tuple(elts=[element, ast.Constant(value=tail)]) if tail is Ellipsis:
                return (element,)
            case ast.Tuple():
                return ()
            case _:
                return (inner,)
    return ()


def _is_non_body_marker(node: ast.expr, context: PythonFileContext) -> bool:
    if isinstance(node, ast.Name):
        node = module_alias(context.fastapi.tree, node.id) or node
    if not isinstance(node, ast.Call):
        return False
    return (
        terminal_name(node.func) in _NON_BODY_MARKERS
        or context.imports.resolved_symbol(node.func, sources=_FASTAPI_SOURCES) in _NON_BODY_MARKERS
    )


def _tool_schemas(context: PythonFileContext) -> Iterator[str]:
    for call in context.nodes(ast.Call):
        if terminal_name(call.func) == "pydantic_function_tool":
            yield from _pydantic_function_tool_models(call)
            continue
        for keyword in call.keywords:
            match keyword:
                case ast.keyword(
                    arg="parameters",
                    value=ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="model_json_schema")),
                ):
                    yield name
                case _:
                    continue


def _pydantic_function_tool_models(call: ast.Call) -> Iterator[str]:
    match call.args:
        case [ast.Name(id=name), *_]:
            yield name
            return
        case _:
            pass
    for keyword in call.keywords:
        match keyword:
            case ast.keyword(arg="model", value=ast.Name(id=name)):
                yield name
            case _:
                continue


def _text(node: ast.expr | None) -> str | None:
    match node:
        case ast.Constant(value=str() as value):
            return value
        case ast.Attribute(value=owner, attr=attr) if terminal_name(owner) == "Extra":
            return attr
        case _:
            return None


def _true(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True
