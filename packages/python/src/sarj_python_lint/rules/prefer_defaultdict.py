from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext

_BAD = "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n    return dict(groups)\n"
_GOOD = "from collections import defaultdict\ndef group(rows):\n    groups = defaultdict(list)\n    for key, value in rows:\n        groups[key].append(value)\n    return dict(groups)\n"


@final
class PreferDefaultdict(Rule):
    id = "prefer-defaultdict"
    code = "SARJ579"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use defaultdict(list) for a locally owned list-grouping dictionary.",
        rationale="setdefault(key, []) constructs a new empty list on every grouping iteration, including keys already present. A declared list factory keeps initialization in one place and avoids discarded defaults for repeated keys.",
        remediation="Use collections.defaultdict(list) for this local accumulator and append or extend through groups[key]. Preserve ordering, missing-key behavior and the concrete type at any returned boundary.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks fresh function-local empty dict literals whose stable binding is used for loop-local grouping and read-only items/keys/values or native len/dict calls.",
            "Chained setdefault(key, []).append(value) is an error. A simple or annotated bucket assignment followed immediately by append or extend on that single-use bucket is a warning. Extra bucket reads, including in nested scopes, and rebinding abstain.",
            "Returned dictionaries, indexing, get/membership probes, aliases, captures, rebinding and opaque escapes abstain because defaultdict can change missing-key and concrete-type behavior. Nonempty defaults, custom mappings, grouping outside loops and loop else suites remain allowed.",
            "One finding is emitted per local accumulator. Cardinality and repeated-key frequency are not inferred; this is an organization grouping policy rather than a guaranteed speedup. Tests remain in scope; generated or malformed sources are excluded. No automatic rewrite changes mapping behavior.",
        ),
        examples=(
            RuleExample(
                example_id="list-grouping",
                title="A loop repeats the list default",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/group.py", _BAD),),
                focus_path=PurePosixPath("app/group.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="declared-list-factory",
                title="The accumulator declares one list factory",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/group.py", _GOOD),),
                focus_path=PurePosixPath("app/group.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None or "setdefault" not in context.symbol_source:
            return []
        facts = AnnotationOrigins(context)
        if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return []
        findings: list[Diagnostic] = []
        reported: set[ast.AST] = set()
        for call in context.nodes(ast.Call):
            match call.func:
                case ast.Attribute(attr="setdefault", value=ast.Name() as receiver):
                    pass
                case _:
                    continue
            anchor = _grouping_anchor(call, facts)
            if anchor is None:
                continue
            binding = facts.provenance.binding(receiver.id, receiver)
            if binding is None or binding in reported or not _local_accumulator(receiver, binding, facts):
                continue
            reported.add(binding)
            if not context.suppressions.is_suppressed(anchor.lineno, self.code):
                findings.append(
                    Diagnostic(
                        context.path,
                        anchor.lineno,
                        anchor.col_offset + 1,
                        self.code,
                        "Declare defaultdict(list) for this local grouping accumulator instead of allocating [] in every setdefault call; preserve missing-key and return-type contracts.",
                        severity=Severity.ERROR if anchor is call else Severity.WARNING,
                    )
                )
        return findings


def _grouping_anchor(call: ast.Call, facts: AnnotationOrigins) -> ast.Call | ast.Assign | ast.AnnAssign | None:
    context = facts.context
    match call.args:
        case [key, ast.List(elts=[])] if not call.keywords and _inside_loop_body(call, context):
            pass
        case _:
            return None
    if _chained_append(call, context):
        return call
    match key:
        case ast.Starred():
            return None
        case _:
            return _split_bucket_assignment(call, facts)


def _chained_append(call: ast.Call, context: PythonFileContext) -> bool:
    match context.parents.get(call):
        case ast.Attribute(attr="append") as method:
            pass
        case _:
            return False
    match context.parents.get(method):
        case ast.Call(func=func, args=[_], keywords=[]):
            return func is method
        case _:
            return False


def _split_bucket_assignment(call: ast.Call, facts: AnnotationOrigins) -> ast.Assign | ast.AnnAssign | None:
    context = facts.context
    match context.parents.get(call):
        case (
            ast.Assign(targets=[ast.Name() as target], value=value)
            | ast.AnnAssign(target=ast.Name() as target, value=value)
        ) as assignment if value is call:
            pass
        case _:
            return None
    provenance = facts.provenance
    scope = provenance.scope(target)
    if target.id in provenance.external_bindings or provenance.binding(target.id, target) is not target:
        return None
    reads = [read for read in provenance.reads.get(target.id, ()) if provenance.contains(scope, read)]
    match reads:
        case [read]:
            pass
        case _:
            return None
    method = context.parents.get(read)
    if not isinstance(method, ast.Attribute) or method.attr not in {"append", "extend"}:
        return None
    update = context.parents.get(method)
    match update:
        case ast.Call(func=func, args=[argument], keywords=[]) if func is method and not isinstance(
            argument, ast.Starred
        ):
            pass
        case _:
            return None
    statement = context.parents.get(update)
    if not isinstance(statement, ast.Expr) or (suite := context.parents.get(statement)) is None:
        return None
    return assignment if previous_statements(statement, suite)[-1:] == (assignment,) else None


def _inside_loop_body(call: ast.Call, context: PythonFileContext) -> bool:
    current: ast.AST = call
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case ast.For() | ast.AsyncFor() | ast.While():
                return current in parent.body
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                return False
            case _:
                pass
        current = parent
    return False


def _local_accumulator(receiver: ast.Name, binding: ast.AST, facts: AnnotationOrigins) -> bool:
    context = facts.context
    scope = facts.provenance.scope(binding)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) or not isinstance(binding, ast.Name):
        return False
    declaration = context.parents.get(binding)
    if not (
        isinstance(declaration, ast.Assign | ast.AnnAssign)
        and isinstance(declaration.value, ast.Dict)
        and not declaration.value.keys
    ):
        return False
    if isinstance(declaration, ast.Assign) and len(declaration.targets) != 1:
        return False
    reads = facts.provenance.binding_reads(receiver.id, binding)
    return bool(reads) and all(facts.provenance.scope(read) is scope and _grouping_read(read, facts) for read in reads)


def _grouping_read(read: ast.Name, facts: AnnotationOrigins) -> bool:
    context = facts.context
    parent = context.parents.get(read)
    if isinstance(parent, ast.Attribute):
        call = context.parents.get(parent)
        if not isinstance(call, ast.Call) or call.func is not parent:
            return False
        if parent.attr == "setdefault":
            return _grouping_anchor(call, facts) is not None
        return parent.attr in {"items", "keys", "values"} and not call.args and not call.keywords
    return (
        isinstance(parent, ast.Call)
        and len(parent.args) == 1
        and parent.args[0] is read
        and not parent.keywords
        and any(facts.builtin(parent.func, name, parent) for name in ("dict", "len"))
    )
