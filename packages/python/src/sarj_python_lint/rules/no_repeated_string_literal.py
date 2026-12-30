from __future__ import annotations

import ast
from collections import defaultdict
import re
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._repeated_statements import (
    NON_PRODUCTION_DIRECTORIES,
    statements_in_other_modules,
    statements_written_again,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_MIN_LENGTH = 40
_MIN_DISTINCT_SCOPES = 2
_PREVIEW_LENGTH = 40

_SCAFFOLDING_KWARGS = frozenset({"examples", "description", "title", "summary"})

_SQL_SHAPE_RE = re.compile(
    r"(?:\bSELECT\b[\s\S]*?\bFROM\b|\bINSERT\s+INTO\b|\bUPDATE\b[\s\S]*?\bSET\b|"
    r"\bDELETE\s+FROM\b|\bMERGE\s+INTO\b|^\s*(?:GROUP\s+BY|ORDER\s+BY|ON\s+CONFLICT|RETURNING)\b)",
    re.IGNORECASE,
)
_IDENTIFIER_RE = re.compile(r"^[a-z_][a-z0-9_.]*$")
_URL_PATH_RE = re.compile(r"^/(?=[^\s]*[A-Za-z0-9])[A-Za-z0-9._~!$&'()*+,;=:@%/?#{}\[\]-]+$")
_CONSTANT_RE = re.compile(r"^_?[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")
_MIN_CONSTANT_NAME_LENGTH = 3

_MODULE_SCOPE = -1


@final
class NoRepeatedStringLiteral(ProjectRule):
    id: str = "no-repeated-structured-string-literal"
    code: str = "SARJ024"
    documentation = RuleDocumentation(
        summary="Exact SQL or route literals repeated across callable scopes should share one named binding.",
        rationale=(
            "When exact copies represent one SQL, route, or protocol contract, editing one copy can silently diverge "
            "the others. Identical text can also represent independent concepts, so this rule is advisory."
        ),
        remediation=(
            "If the occurrences are one maintained concept, reuse an existing constant or extract a descriptive "
            "module-level constant within that ownership boundary. If equality is intentional but ownership is "
            "independent, suppress with a rationale."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        aliases=("no-repeated-string-literal",),
        limitations=(
            "Autofix only reuses one existing stable enclosing local literal binding for an entire repeated group of exact builtin len(literal) calls in closed private nested ordinary synchronous nongenerator helpers. An already-authored closed helper must read that binding through len; the correction introduces no names or module lookups and exposes no string identity.",
            "Containing callables require proven inert execution and no frame/metadata/namespace escapes, comments or type parameters. Reassigned, shadowed, conditional, competing or module bindings, unknown callouts, reachable exceptions and groups with any other use remain manual.",
            "Within a file, exact literals of at least 40 characters repeated across distinct callable scopes are errors.",
            "Within a file, a whole SQL statement of at least nine words that another callable or a constant already holds is a warning, without an autofix, when only whitespace, comments or the way bound values are written differ. A `.format` template also needs equal arguments. f-strings, joined strings and t-strings that insert SQL are skipped, and so are files in a scripts directory.",
            "Across modules, only whole SQL statements of at least nine words are compared, each as one string or t-string with uppercase keywords. Whitespace, comments and the way bound values are written do not matter. f-strings, joined strings, format templates and t-strings that insert SQL are skipped, and so are files in a scripts directory. Every copy gets a warning, without an autofix.",
            "Copies in two packages of one repository are ignored when nothing links the packages.",
            "Cross-scope findings require credible SQL or an absolute route; identifier-like strings require an existing unique module constant.",
            "Prose, documentation scaffolding, annotations, tests, migrations, examples, generated files, match patterns, and f-string fragments are excluded.",
        ),
        examples={
            "repeated-sql-across-functions": RuleExample(
                title="SQL literal is copied across functions",
                outcome=ExampleOutcome.MATCH,
                files={
                    "queries.py": 'def load(cursor):\n    cursor.execute("SELECT id, name, created_at FROM organization")\n\ndef refresh(cursor):\n    cursor.execute("SELECT id, name, created_at FROM organization")\n'
                },
                focus_path="queries.py",
                expected_count=1,
                public=True,
            ),
            "shared-sql-module-constant": RuleExample(
                title="Functions reuse one SQL constant",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "queries.py": '_SELECT_ORGANIZATIONS = "SELECT id, name, created_at FROM organization"\n\ndef load(cursor):\n    cursor.execute(_SELECT_ORGANIZATIONS)\n\ndef refresh(cursor):\n    cursor.execute(_SELECT_ORGANIZATIONS)\n'
                },
                focus_path="queries.py",
                expected_count=0,
                public=True,
            ),
            "repeated-sql-with-other-spacing": RuleExample(
                title="Two methods write the same query with other line breaks",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/orders.py": "class Orders:\n"
                    "    def get(self, cursor, order_id, shop_id):\n"
                    '        cursor.execute("SELECT state, total FROM orders WHERE id = %s AND shop_id = %s", (order_id, shop_id))\n'
                    "        return cursor.fetchone()\n\n"
                    "    def cancel(self, cursor, order_id, shop_id):\n"
                    "        cursor.execute(\"UPDATE orders SET state = 'cancelled' WHERE id = %s\", (order_id,))\n"
                    '        cursor.execute("""\n'
                    "            SELECT state, total FROM orders\n"
                    "            WHERE id = %s AND shop_id = %s\n"
                    '        """, (order_id, shop_id))\n'
                    "        return cursor.fetchone()\n"
                },
                focus_path="app/orders.py",
                expected_count=1,
                public=True,
                scenario="spacing",
            ),
            "one-method-owns-the-query": RuleExample(
                title="One method owns the query and the other calls it",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/orders.py": "class Orders:\n"
                    "    def get(self, cursor, order_id, shop_id):\n"
                    '        cursor.execute("SELECT state, total FROM orders WHERE id = %s AND shop_id = %s", (order_id, shop_id))\n'
                    "        return cursor.fetchone()\n\n"
                    "    def cancel(self, cursor, order_id, shop_id):\n"
                    "        cursor.execute(\"UPDATE orders SET state = 'cancelled' WHERE id = %s\", (order_id,))\n"
                    "        return self.get(cursor, order_id, shop_id)\n"
                },
                focus_path="app/orders.py",
                expected_count=0,
                public=True,
                scenario="spacing",
            ),
            "repeated-sql-across-modules": RuleExample(
                title="Two modules write the same row lock",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/orders.py": "def cancel(cursor, order_id, shop_id):\n"
                    '    cursor.execute("SELECT state, total FROM orders WHERE id = %s AND shop_id = %s FOR UPDATE", (order_id, shop_id))\n',
                    "app/refunds.py": "def refund(cursor, order):\n"
                    '    cursor.execute("SELECT state, total FROM orders WHERE id = %(id)s AND shop_id = %(shop_id)s FOR UPDATE", order)\n',
                },
                focus_path="app/refunds.py",
                expected_count=1,
                public=True,
                scenario="modules",
            ),
            "one-module-owns-the-statement": RuleExample(
                title="One module owns the row lock and the other calls it",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/orders.py": "def lock_order(cursor, order_id, shop_id):\n"
                    '    cursor.execute("SELECT state, total FROM orders WHERE id = %s AND shop_id = %s FOR UPDATE", (order_id, shop_id))\n',
                    "app/refunds.py": "from app.orders import lock_order\n\n\ndef refund(cursor, order):\n    lock_order(cursor, order.id, order.shop_id)\n",
                },
                focus_path="app/refunds.py",
                expected_count=0,
                public=True,
                scenario="modules",
            ),
            "safe-autofix-subset": RuleExample(
                title="Length-only copies reuse an existing local shared binding",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/queries.py": "def length_contracts():\n"
                    "    query = 'SELECT id, name, created_at FROM organization'\n"
                    "    def _canonical():\n"
                    "        return len(query)\n"
                    "    def _first():\n"
                    "        return len('SELECT id, name, created_at FROM organization')\n"
                    "    def _second():\n"
                    "        return len('SELECT id, name, created_at FROM organization')\n"
                    "    return (_canonical(), _first(), _second())\n"
                },
                fixed_files={
                    "app/queries.py": "def length_contracts():\n"
                    "    query = 'SELECT id, name, created_at FROM organization'\n"
                    "    def _canonical():\n"
                    "        return len(query)\n"
                    "    def _first():\n"
                    "        return len(query)\n"
                    "    def _second():\n"
                    "        return len(query)\n"
                    "    return (_canonical(), _first(), _second())\n"
                },
                focus_path="app/queries.py",
                expected_count=2,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if context.generated:
            return []
        if _is_skipped_path(path):
            return []
        tree = context.tree
        if tree is None:
            return []

        canonical_constants = _canonical_constants(tree)

        occurrences: dict[str, list[ast.Constant]] = defaultdict(list)
        scope_of: dict[int, int] = {}
        scope_line_of: dict[int, int] = {}
        excluded: set[int] = set()

        def declaration_scope(
            node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef, scope: int
        ) -> int:
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                excluded.add(id(body[0].value))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scope = id(node)
                scope_line_of[scope] = node.lineno
            return scope

        def collect_literal(node: ast.AST, scope: int) -> None:
            match node:
                case ast.JoinedStr():
                    excluded.update(id(value) for value in node.values)
                case ast.MatchValue():
                    excluded.update(id(child) for child in walk(node) if isinstance(child, ast.Constant))
                case ast.Call():
                    _exclude_scaffolding_strings(node, excluded)
                case ast.Constant() if (
                    isinstance(node.value, str)
                    and len(node.value) >= _MIN_LENGTH
                    and id(node) not in excluded
                    and _is_candidate(node.value)
                ):
                    occurrences[node.value].append(node)
                    scope_of[id(node)] = scope
                case _:
                    pass

        def visit(node: ast.AST, scope: int) -> None:
            pending = [(node, scope)]
            while pending:
                node, scope = pending.pop()
                for annotation in _annotation_exprs(node):
                    excluded.update(id(child) for child in walk(annotation) if isinstance(child, ast.Constant))
                match node:
                    case ast.Module() | ast.ClassDef() | ast.FunctionDef() | ast.AsyncFunctionDef():
                        scope = declaration_scope(node, scope)
                    case ast.Lambda():
                        scope = id(node)
                        scope_line_of[scope] = node.lineno
                    case _:
                        collect_literal(node, scope)
                pending.extend((child, scope) for child in reversed(children(node)))

        visit(tree, _MODULE_SCOPE)

        diags: list[Diagnostic] = []

        def collect_repetitions(value: str, nodes: list[ast.Constant]) -> None:
            function_scopes = {scope for n in nodes if (scope := scope_of.get(id(n), _MODULE_SCOPE)) != _MODULE_SCOPE}
            canonical = canonical_constants.get(value, ())
            eligible_canonical = tuple(
                name for name, line in canonical if all(line < scope_line_of.get(scope, 0) for scope in function_scopes)
            )
            if len(eligible_canonical) == 1 and function_scopes:
                (constant_name,) = eligible_canonical
                function_nodes = [node for node in nodes if scope_of.get(id(node), _MODULE_SCOPE) != _MODULE_SCOPE]
                diags.extend(
                    Diagnostic(
                        path=path,
                        line=node.lineno,
                        col=node.col_offset + 1,
                        code=self.code,
                        message=(
                            f"structured string literal {_preview(value)} duplicates module constant "
                            f"`{constant_name}` — reuse the canonical constant so the copies cannot drift."
                        ),
                        severity=Severity.ERROR,
                    )
                    for node in function_nodes
                )
                return
            if len(function_scopes) < _MIN_DISTINCT_SCOPES:
                return
            if not _is_cross_scope_structured(value):
                return
            nodes.sort(key=lambda n: (n.lineno, n.col_offset))
            first, *repeats = nodes
            diags.extend(
                Diagnostic(
                    path=path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    message=(
                        f"structured string literal {_preview(value)} is repeated across "
                        f"callable scopes (first use at line {first.lineno}) — reuse a named binding "
                        "when they share ownership, or suppress with an independent-ownership rationale."
                    ),
                    severity=Severity.ERROR,
                )
                for node in repeats
            )

        for value, nodes in occurrences.items():
            collect_repetitions(value, nodes)
        exact = {(diagnostic.line, diagnostic.col) for diagnostic in diags}
        diags.extend(
            Diagnostic(
                path=path,
                line=copy.node.lineno,
                col=copy.node.col_offset + 1,
                code=self.code,
                message=(
                    f"SQL statement {_preview(copy.text)} is already written at line {copy.line} — "
                    "keep it in one constant or method that both use, so the copies cannot drift."
                ),
                severity=Severity.WARNING,
            )
            for copy in statements_written_again(context)
            if (copy.node.lineno, copy.node.col_offset + 1) not in exact
        )
        if self.project_indexes is not None:
            diags.extend(
                Diagnostic(
                    path=path,
                    line=copy.node.lineno,
                    col=copy.node.col_offset + 1,
                    code=self.code,
                    message=(
                        f"SQL statement {_preview(copy.text)} is also written at {copy.path.name}:{copy.line} — "
                        "keep it in one module and call it from the other, so the copies cannot drift."
                    ),
                    severity=Severity.WARNING,
                )
                for copy in statements_in_other_modules(context, self.project_indexes)
            )
        diags.sort(key=lambda d: (d.line, d.col))

        return diags


def _canonical_constants(tree: ast.Module) -> dict[str, tuple[tuple[str, int], ...]]:
    names: dict[str, list[tuple[str, int]]] = defaultdict(list)
    binding_counts: dict[str, int] = defaultdict(int)
    for statement in tree.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                pass
            case ast.AnnAssign(target=ast.Name(id=name), value=value):
                pass
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                binding_counts[statement.name] += 1
                continue
            case _:
                continue
        binding_counts[name] += 1
        canonical_value = _canonical_value(name, value)
        if canonical_value is not None:
            names[canonical_value].append((name, statement.lineno))
    return {
        value: tuple((name, line) for name, line in bound_names if binding_counts[name] == 1)
        for value, bound_names in names.items()
    }


def _canonical_value(name: str, value: ast.expr | None) -> str | None:
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        return None
    is_canonical = (
        _CONSTANT_RE.fullmatch(name) is not None
        and len(name.lstrip("_")) >= _MIN_CONSTANT_NAME_LENGTH
        and len(value.value) >= _MIN_LENGTH
        and _is_candidate(value.value)
    )
    return value.value if is_canonical else None


def _annotation_exprs(node: ast.AST) -> list[ast.expr]:
    match node:
        case ast.arg(annotation=annotation) if annotation is not None:
            return [annotation]
        case ast.FunctionDef(returns=returns) | ast.AsyncFunctionDef(returns=returns) if returns is not None:
            return [returns]
        case ast.AnnAssign(annotation=annotation):
            return [annotation]
        case ast.Subscript(value=value, slice=annotation) if _is_annotated(value):
            return [annotation]
        case _:
            return []


def _is_annotated(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id == "Annotated"
    return isinstance(expr, ast.Attribute) and expr.attr == "Annotated"


def _is_candidate(value: str) -> bool:
    return _is_cross_scope_structured(value) or _IDENTIFIER_RE.fullmatch(value) is not None


def _is_cross_scope_structured(value: str) -> bool:
    return _SQL_SHAPE_RE.search(value) is not None or _URL_PATH_RE.fullmatch(value) is not None


def _preview(value: str) -> str:
    if len(value) <= _PREVIEW_LENGTH:
        return repr(value)
    return repr(f"{value[:_PREVIEW_LENGTH]}…")


def _is_skipped_path(path: Path) -> bool:
    return is_test_path(path) or not NON_PRODUCTION_DIRECTORIES.isdisjoint(part.lower() for part in path.parts)


def _exclude_scaffolding_strings(node: ast.Call, excluded: set[int]) -> None:
    for kw in node.keywords:
        if kw.arg in _SCAFFOLDING_KWARGS:
            excluded.update(id(child) for child in walk(kw.value) if isinstance(child, ast.Constant))
