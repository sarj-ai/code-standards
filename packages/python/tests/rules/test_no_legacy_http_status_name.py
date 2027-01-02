from pathlib import Path

import pytest
from sarj_rule_contracts import RuleId
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules.no_legacy_http_status_name import NoLegacyHttpStatusName


_PY313_PYPROJECT = '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.13"\n'
_PY314_PYPROJECT = '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14,<3.15"\n'
_PY312_PYPROJECT = '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.12,<3.15"\n'
_STARLETTE_048_PYPROJECT = '[project]\nname = "app"\nversion = "0.1.0"\ndependencies = ["starlette>=0.48"]\n'
_STARLETTE_047_PYPROJECT = '[project]\nname = "app"\nversion = "0.1.0"\ndependencies = ["starlette>=0.47,<0.48"]\n'
_STARLETTE_LOCK = 'version = 1\n\n[[package]]\nname = "starlette"\nversion = "1.11.1"\n'
_STARLETTE_OLD_LOCK = 'version = 1\n\n[[package]]\nname = "starlette"\nversion = "0.47.3"\n'


def _run(tmp_path: Path, source: str, *, pyproject: str | None = _PY313_PYPROJECT, uv_lock: str | None = None):
    if pyproject is not None:
        (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    if uv_lock is not None:
        (tmp_path / "uv.lock").write_text(uv_lock, encoding="utf-8")
    target = tmp_path / "app.py"
    target.write_text(source, encoding="utf-8")
    return analyze([NoLegacyHttpStatusName.id], [target])


def test_documented_examples() -> None:
    verify_native_rule(NoLegacyHttpStatusName, analyze)


@pytest.mark.parametrize(
    ("old_name", "new_name"),
    [
        ("REQUEST_ENTITY_TOO_LARGE", "CONTENT_TOO_LARGE"),
        ("REQUEST_URI_TOO_LONG", "URI_TOO_LONG"),
        ("REQUESTED_RANGE_NOT_SATISFIABLE", "RANGE_NOT_SATISFIABLE"),
        ("UNPROCESSABLE_ENTITY", "UNPROCESSABLE_CONTENT"),
    ],
)
def test_reports_and_fixes_all_http_status_aliases(tmp_path: Path, old_name: str, new_name: str) -> None:
    source = f"from http import HTTPStatus\n\nCODE = HTTPStatus.{old_name}\n"
    diags = _run(tmp_path, source, pyproject=_PY314_PYPROJECT)
    assert len(diags) == 1
    assert diags[0].code == "SARJ889"
    assert new_name in diags[0].message
    fixed = apply_fixes(source, [fix for d in diags for fix in d.fixes])
    assert fixed == f"from http import HTTPStatus\n\nCODE = HTTPStatus.{new_name}\n"
    assert _run(tmp_path, fixed, pyproject=_PY314_PYPROJECT) == []


def test_resolves_http_status_aliases_and_qualified_module_access(tmp_path: Path) -> None:
    source = (
        "import http\n"
        "from http import HTTPStatus as HS\n\n"
        'MSG = "مرحبا"\n'
        "PAIR = (http.HTTPStatus.REQUEST_ENTITY_TOO_LARGE, HS.UNPROCESSABLE_ENTITY)\n"
        "MULTI = (\n"
        "    HS\n"
        "    .REQUESTED_RANGE_NOT_SATISFIABLE\n"
        ")\n"
    )
    diags = _run(tmp_path, source)
    assert len(diags) == 3
    fixed = apply_fixes(source, [fix for d in diags for fix in d.fixes])
    assert fixed == (
        "import http\n"
        "from http import HTTPStatus as HS\n\n"
        'MSG = "مرحبا"\n'
        "PAIR = (http.HTTPStatus.CONTENT_TOO_LARGE, HS.UNPROCESSABLE_CONTENT)\n"
        "MULTI = (\n"
        "    HS\n"
        "    .RANGE_NOT_SATISFIABLE\n"
        ")\n"
    )
    assert _run(tmp_path, fixed) == []


@pytest.mark.parametrize("pyproject", [_PY312_PYPROJECT, None])
def test_ignores_http_status_when_python_below_313_or_unknown(tmp_path: Path, pyproject: str | None) -> None:
    source = "from http import HTTPStatus\n\nCODE = HTTPStatus.UNPROCESSABLE_ENTITY\n"
    assert _run(tmp_path, source, pyproject=pyproject) == []


@pytest.mark.parametrize(
    ("import_line", "expr", "expected_expr"),
    [
        ("from fastapi import status", "status.HTTP_422_UNPROCESSABLE_ENTITY", "status.HTTP_422_UNPROCESSABLE_CONTENT"),
        ("from starlette import status as s", "s.HTTP_413_REQUEST_ENTITY_TOO_LARGE", "s.HTTP_413_CONTENT_TOO_LARGE"),
        (
            "import starlette.status",
            "starlette.status.HTTP_414_REQUEST_URI_TOO_LONG",
            "starlette.status.HTTP_414_URI_TOO_LONG",
        ),
        (
            "import starlette.status as st",
            "st.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE",
            "st.HTTP_416_RANGE_NOT_SATISFIABLE",
        ),
        (
            "import fastapi",
            "fastapi.status.HTTP_422_UNPROCESSABLE_ENTITY",
            "fastapi.status.HTTP_422_UNPROCESSABLE_CONTENT",
        ),
    ],
)
def test_reports_and_fixes_starlette_and_fastapi_status_attributes(
    tmp_path: Path, import_line: str, expr: str, expected_expr: str
) -> None:
    source = f"{import_line}\n\nCODE = {expr}\n"
    diags = _run(tmp_path, source, pyproject=_STARLETTE_048_PYPROJECT)
    assert len(diags) == 1
    assert diags[0].code == "SARJ889"
    fixed = apply_fixes(source, [fix for d in diags for fix in d.fixes])
    assert fixed == f"{import_line}\n\nCODE = {expected_expr}\n"
    assert _run(tmp_path, fixed, pyproject=_STARLETTE_048_PYPROJECT) == []


def test_starlette_version_resolved_from_uv_lock(tmp_path: Path) -> None:
    source = "from fastapi import status\n\nCODE = status.HTTP_422_UNPROCESSABLE_ENTITY\n"
    diags = _run(tmp_path, source, pyproject='[project]\nname = "app"\nversion = "0.1.0"\n', uv_lock=_STARLETTE_LOCK)
    assert len(diags) == 1
    diags_old = _run(
        tmp_path, source, pyproject='[project]\nname = "app"\nversion = "0.1.0"\n', uv_lock=_STARLETTE_OLD_LOCK
    )
    assert diags_old == []
    assert _run(tmp_path, source, pyproject=_STARLETTE_047_PYPROJECT) == []


def test_direct_starlette_from_import_fixes_only_aliased_form(tmp_path: Path) -> None:
    aliased = "from starlette.status import HTTP_422_UNPROCESSABLE_ENTITY as UNPROC\n\nCODE = UNPROC\n"
    diags = _run(tmp_path, aliased, pyproject=_STARLETTE_048_PYPROJECT)
    assert len(diags) == 1
    fixed = apply_fixes(aliased, [fix for d in diags for fix in d.fixes])
    assert fixed == "from starlette.status import HTTP_422_UNPROCESSABLE_CONTENT as UNPROC\n\nCODE = UNPROC\n"
    assert _run(tmp_path, fixed, pyproject=_STARLETTE_048_PYPROJECT) == []

    unaliased = "from starlette.status import HTTP_422_UNPROCESSABLE_ENTITY\n\nCODE = HTTP_422_UNPROCESSABLE_ENTITY\n"
    unaliased_diags = _run(tmp_path, unaliased, pyproject=_STARLETTE_048_PYPROJECT)
    assert len(unaliased_diags) == 1
    assert unaliased_diags[0].fixes == ()

    compat_shim = (
        "try:\n"
        "    from starlette.status import HTTP_422_UNPROCESSABLE_CONTENT as UNPROC\n"
        "except ImportError:\n"
        "    from starlette.status import HTTP_422_UNPROCESSABLE_ENTITY as UNPROC\n\n"
        "CODE = UNPROC\n"
    )
    assert _run(tmp_path, compat_shim, pyproject=_STARLETTE_048_PYPROJECT) == []


def test_ignores_near_misses_and_suppressions(tmp_path: Path) -> None:
    source = (
        "from http import HTTPStatus\n"
        "import httpx\n\n"
        "class FakeStatus:\n"
        "    UNPROCESSABLE_ENTITY = 422\n"
        "    HTTP_422_UNPROCESSABLE_ENTITY = 422\n\n"
        "A = FakeStatus.UNPROCESSABLE_ENTITY\n"
        "B = FakeStatus.HTTP_422_UNPROCESSABLE_ENTITY\n"
        "C = httpx.codes.UNPROCESSABLE_ENTITY\n"
        'D = "HTTPStatus.UNPROCESSABLE_ENTITY"\n'
        "E = HTTPStatus.UNPROCESSABLE_CONTENT\n"
        "F = HTTPStatus.UNPROCESSABLE_ENTITY  # sarj-noqa: SARJ889 -- keep legacy alias in fixture\n"
    )
    assert _run(tmp_path, source, pyproject=_PY314_PYPROJECT, uv_lock=_STARLETTE_LOCK) == []


def test_ignores_rebound_http_status_and_generated_files(tmp_path: Path) -> None:
    rebound = "from http import HTTPStatus\n\nHTTPStatus = object()\nCODE = HTTPStatus.UNPROCESSABLE_ENTITY\n"
    assert _run(tmp_path, rebound) == []

    generated = (
        "# Code generated by openapi-generator. DO NOT EDIT.\n"
        "from http import HTTPStatus\n\n"
        "CODE = HTTPStatus.UNPROCESSABLE_ENTITY\n"
    )
    assert _run(tmp_path, generated) == []


def test_fix_source_preserves_same_line_non_ascii_and_converges(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(_PY314_PYPROJECT, encoding="utf-8")
    target = tmp_path / "unicode_case.py"
    source = (
        "from http import HTTPStatus\n\n"
        'ERR = ("مرحبا", HTTPStatus.UNPROCESSABLE_ENTITY, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)\n'
    )
    target.write_text(source, encoding="utf-8")
    fixed = fix_source(target, source, rule_ids=(RuleId(NoLegacyHttpStatusName.id),))
    assert fixed == (
        "from http import HTTPStatus\n\n"
        'ERR = ("مرحبا", HTTPStatus.UNPROCESSABLE_CONTENT, HTTPStatus.CONTENT_TOO_LARGE)\n'
    )
    assert fix_source(target, fixed, rule_ids=(RuleId(NoLegacyHttpStatusName.id),)) == fixed


def test_independent_version_gates_for_http_status_and_starlette(tmp_path: Path) -> None:
    pyproject = (
        '[project]\nname = "app"\nversion = "0.1.0"\n'
        'requires-python = ">=3.13"\ndependencies = ["starlette>=0.46,<0.48"]\n'
    )
    source = (
        "from http import HTTPStatus\n"
        "from fastapi import status\n\n"
        "A = HTTPStatus.UNPROCESSABLE_ENTITY\n"
        "B = status.HTTP_422_UNPROCESSABLE_ENTITY\n"
    )
    diags = _run(tmp_path, source, pyproject=pyproject)
    assert len(diags) == 1
    assert diags[0].line == 4

    pyproject_starlette_only = (
        '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.12"\ndependencies = ["starlette>=0.48"]\n'
    )
    diags2 = _run(tmp_path, source, pyproject=pyproject_starlette_only)
    assert len(diags2) == 1
    assert diags2[0].line == 5


def test_fix_source_handles_crlf(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(_PY314_PYPROJECT, encoding="utf-8")
    target = tmp_path / "crlf_case.py"
    source = "from http import HTTPStatus\r\n\r\nCODE = HTTPStatus.UNPROCESSABLE_ENTITY\r\n"
    target.write_text(source, encoding="utf-8")
    fixed = fix_source(target, source, rule_ids=(RuleId(NoLegacyHttpStatusName.id),))
    assert fixed == "from http import HTTPStatus\r\n\r\nCODE = HTTPStatus.UNPROCESSABLE_CONTENT\r\n"
