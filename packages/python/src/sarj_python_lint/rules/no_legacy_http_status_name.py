import ast
from dataclasses import dataclass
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


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_HTTP_STATUS_SINCE: Final = (3, 13)
_STARLETTE_STATUS_SINCE: Final = (0, 48)
_HTTP_SOURCES: Final = frozenset({"http"})
_STARLETTE_STATUS_MODULES: Final = frozenset({"fastapi.status", "starlette.status"})

_HTTP_STATUS_RENAMES: Final[Mapping[str, str]] = {
    "REQUEST_ENTITY_TOO_LARGE": "CONTENT_TOO_LARGE",
    "REQUEST_URI_TOO_LONG": "URI_TOO_LONG",
    "REQUESTED_RANGE_NOT_SATISFIABLE": "RANGE_NOT_SATISFIABLE",
    "UNPROCESSABLE_ENTITY": "UNPROCESSABLE_CONTENT",
}

_STARLETTE_STATUS_RENAMES: Final[Mapping[str, str]] = {
    "HTTP_413_REQUEST_ENTITY_TOO_LARGE": "HTTP_413_CONTENT_TOO_LARGE",
    "HTTP_414_REQUEST_URI_TOO_LONG": "HTTP_414_URI_TOO_LONG",
    "HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE": "HTTP_416_RANGE_NOT_SATISFIABLE",
    "HTTP_422_UNPROCESSABLE_ENTITY": "HTTP_422_UNPROCESSABLE_CONTENT",
}

_PY313_PROJECT: Final = '[project]\nname = "example"\nversion = "0.1"\nrequires-python = ">=3.13"\n'
_PY312_PROJECT: Final = '[project]\nname = "example"\nversion = "0.1"\nrequires-python = ">=3.12"\n'
_STARLETTE_PROJECT: Final = '[project]\nname = "example"\nversion = "0.1"\ndependencies = ["starlette>=0.48"]\n'

_BAD_HTTP_STATUS: Final = (
    "from http import HTTPStatus\n\n\n"
    "def validation_status() -> HTTPStatus:\n"
    "    return HTTPStatus.UNPROCESSABLE_ENTITY\n"
)
_GOOD_HTTP_STATUS: Final = (
    "from http import HTTPStatus\n\n\n"
    "def validation_status() -> HTTPStatus:\n"
    "    return HTTPStatus.UNPROCESSABLE_CONTENT\n"
)
_BAD_STARLETTE_STATUS: Final = (
    "from fastapi import status\n\n\n"
    "def payload_too_large() -> int:\n"
    "    return status.HTTP_413_REQUEST_ENTITY_TOO_LARGE\n"
)
_GOOD_STARLETTE_STATUS: Final = (
    "from fastapi import status\n\n\ndef payload_too_large() -> int:\n    return status.HTTP_413_CONTENT_TOO_LARGE\n"
)


@dataclass(frozen=True, slots=True)
class _SourceBuffer:
    raw_lines: tuple[bytes, ...]
    source_hash: str


@dataclass(frozen=True, slots=True)
class _LegacyStatusHit:
    line: int
    col: int
    old_name: str
    new_name: str
    source_label: str
    deprecated_runtime: bool
    fixes: tuple[Fix, ...]


@final
class NoLegacyHttpStatusName(Rule):
    id = "no-legacy-http-status-name"
    code = "SARJ889"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Use canonical RFC 9110 HTTP status constant names instead of legacy aliases.",
        rationale=(
            "RFC 9110 renamed HTTP status codes 413, 414, 416, and 422 to Content Too Large, URI Too Long, "
            "Range Not Satisfiable, and Unprocessable Content. Python 3.13 made those the canonical `http.HTTPStatus` "
            "members (keeping the old names as aliases), and Starlette 0.48 deprecated the matching `starlette.status` "
            "and `fastapi.status` constants with runtime `DeprecationWarning`s. Mixing legacy aliases with canonical "
            "names splits searches and triggers deprecation warnings under Starlette."
        ),
        remediation=(
            "Replace the legacy constant with its canonical RFC 9110 name (`CONTENT_TOO_LARGE`, `URI_TOO_LONG`, "
            "`RANGE_NOT_SATISFIABLE`, or `UNPROCESSABLE_CONTENT`, and the matching `HTTP_4xx_*` names in "
            "`starlette.status` / `fastapi.status`)."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "`http.HTTPStatus` aliases are reported only when the nearest `pyproject.toml` declares "
                "`requires-python` >= 3.13. Projects targeting Python 3.12 or earlier, and standalone files without a "
                "`pyproject.toml`, are not reported."
            ),
            (
                "`starlette.status` and `fastapi.status` deprecated constants are reported only when the nearest "
                "`pyproject.toml` or `uv.lock` resolves Starlette 0.48 or newer."
            ),
            (
                "Only module-level imports resolved unambiguously to `http.HTTPStatus`, `starlette.status`, or "
                "`fastapi.status` are checked. Custom enums, `httpx.codes`, string literals, and generated files are ignored."
            ),
            (
                "Safe autofix rewrites attribute accesses and aliased `from ... import OLD as ALIAS` statements. "
                "Unaliased `from starlette.status import HTTP_422_UNPROCESSABLE_ENTITY` imports are reported without "
                "an autofix so callers and re-exports are updated deliberately."
            ),
        ),
        examples={
            "legacy-http-status": RuleExample(
                title="Legacy HTTPStatus alias on Python 3.13+",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _PY313_PROJECT, "api.py": _BAD_HTTP_STATUS},
                focus_path="api.py",
                expected_count=1,
                public=True,
                fixed_files={"api.py": _GOOD_HTTP_STATUS},
            ),
            "canonical-http-status": RuleExample(
                title="Canonical RFC 9110 HTTPStatus member",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _PY313_PROJECT, "api.py": _GOOD_HTTP_STATUS},
                focus_path="api.py",
                expected_count=0,
                public=True,
            ),
            "deprecated-starlette-status": RuleExample(
                title="Deprecated FastAPI/Starlette status constant on Starlette 0.48+",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _STARLETTE_PROJECT, "api.py": _BAD_STARLETTE_STATUS},
                focus_path="api.py",
                expected_count=1,
                public=False,
                fixed_files={"api.py": _GOOD_STARLETTE_STATUS},
            ),
            "canonical-starlette-status": RuleExample(
                title="Canonical FastAPI/Starlette status constant",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _STARLETTE_PROJECT, "api.py": _GOOD_STARLETTE_STATUS},
                focus_path="api.py",
                expected_count=0,
                public=False,
            ),
            "python-312-project": RuleExample(
                title="Project still targeting Python 3.12 keeps legacy HTTPStatus name",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _PY312_PROJECT, "api.py": _BAD_HTTP_STATUS},
                focus_path="api.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or context.tree is None
            or not any(name in context.symbol_source for name in _HTTP_STATUS_RENAMES)
        ):
            return []

        buf = _SourceBuffer(
            raw_lines=tuple(context.source.removeprefix("\ufeff").encode("utf-8").splitlines(keepends=True)),
            source_hash=python_source_hash(context.source),
        )

        http_hits = _find_http_status_hits(context, buf, self.code)
        starlette_hits = _find_starlette_attribute_hits(context, buf, self.code) + _find_starlette_import_hits(
            context, buf, self.code
        )

        hits: list[_LegacyStatusHit] = []
        if http_hits and context.session.python_target.has_declared_minimum(context.path, _HTTP_STATUS_SINCE):
            hits.extend(http_hits)
        if starlette_hits and context.session.python_target.installs_minimum(
            context.path, "starlette", _STARLETTE_STATUS_SINCE
        ):
            hits.extend(starlette_hits)

        hits.sort(key=lambda hit: (hit.line, hit.col))
        return [_to_diagnostic(context, hit, self.code) for hit in hits]


def _is_suppressed_range(context: PythonFileContext, start_line: int, end_line: int | None, code: str) -> bool:
    if context.suppressions.is_suppressed(start_line, code):
        return True
    return end_line is not None and end_line != start_line and context.suppressions.is_suppressed(end_line, code)


def _find_http_status_hits(context: PythonFileContext, buf: _SourceBuffer, code: str) -> list[_LegacyStatusHit]:
    imports = context.imports
    hits: list[_LegacyStatusHit] = []
    for node in context.nodes(ast.Attribute):
        if (
            not isinstance(node.ctx, ast.Load)
            or (replacement := _HTTP_STATUS_RENAMES.get(node.attr)) is None
            or not imports.resolves(node.value, sources=_HTTP_SOURCES, symbol="HTTPStatus")
            or _is_suppressed_range(context, node.lineno, node.end_lineno, code)
        ):
            continue
        hits.append(
            _LegacyStatusHit(
                line=node.lineno,
                col=node.col_offset + 1,
                old_name=node.attr,
                new_name=replacement,
                source_label="HTTPStatus",
                deprecated_runtime=False,
                fixes=_attribute_fix(node, buf, old_name=node.attr, new_name=replacement),
            )
        )
    return hits


def _find_starlette_attribute_hits(context: PythonFileContext, buf: _SourceBuffer, code: str) -> list[_LegacyStatusHit]:
    hits: list[_LegacyStatusHit] = []
    for node in context.nodes(ast.Attribute):
        if (
            not isinstance(node.ctx, ast.Load)
            or (replacement := _STARLETTE_STATUS_RENAMES.get(node.attr)) is None
            or (source_label := _starlette_attribute_owner(context, node)) is None
            or _is_suppressed_range(context, node.lineno, node.end_lineno, code)
        ):
            continue
        hits.append(
            _LegacyStatusHit(
                line=node.lineno,
                col=node.col_offset + 1,
                old_name=node.attr,
                new_name=replacement,
                source_label=source_label,
                deprecated_runtime=True,
                fixes=_attribute_fix(node, buf, old_name=node.attr, new_name=replacement),
            )
        )
    return hits


def _starlette_attribute_owner(context: PythonFileContext, node: ast.Attribute) -> str | None:
    imports = context.imports
    if (owner := imports.resolved_qualified_name(node.value)) in _STARLETTE_STATUS_MODULES:
        return owner
    if imports.resolved_symbol(node, sources=_STARLETTE_STATUS_MODULES) == node.attr:
        qualified = imports.resolved_qualified_name(node)
        return qualified.rpartition(".")[0] if qualified is not None else "starlette.status"
    return None


def _find_starlette_import_hits(context: PythonFileContext, buf: _SourceBuffer, code: str) -> list[_LegacyStatusHit]:
    if context.tree is None:
        return []
    hits: list[_LegacyStatusHit] = []
    for import_node in context.tree.body:
        if (
            not isinstance(import_node, ast.ImportFrom)
            or import_node.level != 0
            or import_node.module not in _STARLETTE_STATUS_MODULES
        ):
            continue
        for alias in import_node.names:
            if (
                (replacement := _STARLETTE_STATUS_RENAMES.get(alias.name)) is None
                or _is_suppressed_range(context, import_node.lineno, alias.lineno, code)
                or _is_suppressed_range(context, alias.lineno, alias.end_lineno, code)
            ):
                continue
            fixes = (
                _alias_fix(alias, buf, old_name=alias.name, new_name=replacement) if alias.asname is not None else ()
            )
            hits.append(
                _LegacyStatusHit(
                    line=alias.lineno,
                    col=alias.col_offset + 1,
                    old_name=alias.name,
                    new_name=replacement,
                    source_label=import_node.module,
                    deprecated_runtime=True,
                    fixes=fixes,
                )
            )
    return hits


def _text_replacement_fix(
    raw_lines: Sequence[bytes],
    *,
    line: int,
    start_zero: int,
    end_zero: int,
    old_name: str,
    new_name: str,
    source_hash: str,
) -> tuple[Fix, ...]:
    if (
        line < 1
        or line > len(raw_lines)
        or start_zero < 0
        or raw_lines[line - 1][start_zero:end_zero] != old_name.encode("ascii")
    ):
        return ()
    return (
        Fix(
            title=f"Replace `{old_name}` with `{new_name}`",
            edits=(
                TextEdit(
                    start_line=line,
                    start_col=start_zero + 1,
                    end_line=line,
                    end_col=end_zero + 1,
                    replacement=new_name,
                ),
            ),
            safety=AutofixPolicy.SAFE,
            source_hash=source_hash,
        ),
    )


def _attribute_fix(node: ast.Attribute, buf: _SourceBuffer, *, old_name: str, new_name: str) -> tuple[Fix, ...]:
    if node.end_lineno is None or node.end_col_offset is None:
        return ()
    return _text_replacement_fix(
        buf.raw_lines,
        line=node.end_lineno,
        start_zero=node.end_col_offset - len(old_name),
        end_zero=node.end_col_offset,
        old_name=old_name,
        new_name=new_name,
        source_hash=buf.source_hash,
    )


def _alias_fix(alias: ast.alias, buf: _SourceBuffer, *, old_name: str, new_name: str) -> tuple[Fix, ...]:
    return _text_replacement_fix(
        buf.raw_lines,
        line=alias.lineno,
        start_zero=alias.col_offset,
        end_zero=alias.col_offset + len(old_name),
        old_name=old_name,
        new_name=new_name,
        source_hash=buf.source_hash,
    )


def _to_diagnostic(context: PythonFileContext, hit: _LegacyStatusHit, code: str) -> Diagnostic:
    reason = "is deprecated in Starlette 0.48+" if hit.deprecated_runtime else "is a legacy alias in Python 3.13+"
    return Diagnostic(
        path=context.path,
        line=hit.line,
        col=hit.col,
        code=code,
        message=f"`{hit.source_label}.{hit.old_name}` {reason}; use `{hit.source_label}.{hit.new_name}`.",
        severity=Severity.WARNING,
        fixes=hit.fixes,
    )
