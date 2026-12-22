from textwrap import dedent
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rules.prefer_contextvar_token_with import PreferContextvarTokenWith


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_PYPROJECT = '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n'
_PRELUDE = "from contextvars import ContextVar\n\n_run = ContextVar('run')\n\n"


def _analyze(root: Path, source: str) -> list[Diagnostic]:
    (root / "pyproject.toml").write_text(_PYPROJECT, encoding="utf-8")
    target = root / "app.py"
    target.write_text(source, encoding="utf-8")
    return analyze([PreferContextvarTokenWith.id], [target])


def test_documented_examples() -> None:
    verify_native_rule(PreferContextvarTokenWith, analyze)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            """
            @contextmanager
            def running(run):
                token = _run.set(run)
                try:
                    yield
                finally:
                    _run.reset(token)
            """,
            """
            @contextmanager
            def running(run):
                with _run.set(run):
                    yield
            """,
            id="generator",
        ),
        pytest.param(
            """
            async def capture(building):
                token = _run.set(
                    building,
                )

                try:
                    task = create_task(building())
                    await task
                finally:
                    _run.reset(token)
                return task
            """,
            """
            async def capture(building):
                with _run.set(
                    building,
                ):
                    task = create_task(building())
                    await task
                return task
            """,
            id="multi-line-value-and-code-after",
        ),
        pytest.param(
            """
            def serve(run, handler):
                token = _run.set(run)
                try: return handler()
                finally: _run.reset(token)
            """,
            """
            def serve(run, handler):
                with _run.set(run): return handler()
            """,
            id="one-line-blocks",
        ),
        pytest.param(
            """
            def nested(run, handler):
                if run:
                    token = _run.set("\u00e9")
                    try:
                        handler()  # keeps its comment
                        return "\u00e9"
                    finally:
                        _run.reset(token)
            """,
            """
            def nested(run, handler):
                if run:
                    with _run.set("\u00e9"):
                        handler()  # keeps its comment
                        return "\u00e9"
            """,
            id="nested-non-ascii",
        ),
    ],
)
def test_fix_keeps_the_body(tmp_path: Path, before: str, after: str) -> None:
    source = _PRELUDE + dedent(before)

    (finding,) = _analyze(tmp_path, source)

    fixed = apply_fixes(source, finding.fixes)
    assert fixed == _PRELUDE + dedent(after)
    assert _analyze(tmp_path, fixed) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
            def serve(run, handler):
                token = _run.set(run)
                try:
                    return handler()
                except ValueError:
                    return None
                finally:
                    _run.reset(token)
            """,
            id="except-clause",
        ),
        pytest.param(
            """
            def serve(run, handler):
                token = _run.set(run)
                # The handler reads the run.
                try:
                    return handler()
                finally:
                    _run.reset(token)
            """,
            id="comment-before-try",
        ),
        pytest.param(
            """
            def serve(run, handler):
                token = _run.set(run)
                try:
                    return handler()
                finally:
                    _run.reset(token)  # restore
            """,
            id="comment-after-reset",
        ),
        pytest.param(
            """
            def serve(run, handler):
                handler(); token = _run.set(run)
                try:
                    return handler()
                finally:
                    _run.reset(token)
            """,
            id="statement-before-the-assignment",
        ),
    ],
)
def test_reports_without_a_fix(tmp_path: Path, source: str) -> None:
    (finding,) = _analyze(tmp_path, _PRELUDE + dedent(source))

    assert finding.fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
            def serve(run, handler):
                token = _run.set(run)
                handler(token)
                try:
                    return handler()
                finally:
                    _run.reset(token)
            """,
            id="work-between-set-and-try",
        ),
        pytest.param(
            """
            def serve(run, handler):
                token = _run.set(run)
                try:
                    return handler(token.old_value)
                finally:
                    _run.reset(token)
            """,
            id="token-read-in-body",
        ),
        pytest.param(
            """
            _other = ContextVar("other")

            def serve(run, handler):
                token = _run.set(run)
                try:
                    return handler()
                finally:
                    _other.reset(token)
            """,
            id="another-variable",
        ),
        pytest.param(
            """
            def serve(gauge, run, handler):
                token = gauge.set(run)
                try:
                    return handler()
                finally:
                    gauge.reset(token)
            """,
            id="not-a-context-variable",
        ),
        pytest.param(
            """
            def serve(run, handler):
                global token
                token = _run.set(run)
                try:
                    return handler()
                finally:
                    _run.reset(token)
            """,
            id="global-token",
        ),
        pytest.param(
            """
            token = _run.set("import")
            try:
                import app.jobs
            finally:
                _run.reset(token)
            """,
            id="module-token",
        ),
    ],
)
def test_allows_other_shapes(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, _PRELUDE + dedent(source)) == []


def test_reads_positions_after_a_unicode_line_separator(tmp_path: Path) -> None:
    body = """
def serve(handler):
    "éééééé"
    token = _run.set("éé")
    try:
        return handler()
    finally:
        _run.reset(token)
"""
    source = f"{_PRELUDE}SEPARATOR = '\u2028'\n{body}"

    (finding,) = _analyze(tmp_path, source)

    assert 'with _run.set("éé"):\n        return handler()\n' in apply_fixes(source, finding.fixes)


def test_respects_a_lower_per_file_target(tmp_path: Path) -> None:
    source = _PRELUDE + dedent(
        """
        def serve(run, handler):
            token = _run.set(run)
            try:
                return handler()
            finally:
                _run.reset(token)
        """
    )
    assert len(_analyze(tmp_path, source)) == 1
    (tmp_path / "pyproject.toml").write_text(
        _PYPROJECT + '[tool.ruff.per-file-target-version]\n"app.py" = "py312"\n', encoding="utf-8"
    )

    assert analyze([PreferContextvarTokenWith.id], [tmp_path / "app.py"]) == []
