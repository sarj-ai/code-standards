import ast
from collections import Counter
from dataclasses import dataclass
from io import StringIO
import re
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._constant_uses import is_used_elsewhere


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PRIVATE_NAME: Final = re.compile(r"_[^_]")
_PATH: Final = "app/speech.py"
_BAD: Final = """\
from collections.abc import Sequence

from livekit import rtc

_RUNTIME_ANNOTATION_TYPES = (Sequence, rtc.AudioFrame)


def merge(frames: Sequence[rtc.AudioFrame]) -> rtc.AudioFrame:
    return rtc.combine_audio_frames(list(frames))
"""
_FIXED: Final = """\
from collections.abc import Sequence

from livekit import rtc


def merge(frames: Sequence[rtc.AudioFrame]) -> rtc.AudioFrame:
    return rtc.combine_audio_frames(list(frames))
"""
_READ_TUPLE: Final = """\
from httpx import ConnectError, ReadTimeout

_RETRYABLE = (ConnectError, ReadTimeout)


def should_retry(error: Exception) -> bool:
    return isinstance(error, _RETRYABLE)


def timed_out(error: Exception) -> bool:
    return isinstance(error, ReadTimeout)
"""


@final
class NoImportRetentionConstant(Rule):
    id = "no-import-retention-constant"
    code = "SARJ765"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Delete a private constant that only lists imported names and is never read.",
        rationale=(
            "A constant such as `_RUNTIME_TYPES = (Agent, rtc.Room)` was written to look like a runtime use of its "
            "imports, so that Ruff would not move them under `if TYPE_CHECKING:`. The managed Ruff configuration "
            "ignores TC001, TC002 and TC003, so nothing moves them. The constant is dead code that has to be "
            "updated with every signature change."
        ),
        remediation=(
            "Delete the constant and keep its imports at module top level. Do not move them under "
            "`if TYPE_CHECKING:`: code that evaluates annotations at runtime still needs them. When the constant "
            "was the only use of an import, delete that import too, unless it is imported for a side effect."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports a module-level assignment of a nonempty tuple, list or set to one private name when every "
                "element is a module import, an attribute or subscript of one, or a `|` union of those, and the name "
                "occurs nowhere else in the file, strings and comments included. The constant's name is not considered."
            ),
            (
                "At least one of the imports must be read in the module outside such constants. A constant that is the only use "
                "of all its imports may keep pytest fixtures or registration imports alive and is not reported."
            ),
            "Public names, `_` (see no-unused-value-marker), assignments inside a block, elements with calls, literals or local definitions, and generated files are excluded.",
            "Imports of the private constant from another module do not stop the finding, but they stop the fix.",
            (
                "Safe autofix deletes the statement and leaves the imports alone. It is withheld when an import has "
                "no other read in the module, a comment touches the statement, a string expression follows it, it "
                "shares a line with another statement, two plain imports bind the same root package, or the module "
                "accesses its namespace dynamically."
            ),
        ),
        examples={
            "annotation-imports-kept-alive": RuleExample(
                title="A tuple exists only to look like a use of annotation imports",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                fixed_files={_PATH: _FIXED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "exception-tuple-is-read": RuleExample(
                title="An isinstance tuple of imported classes is read",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _READ_TUPLE},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "import" not in context.symbol_source or context.tree is None or context.generated:
            return []
        findings: list[Diagnostic] = []
        candidates = tuple(_candidates(context, context.tree))
        if not candidates:
            return []
        read = _read_imports(candidates, context)
        for candidate in candidates:
            statement = candidate.statement
            if candidate.imports.isdisjoint(read):
                continue
            listed = {node.id for node in walk_ast(statement) if isinstance(node, ast.Name)}
            unread = listed.intersection(context.module_imports.bindings) - read
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=statement.lineno,
                    col=statement.col_offset + 1,
                    code=self.code,
                    message=(
                        f"`{candidate.name}` only lists imported names and is never read. Ruff no longer moves annotation "
                        "imports (TC001-TC003 are ignored), so delete the constant and keep the imports at module "
                        "top level."
                    ),
                    severity=Severity.ERROR,
                    fixes=()
                    if unread or _shares_a_root(listed, context) or is_used_elsewhere(candidate.name, context)
                    else _build_fix(statement, context),
                )
            )
        return findings


type _Assignment = ast.Assign | ast.AnnAssign


@dataclass(frozen=True, slots=True)
class _Candidate:
    statement: _Assignment
    name: str
    imports: frozenset[str]


def _candidates(context: PythonFileContext, tree: ast.Module) -> Iterator[_Candidate]:
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=value)
            ):
                pass
            case _:
                continue
        if (
            _PRIVATE_NAME.match(name)
            and isinstance(value, ast.Tuple | ast.List | ast.Set)
            and (imports := _import_roots(value.elts, context.module_imports.bindings))
            and len(re.findall(rf"\b{name}\b", context.symbol_source)) == 1
        ):
            yield _Candidate(statement, name, imports)


def _import_roots(elements: Sequence[ast.expr], imported: Collection[str]) -> frozenset[str]:
    roots: set[str] = set()
    pending = list(elements)
    while pending:
        match pending.pop():
            case ast.Name(id=name) if name in imported:
                roots.add(name)
            case ast.Attribute(value=value):
                pending.append(value)
            case ast.Subscript(value=value, slice=ast.Tuple(elts=arguments)):
                pending.extend((value, *arguments))
            case ast.Subscript(value=value, slice=argument):
                pending.extend((value, argument))
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                pending.extend((left, right))
            case _:
                return frozenset()
    return frozenset(roots)


def _read_imports(candidates: Sequence[_Candidate], context: PythonFileContext) -> frozenset[str]:
    retained = {node for candidate in candidates for node in walk_ast(candidate.statement)}
    return frozenset(
        node.id
        for node in context.nodes(ast.Name)
        if node.id in context.imports.bindings and isinstance(node.ctx, ast.Load) and node not in retained
    )


def _shares_a_root(names: Collection[str], context: PythonFileContext) -> bool:
    roots = Counter(
        alias.name.partition(".")[0] for node in context.nodes(ast.Import) for alias in node.names if not alias.asname
    )
    return any(roots[name] > 1 for name in names)


def _build_fix(statement: _Assignment, context: PythonFileContext) -> tuple[Fix, ...]:
    lines = StringIO(context.source, newline="").readlines()
    first, last = statement.lineno, statement.end_lineno
    if last is None or context.dynamic_namespace or not _stands_alone(statement, lines, context):
        return ()
    before = first
    while before > 1 and not lines[before - 2].strip():
        before -= 1
    after = last
    while after < len(lines) and not lines[after].strip():
        after += 1
    if after == len(lines) or after - last > first - before:
        first = before
    else:
        last = after
    end = (last + 1, 1) if lines[last - 1].endswith(("\n", "\r")) else (last, len(lines[last - 1].encode()) + 1)
    return (
        Fix(
            "Delete the unread import-retention constant",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (TextEdit(first, 1, *end, ""),),
        ),
    )


def _stands_alone(statement: _Assignment, lines: Sequence[str], context: PythonFileContext) -> bool:
    if statement.end_lineno is None or statement.end_col_offset is None or context.tree is None:
        return False
    body = context.tree.body
    index = body.index(statement)
    return (
        index > 0
        and statement.col_offset == 0
        and not lines[statement.lineno - 2].rstrip("\r\n").endswith("\\")
        and not lines[statement.end_lineno - 1].encode()[statement.end_col_offset :].strip()
        and comment_line_numbers(context.source).isdisjoint(range(statement.lineno - 1, statement.end_lineno + 1))
        and not (
            index + 1 < len(body)
            and isinstance(following := body[index + 1], ast.Expr)
            and isinstance(following.value, ast.Constant)
        )
    )
