from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.pytest_strict_mode import PytestStrictMode
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


_NINE = '[project]\ndependencies = ["pytest>=9.1"]\n'
_INI = "[tool.pytest.ini_options]\n"
_NATIVE = "[tool.pytest]\n"
_THREE = "strict_config = true\nstrict_markers = true\nstrict_parametrization_ids = true\n"
_ALL = "strict_config, strict_markers, strict_xfail, strict_parametrization_ids"
_PIN = '[[package]]\nname = "pytest"\nversion = "9.1.1"\n'
_MEMBERS = '[manifest]\nmembers = ["my-app", "root"]\n'


def _check(root: Path, name: str, files: Mapping[str, str]) -> list[str]:
    for file, text in files.items():
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text(text, encoding="utf-8")
    findings = textlint.check_paths([str(root / name)], root=root, rule_ids=frozenset({PytestStrictMode.id}))
    return [f"{finding.line}: {finding.message.partition(': ')[2].partition('.')[0]}" for finding in findings]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:pytest-strict-mode"))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    ("options", "off"),
    [
        pytest.param(_INI, _ALL, id="empty-ini-table"),
        pytest.param(_INI + "strict = true\n", None, id="ini-strict"),
        pytest.param(_INI + 'strict = "no"\n', _ALL, id="ini-no"),
        pytest.param(_INI + 'strict = "perhaps"\n', None, id="ini-invalid-boolean"),
        pytest.param(_INI + "strict = true\nstrict_config = false\n", None, id="named-exception"),
        pytest.param(_INI + _THREE + "xfail_strict = true\n", None, id="four-checks-with-alias"),
        pytest.param(_INI + _THREE + "xfail_strict = true\nstrict_xfail = false\n", "strict_xfail", id="name-first"),
        pytest.param(
            _INI + _THREE + "strict_xfail = false\naddopts = '-o xfail_strict=1'\n", None, id="alias-override-first"
        ),
        pytest.param(_NATIVE + "strict = true\n" + _INI, None, id="native-with-empty-ini-table"),
        pytest.param(_NATIVE + 'strict = "false"\n', None, id="native-string-boolean"),
        pytest.param(_NATIVE + 'addopts = ["-ostrict=yes"]\n', None, id="native-attached-override"),
        pytest.param(_NATIVE + "minversion = '9'\n" + _INI + "minversion = 9\n", None, id="both-tables"),
        pytest.param(
            _INI + "addopts = ['--strict-markers', '--strict-config']\n",
            "strict_xfail, strict_parametrization_ids",
            id="two-flags",
        ),
        pytest.param(_INI + "addopts = '-o=strict=1'\n", None, id="attached-equals-override"),
        pytest.param(_INI + "addopts = '--override-ini=strict=1'\n", None, id="attached-long-override"),
        pytest.param(_INI + "strict = true\naddopts = '--override-ini strict=0'\n", _ALL, id="override-beats-file"),
        pytest.param(_INI + "addopts = '--strict -o strict=no'\n", _ALL, id="last-override-wins"),
        pytest.param(_INI + "addopts = '-o strict=no --strict'\n", None, id="last-flag-wins"),
        pytest.param(_INI + "addopts = '-- --strict'\n", _ALL, id="flag-after-separator"),
        pytest.param(_INI + "addopts = '-o'\n", None, id="override-without-value"),
        pytest.param(_INI + 'addopts = "-k \'open"\n', None, id="unbalanced-quote"),
        pytest.param(_NATIVE, None, id="empty-native-table"),
        pytest.param(_NATIVE + "ini_options = 3\n", None, id="ini-table-is-a-number"),
        pytest.param("[tool.pytest\n", None, id="malformed-toml"),
    ],
)
def test_effective_checks(options: str, off: str | None, tmp_path: Path) -> None:
    expected = [] if off is None else [f"3: {off}"]
    assert _check(tmp_path, "pyproject.toml", {"pyproject.toml": _NINE + options}) == expected


@pytest.mark.parametrize(
    ("name", "text", "line"),
    [
        pytest.param("pytest.toml", "# tests\n[pytest]\n", 2, id="pytest-toml"),
        pytest.param("pytest.toml", "", 1, id="empty-pytest-toml"),
        pytest.param("pytest.toml", "[pytest]\nstrict = true\n", None, id="strict-pytest-toml"),
        pytest.param("pytest.toml", "[pytest]\nstrict = 'false'\n", None, id="invalid-pytest-toml"),
        pytest.param("pytest.ini", "", 1, id="empty-pytest-ini"),
        pytest.param("pytest.ini", "[pytest]\nstrict = on\n", None, id="strict-pytest-ini"),
        pytest.param("pytest.ini", "[pytest\n", None, id="malformed-pytest-ini"),
        pytest.param("tox.ini", "[tox]\n[pytest]\naddopts = -ra\n", 2, id="tox"),
        pytest.param("tox.ini", "[tox]\n[tool:pytest]\n", None, id="tox-without-table"),
        pytest.param("setup.cfg", "[flake8]\n[tool:pytest]\n", 2, id="setup-cfg"),
        pytest.param("setup.cfg", "[pytest]\n", None, id="setup-cfg-wrong-table"),
    ],
)
def test_configuration_files(name: str, text: str, line: int | None, tmp_path: Path) -> None:
    expected = [] if line is None else [f"{line}: {_ALL}"]
    assert _check(tmp_path, name, {"pyproject.toml": _NINE, name: text}) == expected


@pytest.mark.parametrize("first", range(7), ids="from-{}".format)
def test_only_the_first_configuration_counts(first: int, tmp_path: Path) -> None:
    order = (
        ("pytest.toml", "[pytest]\n"),
        (".pytest.toml", "[pytest]\n"),
        ("pytest.ini", "[pytest]\n"),
        (".pytest.ini", "[pytest]\n"),
        ("pyproject.toml", _NINE + _INI),
        ("tox.ini", "[pytest]\n"),
        ("setup.cfg", "[tool:pytest]\n"),
    )
    files = {"pyproject.toml": _NINE, **dict(order[first:])}
    reported = [name for name, _text in order[first:] if _check(tmp_path, name, files)]
    assert reported == [order[first][0]]


@pytest.mark.parametrize(
    ("manifest", "reported"),
    [
        pytest.param('dependencies = ["PyTest[dev]>=9,<10"]', True, id="floor"),
        pytest.param('dependencies = ["pytest==9.*"]', True, id="wildcard-pin"),
        pytest.param('dependencies = ["pytest~=9.1"]', True, id="compatible"),
        pytest.param('dependencies = ["pytest>9.0"]', True, id="above"),
        pytest.param('dependencies = ["pytest<10"]', False, id="ceiling-only"),
        pytest.param('dependencies = ["pytest-cov>=9"]', False, id="other-package"),
        pytest.param('dependencies = ["not a requirement"]', False, id="invalid-requirement"),
        pytest.param('optional-dependencies.test = ["pytest>=9"]', True, id="extra"),
        pytest.param('[dependency-groups]\ndev = [{include-group = "test"}, "pytest>=9"]', True, id="group"),
        pytest.param(
            'dependencies = ["pytest>=9"]\n[dependency-groups]\nold = ["pytest==8.4"]', False, id="mixed-versions"
        ),
    ],
)
def test_declared_version(manifest: str, *, reported: bool, tmp_path: Path) -> None:
    files = {"pyproject.toml": f"[project]\n{manifest}\n", "pytest.ini": "[pytest]\n"}
    assert bool(_check(tmp_path, "pytest.ini", files)) is reported


@pytest.mark.parametrize(
    ("minimum", "reported"), [pytest.param("9.0", True, id="nine"), pytest.param("8.4", False, id="eight")]
)
def test_minimum_version(minimum: str, *, reported: bool, tmp_path: Path) -> None:
    assert bool(_check(tmp_path, "pytest.ini", {"pytest.ini": f"[pytest]\nminversion = {minimum}\n"})) is reported


@pytest.mark.parametrize(
    ("files", "reported"),
    [
        pytest.param({"app/uv.lock": _PIN}, True, id="own-lock"),
        pytest.param({"app/uv.lock": _PIN + _PIN.replace("9.1.1", "8.4.2")}, False, id="two-locked-versions"),
        pytest.param({"app/uv.lock": _PIN.replace("pytest", "pytest-cov")}, False, id="lock-without-pytest"),
        pytest.param({"app/uv.lock": "[[package"}, False, id="malformed-lock"),
        pytest.param({"uv.lock": _MEMBERS + _PIN}, True, id="workspace-member"),
        pytest.param({"uv.lock": _PIN}, False, id="path-dependency"),
        pytest.param({"uv.lock": _MEMBERS + _PIN, "app/uv.lock": ""}, False, id="nearest-lock-wins"),
        pytest.param({}, False, id="unknown-version"),
    ],
)
def test_locked_version(files: dict[str, str], *, reported: bool, tmp_path: Path) -> None:
    files = {"app/pyproject.toml": '[project]\nname = "My_App"\n' + _INI, **files}
    assert bool(_check(tmp_path, "app/pyproject.toml", files)) is reported


@pytest.mark.parametrize(
    ("manifest", "reported"),
    [
        pytest.param('[project]\ndependencies = ["pytest>=8"]\n', False, id="dependency"),
        pytest.param('[project]\noptional-dependencies.test = ["pytest"]\n', False, id="extra"),
        pytest.param('[dependency-groups]\ndev = ["pytest>=8"]\n', True, id="group"),
    ],
)
def test_locked_version_with_support_for_older_pytest(manifest: str, *, reported: bool, tmp_path: Path) -> None:
    files = {"pyproject.toml": manifest + _INI, "uv.lock": _PIN}
    assert bool(_check(tmp_path, "pyproject.toml", files)) is reported


def test_message_offers_a_named_exception(tmp_path: Path) -> None:
    source = _NINE + _INI
    (tmp_path / "pyproject.toml").write_text(source, encoding="utf-8")
    [finding] = PytestStrictMode().check(tmp_path / "pyproject.toml", source)
    assert finding.message.endswith(
        "Set `strict = true` (pytest 9) in this file; turn off a check that can't work here by name beside it."
    )
