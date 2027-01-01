import ast
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._model_scope import parse_annotation
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pydantic_field_contract import immutable_module_configs


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_PYDANTIC_VALIDATOR_SOURCES = frozenset({"pydantic", "pydantic.functional_validators"})
_PYDANTIC_BASE_MODEL_SOURCES = frozenset({"pydantic", "pydantic.main"})
_PYDANTIC_CONFIG_SOURCES = frozenset({"pydantic", "pydantic.config"})
_SETTINGS_SOURCES = frozenset({"pydantic_settings", "pydantic_settings.main"})
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})


@final
class NoFrozenAfterValidatorFieldWrite(Rule):
    id = "no-frozen-after-validator-field-write"
    code = "SARJ401"
    documentation = RuleDocumentation(
        summary="Do not assign declared fields in after-validators on frozen Pydantic models.",
        rationale=(
            "Direct field assignment contradicts the model's frozen contract and can fail only when the validator "
            "runs, making construction behavior surprising and brittle."
        ),
        remediation=(
            "Validate without mutation, compute the value before constructing the model, or return an explicitly "
            "updated model when replacement is part of the design."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The rule checks direct public fields on direct Pydantic `BaseModel` subclasses configured with "
                "literal `ConfigDict(frozen=True)`, a literal model_config dictionary, or `frozen=True` as a class argument."
            ),
            (
                "It detects direct assignment, annotated assignment, augmented assignment, and tuple or list "
                "destructuring through the validator's receiver."
            ),
            "Indirect mutation through method calls, `setattr`, or `object.__setattr__` is outside its scope.",
            "Test and generated files are excluded.",
        ),
        examples={
            "after-validator-mutates-frozen-field": RuleExample(
                title="After-validator assigns a frozen model field",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel, ConfigDict, model_validator\n\n"
                    "class Counter(BaseModel):\n"
                    "    model_config = ConfigDict(frozen=True)\n"
                    "    value: int\n\n"
                    '    @model_validator(mode="after")\n'
                    "    def normalize(self):\n"
                    "        self.value = abs(self.value)\n"
                    "        return self\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "after-validator-only-validates-frozen-field": RuleExample(
                title="Before-validator normalizes the input value",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel, ConfigDict, field_validator\n\n"
                    "class Counter(BaseModel):\n"
                    "    model_config = ConfigDict(frozen=True)\n"
                    "    value: int\n\n"
                    '    @field_validator("value", mode="before")\n'
                    "    @classmethod\n"
                    "    def normalize(cls, value: int) -> int:\n"
                    "        return abs(value)\n"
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
        if is_test_path(path) or context.generated or context.tree is None:
            return []
        imports = context.imports
        module_configs = immutable_module_configs(context)
        diagnostics: list[Diagnostic] = []

        def collect_validator_writes(class_node: ast.ClassDef, fields: frozenset[str]) -> None:
            for statement in class_node.body:
                if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                receiver = _after_validator_receiver(statement, imports)
                if receiver is None:
                    continue
                diagnostics.extend(
                    Diagnostic(
                        path=path,
                        line=target.lineno,
                        col=target.col_offset + 1,
                        code=self.code,
                        message=(
                            f"Frozen model `{class_node.name}` assigns declared field `{target.attr}` in an "
                            "after-validator; validate without mutation or compute the value before freezing."
                        ),
                    )
                    for target in _declared_field_writes(statement, receiver, fields)
                )

        for class_node in context.nodes(ast.ClassDef):
            if not _is_frozen_direct_model(class_node, imports, module_configs):
                continue
            fields = _direct_public_fields(class_node, imports)
            if not fields:
                continue
            collect_validator_writes(class_node, fields)
        return diagnostics


def _is_frozen_direct_model(node: ast.ClassDef, imports: ImportIndex, module_configs: Mapping[str, ast.expr]) -> bool:
    if not _is_direct_model_bases(node.bases, imports):
        return False
    configs: list[ast.expr] = []
    for statement in node.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id="model_config")]) | ast.AnnAssign(target=ast.Name(id="model_config")):
                if isinstance(statement.value, ast.expr):
                    configs.append(statement.value)
            case _:
                pass
    if len(configs) > 1:
        return False
    configs = configs or _shared_configs(node, imports)
    values = {
        value
        for keyword in node.keywords
        if keyword.arg == "frozen"
        if (value := _literal_bool(keyword.value)) is not None
    }
    if configs and (value := _model_config_frozen(configs[0], imports, module_configs, frozenset())) is not None:
        values.add(value)
    return values == {True}


def _shared_configs(node: ast.ClassDef, imports: ImportIndex) -> list[ast.expr]:
    return [
        imports.shared_model_configs[base.id]
        for base in node.bases
        if isinstance(base, ast.Name) and base.id in imports.shared_model_configs
    ]


def _is_direct_model_bases(bases: Sequence[ast.expr], imports: ImportIndex) -> bool:
    has_model = False
    for base in bases:
        if imports.resolves(base, sources=_PYDANTIC_BASE_MODEL_SOURCES, symbol="BaseModel") or imports.resolves(
            base, sources=_SETTINGS_SOURCES, symbol="BaseSettings"
        ):
            has_model = True
        elif (
            isinstance(base, ast.Subscript) and imports.resolves(base.value, sources=_TYPING_SOURCES, symbol="Generic")
        ) or imports.resolves(base, sources=_TYPING_SOURCES, symbol="Generic"):
            continue
        else:
            return False
    return has_model


def _model_config_frozen(
    node: ast.expr,
    imports: ImportIndex,
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str],
) -> bool | None:
    match node:
        case ast.Name(id=name) if name in module_configs and name not in seen:
            return _model_config_frozen(module_configs[name], imports, module_configs, seen | {name})
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            right_val = _model_config_frozen(right, imports, module_configs, seen)
            return right_val if right_val is not None else _model_config_frozen(left, imports, module_configs, seen)
        case ast.Call() if _is_config_dict_call(node.func, imports):
            return _call_frozen_value(node.keywords, imports, module_configs, seen)
        case ast.Dict():
            return _dictionary_frozen_value(node, imports, module_configs, seen)
        case _:
            pass
    return None


def _is_config_dict_call(func: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(func, sources=_PYDANTIC_CONFIG_SOURCES, symbol="ConfigDict") or imports.resolves(
        func, sources=_SETTINGS_SOURCES, symbol="SettingsConfigDict"
    )


def _call_frozen_value(
    keywords: Sequence[ast.keyword],
    imports: ImportIndex,
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str],
) -> bool | None:
    frozen: bool | None = None
    for keyword in keywords:
        match keyword.arg:
            case "frozen":
                if (value := _literal_bool(keyword.value)) is None:
                    return None
                frozen = value
            case None:
                spread = _model_config_frozen(keyword.value, imports, module_configs, seen)
                if spread is not None:
                    frozen = spread
                elif not _is_known_non_frozen_config(keyword.value, imports, module_configs, seen):
                    frozen = None
            case _:
                pass
    return frozen


def _is_known_non_frozen_config(
    node: ast.expr,
    imports: ImportIndex,
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str],
) -> bool:
    match node:
        case ast.Name(id=name) if name in module_configs and name not in seen:
            return _is_known_non_frozen_config(module_configs[name], imports, module_configs, seen | {name})
        case ast.Call(args=[], keywords=keywords) if _is_config_dict_call(node.func, imports):
            return all(keyword.arg is not None and keyword.arg != "frozen" for keyword in keywords)
        case ast.Dict(keys=keys):
            return all(
                isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value != "frozen" for key in keys
            )
        case _:
            return False


def _literal_bool(node: ast.expr) -> bool | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, bool) else None


def _direct_public_fields(node: ast.ClassDef, imports: ImportIndex) -> frozenset[str]:
    fields: set[str] = set()
    for statement in node.body:
        if not isinstance(statement, ast.AnnAssign) or not isinstance(statement.target, ast.Name):
            continue
        name = statement.target.id
        if name.startswith("_") or name == "model_config" or _is_class_only_annotation(statement.annotation, imports):
            continue
        fields.add(name)
    return frozenset(fields)


def _is_class_only_annotation(node: ast.expr, imports: ImportIndex) -> bool:
    current = parse_annotation(node)
    while isinstance(current, ast.Subscript) and imports.resolves(
        current.value, sources=_TYPING_SOURCES, symbol="Annotated"
    ):
        current = current.slice.elts[0] if isinstance(current.slice, ast.Tuple) and current.slice.elts else None
    return isinstance(current, ast.Subscript) and any(
        imports.resolves(current.value, sources=_TYPING_SOURCES, symbol=symbol) for symbol in ("ClassVar", "Final")
    )


def _after_validator_receiver(node: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> str | None:
    if any(_decorator_name(decorator) in {"classmethod", "staticmethod"} for decorator in node.decorator_list):
        return None
    is_after = False
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call) or not imports.resolves(
            decorator.func, sources=_PYDANTIC_VALIDATOR_SOURCES, symbol="model_validator"
        ):
            continue
        is_after = is_after or any(
            keyword.arg == "mode" and isinstance(keyword.value, ast.Constant) and keyword.value.value == "after"
            for keyword in decorator.keywords
        )
    if not is_after:
        return None
    positional = (*node.args.posonlyargs, *node.args.args)
    return positional[0].arg if positional else None


def _decorator_name(node: ast.expr) -> str | None:
    target = node.func if isinstance(node, ast.Call) else node
    match target:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return None


def _declared_field_writes(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    receiver: str,
    fields: frozenset[str],
) -> tuple[ast.Attribute, ...]:
    writes: list[ast.Attribute] = []
    stack: list[ast.AST] = list(node.body)
    while stack:
        current = stack.pop()
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        targets: tuple[ast.expr, ...] = ()
        match current:
            case ast.Assign() | ast.Delete():
                targets = tuple(current.targets)
            case ast.AnnAssign() | ast.AugAssign() | ast.For() | ast.AsyncFor():
                targets = (current.target,)
            case ast.With() | ast.AsyncWith():
                targets = tuple(item.optional_vars for item in current.items if item.optional_vars is not None)
            case _:
                pass
        for target in targets:
            writes.extend(_matching_attributes(target, receiver, fields))
        stack.extend(child_nodes(current))
    return tuple(sorted(writes, key=lambda target: (target.lineno, target.col_offset)))


def _matching_attributes(node: ast.expr, receiver: str, fields: frozenset[str]) -> list[ast.Attribute]:
    match node:
        case ast.Attribute() if isinstance(node.value, ast.Name) and node.value.id == receiver and node.attr in fields:
            return [node]
        case ast.Starred(value=inner):
            return _matching_attributes(inner, receiver, fields)
        case ast.Tuple() | ast.List():
            return [match for element in node.elts for match in _matching_attributes(element, receiver, fields)]
        case _:
            pass
    return []


def _dictionary_frozen_value(
    node: ast.Dict,
    imports: ImportIndex,
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str],
) -> bool | None:
    frozen: bool | None = None
    explicit_count = 0
    for key, raw_value in zip(node.keys, node.values, strict=True):
        match key:
            case ast.Constant(value="frozen"):
                if (value := _literal_bool(raw_value)) is None:
                    return None
                explicit_count += 1
                frozen = value
            case None:
                explicit_count = 0
                spread = _model_config_frozen(raw_value, imports, module_configs, seen)
                if spread is not None:
                    frozen = spread
                elif not _is_known_non_frozen_config(raw_value, imports, module_configs, seen):
                    frozen = None
            case _:
                pass
    return frozen if explicit_count <= 1 else None
