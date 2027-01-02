import cProfile
from pathlib import Path
from types import CodeType

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Diagnostic, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.duplicate_module_helper import DuplicateModuleHelper


_RULE = "duplicate-module-helper"
_HELPER = "def {name}(value: str) -> str:\n    cleaned = value.strip()\n    if not cleaned:\n        raise ValueError(value)\n    return cleaned.casefold()\n"
_EMAIL_HELPER = _HELPER.format(name="normalized_email")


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


def _compare(project: Path, relative: str, copy: str, *, original: str = _EMAIL_HELPER) -> list[Diagnostic]:
    paths = [_write(project, "original.py", original), _write(project.parent, relative, copy)]
    return analyze([_RULE], paths)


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


def test_each_helper_body_is_normalized_at_most_twice(project: Path) -> None:
    paths = [_write(project, f"module_{number}.py", _HELPER.format(name=f"helper_{number}")) for number in range(4)]
    with cProfile.Profile() as profile:
        assert len(analyze([_RULE], paths)) == len(paths)
    calls = {entry.code.co_name: entry.callcount for entry in profile.getstats() if isinstance(entry.code, CodeType)}
    assert calls["_normalized"] <= 2 * len(paths)


@pytest.mark.parametrize(
    "original",
    [
        pytest.param("\ufeff" + _EMAIL_HELPER, id="byte-order-mark"),
        pytest.param("LABEL = 'سعر'\n\n\n" + _EMAIL_HELPER.replace("()", "()  # سعر"), id="text-outside-ascii"),
        pytest.param(
            "def page() -> str:\n    return '''\n" + _HELPER.format(name="shown") + "'''\n\n\n" + _EMAIL_HELPER,
            id="after-a-string-that-holds-a-function",
        ),
        pytest.param(
            "class Emails:\n    def first(self) -> None:\n        return None\n\n"
            "    @staticmethod\n    # shared\n    " + _EMAIL_HELPER.replace("\n", "\n    ") + "\nLIMIT = 3\n",
            id="last-static-method-of-a-class",
        ),
    ],
)
def test_finds_the_unselected_copy_wherever_it_is(project: Path, original: str) -> None:
    _write(project, "emails.py", original)
    [finding] = analyze([_RULE], [_write(project, "invites.py", _HELPER.format(name="_key"))])
    assert "`_key` repeats `normalized_email` at emails.py" in finding.message


@pytest.mark.parametrize(
    "helper",
    [
        pytest.param(
            _HELPER.replace("(value)\n    return", "('Loading…')\n    return"), id="text-that-normalizes-to-ascii"
        ),
        pytest.param(
            'def {name}(path) -> None:\n    opening = \'"""\'\n    text = """\ndef example():\n"""\n'
            "    path.write_text(opening + text)\n    path.chmod(0o600)\n",
            id="lone-quotes-before-a-string-with-a-function",
        ),
        pytest.param(
            "def {name}(path) -> None:\n    text = 'import os\\n\\\ndef example(): pass'\n"
            "    path.write_text(text)\n    path.chmod(0o600)\n",
            id="continued-string-with-a-function",
        ),
    ],
)
def test_finds_the_unselected_copy_of_unusual_text(project: Path, helper: str) -> None:
    _write(project, "emails.py", helper.format(name="first"))
    assert len(analyze([_RULE], [_write(project, "invites.py", helper.format(name="second"))])) == 1


def test_a_bare_annotation_counts_as_pass(project: Path) -> None:
    helper = "def {name}(value):\n    {first}\n    cleaned = value.strip()\n    return cleaned.casefold()\n"
    findings = _compare(
        project,
        "app/copy.py",
        helper.format(name="_key", first="pass"),
        original=helper.format(name="key", first="text: str"),
    )
    assert len(findings) == 2


def test_a_copied_body_may_hold_source_text(project: Path) -> None:
    helper = (
        "def {name}(path) -> None:\n    text = '''\ndef example():\n@given\nclass Example:\n'''\n"
        "    path.write_text(text)\n    path.chmod(0o600)\n"
    )
    _write(project, "emails.py", helper.format(name="write_example"))
    findings = analyze([_RULE], [_write(project, "invites.py", helper.format(name="_example"))])
    assert [finding.line for finding in findings] == [1]


def test_project_index_finds_the_unselected_copy(project: Path) -> None:
    _write(project, "emails.py", _HELPER.format(name="normalized_email"))
    second = _write(project, "invites.py", "import re\n\n\n" + _HELPER.format(name="_key"))
    [finding] = analyze([_RULE], [second])
    assert (finding.path.name, finding.line) == ("invites.py", 4)


def test_ignores_names_annotations_and_docstrings(project: Path) -> None:
    renamed = (
        'def other(text: object) -> object:\n    """Fold the address."""\n    trimmed: str = text.strip()\n'
        "    if not trimmed:\n        raise ValueError(text)\n    return trimmed.casefold()\n"
    )
    assert len(_compare(project, "app/invites.py", renamed)) == 2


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
    assert _compare(project, "app/invites.py", copy) == []


def test_same_module_copies_belong_to_another_rule(project: Path) -> None:
    path = _write(project, "emails.py", _HELPER.format(name="first") + "\n\n" + _HELPER.format(name="second"))
    assert analyze([_RULE], [path]) == []


@pytest.mark.parametrize(
    "relative",
    ["tests/test_keys.py", "tests/conftest.py", "app/fakes/keys.py", "app/keys.pyi", "app/generated/keys.py"],
)
def test_tests_stubs_and_generated_copies_are_not_evidence(project: Path, relative: str) -> None:
    assert _compare(project, relative, _HELPER.format(name="key")) == []


def test_exact_suppression(project: Path) -> None:
    reason = "-> str:  # sarj-noqa: SARJ760 -- kept apart for an independent release.\n"
    suppressed = _EMAIL_HELPER.replace("-> str:\n", reason, 1)
    findings = _compare(project, "app/invites.py", _HELPER.format(name="key"), original=suppressed)
    assert [finding.path.name for finding in findings] == ["invites.py"]


def test_short_helpers_are_not_compared(project: Path) -> None:
    short = "def {name}(value: str) -> str:\n    cleaned = value.strip()\n    return cleaned.casefold()\n"
    assert _compare(project, "app/invites.py", short.format(name="key"), original=short.format(name="email")) == []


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


_LABEL = (
    "_NO_PRICE = {no_price}\n\n\ndef {name}(cents: int, currency: str) -> str:\n"
    '    return f"{{cents // 100}}.{{cents % 100:02d}} {{currency.upper()}}" if cents else _NO_PRICE\n'
)
_FEE = (
    "{setup}\n\n\ndef {name}(cents: int) -> int:\n"
    "    return min(max(cents * rate(cents) // 100, 25), 900) if cents > 0 else 0\n"
)


def _short(name: str = "price_label", no_price: str = "'free'") -> str:
    return _LABEL.format(name=name, no_price=no_price)


def test_warns_on_each_copy_of_a_short_helper(project: Path) -> None:
    first = _write(project, "invoices.py", _short())
    second = _write(project, "receipts.py", _short(name="_price_label"))

    findings = analyze([_RULE], [first, second])

    assert [(finding.path.name, finding.line, finding.severity) for finding in findings] == [
        ("invoices.py", 4, Severity.WARNING),
        ("receipts.py", 4, Severity.WARNING),
    ]
    assert findings[0].message == (
        "`price_label` repeats `_price_label` at receipts.py:4; keep one implementation and import it."
    )


@pytest.mark.parametrize(
    ("copy", "advice"),
    [
        (_short(no_price="'on request'"), "keep one implementation that takes `_NO_PRICE` as a parameter."),
        (_short(no_price="'fr' 'ee'"), "keep one implementation and import it."),
        ("import re\n\n" + _short(), "keep one implementation and import it."),
        (
            "class Labels:\n    @staticmethod\n    "
            + _short().partition("\n\n\n")[2].replace("\n", "\n    ").rstrip(" ")
            + "\n\n_NO_PRICE = 'free'\n",
            "keep one implementation and import it.",
        ),
    ],
    ids=["one-literal-differs", "equal-literal", "unused-import", "static-method"],
)
def test_warns_when_the_names_of_a_short_helper_mean_the_same(project: Path, copy: str, advice: str) -> None:
    _write(project, "invoices.py", _short())
    second = _write(project, "receipts.py", copy)

    [finding] = analyze([_RULE], [second])

    assert finding.severity is Severity.WARNING
    assert finding.message.endswith(advice)


@pytest.mark.parametrize(
    ("setup", "copied_setup", "expected"),
    [
        ("from app.fees import rate", "from app.fees import rate", 2),
        ("from app.fees import rate", "from .fees import rate", 2),
        ("rate = {}.get", "rate = {}.get", 2),
        ("base = 2\nrate = base.__mul__", "base = 2\nrate = base.__mul__", 2),
        ("base = 2\nrate = base.__mul__", "base = 3\nrate = base.__mul__", 0),
        ("rate = {}.get", "rate = {1: 2}.get", 0),
        ("from app.fees import rate", "from app.fees import fee_rate as rate", 0),
        ("from app.fees import rate", "from app.taxes import rate", 0),
        ("from app.fees import rate", "def rate(cents: int) -> int:\n    return 3", 0),
        ("def rate(cents: int) -> int:\n    return 2", "def rate(cents: int) -> int:\n    return 3", 0),
        ("rate = int\nrate = abs", "rate = int\nrate = abs", 0),
        ("from app.fees import *", "from app.fees import *", 0),
        ("rate = rate", "rate = rate", 0),
    ],
    ids=[
        "same-import",
        "relative-import",
        "equal-values",
        "equal-values-from-equal-names",
        "equal-values-from-other-names",
        "computed-values-differ",
        "other-symbol",
        "other-module",
        "own-function-in-one",
        "own-function-in-both",
        "assigned-twice",
        "wildcard",
        "self-reference",
    ],
)
def test_compares_what_the_names_of_a_short_helper_stand_for(
    project: Path, setup: str, copied_setup: str, expected: int
) -> None:
    for module in ("fees", "taxes"):
        _write(project, f"{module}.py", "def rate(cents: int) -> int:\n    return 2\n\n\nfee_rate = rate\n")
    first = _write(project, "orders.py", _FEE.format(setup=setup, name="fee"))
    second = _write(project, "refunds.py", _FEE.format(setup=copied_setup, name="_fee"))

    assert len(analyze([_RULE], [first, second])) == expected


def test_keeps_short_helpers_with_different_names(project: Path) -> None:
    assert _compare(project, "app/receipts.py", _short(name="amount_text"), original=_short()) == []


def test_keeps_short_helpers_that_differ_in_two_constants(project: Path) -> None:
    label = _short().replace(" else _NO_PRICE", " else _NO_PRICE + _SUFFIX")
    copy = "_SUFFIX = '!'\n" + label.replace("'free'", "'on request'")
    assert _compare(project, "app/receipts.py", copy, original="_SUFFIX = '.'\n" + label) == []


def test_a_short_copy_in_a_test_is_kept(project: Path) -> None:
    assert _compare(project, "tests/test_invoices.py", _short(), original=_short()) == []


def test_a_short_copy_can_be_suppressed(project: Path) -> None:
    _write(project, "invoices.py", _short())
    copy = _short().replace("-> str:\n", "-> str:  # sarj-noqa: SARJ760 -- released on its own.\n")
    second = _write(project, "receipts.py", copy)

    assert analyze([_RULE], [second]) == []
