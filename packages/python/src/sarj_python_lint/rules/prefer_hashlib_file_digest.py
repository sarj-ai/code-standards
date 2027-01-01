import ast
from dataclasses import dataclass
from itertools import pairwise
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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._comments import script_metadata
from sarj_python_lint.rules._pathlib_receivers import PathReceivers
from sarj_python_lint.rules._runtime_names import RuntimeNames
from sarj_python_lint.rules._statement_blocks import statement_blocks


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext


_ALGORITHMS: Final = frozenset(
    {
        "blake2b",
        "blake2s",
        "md5",
        "sha1",
        "sha224",
        "sha256",
        "sha384",
        "sha3_224",
        "sha3_256",
        "sha3_384",
        "sha3_512",
        "sha512",
    }
)


@dataclass(frozen=True, slots=True)
class _HashedFile:
    created: ast.Assign
    constructor: ast.expr
    algorithm: str
    digest: str
    opened: ast.With
    opener: ast.Call
    stream: str
    loop: ast.For | ast.While
    chunk: str


@final
class PreferHashlibFileDigest(Rule):
    id = "prefer-hashlib-file-digest"
    code = "SARJ857"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Hash a whole file with hashlib.file_digest instead of a hand-written read loop.",
        rationale=(
            "Each hand-written loop picks its own chunk size and end-of-file check, and a mistake in either hashes only "
            "part of the file. hashlib.file_digest, available since Python 3.11, reads the whole file in bounded memory."
        ),
        remediation=(
            'Inside the `with` block, write `digest = hashlib.file_digest(stream, "sha256")` and remove the empty hash '
            "object and the loop."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            'Only a new hashlib object without arguments, followed directly by `with path.open("rb")` or `with open(path, "rb")` whose whole body is the read loop, is reported. The loop must be `while chunk := stream.read(size)` or `for chunk in iter(lambda: stream.read(size), b"")` and only update the hash.',
            "Loops that also copy, count or frame the chunks, and hashes that cover more than one file, are not reported. Neither is `hashlib.sha256(path.read_bytes())`, which is fine for small files.",
            "`while True` loops with a break are left to prefer-walrus-stream-loop, which rewrites the common form into one that this rule reads.",
            "The fix needs `import hashlib` and a file opened by the builtin open or a proven pathlib.Path, because other openers may return objects that file_digest rejects. It is withheld for comments or semicolons in the replaced lines, when the function uses the chunk elsewhere, and inside another `try` or `with`, where a handler may use the empty hash after a failed open.",
            "Generated files are not checked, and neither are projects or scripts whose `requires-python` allows Python before 3.11. Versions declared only in setup.py, setup.cfg, Poetry or Ruff settings are not read.",
            "file_digest never finishes on a `mock_open` handle, so a test that replaces `open` needs a real file.",
        ),
        examples={
            "read-loop": RuleExample(
                title="The function repeats what file_digest does",
                outcome=ExampleOutcome.MATCH,
                files={
                    "checksums.py": (
                        "import hashlib\n"
                        "from pathlib import Path\n\n\n"
                        "def sha256_file(path: Path) -> str:\n"
                        "    digest = hashlib.sha256()\n"
                        '    with path.open("rb") as stream:\n'
                        "        while chunk := stream.read(65536):\n"
                        "            digest.update(chunk)\n"
                        "    return digest.hexdigest()\n"
                    )
                },
                fixed_files={
                    "checksums.py": (
                        "import hashlib\n"
                        "from pathlib import Path\n\n\n"
                        "def sha256_file(path: Path) -> str:\n"
                        '    with path.open("rb") as stream:\n'
                        '        digest = hashlib.file_digest(stream, "sha256")\n'
                        "    return digest.hexdigest()\n"
                    )
                },
                focus_path="checksums.py",
                expected_count=1,
                public=True,
            ),
            "copy-and-hash": RuleExample(
                title="The loop also writes each chunk",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "checksums.py": (
                        "import hashlib\n"
                        "from pathlib import Path\n\n\n"
                        "def copy(source: Path, target: Path) -> str:\n"
                        "    digest = hashlib.sha256()\n"
                        '    with source.open("rb") as reader, target.open("wb") as writer:\n'
                        "        while chunk := reader.read(65536):\n"
                        "            digest.update(chunk)\n"
                        "            writer.write(chunk)\n"
                        "    return digest.hexdigest()\n"
                    )
                },
                focus_path="checksums.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated:
            return []
        names = RuntimeNames(context)
        found = [
            hashed
            for block in statement_blocks(context.tree, include_module=True)
            for created, opened in pairwise(block)
            if (hashed := _hashed_file(created, opened, names)) is not None
            and not context.suppressions.is_suppressed(hashed.loop.lineno, self.code)
        ]
        if not found or _supports_python_before_file_digest(context):
            return []
        paths = PathReceivers(context, names)
        return sorted(
            (
                Diagnostic(
                    path=context.path,
                    line=hashed.loop.lineno,
                    col=hashed.loop.col_offset + 1,
                    code=self.code,
                    message=(
                        f"This loop hashes the whole file by hand; use "
                        f'`{hashed.digest} = hashlib.file_digest({hashed.stream}, "{hashed.algorithm}")`.'
                    ),
                    severity=Severity.WARNING,
                    fixes=_fixes(hashed, context, paths),
                )
                for hashed in found
            ),
            key=lambda item: (item.line, item.col),
        )


def _supports_python_before_file_digest(context: PythonFileContext) -> bool:
    metadata = script_metadata(context.source)
    return context.session.python_target.has_script_support_before(
        context.path, metadata.requires_python if metadata is not None else None, python_minor=11
    )


def _hashed_file(created: ast.stmt, opened: ast.stmt, names: RuntimeNames) -> _HashedFile | None:
    match created, opened:
        case (
            ast.Assign(targets=[ast.Name(id=digest)], value=ast.Call(func=constructor, args=[], keywords=[])),
            ast.With(
                items=[ast.withitem(context_expr=ast.Call() as opener, optional_vars=ast.Name(id=stream))],
                body=[ast.For() | ast.While() as loop],
            ),
        ):
            pass
        case _:
            return None
    algorithm = (names.imported_qualified(constructor) or "").removeprefix("hashlib.")
    chunk = _read_chunk(loop, stream, names)
    if (
        chunk is None
        or algorithm not in _ALGORITHMS
        or len({digest, stream, chunk}) != len((digest, stream, chunk))
        or not _opens_for_binary_reading(opener, names)
        or not _only_updates(loop, digest, chunk)
    ):
        return None
    return _HashedFile(created, constructor, algorithm, digest, opened, opener, stream, loop, chunk)


def _opens_for_binary_reading(opener: ast.Call, names: RuntimeNames) -> bool:
    match opener:
        case ast.Call(func=ast.Attribute(attr="open"), args=[ast.Constant(value="rb")], keywords=[]):
            return True
        case ast.Call(func=ast.Name(id="open") as function, args=[_, ast.Constant(value="rb")], keywords=[]):
            return names.builtin(function)
        case _:
            return False


def _read_chunk(loop: ast.For | ast.While, stream: str, names: RuntimeNames) -> str | None:
    match loop:
        case ast.While(test=ast.NamedExpr(target=ast.Name(id=chunk), value=read), orelse=[]):
            return chunk if _reads_block(read, stream) else None
        case ast.For(
            target=ast.Name(id=chunk),
            iter=ast.Call(
                func=ast.Name(id="iter") as function,
                args=[ast.Lambda(args=parameters, body=read), ast.Constant(value=b"")],
                keywords=[],
            ),
            orelse=[],
        ):
            return (
                chunk if _reads_block(read, stream) and not _takes_any(parameters) and names.builtin(function) else None
            )
        case _:
            return None


def _takes_any(parameters: ast.arguments) -> bool:
    return any(isinstance(node, ast.arg) for node in walk(parameters))


def _reads_block(read: ast.expr, stream: str) -> bool:
    match read:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="read"), args=[size], keywords=[]):
            return name == stream and all(
                isinstance(node, ast.Constant | ast.Name | ast.Attribute | ast.BinOp | ast.operator | ast.expr_context)
                for node in walk(size)
            )
        case _:
            return False


def _only_updates(loop: ast.For | ast.While, digest: str, chunk: str) -> bool:
    match loop.body:
        case [
            ast.Expr(
                value=ast.Call(
                    func=ast.Attribute(value=ast.Name(id=target), attr="update"), args=[ast.Name(id=value)], keywords=[]
                )
            )
        ]:
            return target == digest and value == chunk
        case _:
            return False


def _fixes(hashed: _HashedFile, context: PythonFileContext, paths: PathReceivers) -> tuple[Fix, ...]:
    match hashed.constructor:
        case ast.Attribute(value=ast.Name(id=module)):
            pass
        case _:
            return ()
    if (
        _unproven_opener(hashed.opener, paths)
        or _chunk_outlives_loop(hashed, context)
        or _failed_open_may_be_handled(hashed, context)
        or _comment_or_second_statement(hashed, context)
        or hashed.loop.end_col_offset is None
    ):
        return ()
    call = f'{hashed.digest} = {module}.file_digest({hashed.stream}, "{hashed.algorithm}")'
    return (
        Fix(
            "Hash the file with hashlib.file_digest",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (
                TextEdit(
                    hashed.created.lineno,
                    hashed.created.col_offset + 1,
                    hashed.opened.lineno,
                    hashed.opened.col_offset + 1,
                    "",
                ),
                TextEdit(
                    hashed.loop.lineno,
                    hashed.loop.col_offset + 1,
                    hashed.loop.end_lineno or hashed.loop.lineno,
                    hashed.loop.end_col_offset + 1,
                    call,
                ),
            ),
        ),
    )


def _unproven_opener(opener: ast.Call, paths: PathReceivers) -> bool:
    return isinstance(opener.func, ast.Attribute) and paths.path_sources(opener.func.value) is None


def _chunk_outlives_loop(hashed: _HashedFile, context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    if hashed.chunk in inventory.external_bindings or hashed.digest in inventory.external_bindings:
        return True
    scope = inventory.scope(hashed.loop)
    inside = frozenset(walk(hashed.loop))
    return any(
        node.id == hashed.chunk
        and not isinstance(node.ctx, ast.Store)
        and node not in inside
        and _is_within(node, scope, inventory.parents)
        for node in context.nodes(ast.Name)
    )


def _comment_or_second_statement(hashed: _HashedFile, context: PythonFileContext) -> bool:
    replaced = "\n".join(context.source_lines[hashed.created.lineno - 1 : hashed.loop.end_lineno])
    return "#" in replaced or ";" in replaced


def _failed_open_may_be_handled(hashed: _HashedFile, context: PythonFileContext) -> bool:
    scope = context.binding_inventory.scope(hashed.opened)
    parent = context.parents.get(hashed.opened)
    while parent is not None and parent is not scope:
        if isinstance(parent, ast.Try | ast.TryStar | ast.With | ast.AsyncWith):
            return True
        parent = context.parents.get(parent)
    return False


def _is_within(node: ast.AST, scope: ast.AST | None, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current: ast.AST | None = node
    while current is not None and current is not scope:
        current = parents.get(current)
    return current is scope
