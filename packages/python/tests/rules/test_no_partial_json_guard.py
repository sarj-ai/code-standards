import json
from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_partial_json_guard import NoPartialJsonGuard


_RULE = "no-partial-json-guard"
_IMPORTS = "import json\nfrom pathlib import Path\nimport httpx\nimport pydantic\n"


def _findings(tmp_path: Path, source: str, *, imports: str = _IMPORTS) -> list[Diagnostic]:
    path = tmp_path / "client.py"
    path.write_text(imports + source, encoding="utf-8")
    return analyze([_RULE], [path])


def _guard(read: str, caught: str, answer: str = "return None") -> str:
    return f"async def load(source, adapter):\n    try:\n        value = {read}\n    except {caught}:\n        {answer}\n    return value\n"


def test_warning_is_registered() -> None:
    rule = DEFAULT_REGISTRY[_RULE]
    assert rule is NoPartialJsonGuard
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.WARNING


def test_legacy_encoding_is_not_a_json_decode_error() -> None:
    with pytest.raises(UnicodeDecodeError) as caught:
        json.loads("<html>خطأ</html>".encode("cp1256"))
    assert not isinstance(caught.value, json.JSONDecodeError)


@pytest.mark.parametrize(
    ("read", "caught"),
    [
        ("source.json()", "json.JSONDecodeError"),
        ("await source.json()", "json.JSONDecodeError"),
        ("source.json()['code']", "(json.JSONDecodeError, KeyError)"),
        ("json.loads(source.read_text())", "(OSError, json.JSONDecodeError)"),
        ("json.loads(source.read_text('utf-8'))", "json.JSONDecodeError"),
        ("json.loads(source.read_bytes())", "json.JSONDecodeError"),
        ("json.loads(await source.body())", "json.JSONDecodeError"),
    ],
)
def test_reports_a_guard_for_syntax_errors_only(tmp_path: Path, read: str, caught: str) -> None:
    [finding] = _findings(tmp_path, _guard(read, caught))
    assert (finding.line, finding.code, finding.severity) == (7, "SARJ882", Severity.WARNING)
    assert "catch `UnicodeDecodeError` too" in finding.message


@pytest.mark.parametrize(
    ("read", "caught"),
    [
        ("adapter.validate_json(source.read_text(encoding='utf-8'))", "pydantic.ValidationError"),
        ("Model.model_validate_json(source.read_text())", "(OSError, pydantic.ValidationError)"),
    ],
)
def test_pydantic_is_told_to_read_bytes(tmp_path: Path, read: str, caught: str) -> None:
    [finding] = _findings(tmp_path, _guard(read, caught))
    assert "pass `read_bytes()`" in finding.message


@pytest.mark.parametrize(
    ("read", "caught"),
    [
        ("source.json()", "(json.JSONDecodeError, UnicodeDecodeError)"),
        ("source.json()", "ValueError"),
        ("source.json()", "(json.JSONDecodeError, PARSE_ERRORS)"),
        ("source.json()", "KeyError"),
        ("source.json()", "(json.JSONDecodeError, parse_errors)"),
        ("json.loads(source)", "json.JSONDecodeError"),
        ("json.loads(source.read_text(errors='replace'))", "json.JSONDecodeError"),
        ("json.loads(source.read_text(encoding='latin-1'))", "json.JSONDecodeError"),
        ("adapter.validate_json(source.read_bytes())", "pydantic.ValidationError"),
        ("adapter.validate_json(source.read_text(encoding='utf-8-sig'))", "pydantic.ValidationError"),
        ("adapter.validate_json(source.read_text())", "json.JSONDecodeError"),
    ],
)
def test_accepts_complete_guards_and_other_reads(tmp_path: Path, read: str, caught: str) -> None:
    assert _findings(tmp_path, _guard(read, caught)) == []


def test_accepts_a_guard_that_raises_the_same_error_again(tmp_path: Path) -> None:
    assert _findings(tmp_path, _guard("source.json()", "json.JSONDecodeError", "raise")) == []


@pytest.mark.parametrize(
    "imports",
    [
        "import json\nimport fastapi\n",
        "import json\nimport httpx\nimport requests\n",
        "import json\nimport httpx\nfrom google.auth.transport.requests import AuthorizedSession\n",
        "import json\nimport httpx\nclass Saved:\n    def json(self):\n        return json.loads(self.text)\n",
    ],
)
def test_accepts_json_of_other_clients(tmp_path: Path, imports: str) -> None:
    assert _findings(tmp_path, _guard("source.json()", "json.JSONDecodeError"), imports=imports) == []


@pytest.mark.parametrize(("outer", "count"), [("Exception", 0), ("ValueError", 0), ("httpx.HTTPError", 1)])
def test_enclosing_handler_decides(tmp_path: Path, outer: str, count: int) -> None:
    source = (
        "def load(source):\n"
        "    try:\n"
        "        try:\n"
        "            return source.json()\n"
        "        except json.JSONDecodeError:\n"
        "            return None\n"
        f"    except {outer}:\n"
        "        return None\n"
    )
    assert len(_findings(tmp_path, source)) == count


def test_ignores_a_read_inside_the_handler(tmp_path: Path) -> None:
    source = (
        "def load(source):\n"
        "    try:\n"
        "        source.raise_for_status()\n"
        "    except json.JSONDecodeError:\n"
        "        return source.json()\n"
    )
    assert _findings(tmp_path, source) == []


def test_ignores_a_read_that_runs_later(tmp_path: Path) -> None:
    assert _findings(tmp_path, _guard("[lambda: source.json()]", "json.JSONDecodeError")) == []


def test_exception_groups_and_else_blocks(tmp_path: Path) -> None:
    source = (
        "def load(source):\n"
        "    try:\n"
        "        first = source.json()\n"
        "    except* json.JSONDecodeError:\n"
        "        first = None\n"
        "    else:\n"
        "        first = source.json()\n"
        "    finally:\n"
        "        source.json()\n"
        "    return first\n"
    )
    assert [finding.line for finding in _findings(tmp_path, source)] == [7]
