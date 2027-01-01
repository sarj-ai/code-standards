from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_names import root_name as sequence_root
from sarj_python_lint.rules._comments import script_metadata
from sarj_python_lint.rules._sequence_iteration import only_index_reads, stable_iteration_nodes


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


@dataclass(frozen=True, slots=True)
class _ChunkSlice:
    width: ast.expr
    indices: frozenset[ast.Name]


@final
class PreferItertoolsBatched(Rule):
    id = "prefer-itertools-batched"
    code = "SARJ605"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Iterate fixed-size chunks with itertools.batched instead of restating the batch size in a slice.",
        rationale=(
            "A range step and a slice width express the same batch size twice and can drift independently. "
            "itertools.batched states the width once and includes a final partial batch."
        ),
        remediation=(
            "Import batched from itertools and iterate batched(sequence, size, strict=False). "
            "Review consumers because each batch is a tuple. Omit strict=False when supporting Python 3.12."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only synchronous range(0, len(sequence), step) loops, optionally wrapped in enumerate, and single-generator comprehensions without filters are checked. The sequence must be a local name.",
            "Every offset read must belong to a matching slice bound. Rebindings, nested scopes that capture the index (other than in a comprehension's first iterable), shadowed builtins, stub files, generated sources and declared targets below Python 3.12 are excluded. While loops are not reported.",
            "Every binding of the name in the loop's scope must prove a list or tuple: a list, tuple, Sequence or MutableSequence annotation (optionally `| None`), a list or tuple display, a list comprehension, a list, tuple or sorted call, or a splitlines, split or rsplit method call written as str and bytes accept it, where split and rsplit take no arguments or a literal separator. Column methods reached through `.str` are not proof. Attribute chains, unannotated parameters and other values are skipped because str, bytes, array and ndarray slices keep their type while batched yields tuples of elements. Python 3.12 advice omits the strict keyword introduced in Python 3.13.",
        ),
        examples={
            "repeated-batch-size": RuleExample(
                title="The range and slice repeat the batch size",
                outcome=ExampleOutcome.MATCH,
                files={
                    "batches.py": "def run(files: list[str], size: int):\n    for offset in range(0, len(files), size):\n        consume(files[offset : offset + size])\n"
                },
                focus_path="batches.py",
                expected_count=1,
                public=True,
            ),
            "one-batch-size": RuleExample(
                title="batched owns the batch size",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "batches.py": "from itertools import batched\ndef run(files: list[str], size: int):\n    for batch in batched(files, size, strict=False):\n        consume(batch)\n"
                },
                focus_path="batches.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.path.suffix == ".pyi" or context.generated or "range" not in context.source or context.tree is None:
            return []
        findings: list[Diagnostic] = []
        target = context.session.python_target
        script_requirement = _script_requirement(context.source)
        for loop in context.nodes(ast.For, ast.ListComp, ast.SetComp, ast.GeneratorExp):
            if _shadowed_builtins(context, loop):
                continue
            parts = _parts(loop)
            if parts is None:
                continue
            loop_target, iterator, body = parts
            candidate = _range(iterator, loop_target)
            if candidate is None:
                continue
            sequence, step, index = candidate
            width = _slice_width(sequence, index, body)
            if (
                width is None
                or not _sliced_as_list(context, loop, sequence)
                or context.suppressions.is_suppressed(loop.lineno, self.code)
                or target.has_script_support_before(context.path, script_requirement, python_minor=12)
            ):
                continue
            strict = (
                ""
                if target.has_script_support_before(context.path, script_requirement, python_minor=13)
                else ", strict=False"
            )
            subject = ast.unparse(sequence)
            drift = (
                f" and the slice width `{ast.unparse(width)}` differs from the step `{ast.unparse(step)}`"
                if ast.dump(width) != ast.dump(step)
                else ""
            )
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=loop.lineno,
                    col=loop.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=f"Manual chunking of `{subject}` states the batch size twice{drift}; iterate `itertools.batched({subject}, {ast.unparse(step)}{strict})`.",
                )
            )
        return sorted(findings, key=lambda item: (item.line, item.col))


def _script_requirement(source: str) -> str | None:
    metadata = script_metadata(source)
    return metadata.requires_python if metadata is not None else None


_LIST_LIKE_TYPES = frozenset({"list", "tuple", "Sequence", "MutableSequence"})
_LIST_CONSTRUCTORS = frozenset({"list", "tuple", "sorted"})


def _sliced_as_list(context: PythonFileContext, loop: ast.AST, sequence: ast.expr) -> bool:
    if not isinstance(sequence, ast.Name):
        return False
    inventory = context.binding_inventory
    bindings = inventory.bindings.get(inventory.scope(loop), {}).get(sequence.id, ())
    return bool(bindings) and all(_list_binding(node, inventory.parents.get(node)) for node in bindings)


def _list_binding(node: ast.AST, parent: ast.AST | None) -> bool:
    match node, parent:
        case ast.arg(annotation=ast.expr() as annotation), _:
            return _list_annotation(annotation)
        case ast.Name(), ast.AnnAssign(target=target, annotation=annotation) if target is node:
            return _list_annotation(annotation)
        case ast.Name(), ast.Assign(targets=[target], value=value) if target is node:
            return _list_value(value)
        case _:
            return False


def _list_annotation(annotation: ast.expr) -> bool:
    match annotation:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in _LIST_LIKE_TYPES
        case ast.Subscript(value=value):
            return _list_annotation(value)
        case ast.BinOp(op=ast.BitOr(), left=left, right=ast.Constant(value=None)):
            return _list_annotation(left)
        case _:
            return False


def _list_value(value: ast.expr) -> bool:
    match value:
        case ast.List() | ast.Tuple() | ast.ListComp():
            return True
        case ast.Call(func=ast.Name(id=name)):
            return name in _LIST_CONSTRUCTORS
        case ast.Call(func=ast.Attribute(value=ast.Attribute(attr="str"))):
            return False
        case ast.Call(func=ast.Attribute(attr="splitlines"), args=arguments, keywords=keywords):
            options = [*arguments, *(keyword.value for keyword in keywords)]
            return all(isinstance(option, ast.Constant) and isinstance(option.value, bool) for option in options)
        case ast.Call(func=ast.Attribute(attr="split" | "rsplit")) as call:
            return _splits_text(call)
        case _:
            return False


def _splits_text(call: ast.Call) -> bool:
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    if not options.keys() <= {"sep", "maxsplit"} or (call.args and "sep" in options):
        return False
    separator = call.args[0] if call.args else options.get("sep")
    if separator is None:
        return not options
    return isinstance(separator, ast.Constant) and isinstance(separator.value, str | bytes)


def _shadowed_builtins(context: PythonFileContext, loop: ast.AST) -> bool:
    scope = context.binding_inventory.scope(loop)
    return any(
        name in names
        for owner, names in context.binding_inventory.bindings.items()
        if not isinstance(owner, ast.ClassDef) or owner is scope
        for name in ("range", "len", "enumerate")
    )


def _parts(node: ast.AST) -> tuple[ast.expr, ast.expr, tuple[ast.AST, ...]] | None:
    match node:
        case ast.For(target=target, iter=iterator, body=body, orelse=orelse):
            return target, iterator, (*body, *orelse)
        case (
            ast.ListComp(elt=element, generators=[generator])
            | ast.SetComp(elt=element, generators=[generator])
            | ast.GeneratorExp(elt=element, generators=[generator])
        ) if not generator.is_async and not generator.ifs:
            return generator.target, generator.iter, (element,)
        case _:
            return None


def _range(iterator: ast.expr, target: ast.expr) -> tuple[ast.expr, ast.expr, str] | None:
    match iterator, target:
        case ast.Call(func=ast.Name(id="enumerate"), args=[inner, *_]), ast.Tuple(elts=[_, ast.Name() as offset]):
            return _range(inner, offset)
        case ast.Call(
            func=ast.Name(id="range"),
            args=[ast.Constant(value=0), ast.Call(func=ast.Name(id="len"), args=[sequence], keywords=[]), step],
            keywords=[],
        ), ast.Name(id=index):
            if sequence_root(sequence) is not None and not (
                (isinstance(step, ast.Constant) and isinstance(step.value, int) and step.value <= 0)
                or (isinstance(step, ast.UnaryOp) and isinstance(step.op, ast.USub))
            ):
                return sequence, step, index
        case _:
            pass
    return None


def _slice_width(sequence: ast.expr, index: str, body: tuple[ast.AST, ...]) -> ast.expr | None:
    nodes = stable_iteration_nodes(body, sequence, index)
    if nodes is None:
        return None
    slices = [chunk for node in nodes if (chunk := _chunk_slice(node, sequence, index)) is not None]
    allowed = frozenset(offset for chunk in slices for offset in chunk.indices)
    if not slices or not only_index_reads(nodes, index, allowed):
        return None
    return slices[0].width


def _chunk_slice(node: ast.AST, sequence: ast.expr, index: str) -> _ChunkSlice | None:
    match node:
        case ast.Subscript(
            value=value,
            slice=ast.Slice(lower=ast.Name(id=name) as lower, upper=ast.BinOp(op=ast.Add()) as upper, step=None),
            ctx=ast.Load(),
        ) if name == index and ast.dump(value) == ast.dump(sequence):
            match upper.left, upper.right:
                case ast.Name(id=bound_name) as bound, width if bound_name == index:
                    return _ChunkSlice(width, frozenset((lower, bound)))
                case width, ast.Name(id=bound_name) as bound if bound_name == index:
                    return _ChunkSlice(width, frozenset((lower, bound)))
                case _:
                    pass
        case _:
            pass
    return None
