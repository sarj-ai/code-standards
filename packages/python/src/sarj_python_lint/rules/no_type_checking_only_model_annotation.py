from __future__ import annotations

import ast
from dataclasses import dataclass
from io import StringIO
import tokenize
from typing import TYPE_CHECKING, Final, Literal, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._local_source import unshadowed_import_namespace
from sarj_python_lint.rules._model_scope import field_statements, parse_annotation, pydantic_models
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_TYPING: Final = frozenset({"typing", "typing_extensions"})
_PYDANTIC_DATACLASS: Final = frozenset({"pydantic.dataclasses.dataclass", "pydantic.dataclasses.dataclasses.dataclass"})
_REBUILD_CALLS: Final = frozenset({"model_rebuild", "update_forward_refs"})
_SAFE_STDLIB_MODULES: Final = frozenset(
    {
        "collections.abc",
        "datetime",
        "decimal",
        "enum",
        "fractions",
        "ipaddress",
        "pathlib",
        "re",
        "typing",
        "uuid",
        "zoneinfo",
    }
)
_MESSAGE = (
    "{owner} annotates `{field}` with {names}, imported only under `TYPE_CHECKING`. Pydantic and FastAPI evaluate "
    "annotations at runtime, so the name is undefined when the model or route is built; import it at runtime."
)
_BAD = (
    "from typing import TYPE_CHECKING\n"
    "from pydantic import BaseModel\n"
    "\n"
    "if TYPE_CHECKING:\n"
    "    from decimal import Decimal\n"
    "\n"
    "\n"
    "class Invoice(BaseModel):\n"
    "    total: Decimal\n"
)
_FIXED = (
    "from pydantic import BaseModel\n\nfrom decimal import Decimal\n\n\nclass Invoice(BaseModel):\n    total: Decimal\n"
)
_GOOD = "from decimal import Decimal\nfrom pydantic import BaseModel\nclass Invoice(BaseModel):\n    total: Decimal\n"


@dataclass(frozen=True, slots=True)
class _Position:
    owner: str
    field: str
    annotation: ast.expr
    statement: ast.stmt


@dataclass(frozen=True, slots=True)
class _LazyImport:
    name: str
    statement: ast.ImportFrom
    block: ast.If


@dataclass(frozen=True, slots=True)
class _SourceLayout:
    lines: tuple[str, ...]
    comment_lines: frozenset[int]


@dataclass(frozen=True, slots=True)
class _FixPlan:
    tree: ast.Module
    layout: _SourceLayout
    imports_by_name: Mapping[str, _LazyImport]
    exported_names: frozenset[str]


@dataclass(frozen=True, slots=True)
class _CleanupOutcome:
    ok: bool
    edit: TextEdit | None = None
    statement_id: int | None = None


@dataclass(frozen=True, slots=True)
class _BuiltFix:
    fix: Fix
    claimed_import_ids: frozenset[int]
    emptied_block: bool


@dataclass(frozen=True, slots=True)
class _BlockGroup:
    block: ast.If
    items: tuple[_LazyImport, ...]


@dataclass(frozen=True, slots=True)
class _GuardRef:
    kind: Literal["from", "import"]
    symbol: str


@dataclass(frozen=True, slots=True)
class _GroupEdits:
    edits: tuple[TextEdit, ...]
    emptied: bool


@final
class NoTypeCheckingOnlyModelAnnotation(Rule):
    id = "no-type-checking-only-model-annotation"
    code = "SARJ680"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Annotations of Pydantic models and FastAPI routes must not use names imported only under TYPE_CHECKING.",
        rationale=(
            "Pydantic resolves field annotations when a model is built and FastAPI resolves route annotations when a "
            "route is registered. A name imported only under `TYPE_CHECKING` does not exist then, so the model stays "
            "unusable or the import fails, and type checkers and linters that move imports under `TYPE_CHECKING` "
            "hide the problem until the code runs."
        ),
        remediation=(
            "Import the name at runtime, outside the `TYPE_CHECKING` block, for every annotation that a model field "
            "or a route parameter or return type uses."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Names are those imported inside a module-level `if TYPE_CHECKING:` body and not also bound at module "
                "level outside it. Checked scopes are annotated public fields of same-file Pydantic models and "
                "settings (including through same-file bases), Pydantic dataclasses and FastAPI route functions; "
                "a quoted name counts only in a file with `from __future__ import annotations`, because an explicit quoted forward reference is a deliberate deferral that another module may complete."
            ),
            (
                "Standard-library dataclasses are not inspected because their annotations are not evaluated when the "
                "class is created. A route whose decorator passes `response_model` (even None) is not checked for its return annotation, because FastAPI then ignores it. A file with a `model_rebuild` or `update_forward_refs` call abstains for its models, since the name may be "
                "supplied at that call."
            ),
            (
                "Safe autofixes move single-line, single-alias absolute `from <module> import <name>` statements out "
                "of a top-level `if TYPE_CHECKING:` block (without `else`/`elif` or comments) only when `<module>` is "
                "in the pure-stdlib allowlist (`collections.abc`, `datetime`, `decimal`, `enum`, `fractions`, "
                "`ipaddress`, `pathlib`, `re`, `typing`, `uuid`, `zoneinfo`) and is unshadowed in the project; "
                "first-party, third-party, relative, multiline, multi-alias, and plain `import` statements are "
                "reported without a fix. When the moved import was the sole statement in `if TYPE_CHECKING:`, the "
                "block is replaced with the unindented import and an unused single-line `TYPE_CHECKING` import is "
                "deleted or trimmed unless a quoted expression reads it (or the fix bails out if cleanup cannot avoid leaving an unused import)."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "type-checking-only-field-type": RuleExample(
                title="A model field uses a name imported only for type checking",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _BAD},
                focus_path="app/models.py",
                expected_count=1,
                public=True,
                fixed_files={"app/models.py": _FIXED},
            ),
            "runtime-field-type": RuleExample(
                title="The field type is imported at runtime",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/models.py": _GOOD},
                focus_path="app/models.py",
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
            or "TYPE_CHECKING" not in context.symbol_source
        ):
            return []
        lazy = _checking_only_names(context)
        if not lazy:
            return []
        deferred = _has_future_annotations(context)
        positions = tuple(_annotated_positions(context))
        used_by_position = tuple(sorted(_used_names(pos.annotation, deferred=deferred) & lazy) for pos in positions)
        plan = _build_fix_plan(context, lazy, positions, used_by_position)
        claimed_imports: set[int] = set()
        emptied_block = False
        findings: list[Diagnostic] = []
        for position, used in zip(positions, used_by_position, strict=True):
            statement = position.statement
            if not used or context.suppressions.is_suppressed(statement.lineno, self.code):
                continue
            fixes: tuple[Fix, ...] = ()
            if plan is not None:
                built = _build_diagnostic_fix(
                    context,
                    plan,
                    used,
                    claimed_imports=claimed_imports,
                    emptied_block_in_pass=emptied_block,
                )
                if built is not None:
                    fixes = (built.fix,)
                    claimed_imports.update(built.claimed_import_ids)
                    emptied_block = emptied_block or built.emptied_block
            names = ", ".join(f"`{name}`" for name in used)
            findings.append(
                Diagnostic(
                    context.path,
                    statement.lineno,
                    statement.col_offset + 1,
                    self.code,
                    _MESSAGE.format(owner=position.owner, field=position.field, names=names),
                    severity=Severity.ERROR,
                    fixes=fixes,
                )
            )
        return findings


def _checking_only_names(context: PythonFileContext) -> frozenset[str]:
    tree = context.tree
    if tree is None:
        return frozenset()
    lazy: set[str] = set()
    runtime: set[str] = set()
    pending: list[ast.stmt] = list(tree.body)
    while pending:
        statement = pending.pop()
        if isinstance(statement, ast.If) and context.module_imports.resolves(
            statement.test, sources=_TYPING, symbol="TYPE_CHECKING"
        ):
            lazy.update(_import_names(statement.body))
            pending.extend(statement.orelse)
            continue
        runtime.update(_bound_names(statement))
        if isinstance(statement, ast.If | ast.Try | ast.With):
            pending.extend(_nested_blocks(statement))
    return frozenset(lazy - runtime)


def _nested_blocks(statement: ast.If | ast.Try | ast.With) -> Iterator[ast.stmt]:
    yield from statement.body
    match statement:
        case ast.If(orelse=orelse):
            yield from orelse
        case ast.Try(handlers=handlers, orelse=orelse, finalbody=finalbody):
            for handler in handlers:
                yield from handler.body
            yield from orelse
            yield from finalbody
        case _:
            return


def _import_names(statements: Sequence[ast.stmt]) -> Iterator[str]:
    for statement in statements:
        if isinstance(statement, ast.Import | ast.ImportFrom):
            for alias in statement.names:
                if alias.name != "*":
                    yield alias.asname or alias.name.partition(".")[0]


def _bound_names(statement: ast.stmt) -> Iterator[str]:
    match statement:
        case ast.Import(names=names) | ast.ImportFrom(names=names):
            for alias in names:
                yield alias.asname or alias.name.partition(".")[0]
        case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            yield name
        case ast.Assign(targets=targets):
            for target in targets:
                yield from (node.id for node in walk_ast(target) if isinstance(node, ast.Name))
        case ast.AnnAssign(target=ast.Name(id=name)):
            yield name
        case _:
            return


def _annotated_positions(context: PythonFileContext) -> Iterator[_Position]:
    models = pydantic_models(context)
    if not _rebuilds_models(context):
        for model in models.values():
            for field in field_statements(model.node):
                yield _Position(f"Model `{model.node.name}`", ast.unparse(field.target), field.annotation, field)
    for node in context.nodes(ast.ClassDef):
        if node.name not in models and _is_pydantic_dataclass(context, node):
            for field in field_statements(node):
                yield _Position(f"Dataclass `{node.name}`", ast.unparse(field.target), field.annotation, field)
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if context.fastapi.routes(function):
            yield from _route_annotations(function, evaluates_return=_fastapi_reads_return_annotation(function))


def _rebuilds_models(context: PythonFileContext) -> bool:
    return any(terminal_name(call.func) in _REBUILD_CALLS for call in context.nodes(ast.Call))


def _fastapi_reads_return_annotation(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return not any(
        isinstance(decorator, ast.Call)
        and any(keyword.arg in {"response_model", None} for keyword in decorator.keywords)
        for decorator in function.decorator_list
    )


def _route_annotations(
    function: ast.FunctionDef | ast.AsyncFunctionDef, *, evaluates_return: bool
) -> Iterator[_Position]:
    owner = f"Route `{function.name}`"
    for argument in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
        if argument.annotation is not None:
            yield _Position(owner, argument.arg, argument.annotation, function)
    if function.returns is not None and evaluates_return:
        yield _Position(owner, "return", function.returns, function)


def _is_pydantic_dataclass(context: PythonFileContext, node: ast.ClassDef) -> bool:
    return any(
        context.module_imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        in _PYDANTIC_DATACLASS
        for decorator in node.decorator_list
    )


def _has_future_annotations(context: PythonFileContext) -> bool:
    return any(
        isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
        and any(a.name == "annotations" for a in node.names)
        for node in (context.tree.body if context.tree is not None else [])
    )


def _used_names(annotation: ast.expr, *, deferred: bool) -> frozenset[str]:
    names: set[str] = set()
    pending: list[ast.AST] = [annotation]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            parsed = parse_annotation(node)
            if deferred and parsed is not None and parsed is not node:
                pending.append(parsed)
            continue
        if isinstance(node, ast.Name):
            names.add(node.id)
        pending.extend(child_nodes(node))
    return frozenset(names)


def _build_fix_plan(
    context: PythonFileContext,
    lazy: frozenset[str],
    positions: Sequence[_Position],
    used_by_position: Sequence[Sequence[str]],
) -> _FixPlan | None:
    tree = context.tree
    if (
        tree is None
        or context.source.startswith("\ufeff")
        or context.has_wildcard_import
        or context.dynamic_namespace
        or (layout := _source_layout(context.source)) is None
    ):
        return None
    earliest_use: dict[str, int] = {}
    for position, used in zip(positions, used_by_position, strict=True):
        for name in used:
            earliest_use[name] = min(earliest_use.get(name, position.statement.lineno), position.statement.lineno)
    if not earliest_use:
        return None
    binding_counts = _type_checking_binding_counts(context, tree)
    candidates: dict[str, _LazyImport] = {}
    for statement in tree.body:
        if not (
            isinstance(statement, ast.If)
            and context.module_imports.resolves(statement.test, sources=_TYPING, symbol="TYPE_CHECKING")
        ):
            continue
        for item in _eligible_block_imports(context, statement, lazy, layout):
            if (
                binding_counts.get(item.name, 0) == 1
                and item.name in earliest_use
                and statement.end_lineno is not None
                and statement.end_lineno < earliest_use[item.name]
            ):
                candidates[item.name] = item
    if not candidates:
        return None
    return _FixPlan(tree=tree, layout=layout, imports_by_name=candidates, exported_names=_exported_names(tree))


def _source_layout(source: str) -> _SourceLayout | None:
    lines = tuple(StringIO(source, newline="").readlines())
    comment_lines: set[int] = set()
    try:
        for token in tokenize.generate_tokens(StringIO(source, newline="").readline):
            if token.type == tokenize.COMMENT:
                comment_lines.add(token.start[0])
    except tokenize.TokenError:
        return None
    return _SourceLayout(lines=lines, comment_lines=frozenset(comment_lines))


def _type_checking_binding_counts(context: PythonFileContext, tree: ast.Module) -> dict[str, int]:
    counts: dict[str, int] = {}
    pending: list[ast.stmt] = list(tree.body)
    while pending:
        statement = pending.pop()
        match statement:
            case ast.If() if context.module_imports.resolves(statement.test, sources=_TYPING, symbol="TYPE_CHECKING"):
                for name in _block_bound_names(statement.body):
                    counts[name] = counts.get(name, 0) + 1
                pending.extend(statement.orelse)
            case ast.If() | ast.Try() | ast.With():
                pending.extend(_nested_blocks(statement))
            case _:
                pass
    return counts


def _block_bound_names(statements: Sequence[ast.stmt]) -> Iterator[str]:
    pending: list[ast.stmt] = list(statements)
    while pending:
        statement = pending.pop()
        match statement:
            case ast.TypeAlias(name=ast.Name(id=name)):
                yield name
            case _:
                yield from _bound_names(statement)
        if isinstance(statement, ast.If | ast.Try | ast.With):
            pending.extend(_nested_blocks(statement))


def _eligible_block_imports(
    context: PythonFileContext,
    block: ast.If,
    lazy: frozenset[str],
    layout: _SourceLayout,
) -> Iterator[_LazyImport]:
    if not _is_rewritable_block(block, layout):
        return
    for statement in block.body:
        item = _eligible_import(context, block, statement, lazy, layout)
        if item is not None:
            yield item


def _is_rewritable_block(block: ast.If, layout: _SourceLayout) -> bool:
    if block.orelse or block.col_offset != 0 or block.end_lineno is None or not block.body:
        return False
    return block.body[0].lineno > block.lineno and not _has_comment_in_range(
        layout.comment_lines, block.lineno, block.end_lineno
    )


def _eligible_import(
    context: PythonFileContext,
    block: ast.If,
    statement: ast.stmt,
    lazy: frozenset[str],
    layout: _SourceLayout,
) -> _LazyImport | None:
    if (
        not isinstance(statement, ast.ImportFrom)
        or statement.level != 0
        or statement.module not in _SAFE_STDLIB_MODULES
        or len(statement.names) != 1
    ):
        return None
    alias = statement.names[0]
    bound = alias.asname or alias.name
    if (
        alias.name in {"*", "TYPE_CHECKING"}
        or bound not in lazy
        or bound == "TYPE_CHECKING"
        or not _is_single_moved_line(statement, block.lineno, layout.lines)
    ):
        return None
    top_package = statement.module.partition(".")[0]
    if not unshadowed_import_namespace(context.path, top_package, facts=context.session.first_party):
        return None
    return _LazyImport(name=bound, statement=statement, block=block)


def _is_single_moved_line(statement: ast.ImportFrom, block_lineno: int, lines: Sequence[str]) -> bool:
    return (
        statement.lineno == statement.end_lineno
        and statement.end_col_offset is not None
        and statement.lineno > block_lineno
        and _is_full_line(statement, lines)
        and lines[statement.lineno - 1].endswith(("\r\n", "\n"))
    )


def _exported_names(tree: ast.Module) -> frozenset[str]:
    exported: set[str] = set()
    for statement in tree.body:
        if any(isinstance(node, ast.Name) and node.id == "__all__" for node in walk_ast(statement)):
            exported.update(
                node.value
                for node in walk_ast(statement)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            )
    return frozenset(exported)


def _build_diagnostic_fix(
    context: PythonFileContext,
    plan: _FixPlan,
    used: Sequence[str],
    *,
    claimed_imports: AbstractSet[int],
    emptied_block_in_pass: bool,
) -> _BuiltFix | None:
    needed = _unclaimed_imports(plan, used, claimed_imports)
    if not needed:
        return None
    edits: list[TextEdit] = []
    emptied_blocks: list[ast.If] = []
    for group in _group_by_block(needed):
        if (group_edits := _block_group_edits(group, plan, emptied_block_in_pass=emptied_block_in_pass)) is None:
            return None
        edits.extend(group_edits.edits)
        if group_edits.emptied:
            emptied_blocks.append(group.block)
    if emptied_blocks:
        if (cleanup_edits := _cleanup_type_checking_imports(context, emptied_blocks, plan)) is None:
            return None
        edits.extend(cleanup_edits)
    edits.sort(key=lambda edit: (edit.start_line, edit.start_col, edit.end_line, edit.end_col))
    description = (
        f"Import `{needed[0].name}` at runtime" if len(needed) == 1 else "Import model annotation types at runtime"
    )
    return _BuiltFix(
        fix=Fix(description, AutofixPolicy.SAFE, python_source_hash(context.source), tuple(edits)),
        claimed_import_ids=frozenset(id(item.statement) for item in needed),
        emptied_block=bool(emptied_blocks),
    )


def _unclaimed_imports(
    plan: _FixPlan, used: Sequence[str], claimed_imports: AbstractSet[int]
) -> tuple[_LazyImport, ...]:
    needed: list[_LazyImport] = []
    seen_ids: set[int] = set()
    for name in used:
        item = plan.imports_by_name.get(name)
        if item is None or id(item.statement) in claimed_imports or id(item.statement) in seen_ids:
            continue
        seen_ids.add(id(item.statement))
        needed.append(item)
    return tuple(needed)


def _block_group_edits(group: _BlockGroup, plan: _FixPlan, *, emptied_block_in_pass: bool) -> _GroupEdits | None:
    block = group.block
    if (moved_text := _render_moved_imports(group.items, plan.layout.lines)) is None:
        return None
    if len(group.items) == len(block.body):
        if emptied_block_in_pass or _has_indented_trailing_comment(block, plan.layout) or block.end_lineno is None:
            return None
        return _GroupEdits(
            edits=(TextEdit(block.lineno, 1, block.end_lineno + 1, 1, moved_text),),
            emptied=True,
        )
    deletes = tuple(TextEdit(item.statement.lineno, 1, item.statement.lineno + 1, 1, "") for item in group.items)
    return _GroupEdits(
        edits=(TextEdit(block.lineno, 1, block.lineno, 1, moved_text), *deletes),
        emptied=False,
    )


def _group_by_block(items: Sequence[_LazyImport]) -> tuple[_BlockGroup, ...]:
    blocks: dict[int, ast.If] = {}
    grouped: dict[int, list[_LazyImport]] = {}
    for item in items:
        key = id(item.block)
        blocks[key] = item.block
        grouped.setdefault(key, []).append(item)
    ordered_keys = sorted(blocks, key=lambda key: blocks[key].lineno)
    return tuple(
        _BlockGroup(block=blocks[key], items=tuple(sorted(grouped[key], key=lambda item: item.statement.lineno)))
        for key in ordered_keys
    )


def _render_moved_imports(items: Sequence[_LazyImport], lines: Sequence[str]) -> str | None:
    parts: list[str] = []
    for item in items:
        statement = item.statement
        if statement.end_col_offset is None:
            return None
        line = lines[statement.lineno - 1]
        if not line.endswith(("\r\n", "\n")):
            return None
        newline = "\r\n" if line.endswith("\r\n") else "\n"
        text = line.encode("utf-8")[statement.col_offset : statement.end_col_offset].decode("utf-8")
        parts.append(f"{text}{newline}")
    return "".join(parts)


def _cleanup_type_checking_imports(
    context: PythonFileContext,
    emptied_blocks: Sequence[ast.If],
    plan: _FixPlan,
) -> tuple[TextEdit, ...] | None:
    if not emptied_blocks:
        return ()
    guards: dict[_GuardRef, None] = {}
    for block in emptied_blocks:
        match block.test:
            case ast.Name(id=guard_name):
                guard = _GuardRef(kind="from", symbol=guard_name)
            case ast.Attribute(value=ast.Name(id=module_name), attr="TYPE_CHECKING"):
                guard = _GuardRef(kind="import", symbol=module_name)
            case _:
                return None
        guards[guard] = None
    min_block_line = min((block.lineno for block in emptied_blocks), default=0)
    edits: list[TextEdit] = []
    seen_statement_ids: set[int] = set()
    for guard in guards:
        outcome = (
            _cleanup_from_type_checking(context, guard.symbol, emptied_blocks, min_block_line, plan)
            if guard.kind == "from"
            else _cleanup_import_typing(context, guard.symbol, emptied_blocks, min_block_line, plan)
        )
        if not outcome.ok:
            return None
        if outcome.edit is not None:
            if outcome.statement_id in seen_statement_ids:
                return None
            if outcome.statement_id is not None:
                seen_statement_ids.add(outcome.statement_id)
            edits.append(outcome.edit)
    return tuple(edits)


def _cleanup_from_type_checking(
    context: PythonFileContext,
    guard_name: str,
    emptied_blocks: Sequence[ast.If],
    min_block_line: int,
    plan: _FixPlan,
) -> _CleanupOutcome:
    excluded = {id(block.test) for block in emptied_blocks if isinstance(block.test, ast.Name)}
    if (
        guard_name in plan.exported_names
        or _named_in_text(context, guard_name)
        or any(node.id == guard_name and id(node) not in excluded for node in context.nodes(ast.Name))
    ):
        return _CleanupOutcome(ok=True)
    tc_import = _sole_top_level_import_binding(context, plan.tree, guard_name)
    if (
        not isinstance(tc_import, ast.ImportFrom)
        or tc_import.level != 0
        or tc_import.module not in _TYPING
        or not _is_editable_header_import(tc_import, min_block_line, plan.layout)
    ):
        return _CleanupOutcome(ok=False)
    return _trim_type_checking_import(tc_import, guard_name)


def _named_in_text(context: PythonFileContext, name: str) -> bool:
    return any(
        isinstance(node.value, str)
        and name in node.value
        and not isinstance(context.parents.get(node), ast.Expr | ast.JoinedStr)
        and _reads_name(node.value, name)
        for node in context.nodes(ast.Constant)
    )


def _reads_name(text: str, name: str) -> bool:
    try:
        expression = ast.parse(text, mode="eval")
    except SyntaxError, ValueError, RecursionError:
        return False
    return any(isinstance(node, ast.Name) and node.id == name for node in walk_ast(expression))


def _trim_type_checking_import(tc_import: ast.ImportFrom, guard_name: str) -> _CleanupOutcome:
    if tc_import.end_lineno is None or tc_import.end_col_offset is None:
        return _CleanupOutcome(ok=False)
    matching = [
        alias
        for alias in tc_import.names
        if alias.name == "TYPE_CHECKING" and (alias.asname or alias.name) == guard_name
    ]
    if len(matching) != 1:
        return _CleanupOutcome(ok=False)
    if len(tc_import.names) == 1:
        return _CleanupOutcome(
            ok=True,
            edit=TextEdit(tc_import.lineno, 1, tc_import.lineno + 1, 1, ""),
            statement_id=id(tc_import),
        )
    remaining = [alias for alias in tc_import.names if alias is not matching[0]]
    formatted = ", ".join(f"{alias.name} as {alias.asname}" if alias.asname else alias.name for alias in remaining)
    replacement = f"from {tc_import.module} import {formatted}"
    return _CleanupOutcome(
        ok=True,
        edit=TextEdit(
            tc_import.lineno,
            tc_import.col_offset + 1,
            tc_import.end_lineno,
            tc_import.end_col_offset + 1,
            replacement,
        ),
        statement_id=id(tc_import),
    )


def _cleanup_import_typing(
    context: PythonFileContext,
    module_name: str,
    emptied_blocks: Sequence[ast.If],
    min_block_line: int,
    plan: _FixPlan,
) -> _CleanupOutcome:
    excluded = {
        id(block.test.value)
        for block in emptied_blocks
        if isinstance(block.test, ast.Attribute) and isinstance(block.test.value, ast.Name)
    }
    if (
        module_name in plan.exported_names
        or _named_in_text(context, module_name)
        or any(node.id == module_name and id(node) not in excluded for node in context.nodes(ast.Name))
    ):
        return _CleanupOutcome(ok=True)
    tc_import = _sole_top_level_import_binding(context, plan.tree, module_name)
    if (
        not isinstance(tc_import, ast.Import)
        or len(tc_import.names) != 1
        or tc_import.names[0].name not in _TYPING
        or not _is_editable_header_import(tc_import, min_block_line, plan.layout)
    ):
        return _CleanupOutcome(ok=False)
    return _CleanupOutcome(
        ok=True,
        edit=TextEdit(tc_import.lineno, 1, tc_import.lineno + 1, 1, ""),
        statement_id=id(tc_import),
    )


def _sole_top_level_import_binding(
    context: PythonFileContext, tree: ast.Module, name: str
) -> ast.Import | ast.ImportFrom | None:
    bindings = [
        statement
        for statement in context.nodes(ast.Import, ast.ImportFrom)
        if any((alias.asname or alias.name.partition(".")[0]) == name for alias in statement.names)
    ]
    if len(bindings) != 1:
        return None
    statement = bindings[0]
    return statement if statement in tree.body else None


def _is_editable_header_import(
    statement: ast.Import | ast.ImportFrom,
    min_block_line: int,
    layout: _SourceLayout,
) -> bool:
    return (
        statement.col_offset == 0
        and statement.lineno == statement.end_lineno
        and statement.end_col_offset is not None
        and statement.lineno < min_block_line
        and statement.lineno not in layout.comment_lines
        and _is_full_line(statement, layout.lines)
        and layout.lines[statement.lineno - 1].endswith(("\r\n", "\n"))
    )


def _is_full_line(statement: ast.stmt, lines: Sequence[str]) -> bool:
    if statement.end_lineno != statement.lineno or statement.end_col_offset is None:
        return False
    line_bytes = lines[statement.lineno - 1].encode("utf-8")
    return not line_bytes[: statement.col_offset].strip(b" \t") and not line_bytes[statement.end_col_offset :].strip(
        b" \t\r\n"
    )


def _has_comment_in_range(comment_lines: frozenset[int], start_line: int, end_line: int) -> bool:
    return any(start_line <= line <= end_line for line in comment_lines)


def _has_indented_trailing_comment(block: ast.If, layout: _SourceLayout) -> bool:
    end_line = block.end_lineno or block.lineno
    for line_no in range(end_line + 1, len(layout.lines) + 1):
        line = layout.lines[line_no - 1]
        stripped = line.lstrip(" \t")
        if not stripped.strip():
            continue
        if line_no in layout.comment_lines and stripped.startswith("#"):
            return len(stripped) < len(line)
        return False
    return False
