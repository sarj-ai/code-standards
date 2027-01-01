from __future__ import annotations

import ast
from dataclasses import dataclass
from enum import Enum, auto
from io import StringIO
import tokenize
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint._secret_names import is_secret_name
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
    TextEdit,
)
from sarj_python_lint.rules._ast_index import nodes, walk as walk_ast
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._model_scope import module_config_constants
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._pydantic_field_contract import (
    FIELD_SOURCES,
    MODEL_SOURCES,
    SETTINGS_SOURCES,
    TYPING_SOURCES,
    model_namespace_hazards,
)
from sarj_python_lint.rules._value_models import stable_native


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
    from sarj_python_lint.rules._imports import ImportIndex


_FLAG = "hide_input_in_errors"
_CONFIG_SOURCES = frozenset({"pydantic", "pydantic.config"})
_SECRET_SOURCES = frozenset({"pydantic", "pydantic.types"})
_SECRET_TYPES = frozenset({"SecretStr", "SecretBytes"})
_TEXT_TYPES = frozenset({"str", "bytes"})
_PYDANTIC_TEXT_TYPES = frozenset(
    {
        "AmqpDsn",
        "AnyHttpUrl",
        "AnyUrl",
        "ClickHouseDsn",
        "CockroachDsn",
        "HttpUrl",
        "KafkaDsn",
        "MariaDBDsn",
        "MongoDsn",
        "MySQLDsn",
        "NatsDsn",
        "PostgresDsn",
        "RedisDsn",
        "SnowflakeDsn",
        "StrictBytes",
        "StrictStr",
    }
)
_DICT_MUTATION_METHODS = frozenset({"clear", "pop", "popitem", "setdefault", "update"})
_ALIAS_KEYWORDS = frozenset({"alias", "validation_alias"})
_NEUTRAL_BASES = ((MODEL_SOURCES, "BaseModel"), (TYPING_SOURCES, "Generic"), (frozenset({"abc"}), "ABC"))
_IMPORTS = "from pydantic import SecretStr\nfrom pydantic_settings import BaseSettings, SettingsConfigDict\n"


_OPEN_DELIMITERS = frozenset({"(", "[", "{"})
_CLOSE_DELIMITERS = frozenset({")", "]", "}"})
_MIN_DOCSTRING_BODY_LEN = 2


class _Flag(Enum):
    UNSET = auto()
    HIDDEN = auto()
    SHOWN = auto()


@dataclass(frozen=True, slots=True)
class _SettingsFacts:
    settings: bool
    flag: _Flag
    exposed: frozenset[str]
    own_flag: _Flag = _Flag.UNSET

    @property
    def reported(self) -> bool:
        return self.settings and self.flag is not _Flag.HIDDEN and bool(self.exposed)


@dataclass(frozen=True, slots=True)
class _ModelConfigStatus:
    statement: ast.Assign | ast.AnnAssign | None = None
    value: ast.expr | None = None
    ambiguous: bool = False


@dataclass(frozen=True, slots=True)
class _SourceLayout:
    lines: tuple[str, ...]
    header_colon_line: int
    comment_lines: frozenset[int]


_NATIVE_SETTINGS = _SettingsFacts(settings=True, flag=_Flag.UNSET, exposed=frozenset())
_NEUTRAL = _SettingsFacts(settings=False, flag=_Flag.UNSET, exposed=frozenset())


@final
class RequireHiddenSettingsInput(ProjectRule):
    id = "require-hidden-settings-input"
    code = "SARJ575"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Hide validation inputs on settings classes that load secrets.",
        rationale="A pydantic-settings ValidationError echoes the loaded input. One missing required field prints the whole input mapping, including every secret already read from the environment, and SecretStr masks only the validated value, not that raw input.",
        remediation="Set hide_input_in_errors=True in the model_config of this class or of a shared settings base it inherits from.",
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "A field is secret when its annotation is SecretStr or SecretBytes, or when it holds plain str/bytes text and its name or a literal alias/validation_alias passes the shared secret-name vocabulary. Paths, numbers, flags and nested models are references or structure, not credential text, and stay out of scope.",
            "The flag is read the way Pydantic merges configuration: class keywords, then the class's own model_config, then its bases from last to first. Literal ConfigDict, SettingsConfigDict, dict() and dict-literal configurations are read; computed configurations, legacy Config classes, metaclasses, external model_config writes and unresolved bases make the class opaque and silent.",
            "Bases resolve through the project index. Each exposure is reported once, at the first settings class that leaves it visible; subclasses of a reported base stay silent for the inherited fields.",
            "Only module-level classes are inspected. Files with wildcard imports, rebound pydantic or pydantic_settings names, or dynamic namespace access are skipped.",
            "Safe autofixes apply only to non-test, direct BaseSettings subclasses (plus optional neutral bases) without class keywords or an explicit hide_input_in_errors=False: they append hide_input_in_errors=True to a single-line SettingsConfigDict(...) or ConfigDict(...) assignment without **kwargs or interior comments, or insert model_config = SettingsConfigDict(hide_input_in_errors=True) when SettingsConfigDict is already imported at runtime scope before the class.",
        ),
        examples={
            "exposed-secret-settings": RuleExample(
                title="A settings secret is echoed by validation errors",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/settings.py": _IMPORTS
                    + "class Settings(BaseSettings):\n    api_token: SecretStr\n    region: str\n"
                },
                focus_path="app/settings.py",
                expected_count=1,
                public=True,
                fixed_files={
                    "app/settings.py": _IMPORTS
                    + "class Settings(BaseSettings):\n"
                    + "    model_config = SettingsConfigDict(hide_input_in_errors=True)\n"
                    + "    api_token: SecretStr\n    region: str\n"
                },
            ),
            "hidden-secret-settings": RuleExample(
                title="The settings class hides validation inputs",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/settings.py": _IMPORTS
                    + "class Settings(BaseSettings):\n"
                    + "    model_config = SettingsConfigDict(hide_input_in_errors=True)\n"
                    + "    api_token: SecretStr\n    region: str\n"
                },
                focus_path="app/settings.py",
                expected_count=0,
                public=True,
            ),
            "exposed-imported-base": RuleExample(
                scenario="inherited-config",
                title="An imported base leaves its subclass's secret visible",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/__init__.py": "\n",
                    "app/base.py": _IMPORTS
                    + "class SecretSettings(BaseSettings):\n"
                    + "    model_config = SettingsConfigDict(env_prefix='APP_')\n",
                    "app/settings.py": "from app.base import SecretSettings\nclass Settings(SecretSettings):\n    client_secret: str\n",
                },
                focus_path="app/settings.py",
                expected_count=1,
                public=True,
            ),
            "hidden-imported-base": RuleExample(
                scenario="inherited-config",
                title="A subclass inherits the flag from an imported base",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/__init__.py": "\n",
                    "app/base.py": _IMPORTS
                    + "class SecretSettings(BaseSettings):\n"
                    + "    model_config = SettingsConfigDict(hide_input_in_errors=True)\n",
                    "app/settings.py": "from app.base import SecretSettings\nclass Settings(SecretSettings):\n    client_secret: str\n",
                },
                focus_path="app/settings.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated:
            return []
        candidates = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.bases]
        if not candidates or model_namespace_hazards(
            context, include_settings=True, escape_symbols=MODEL_BASES | SETTINGS_BASES
        ):
            return []
        resolver = _SettingsResolver(context)
        unit = resolver.contracts.unit
        if unit is None:
            return []
        imports = resolver.contracts.imports_for(unit)
        findings: list[Diagnostic] = []
        for declaration in candidates:
            model = DeclaredClass(unit, declaration)
            facts = resolver.facts(model)
            if facts is None or not facts.reported or context.suppressions.is_suppressed(declaration.lineno, self.code):
                continue
            fixes = _build_fix(model, facts, imports, context)
            findings.append(_diagnostic(declaration, facts.exposed, context, self.code, fixes))
        return findings


class _SettingsResolver:
    def __init__(self, context: PythonFileContext) -> None:
        self.contracts = DeclaredContracts(context)
        self._facts: dict[ast.ClassDef, _SettingsFacts | None] = {}
        self._external_config: dict[ast.Module, frozenset[str]] = {}
        self._module_configs_cache: dict[ast.Module, Mapping[str, ast.expr]] = {}

    def facts(self, model: DeclaredClass) -> _SettingsFacts | None:
        declaration = model.declaration
        if declaration in self._facts:
            return self._facts[declaration]
        self._facts[declaration] = None
        facts = self._resolve(model)
        self._facts[declaration] = facts
        return facts

    def _resolve(self, model: DeclaredClass) -> _SettingsFacts | None:
        imports = self.contracts.imports_for(model.unit)
        tree = model.unit.tree
        if (
            tree is None
            or not self._plain_declaration(model, imports)
            or (own_flag := _own_flag(model.declaration, imports, self._module_configs(tree))) is None
        ):
            return None
        inherited = self._inherited(model, imports)
        if inherited is None:
            return None
        exposed = set(inherited.exposed)
        semantics = self.contracts.semantics_for(model.unit)
        for name, field in self.contracts.model_fields(model).items():
            if _secret_field(name, field, semantics):
                exposed.add(name)
            else:
                exposed.discard(name)
        flag = inherited.flag if own_flag is _Flag.UNSET else own_flag
        return _SettingsFacts(inherited.settings, flag, frozenset(exposed), own_flag=own_flag)

    def _inherited(self, model: DeclaredClass, imports: ImportIndex) -> _SettingsFacts | None:
        settings = False
        flag = _Flag.UNSET
        exposed: set[str] = set()
        for base in model.declaration.bases:
            facts = self._base_facts(base, model, imports)
            if facts is None:
                return None
            settings = settings or facts.settings
            if facts.flag is not _Flag.UNSET:
                flag = facts.flag
            if not facts.reported:
                exposed |= facts.exposed
        return _SettingsFacts(settings, flag, frozenset(exposed))

    def _base_facts(self, base: ast.expr, model: DeclaredClass, imports: ImportIndex) -> _SettingsFacts | None:
        if stable_native(base, model) and imports.resolves(base, sources=SETTINGS_SOURCES, symbol="BaseSettings"):
            return _NATIVE_SETTINGS
        if _neutral_base(base, model, imports):
            return _NEUTRAL
        parent = self.contracts.class_type(base, model.unit)
        return self.facts(parent) if parent is not None else None

    def _plain_declaration(self, model: DeclaredClass, imports: ImportIndex) -> bool:
        declaration = model.declaration
        tree = model.unit.tree
        return (
            tree is not None
            and not declaration.type_params
            and all(
                imports.resolves(node, sources=TYPING_SOURCES, symbol="final") for node in declaration.decorator_list
            )
            and declaration.name not in self._externally_configured(tree)
        )

    def _externally_configured(self, tree: ast.Module) -> frozenset[str]:
        names = self._external_config.get(tree)
        if names is None:
            names = self._external_config[tree] = frozenset(
                node.value.id
                for node in nodes(tree, ast.Attribute)
                if node.attr == "model_config" and isinstance(node.value, ast.Name)
            )
        return names

    def _module_configs(self, tree: ast.Module) -> Mapping[str, ast.expr]:
        cached = self._module_configs_cache.get(tree)
        if cached is None:
            candidates = module_config_constants(tree)
            mutated = _mutated_config_names(tree, candidates) if candidates else frozenset[str]()
            cached = self._module_configs_cache[tree] = {
                name: expr for name, expr in candidates.items() if name not in mutated
            }
        return cached


def _mutated_config_names(tree: ast.Module, candidates: Mapping[str, ast.expr]) -> frozenset[str]:
    mutated: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.Subscript(value=ast.Name(id=name), ctx=ast.Store() | ast.Del()) if name in candidates:
                mutated.add(name)
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=attr)) if (
                name in candidates and attr in _DICT_MUTATION_METHODS
            ):
                mutated.add(name)
            case _:
                pass
    return frozenset(mutated)


def _own_flag(
    declaration: ast.ClassDef,
    imports: ImportIndex,
    module_configs: Mapping[str, ast.expr],
) -> _Flag | None:
    flag: _Flag | None = _Flag.UNSET
    for statement in declaration.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id="model_config")], value=value)
                | ast.AnnAssign(target=ast.Name(id="model_config"), value=ast.expr() as value)
            ):
                flag = _config_flag(value, imports, module_configs, frozenset())
            case ast.ClassDef(name="Config") | ast.AugAssign(target=ast.Name(id="model_config")):
                return None
            case _:
                continue
        if flag is None:
            return None
    for keyword in declaration.keywords:
        if keyword.arg is None or keyword.arg == "metaclass":
            return None
        if keyword.arg == _FLAG:
            return _literal_flag(keyword.value)
    return flag


def _config_flag(
    value: ast.expr,
    imports: ImportIndex,
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str],
) -> _Flag | None:
    match value:
        case ast.Name(id=name) if name in module_configs and name not in seen:
            return _config_flag(module_configs[name], imports, module_configs, seen | {name})
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            left_flag = _config_flag(left, imports, module_configs, seen)
            right_flag = _config_flag(right, imports, module_configs, seen)
            if left_flag is None or right_flag is None:
                return None
            return left_flag if right_flag is _Flag.UNSET else right_flag
        case ast.Call(func=func, args=[], keywords=keywords) if _config_constructor(func, imports):
            entries = [(keyword.arg, keyword.value) for keyword in keywords]
        case ast.Dict(keys=keys, values=values):
            entries = [(_literal_key(key), item) for key, item in zip(keys, values, strict=True)]
        case _:
            return None
    flag: _Flag | None = _Flag.UNSET
    for key, item in entries:
        if key is None:
            flag = None
        elif key == _FLAG:
            flag = _literal_flag(item)
    return flag


def _literal_key(key: ast.expr | None) -> str | None:
    return key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None


def _literal_flag(value: ast.expr) -> _Flag | None:
    match value:
        case ast.Constant(value=bool() as hidden):
            return _Flag.HIDDEN if hidden else _Flag.SHOWN
        case _:
            return None


def _config_constructor(func: ast.expr, imports: ImportIndex) -> bool:
    return (
        imports.resolves(func, sources=_CONFIG_SOURCES, symbol="ConfigDict")
        or imports.resolves(func, sources=SETTINGS_SOURCES, symbol="SettingsConfigDict")
        or (isinstance(func, ast.Name) and func.id == "dict" and imports.builtin_is_unshadowed("dict"))
    )


def _neutral_base(base: ast.expr, model: DeclaredClass, imports: ImportIndex) -> bool:
    target = base.value if isinstance(base, ast.Subscript) else base
    if isinstance(target, ast.Name) and target.id == "object":
        return imports.builtin_is_unshadowed("object")
    if imports.shares_model_config(target):
        return False
    return stable_native(target, model) and any(
        imports.resolves(target, sources=sources, symbol=symbol) for sources, symbol in _NEUTRAL_BASES
    )


def _secret_field(name: str, field: ast.AnnAssign, semantics: AnnotationSemantics) -> bool:
    imports = semantics.imports
    members = semantics.transparent_members(field.annotation)
    if any(_is_secret_type(member, imports) for member in members):
        return True
    return _text_valued(members, imports) and any(is_secret_name(label) for label in (name, *_aliases(field, imports)))


def _is_secret_type(member: ast.expr, imports: ImportIndex) -> bool:
    if imports.resolved_symbol(member, sources=_SECRET_SOURCES) in _SECRET_TYPES:
        return True
    return isinstance(member, ast.Subscript) and imports.resolves(
        member.value, sources=_SECRET_SOURCES, symbol="Secret"
    )


def _text_valued(members: Sequence[ast.expr], imports: ImportIndex) -> bool:
    values = [member for member in members if not (isinstance(member, ast.Constant) and member.value is None)]
    return bool(values) and all(_is_text_member(member, imports) for member in values)


def _is_text_member(member: ast.expr, imports: ImportIndex) -> bool:
    if isinstance(member, ast.Name) and member.id in _TEXT_TYPES and imports.builtin_is_unshadowed(member.id):
        return True
    return imports.resolved_symbol(member, sources=_SECRET_SOURCES) in _PYDANTIC_TEXT_TYPES


def _aliases(field: ast.AnnAssign, imports: ImportIndex) -> Iterator[str]:
    for node in walk_ast(field):
        if not isinstance(node, ast.Call) or not imports.resolves(node.func, sources=FIELD_SOURCES, symbol="Field"):
            continue
        for keyword in node.keywords:
            if keyword.arg in _ALIAS_KEYWORDS:
                yield from (
                    alias.value
                    for alias in walk_ast(keyword.value)
                    if isinstance(alias, ast.Constant) and isinstance(alias.value, str)
                )


def _build_fix(
    model: DeclaredClass,
    facts: _SettingsFacts,
    imports: ImportIndex,
    context: PythonFileContext,
) -> tuple[Fix, ...]:
    if (
        not _autofix_allowed(model, facts, imports, context)
        or (edit := _config_edit(model.declaration, imports, context)) is None
    ):
        return ()
    return (
        Fix(
            "Set hide_input_in_errors=True in model_config",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (edit,),
        ),
    )


def _autofix_allowed(
    model: DeclaredClass,
    facts: _SettingsFacts,
    imports: ImportIndex,
    context: PythonFileContext,
) -> bool:
    return (
        facts.own_flag is _Flag.UNSET
        and not model.declaration.keywords
        and not is_test_path(context.path)
        and not is_test_support_path(context.path)
        and _is_direct_base_settings(model, imports)
    )


def _is_direct_base_settings(model: DeclaredClass, imports: ImportIndex) -> bool:
    has_base_settings = False
    for base in model.declaration.bases:
        if stable_native(base, model) and imports.resolves(base, sources=SETTINGS_SOURCES, symbol="BaseSettings"):
            has_base_settings = True
        elif not _neutral_base(base, model, imports):
            return False
    return has_base_settings


def _config_edit(declaration: ast.ClassDef, imports: ImportIndex, context: PythonFileContext) -> TextEdit | None:
    status = _find_model_config(declaration)
    if status.ambiguous or (layout := _source_layout(context.source, declaration.lineno)) is None:
        return None
    if status.statement is not None:
        return _existing_config_edit(status.statement, status.value, imports, layout)
    if not _has_runtime_settings_config_dict(declaration, context):
        return None
    return _insert_config_edit(declaration, layout)


def _find_model_config(declaration: ast.ClassDef) -> _ModelConfigStatus:
    found = _ModelConfigStatus()
    for statement in declaration.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id="model_config")], value=value)
                | ast.AnnAssign(target=ast.Name(id="model_config"), value=ast.expr() as value)
            ):
                if found.statement is not None or _references_name(value, "model_config"):
                    return _ModelConfigStatus(ambiguous=True)
                found = _ModelConfigStatus(statement=statement, value=value)
            case _:
                if _references_name(statement, "model_config"):
                    return _ModelConfigStatus(ambiguous=True)
    return found


def _references_name(node: ast.AST, target: str) -> bool:
    return any(isinstance(child, ast.Name) and child.id == target for child in walk_ast(node))


def _source_layout(source: str, class_lineno: int) -> _SourceLayout | None:
    lines = tuple(StringIO(source, newline="").readlines())
    comment_lines: set[int] = set()
    header_colon_line: int | None = None
    depth = 0
    in_header = False
    try:
        tokens = list(tokenize.generate_tokens(StringIO(source, newline="").readline))
    except tokenize.TokenError, IndentationError:
        return None
    for token in tokens:
        if token.type == tokenize.COMMENT:
            comment_lines.add(token.start[0])
            continue
        if header_colon_line is not None:
            continue
        if not in_header and token.start[0] == class_lineno and token.type == tokenize.NAME and token.string == "class":
            in_header = True
            continue
        if not in_header:
            continue
        if token.type == tokenize.OP and token.string in _OPEN_DELIMITERS:
            depth += 1
        elif token.type == tokenize.OP and token.string in _CLOSE_DELIMITERS:
            depth = max(0, depth - 1)
        elif token.type == tokenize.OP and token.string == ":" and depth == 0:
            header_colon_line = token.start[0]
    if header_colon_line is None:
        return None
    return _SourceLayout(lines=lines, header_colon_line=header_colon_line, comment_lines=frozenset(comment_lines))


def _existing_config_edit(
    statement: ast.Assign | ast.AnnAssign,
    value: ast.expr | None,
    imports: ImportIndex,
    layout: _SourceLayout,
) -> TextEdit | None:
    if (
        not isinstance(value, ast.Call)
        or not _is_editable_config_call(value, imports)
        or not _is_single_line_statement(statement, value, layout)
    ):
        return None
    line_bytes = layout.lines[statement.lineno - 1].encode("utf-8")
    if line_bytes[: statement.col_offset].strip(b" \t"):
        return None
    return _call_config_edit(value, line_bytes)


def _is_editable_config_call(call: ast.Call, imports: ImportIndex) -> bool:
    return (
        _is_config_dict_constructor(call.func, imports)
        and not call.args
        and not any(keyword.arg is None or keyword.arg == _FLAG for keyword in call.keywords)
    )


def _is_single_line_statement(
    statement: ast.Assign | ast.AnnAssign,
    call: ast.Call,
    layout: _SourceLayout,
) -> bool:
    return (
        statement.lineno == statement.end_lineno == call.lineno == call.end_lineno
        and layout.header_colon_line < statement.lineno <= len(layout.lines)
        and call.end_col_offset is not None
    )


def _is_config_dict_constructor(func: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(func, sources=_CONFIG_SOURCES, symbol="ConfigDict") or imports.resolves(
        func, sources=SETTINGS_SOURCES, symbol="SettingsConfigDict"
    )


def _call_config_edit(call: ast.Call, line_bytes: bytes) -> TextEdit | None:
    if (
        call.end_lineno is None
        or call.end_col_offset is None
        or call.end_col_offset > len(line_bytes)
        or line_bytes[call.end_col_offset - 1 : call.end_col_offset] != b")"
    ):
        return None
    if not call.keywords:
        func_end = call.func.end_col_offset
        if func_end is None or line_bytes[func_end : call.end_col_offset].strip() != b"()":
            return None
        return TextEdit(
            call.end_lineno,
            call.end_col_offset,
            call.end_lineno,
            call.end_col_offset,
            f"{_FLAG}=True",
        )
    last_kw = call.keywords[-1]
    if last_kw.end_lineno != call.end_lineno or last_kw.end_col_offset is None:
        return None
    between = line_bytes[last_kw.end_col_offset : call.end_col_offset - 1]
    if b"#" in between:
        return None
    if b"," in between:
        prefix = "" if between.endswith(b" ") else " "
        return TextEdit(
            call.end_lineno,
            call.end_col_offset,
            call.end_lineno,
            call.end_col_offset,
            f"{prefix}{_FLAG}=True",
        )
    return TextEdit(
        call.end_lineno,
        last_kw.end_col_offset + 1,
        call.end_lineno,
        last_kw.end_col_offset + 1,
        f", {_FLAG}=True",
    )


def _has_runtime_settings_config_dict(declaration: ast.ClassDef, context: PythonFileContext) -> bool:
    tree = context.tree
    if tree is None:
        return False
    target = context.imports.bindings.get("SettingsConfigDict")
    if target is None or target.module not in SETTINGS_SOURCES or target.symbol != "SettingsConfigDict":
        return False
    return any(
        isinstance(statement, ast.ImportFrom)
        and statement.level == 0
        and statement.module in SETTINGS_SOURCES
        and statement.end_lineno is not None
        and statement.end_lineno < declaration.lineno
        and any(
            alias.name == "SettingsConfigDict" and (alias.asname or alias.name) == "SettingsConfigDict"
            for alias in statement.names
        )
        for statement in tree.body
    )


def _insert_config_edit(declaration: ast.ClassDef, layout: _SourceLayout) -> TextEdit | None:
    body = declaration.body
    if not body:
        return None
    if _is_docstring_statement(body[0]):
        if (
            len(body) < _MIN_DOCSTRING_BODY_LEN
            or body[0].lineno <= layout.header_colon_line
            or body[0].end_lineno is None
        ):
            return None
        prev_end_line = body[0].end_lineno
        anchor = body[1]
    else:
        prev_end_line = layout.header_colon_line
        anchor = body[0]
    insert_line = _statement_start_line(anchor)
    if (
        insert_line <= prev_end_line
        or insert_line - 1 >= len(layout.lines)
        or any(prev_end_line < line < insert_line for line in layout.comment_lines)
    ):
        return None
    indent = _statement_indent(anchor, layout.lines[insert_line - 1])
    newline = _line_ending(layout.lines[layout.header_colon_line - 1])
    if indent is None or newline is None:
        return None
    return TextEdit(
        insert_line,
        1,
        insert_line,
        1,
        f"{indent}model_config = SettingsConfigDict({_FLAG}=True){newline}",
    )


def _is_docstring_statement(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def _statement_start_line(statement: ast.stmt) -> int:
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and statement.decorator_list:
        return statement.decorator_list[0].lineno
    return statement.lineno


def _statement_indent(statement: ast.stmt, line: str) -> str | None:
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and statement.decorator_list:
        indent = line[: len(line) - len(line.lstrip(" \t"))]
        return indent if indent and line[len(indent) :].startswith("@") else None
    prefix = line.encode("utf-8")[: statement.col_offset]
    return prefix.decode("ascii") if prefix and not prefix.strip(b" \t") else None


def _line_ending(line: str) -> str | None:
    if line.endswith("\r\n"):
        return "\r\n"
    if line.endswith("\n"):
        return "\n"
    return None


def _diagnostic(
    declaration: ast.ClassDef,
    exposed: frozenset[str],
    context: PythonFileContext,
    code: str,
    fixes: tuple[Fix, ...],
) -> Diagnostic:
    fields = ", ".join(sorted(exposed))
    return Diagnostic(
        context.path,
        declaration.lineno,
        declaration.col_offset + 1,
        code,
        f"Set hide_input_in_errors=True in the model_config of {declaration.name} or a shared settings base; "
        f"a ValidationError otherwise prints the loaded secret input ({fields}).",
        severity=Severity.ERROR,
        fixes=fixes,
    )
