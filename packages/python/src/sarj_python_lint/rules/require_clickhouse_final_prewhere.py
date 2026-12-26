import ast
from dataclasses import dataclass
import re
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
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sql import strip_sql_noise


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from pydantic import NonNegativeInt

    from sarj_python_lint._file_context import PythonFileContext


_MAX_RESOLVE_DEPTH: Final = 6
_EXACT_CLICKHOUSE_PACKAGES: Final = ("asynch", "aiochclient")
_QUERY_METHODS: Final = frozenset(
    {
        "command",
        "execute",
        "query",
        "query_arrow",
        "query_df",
        "query_row_block_stream",
        "query_with_timeout",
        "raw_query",
        "raw_stream",
        "row_blocks",
    }
)
_MUTATING_DICT_METHODS: Final = frozenset({"clear", "pop", "popitem", "setdefault", "update"})
_SELECT_RE: Final = re.compile(r"\bSELECT\b", re.IGNORECASE)
_WHERE_RE: Final = re.compile(r"\bWHERE\b", re.IGNORECASE)
_PREWHERE_RE: Final = re.compile(r"\bPREWHERE\b", re.IGNORECASE)
_IDENT_RE: Final = r'(?:`[^`]+`|"[^"]+"|[\w.]+)'
_ALIAS_RE: Final = r'(?:`[^`]+`|"[^"]+"|\w+)'
_CLAUSE_KEYWORD_RE: Final = (
    r"AS|WHERE|PREWHERE|ON|USING|JOIN|LEFT|RIGHT|INNER|OUTER|FULL|CROSS|GLOBAL|ANY|ALL|"
    r"ASOF|SEMI|ANTI|ARRAY|SAMPLE|GROUP|ORDER|HAVING|LIMIT|SETTINGS|UNION|FORMAT|WINDOW|QUALIFY|FINAL"
)
_FINAL_CLAUSE_RE: Final = re.compile(
    rf"\b(?:FROM|JOIN)\s+{_IDENT_RE}(?:\s+(?:AS\s+{_ALIAS_RE}|(?!{_CLAUSE_KEYWORD_RE}\b){_ALIAS_RE}))?\s+FINAL\b",
    re.IGNORECASE,
)
_PREWHERE_IF_FINAL_SETTING_RE: Final = re.compile(r"\boptimize_move_to_prewhere_if_final\b", re.IGNORECASE)
_SETTING_KEY: Final = "optimize_move_to_prewhere_if_final"
_FINAL_SETTING_KEY: Final = "final"
_SCOPE_BOUNDARIES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_COMPREHENSIONS: Final = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_PATH: Final = "app/event_store.py"
_MESSAGE: Final = (
    "ClickHouse FINAL query with WHERE omits `optimize_move_to_prewhere_if_final`. "
    "Add `SETTINGS optimize_move_to_prewhere_if_final = 1` (or `settings={'optimize_move_to_prewhere_if_final': 1}`) "
    "so ClickHouse moves sorting-key predicates to PREWHERE without reading non-key columns for skipped rows, "
    "or set it to `0` explicitly."
)
_EX_BAD: Final = """\
from clickhouse_connect.driver.asyncclient import AsyncClient


async def count_events(client: AsyncClient, tenant_id: str) -> object:
    return await client.query(
        "SELECT count() FROM events FINAL WHERE tenant_id = {tenant_id:UUID}",
        parameters={"tenant_id": tenant_id},
    )
"""
_EX_GOOD_SQL: Final = """\
from clickhouse_connect.driver.asyncclient import AsyncClient


async def count_events(client: AsyncClient, tenant_id: str) -> object:
    return await client.query(
        "SELECT count() FROM events FINAL WHERE tenant_id = {tenant_id:UUID} "
        "SETTINGS optimize_move_to_prewhere_if_final = 1",
        parameters={"tenant_id": tenant_id},
    )
"""
_EX_GOOD_DICT: Final = """\
from clickhouse_connect.driver.asyncclient import AsyncClient


async def count_events(client: AsyncClient, tenant_id: str) -> object:
    return await client.query(
        "SELECT count() FROM events FINAL WHERE tenant_id = {tenant_id:UUID}",
        parameters={"tenant_id": tenant_id},
        settings={"optimize_move_to_prewhere_if_final": 1},
    )
"""
_EX_GOOD_OPTOUT: Final = """\
from clickhouse_connect.driver.asyncclient import AsyncClient


async def search_records(client: AsyncClient, title: str) -> object:
    return await client.query(
        "SELECT id FROM records FINAL WHERE title = {title:String} "
        "SETTINGS optimize_move_to_prewhere_if_final = 0",
        parameters={"title": title},
    )
"""
_EX_GOOD_UNFILTERED: Final = """\
from clickhouse_connect.driver.asyncclient import AsyncClient


async def count_all(client: AsyncClient) -> object:
    return await client.query("SELECT count() FROM events FINAL")
"""
_EX_GOOD_PREWHERE: Final = """\
from clickhouse_connect.driver.asyncclient import AsyncClient


async def count_events(client: AsyncClient, tenant_id: str) -> object:
    return await client.query(
        "SELECT count() FROM events FINAL PREWHERE tenant_id = {tenant_id:UUID} WHERE is_deleted = 0",
        parameters={"tenant_id": tenant_id},
    )
"""
_EX_GOOD_FRAGMENT: Final = """\
from clickhouse_connect.driver.asyncclient import AsyncClient


_ACTIVE_REVIEWS = "SELECT item_id FROM reviews FINAL WHERE is_deleted = 0"
"""


@dataclass(frozen=True, slots=True)
class _ExtractedSql:
    text: str
    positional_index: NonNegativeInt | None


@final
class RequireClickhouseFinalPrewhere(Rule):
    id = "require-clickhouse-final-prewhere"
    code = "SARJ823"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Set optimize_move_to_prewhere_if_final on filtered ClickHouse FINAL queries.",
        rationale=(
            "ClickHouse defaults `optimize_move_to_prewhere_if_final` to `0`, so queries that read a "
            "ReplacingMergeTree table with `FINAL` and a `WHERE` filter read wide non-key columns before "
            "filtering by the sorting key. Enabling `optimize_move_to_prewhere_if_final = 1` moves only "
            "sorting-key predicates to `PREWHERE`, cutting bytes read while preserving deduplication semantics."
        ),
        remediation=(
            "Add `SETTINGS optimize_move_to_prewhere_if_final = 1` to the ClickHouse query (or pass "
            "`settings={'optimize_move_to_prewhere_if_final': 1}` to the client). Set it to `0` explicitly "
            "when prewhere optimization must remain disabled for that query."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks non-test Python modules that import ClickHouse libraries or helpers (`clickhouse*`, "
                "`asynch`, or `aiochclient`) and inspect query calls (`query`, `query_with_timeout`, "
                "`row_blocks`, `query_row_block_stream`, `query_df`, `query_arrow`, `raw_query`, "
                "`raw_stream`, `execute`, `command`)."
            ),
            (
                "Only reports executed queries that contain `SELECT`, `WHERE`, and either `FROM`/`JOIN ... FINAL` "
                "or `settings={'final': 1}` without `PREWHERE` or an explicit `optimize_move_to_prewhere_if_final` "
                "setting. Subquery fragments that are not passed directly to a query call stay silent."
            ),
            (
                "Bindings that are reassigned or mutated in scope, calls with `**kwargs` or positional "
                "`settings`, and dynamic `settings` values or non-literal dict keys stay silent to avoid false "
                "positives."
            ),
        ),
        examples={
            "rejects-antipattern": RuleExample(
                title="Reject filtered ClickHouse FINAL query without optimize_move_to_prewhere_if_final",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _EX_BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "accepts-alternative": RuleExample(
                title="Accept filtered ClickHouse FINAL query with SETTINGS optimize_move_to_prewhere_if_final = 1",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _EX_GOOD_SQL},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "accepts-settings-dict": RuleExample(
                title="Accept optimize_move_to_prewhere_if_final passed in Python settings dict",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _EX_GOOD_DICT},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
            "accepts-explicit-opt-out": RuleExample(
                title="Accept explicit opt-out optimize_move_to_prewhere_if_final = 0",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _EX_GOOD_OPTOUT},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
            "accepts-unfiltered-final": RuleExample(
                title="Accept FINAL query without WHERE clause",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _EX_GOOD_UNFILTERED},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
            "accepts-explicit-prewhere": RuleExample(
                title="Accept FINAL query with explicit PREWHERE clause",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _EX_GOOD_PREWHERE},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
            "accepts-subquery-fragment": RuleExample(
                title="Accept unexecuted subquery fragment constant",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _EX_GOOD_FRAGMENT},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None or is_test_path(context.path) or not _imports_clickhouse(context):
            return []
        module_bindings = _collect_scope_bindings(context.tree.body)
        diagnostics: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            if _callee_name(call) not in _QUERY_METHODS:
                continue
            bindings = _scope_bindings(call, context, module_bindings)
            if (extracted := _extract_call_sql(call, bindings)) is None:
                continue
            if _should_report(
                call, extracted.text, extracted.positional_index, bindings
            ) and not context.suppressions.is_suppressed(call.lineno, self.code):
                diagnostics.append(
                    Diagnostic(
                        context.path,
                        call.lineno,
                        call.col_offset + 1,
                        self.code,
                        _MESSAGE,
                        severity=Severity.WARNING,
                    )
                )
        return diagnostics


def _imports_clickhouse(context: PythonFileContext) -> bool:
    return any(_is_clickhouse_import(node) for node in context.nodes(ast.Import, ast.ImportFrom))


def _is_clickhouse_import(node: ast.Import | ast.ImportFrom) -> bool:
    match node:
        case ast.Import(names=aliases):
            return any(_is_clickhouse_module(alias.name) for alias in aliases)
        case ast.ImportFrom(module=module, names=aliases):
            return (module is not None and _is_clickhouse_module(module)) or any(
                "clickhouse" in alias.name.lower() for alias in aliases
            )


def _is_clickhouse_module(name: str) -> bool:
    lowered = name.lower()
    return "clickhouse" in lowered or any(
        lowered == pkg or lowered.startswith(f"{pkg}.") for pkg in _EXACT_CLICKHOUSE_PACKAGES
    )


def _callee_name(call: ast.Call) -> str | None:
    match call.func:
        case ast.Name(id=name):
            return name
        case ast.Attribute(attr=attr):
            return attr
        case _:
            return None


def _scope_bindings(
    call: ast.Call, context: PythonFileContext, module_bindings: Mapping[str, ast.expr | None]
) -> dict[str, ast.expr | None]:
    enclosing_scopes: list[ast.AST] = []
    parent: ast.AST | None = context.parents.get(call)
    while parent is not None:
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, *_COMPREHENSIONS)):
            enclosing_scopes.append(parent)
        parent = context.parents.get(parent)
    merged: dict[str, ast.expr | None] = dict(module_bindings)
    for scope in reversed(enclosing_scopes):
        merged.update(_collect_inner_scope_bindings(scope))
    return merged


def _collect_inner_scope_bindings(scope: ast.AST) -> dict[str, ast.expr | None]:
    match scope:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            bindings = _collect_scope_bindings(scope.body)
            _invalidate_arguments(bindings, scope.args)
            return bindings
        case ast.Lambda(args=args):
            bindings: dict[str, ast.expr | None] = {}
            _invalidate_arguments(bindings, args)
            return bindings
        case (
            ast.ListComp(generators=gens)
            | ast.SetComp(generators=gens)
            | ast.DictComp(generators=gens)
            | ast.GeneratorExp(generators=gens)
        ):
            bindings = {}
            for gen in gens:
                _invalidate_target(bindings, gen.target)
            return bindings
        case _:
            return {}


def _invalidate_arguments(bindings: dict[str, ast.expr | None], args: ast.arguments) -> None:
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        bindings[arg.arg] = None
    if args.vararg is not None:
        bindings[args.vararg.arg] = None
    if args.kwarg is not None:
        bindings[args.kwarg.arg] = None


def _collect_scope_bindings(statements: Sequence[ast.stmt]) -> dict[str, ast.expr | None]:
    bindings: dict[str, ast.expr | None] = {}
    stack: list[ast.AST] = list(statements)
    while stack:
        node = stack.pop()
        if isinstance(node, _SCOPE_BOUNDARIES):
            _invalidate_scope_name(bindings, node)
            continue
        _record_scope_node(bindings, node)
        stack.extend(child_nodes(node))
    return bindings


def _invalidate_scope_name(bindings: dict[str, ast.expr | None], node: ast.AST) -> None:
    match node:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            bindings[name] = None
        case _:
            pass


def _record_scope_node(bindings: dict[str, ast.expr | None], node: ast.AST) -> None:
    match node:
        case ast.Assign(targets=[ast.Name(id=name)], value=value):
            bindings[name] = None if name in bindings else value
        case ast.Assign(targets=targets):
            for target in targets:
                _invalidate_target(bindings, target)
        case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None:
            bindings[name] = None if name in bindings else value
        case ast.AnnAssign(target=target):
            _invalidate_target(bindings, target)
        case ast.AugAssign(target=target) | ast.NamedExpr(target=target):
            _invalidate_target(bindings, target)
        case ast.For(target=target) | ast.AsyncFor(target=target):
            _invalidate_target(bindings, target)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    _invalidate_target(bindings, item.optional_vars)
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=attr)) if attr in _MUTATING_DICT_METHODS:
            bindings[name] = None
        case _:
            pass


def _invalidate_target(bindings: dict[str, ast.expr | None], target: ast.AST) -> None:
    match target:
        case ast.Name(id=name):
            bindings[name] = None
        case ast.Subscript(value=ast.Name(id=name)):
            bindings[name] = None
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            for elt in elts:
                _invalidate_target(bindings, elt)
        case _:
            pass


def _extract_call_sql(call: ast.Call, bindings: Mapping[str, ast.expr | None]) -> _ExtractedSql | None:
    for kw in call.keywords:
        if kw.arg in {"query", "sql"}:
            recovered = _recover_text(kw.value, bindings, 0)
            if recovered is not None and _SELECT_RE.search(recovered):
                return _ExtractedSql(text=recovered, positional_index=None)
    for index, arg in enumerate(call.args[:2]):
        recovered = _recover_text(arg, bindings, 0)
        if recovered is not None and _SELECT_RE.search(recovered):
            return _ExtractedSql(text=recovered, positional_index=index)
    return None


def _recover_text(node: ast.expr, bindings: Mapping[str, ast.expr | None], depth: int) -> str | None:
    if depth > _MAX_RESOLVE_DEPTH:
        return None
    match node:
        case ast.Constant(value=str() as text):
            return text
        case ast.Name(id=name):
            return _recover_text(bound, bindings, depth + 1) if (bound := bindings.get(name)) is not None else None
        case ast.JoinedStr(values=values) | ast.TemplateStr(values=values):
            return _recover_parts(values, bindings, depth + 1, "")
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            left_text = _recover_text(left, bindings, depth + 1)
            right_text = _recover_text(right, bindings, depth + 1)
            return None if left_text is None or right_text is None else left_text + right_text
        case ast.Call() as call:
            return _recover_call_text(call, bindings, depth + 1)
        case _:
            return None


def _recover_parts(
    values: Sequence[ast.expr], bindings: Mapping[str, ast.expr | None], depth: int, separator: str
) -> str | None:
    pieces: list[str] = []
    for item in values:
        match item:
            case ast.Constant(value=str() as text):
                pieces.append(text)
            case ast.FormattedValue(value=expr) | ast.Interpolation(value=expr):
                resolved = _recover_text(expr, bindings, depth)
                pieces.append(resolved if resolved is not None else "__hole__")
            case _:
                if (resolved := _recover_text(item, bindings, depth)) is not None:
                    pieces.append(resolved)
    return separator.join(pieces) if pieces else None


def _recover_call_text(call: ast.Call, bindings: Mapping[str, ast.expr | None], depth: int) -> str | None:
    match call.func:
        case ast.Name(id="SQL") if call.args:
            return _recover_text(call.args[0], bindings, depth)
        case ast.Attribute(value=target, attr="as_string" | "strip" | "lstrip" | "rstrip"):
            return _recover_text(target, bindings, depth)
        case ast.Attribute(value=target, attr="format"):
            base = _recover_text(target, bindings, depth)
            extras = [_recover_text(arg, bindings, depth) for arg in call.args]
            extras.extend(_recover_text(kw.value, bindings, depth) for kw in call.keywords)
            return _join_optional((base, *extras), " ")
        case ast.Attribute(value=target, attr="replace") if not call.keywords:
            match call.args:
                case [old_expr, new_expr]:
                    return _recover_replace(target, old_expr, new_expr, bindings, depth)
                case _:
                    return None
        case ast.Attribute(value=target, attr="join") if len(call.args) == 1:
            sep = _recover_text(target, bindings, depth) or " "
            match call.args[0]:
                case ast.Tuple(elts=elts) | ast.List(elts=elts):
                    return _join_optional([_recover_text(elt, bindings, depth) for elt in elts], sep)
                case _:
                    return None
        case _:
            return None


def _recover_replace(
    target: ast.expr,
    old_expr: ast.expr,
    new_expr: ast.expr,
    bindings: Mapping[str, ast.expr | None],
    depth: int,
) -> str | None:
    base = _recover_text(target, bindings, depth)
    old = _recover_text(old_expr, bindings, depth)
    new = _recover_text(new_expr, bindings, depth)
    if base is None or old is None or new is None:
        return None
    return base.replace(old, new)


def _join_optional(parts: Sequence[str | None], separator: str) -> str | None:
    present = [part for part in parts if part]
    return separator.join(present) if present else None


def _should_report(
    call: ast.Call,
    sql_text: str,
    sql_pos_index: int | None,
    bindings: Mapping[str, ast.expr | None],
) -> bool:
    if any(kw.arg is None for kw in call.keywords) or any(isinstance(arg, ast.Starred) for arg in call.args):
        return False
    cleaned = strip_sql_noise(sql_text, mask_double_quotes=False)
    if not _WHERE_RE.search(cleaned) or _PREWHERE_RE.search(cleaned) or _PREWHERE_IF_FINAL_SETTING_RE.search(cleaned):
        return False
    has_sql_final = _FINAL_CLAUSE_RE.search(cleaned) is not None
    if (settings_expr := _settings_keyword(call)) is None:
        if sql_pos_index is not None and len(call.args) > sql_pos_index + 2:
            return False
        return has_sql_final
    if (resolved_settings := _resolve_settings_dict(settings_expr, bindings, 0)) is None or (
        _SETTING_KEY in resolved_settings
    ):
        return False
    return has_sql_final or _is_truthy_final(resolved_settings.get(_FINAL_SETTING_KEY))


def _settings_keyword(call: ast.Call) -> ast.expr | None:
    return next((kw.value for kw in call.keywords if kw.arg == "settings"), None)


def _resolve_settings_dict(
    node: ast.expr, bindings: Mapping[str, ast.expr | None], depth: int
) -> dict[str, ast.expr | None] | None:
    if depth > _MAX_RESOLVE_DEPTH:
        return None
    match node:
        case ast.Constant(value=None):
            return {}
        case ast.Name(id=name):
            return (
                _resolve_settings_dict(bound, bindings, depth + 1)
                if (bound := bindings.get(name)) is not None
                else None
            )
        case ast.Dict() as dict_node:
            return _extract_dict_entries(dict_node, bindings, depth + 1)
        case ast.Call(func=ast.Name(id="dict")) as dict_call:
            return _extract_dict_call_entries(dict_call, bindings, depth + 1)
        case _:
            return None


def _extract_dict_entries(
    node: ast.Dict, bindings: Mapping[str, ast.expr | None], depth: int
) -> dict[str, ast.expr | None] | None:
    entries: dict[str, ast.expr | None] = {}
    for key, value in zip(node.keys, node.values, strict=True):
        match key:
            case ast.Constant(value=str() as key_name):
                entries[key_name] = value
            case None:
                if (unpacked := _resolve_settings_dict(value, bindings, depth)) is None:
                    return None
                entries.update(unpacked)
            case _:
                return None
    return entries


def _extract_dict_call_entries(
    call: ast.Call, bindings: Mapping[str, ast.expr | None], depth: int
) -> dict[str, ast.expr | None] | None:
    entries: dict[str, ast.expr | None] = {}
    if call.args:
        if len(call.args) != 1 or (base := _resolve_settings_dict(call.args[0], bindings, depth)) is None:
            return None
        entries.update(base)
    for kw in call.keywords:
        if kw.arg is None:
            if (unpacked := _resolve_settings_dict(kw.value, bindings, depth)) is None:
                return None
            entries.update(unpacked)
        else:
            entries[kw.arg] = kw.value
    return entries


def _is_truthy_final(value: ast.expr | None) -> bool:
    match value:
        case ast.Constant(value=bool() as flag):
            return flag
        case ast.Constant(value=int() as number):
            return number != 0
        case ast.Constant(value=str() as text):
            return text.strip().lower() in {"1", "true"}
        case _:
            return False
