from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_discarded_validation_result import NoDiscardedValidationResult


_RULE = NoDiscardedValidationResult.id
_CHECKED = """\
def _pause(name: str) -> bool:
    if name in PAUSED:
        return True
    save(name)
    return True


def run() -> None:
    if not _pause("a"):
        stop()
"""
_TWICE = """\
def _export(rows: Rows) -> int:
    if not rows:
        return 0
    save(rows)
    return 0


def main(rows: Rows) -> int:
    return _export(rows)
"""
_METHOD = """\
class Client:
    def _pause(self, name: str) -> bool:
        if name in PAUSED:
            return True
        self.name = name
        return True

    def run(self) -> None:
        if not self._pause("a"):
            stop()
"""
_NESTED = """\
def outer(rows: Rows) -> None:
    def keep(row: Row) -> bool:
        if row in rows:
            return True
        rows.append(row)
        return True

    if keep(rows[0]):
        save(rows)
"""

pytestmark = pytest.mark.usefixtures("repository")


@pytest.fixture
def repository(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")


def _message(name: str, constant: str) -> str:
    return (
        f"`{name}` returns {constant} on every path, so callers learn nothing; return None, "
        "and let a caller that needs the value write it"
    )


def _messages(path: Path, source: str) -> list[str]:
    path.write_text(source, encoding="utf-8")
    return [finding.message for finding in analyze([_RULE], [path])]


def _checks(use: str) -> str:
    return _CHECKED.replace('    if not _pause("a"):\n        stop()\n', use)


def _returns(value: str) -> str:
    return _CHECKED.replace("return True", f"return {value}")


def _ends(body: str) -> str:
    return _CHECKED.replace("    save(name)\n    return True\n", body)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_CHECKED, id="not"),
        pytest.param(_METHOD, id="method"),
        pytest.param(
            _CHECKED.replace("    save(name)\n", "").replace("        stop()", "        raise SystemExit"),
            id="no-call-is-a-statement",
        ),
        pytest.param(
            _METHOD.replace("    def _pause(self, ", "    @staticmethod\n    def _pause(").replace(
                "self.name = name", "save(name)"
            ),
            id="static-method",
        ),
        pytest.param(
            _CHECKED.replace("def ", "async def ").replace("not _pause", "not await _pause"), id="awaited-function"
        ),
        pytest.param(_checks("    return _pause('a')\n"), id="passed-on"),
        pytest.param(_checks("    _pause('a')\n    log(_pause('b'))\n"), id="one-call-drops-it"),
        pytest.param(_CHECKED.replace(" -> bool", ""), id="no-annotation"),
        pytest.param(_CHECKED.replace("save(name)", "if not name:\n        raise ValueError(name)"), id="may-raise"),
        pytest.param(
            _ends("    if name:\n        return True\n    else:\n        raise ValueError(name)\n"), id="both-branches"
        ),
        pytest.param(
            _ends(
                "    try:\n        save(name)\n    except OSError:\n        return True\n    else:\n        return True\n"
            ),
            id="try-else",
        ),
        pytest.param(
            _ends("    try:\n        return True\n    except OSError:\n        raise\n    finally:\n        close()\n"),
            id="try-finally",
        ),
        pytest.param(
            _ends(
                "    match name:\n        case 'a':\n            return True\n        case _:\n            return True\n"
            ),
            id="match",
        ),
        pytest.param(
            _CHECKED.replace("save(name)", "def other() -> bool:\n        return False\n    save(other)"),
            id="inner-function-returns-something-else",
        ),
        pytest.param(
            _CHECKED.replace("save(name)", "def names():\n        yield name\n    save(names)"), id="inner-generator"
        ),
    ],
)
def test_reports_one_constant_on_every_path(tmp_path: Path, source: str) -> None:
    assert _messages(tmp_path / "client.py", source) == [_message("_pause", "True")]


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("False", "False"),
        ("0", "0"),
        ("-1", "-1"),
        ('"ok"', "'ok'"),
        ("'a long sentence that a message should not repeat in full'", "'a long sentence that a message [...]"),
    ],
)
def test_names_the_constant(tmp_path: Path, value: str, shown: str) -> None:
    assert _messages(tmp_path / "client.py", _returns(value)) == [_message("_pause", shown)]


def test_reports_several_returns_of_one_constant(tmp_path: Path) -> None:
    path = tmp_path / "client.py"
    path.write_text(_TWICE, encoding="utf-8")
    [finding] = analyze([_RULE], [path])
    assert (finding.message, finding.severity) == (_message("_export", "0"), Severity.WARNING)
    assert (finding.line, finding.col, finding.fixes) == (1, 1, ())


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_CHECKED.replace("_pause", "pause"), id="public"),
        pytest.param("@app.hook\n" + _CHECKED, id="decorated"),
        pytest.param(_METHOD.replace("Client:", "Client(Base):"), id="unknown-base-class"),
        pytest.param(_METHOD.replace("Client:", "Client(Protocol):"), id="protocol"),
        pytest.param(
            _METHOD + "\n\nclass Quiet(Client):\n    def _pause(self, name: str) -> bool:\n        return False\n",
            id="overridden",
        ),
        pytest.param(_CHECKED.replace("save(name)", "yield name"), id="generator"),
        pytest.param(_returns("None"), id="none"),
        pytest.param(_returns(""), id="bare-return"),
        pytest.param(_returns("name"), id="parameter"),
        pytest.param(_returns("[]"), id="new-list-each-time"),
        pytest.param(_returns("not True"), id="other-operator"),
        pytest.param(_returns("_PAUSED"), id="module-name-may-change"),
        pytest.param(_returns("self._TOKEN"), id="attribute-may-change"),
        pytest.param(_CHECKED.replace("save(name)", "if name:\n        return False"), id="two-constants"),
        pytest.param(_CHECKED.replace("save(name)", "if name:\n        return 1"), id="one-is-not-true"),
        pytest.param(_returns("0").replace("save(name)", "if name:\n        return False"), id="zero-is-not-false"),
        pytest.param(_returns("1").replace("save(name)", "if name:\n        return 1.0"), id="int-is-not-float"),
        pytest.param(_CHECKED.replace("save(name)", "if name:\n        return"), id="one-bare-return"),
        pytest.param(_ends("    if name:\n        return True\n"), id="falls-off-after-if"),
        pytest.param(_ends("    if name:\n        save(name)\n    else:\n        return True\n"), id="falls-off-in-if"),
        pytest.param(_ends("    for _ in name:\n        return True\n"), id="falls-off-after-loop"),
        pytest.param(_ends("    with suppress(OSError):\n        return True\n"), id="context-may-swallow"),
        pytest.param(_ends("    while True:\n        if name:\n            break\n        return True\n"), id="while"),
        pytest.param(
            _ends("    try:\n        return True\n    except OSError:\n        log(name)\n"), id="handler-falls-off"
        ),
        pytest.param(
            _ends("    try:\n        save(name)\n    except OSError:\n        return True\n"), id="try-body-falls-off"
        ),
        pytest.param(
            _ends("    match name:\n        case 'a':\n            return True\n"), id="match-without-wildcard"
        ),
        pytest.param(
            _ends("    match name:\n        case _ if name:\n            return True\n"),
            id="match-with-guarded-wildcard",
        ),
        pytest.param(
            _ends(
                "    match name:\n        case 'a':\n            save(name)\n        case _:\n            return True\n"
            ),
            id="match-case-falls-off",
        ),
        pytest.param(
            _ends(
                "    match name:\n        case 'a':\n            return True\n        case _:\n            save(name)\n"
            ),
            id="match-wildcard-falls-off",
        ),
        pytest.param(_ends("    raise NotImplementedError\n"), id="one-return"),
        pytest.param(_CHECKED + "    register(_pause)\n", id="also-passed-as-a-value"),
        pytest.param(_TWICE + "\n\nCOMMANDS = {'export': _export}\n", id="in-a-dispatch-table"),
        pytest.param(_CHECKED.replace("def _", "async def _"), id="coroutine-tested"),
        pytest.param(_CHECKED + "    patch('app.client._pause')\n", id="named-in-a-string"),
        pytest.param(_CHECKED + "    getattr(client, name)()\n", id="getattr"),
        pytest.param(_TWICE.replace("return _export(rows)", "return 0"), id="never-called"),
        pytest.param(
            _TWICE.replace("    save(rows)", "    if _export(rows[1:]):\n        stop()").replace(
                "return _export(rows)", "return 0"
            ),
            id="only-called-by-itself",
        ),
        pytest.param(_CHECKED.replace("-> bool:", "-> bool:  # sarj-noqa: SARJ519 -- fixed interface"), id="accepted"),
        pytest.param("# Code generated by a tool. DO NOT EDIT.\n" + _CHECKED, id="generated"),
    ],
)
def test_silent(tmp_path: Path, source: str) -> None:
    assert _messages(tmp_path / "client.py", source) == []


def test_reports_a_nested_function(tmp_path: Path) -> None:
    assert _messages(tmp_path / "rows.py", _NESTED) == [_message("keep", "True")]


def test_a_constant_no_call_reads_is_reported_once(tmp_path: Path) -> None:
    source = _TWICE.replace("return _export(rows)", "_export(rows)")
    [message] = _messages(tmp_path / "client.py", source)
    assert message.startswith("No call of `_export` reads")


@pytest.mark.parametrize(
    ("name", "text", "count"),
    [
        ("tests/test_client.py", "from app.client import _pause\n\nassert _pause('b')\n", 0),
        ("jobs.yaml", "run: app.client._pause\n", 0),
        ("app/other.py", "def _pause() -> int:\n    return 1\n", 1),
    ],
)
def test_reads_the_other_files(tmp_path: Path, name: str, text: str, count: int) -> None:
    for folder in ("app", "tests"):
        (tmp_path / folder).mkdir()
    (tmp_path / name).write_text(text, encoding="utf-8")
    assert len(_messages(tmp_path / "app" / "client.py", _CHECKED)) == count


@pytest.mark.parametrize("name", ["test_client.py", "testing/client.py"])
def test_leaves_test_helpers_alone(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True)
    assert _messages(path, _CHECKED) == []
