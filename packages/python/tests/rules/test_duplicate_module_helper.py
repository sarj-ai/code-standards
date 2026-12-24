from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.duplicate_module_helper import DuplicateModuleHelper


_RULE = "duplicate-module-helper"
_HELPER = "def {name}(value: str) -> str:\n    cleaned = value.strip()\n    if not cleaned:\n        raise ValueError(value)\n    return cleaned.casefold()\n"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    return tmp_path / "app"


def _write(directory: Path, name: str, source: str) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def test_documented_examples() -> None:
    verify_native_rule(DuplicateModuleHelper, analyze)


def test_error_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY[_RULE]
    assert rule is DuplicateModuleHelper
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.ERROR
    assert rule.documentation.autofix is AutofixPolicy.NONE


def test_reports_every_copy_with_its_counterpart(project: Path) -> None:
    first = _write(project, "emails.py", _HELPER.format(name="normalized_email"))
    second = _write(
        project,
        "invites.py",
        "class Invites:\n    @staticmethod\n    " + _HELPER.format(name="_key").replace("\n", "\n    "),
    )
    findings = analyze([_RULE], [first, second])
    assert [(finding.path.name, finding.line, finding.severity) for finding in findings] == [
        ("emails.py", 1, Severity.ERROR),
        ("invites.py", 3, Severity.ERROR),
    ]
    assert "`normalized_email` repeats `_key` at invites.py:3" in findings[0].message


def test_project_index_finds_the_unselected_copy(project: Path) -> None:
    _write(project, "emails.py", _HELPER.format(name="normalized_email"))
    second = _write(project, "invites.py", "import re\n\n\n" + _HELPER.format(name="_key"))
    [finding] = analyze([_RULE], [second])
    assert (finding.path.name, finding.line) == ("invites.py", 4)


def test_ignores_names_annotations_and_docstrings(project: Path) -> None:
    first = _write(project, "emails.py", _HELPER.format(name="normalized_email"))
    renamed = (
        'def other(text: object) -> object:\n    """Fold the address."""\n    trimmed: str = text.strip()\n'
        "    if not trimmed:\n        raise ValueError(text)\n    return trimmed.casefold()\n"
    )
    second = _write(project, "invites.py", renamed)
    assert len(analyze([_RULE], [first, second])) == 2


@pytest.mark.parametrize(
    "copy",
    [
        _HELPER.format(name="key").replace("casefold", "lower"),
        _HELPER.format(name="key").replace("raise ValueError(value)", "return value"),
        "def key(value: str) -> str:\n    cleaned = value.strip()\n    return cleaned.casefold()\n",
        "@cache\n" + _HELPER.format(name="key"),
        "class Keys:\n    def key(self, value):\n        cleaned = value.strip()\n        if not cleaned:\n            raise ValueError(value)\n        return cleaned.casefold()\n",
        "def outer():\n    " + _HELPER.format(name="key").replace("\n", "\n    "),
        "async " + _HELPER.format(name="key"),
        _HELPER.format(name="key").replace("value: str)", "value: str, default: str = '')"),
    ],
    ids=["other-call", "other-branch", "two-statements", "decorated", "method", "nested", "async", "extra-parameter"],
)
def test_keeps_distinct_or_unsupported_helpers(project: Path, copy: str) -> None:
    first = _write(project, "emails.py", _HELPER.format(name="normalized_email"))
    second = _write(project, "invites.py", copy)
    assert analyze([_RULE], [first, second]) == []


def test_same_module_copies_belong_to_another_rule(project: Path) -> None:
    path = _write(project, "emails.py", _HELPER.format(name="first") + "\n\n" + _HELPER.format(name="second"))
    assert analyze([_RULE], [path]) == []


@pytest.mark.parametrize(
    "relative",
    ["tests/test_keys.py", "tests/conftest.py", "app/fakes/keys.py", "app/keys.pyi", "app/generated/keys.py"],
)
def test_tests_stubs_and_generated_copies_are_not_evidence(project: Path, relative: str) -> None:
    first = _write(project, "emails.py", _HELPER.format(name="normalized_email"))
    second = _write(project.parent, relative, _HELPER.format(name="key"))
    assert analyze([_RULE], [first, second]) == []


def test_exact_suppression(project: Path) -> None:
    first = _write(
        project,
        "emails.py",
        _HELPER.format(name="normalized_email").replace(
            "-> str:\n", "-> str:  # sarj-noqa: SARJ760 -- kept apart for an independent release.\n", 1
        ),
    )
    second = _write(project, "invites.py", _HELPER.format(name="key"))
    assert [finding.path.name for finding in analyze([_RULE], [first, second])] == ["invites.py"]


def test_short_helpers_are_not_compared(project: Path) -> None:
    short = "def {name}(value: str) -> str:\n    cleaned = value.strip()\n    return cleaned.casefold()\n"
    first = _write(project, "emails.py", short.format(name="normalized_email"))
    second = _write(project, "invites.py", short.format(name="key"))
    assert analyze([_RULE], [first, second]) == []


@pytest.mark.parametrize(
    ("dependencies", "extra", "expected"),
    [
        ({}, "", 0),
        ({"api": ["worker"]}, "", 2),
        ({"worker": ["api"]}, "", 2),
        ({"api": ["shared"], "worker": ["shared"]}, "", 2),
        ({}, "import api.keys\n\n\n", 2),
    ],
    ids=["unlinked", "depends", "depended-on", "shared-dependency", "undeclared-import"],
)
def test_copies_in_unlinked_packages_are_kept(
    tmp_path: Path, dependencies: dict[str, list[str]], extra: str, expected: int
) -> None:
    (tmp_path / ".git").mkdir()
    for name in ("api", "worker", "shared"):
        manifest = f"[project]\nname = '{name}'\nversion = '0.1.0'\ndependencies = {dependencies.get(name, [])}\n"
        _write(tmp_path / name, "pyproject.toml", manifest)
        _write(tmp_path / name / name, "__init__.py", "")
    first = _write(tmp_path / "api" / "api", "keys.py", _HELPER.format(name="normalized_email"))
    second = _write(tmp_path / "worker" / "worker", "keys.py", extra + _HELPER.format(name="key"))
    assert len(analyze([_RULE], [first, second])) == expected


@pytest.mark.parametrize(
    ("root_manifest", "expected"),
    [("[tool.uv.workspace]\nmembers = ['api', 'worker']\n", 0), ("[tool.ruff]\nline-length = 120\n", 2)],
    ids=["virtual-workspace", "tool-only"],
)
def test_root_manifest_without_a_project_table(tmp_path: Path, root_manifest: str, expected: int) -> None:
    (tmp_path / ".git").mkdir()
    _write(tmp_path, "pyproject.toml", root_manifest)
    copies: list[Path] = []
    for name in ("api", "worker"):
        _write(tmp_path / name, "pyproject.toml", f"[project]\nname = '{name}'\nversion = '0.1.0'\n")
        _write(tmp_path / name / name, "__init__.py", "")
        copies.append(_write(tmp_path / name / name, "keys.py", _HELPER.format(name="key")))
    assert len(analyze([_RULE], copies)) == expected
