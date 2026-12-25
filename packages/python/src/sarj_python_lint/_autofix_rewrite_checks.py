from __future__ import annotations

import ast
import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import cached_property
from io import StringIO
import re
import sys
import tokenize
from typing import TYPE_CHECKING, final

from sarj_rule_contracts import apply_edits

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules import REGISTRY
from sarj_python_lint.rules._closed_helpers import dynamic_namespace


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from sarj_rule_contracts import TextEdit


_FRAME_ACCESS = frozenset(
    {
        "_getframe",
        "_getframemodulename",
        "_current_frames",
        "currentframe",
        "getouterframes",
        "getinnerframes",
        "getframeinfo",
        "getargvalues",
        "get_stack",
        "settrace",
        "setprofile",
        "settrace_all_threads",
        "setprofile_all_threads",
        "f_back",
        "f_code",
        "tb_frame",
        "gi_frame",
        "cr_frame",
        "ag_frame",
        "__closure__",
        "co_firstlineno",
        "getsource",
        "getsourcelines",
        "getmembers",
        "monitoring",
    }
)
_RUFF_TIMEOUT_SECONDS = 5
_RUFF_LINT_FAILURES = frozenset({0, 1})
_RUFF_CHECK = ("check", "--output-format", "concise", "--preview", "--no-fix", "--extend-select", "SIM102,E30,EM10")
_RUFF_DIAGNOSTIC = re.compile(r"^.+:\d+:\d+: (.+)$", re.MULTILINE)
_LAYOUT_TOKENS = frozenset({tokenize.INDENT, tokenize.DEDENT, tokenize.NL, tokenize.NEWLINE, tokenize.ENDMARKER})


@final
class RewriteChecks:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context

    @cached_property
    def observes_namespace(self) -> bool:
        return dynamic_namespace(self.context) or self.observes_frames

    @cached_property
    def observes_frames(self) -> bool:
        return any(_frame_access(node) for node in self.context.nodes(ast.Name, ast.Attribute, ast.alias, ast.Constant))

    @cached_property
    def _errors(self) -> Counter[str]:
        return _errors(self.context)

    @cached_property
    def _ruff_findings(self) -> Counter[str] | None:
        return _ruff_findings(self.context.path, self.context.source)

    def removes_finding(self, edits: Sequence[TextEdit], code: str, *, without_adding: frozenset[str]) -> bool:
        after = PythonFileContext(self.context.path, apply_edits(self.context.source, edits), self.context.session)
        return (
            after.tree is not None
            and _removes_finding(self.context, after, code)
            and not any(_adds_finding(self.context, after, other) for other in without_adding)
        )

    def preserves_checks(self, edits: Sequence[TextEdit], code: str) -> bool:
        updated = apply_edits(self.context.source, edits)
        after = PythonFileContext(self.context.path, updated, self.context.session)
        return (
            after.tree is not None
            and _removes_finding(self.context, after, code)
            and _formatter_preserves_tokens(after.path, updated)
            and self._preserves_ruff_findings(updated)
            and not (_errors(after) - self._errors)
        )

    def _preserves_ruff_findings(self, source: str) -> bool:
        if self._ruff_findings is None:
            return False
        after = _ruff_findings(self.context.path, source)
        return after is not None and not (after - self._ruff_findings)


def _frame_access(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name) | ast.alias(name=name) | ast.Constant(value=str() as name):
            return name in _FRAME_ACCESS
        case _:
            return False


def _errors(context: PythonFileContext) -> Counter[str]:
    return Counter(
        f"{item.code} {_finding_message(item.code, item.message)}"
        for rule_type in REGISTRY.values()
        for item in rule_type().check_context(context)
        if item.severity is Severity.ERROR and not context.suppressions.is_suppressed(item.line, item.code)
    )


def _removes_finding(before: PythonFileContext, after: PythonFileContext, code: str) -> bool:
    original, updated = _messages(before, code), _messages(after, code)
    return bool(original - updated) and not (updated - original)


def _adds_finding(before: PythonFileContext, after: PythonFileContext, code: str) -> bool:
    return bool(_messages(after, code) - _messages(before, code))


def _messages(context: PythonFileContext, code: str) -> Counter[str]:
    return Counter(
        _finding_message(code, item.message)
        for rule_type in REGISTRY.values()
        if rule_type.code == code
        for item in rule_type().check_context(context)
    )


def _finding_message(code: str, message: str) -> str:
    return re.sub(r"\(referenced at line \d+\)", "", message) if code == "SARJ023" else message


def _formatter_preserves_tokens(path: Path, source: str) -> bool:
    formatted = _run_ruff(path, source, ("format",), accepted=frozenset({0}))
    try:
        return formatted is not None and _source_tokens(formatted) == _source_tokens(source)
    except tokenize.TokenError:
        return False


def _ruff_findings(path: Path, source: str) -> Counter[str] | None:
    if (output := _run_ruff(path, source, _RUFF_CHECK, accepted=_RUFF_LINT_FAILURES)) is None:
        return None
    findings = Counter(_RUFF_DIAGNOSTIC.findall(output))
    return findings if findings or output.strip() == "All checks passed!" else None


def _run_ruff(path: Path, source: str, arguments: tuple[str, ...], *, accepted: frozenset[int]) -> str | None:
    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            return worker.submit(asyncio.run, _ruff_output(str(path.absolute()), source, arguments, accepted)).result()
    except OSError, TimeoutError, UnicodeError:
        return None


async def _ruff_output(filename: str, source: str, arguments: tuple[str, ...], accepted: frozenset[int]) -> str | None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "ruff",
        *arguments,
        "--no-cache",
        "--stdin-filename",
        filename,
        "-",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(_RUFF_TIMEOUT_SECONDS):
            output, _ = await process.communicate(source.encode("utf-8"))
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()
    return output.decode("utf-8") if process.returncode in accepted else None


def _source_tokens(source: str) -> tuple[str, ...]:
    return tuple(
        f"{token.type}:{token.string}"
        for token in tokenize.generate_tokens(StringIO(source, newline=None).readline)
        if token.type not in _LAYOUT_TOKENS
    )
