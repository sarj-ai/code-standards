from dataclasses import replace
from textwrap import indent
from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_redundant_hypothesis_fixture_suppression import (
    NoRedundantHypothesisFixtureSuppression,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_HEADER: Final = """\
from hypothesis import HealthCheck as H, given as cases, settings as configure, strategies as st

"""
_CHECK: Final = "H.function_scoped_fixture"
_SETTINGS: Final = f"@configure(suppress_health_check=[{_CHECK}])\n"
_GIVEN: Final = "@cases(st.integers())\n"
_TEST: Final = "def test_round_trip(n): assert int(str(n)) == n\n"
_SUPPRESSED: Final = _SETTINGS + _GIVEN + _TEST
_METHOD: Final = indent(_SUPPRESSED.replace("(n):", "(self, n):"), "    ")
_CLASS: Final = "class TestNumbers:\n" + _METHOD
_PRIVATE: Final = "_policy = " + _SETTINGS[1:]
_PROPERTY: Final = "@_policy\n" + _GIVEN + _TEST
_SHARED: Final = _PRIVATE + _PROPERTY


def _analyze(root: Path, source: str) -> list[Diagnostic]:
    path = root / "test_numbers.py"
    path.write_text(source, encoding="utf-8")
    return analyze([NoRedundantHypothesisFixtureSuppression.id], [path])


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(_HEADER + _SUPPRESSED, "[]", id="explicit-empty-override"),
        pytest.param(
            _HEADER
            + "from functools import partial\nfrom helpers import trace\n"
            + "options = {'name': 'helper'}\nwatch = partial(trace, **options)\n@watch()\ndef helper(): pass\n"
            + _CLASS,
            "[]",
            id="inline-unrelated-decorator-factory",
        ),
        pytest.param(
            "from typing import Final\n" + _HEADER + _SHARED.replace("_policy =", "_policy: Final ="),
            "[]",
            id="annotated-private-settings",
        ),
        pytest.param(
            _HEADER + "base = configure(deadline=None)\n" + _SHARED.replace("configure(", "configure(parent=base, "),
            "[]",
            id="private-child-settings",
        ),
        pytest.param(
            _HEADER
            + _SHARED.replace(_CHECK, f"H.too_slow, {_CHECK}")
            + "class TestMore:\n"
            + "    @cases(x=st.text())\n    @_policy\n    def test_more(self, x): pass\n",
            "[H.too_slow]",
            id="one-edit-for-every-consumer",
        ),
        pytest.param(
            _HEADER
            + "shared = configure(deadline=None)\n"
            + "class TestNames:\n"
            + indent(
                _SETTINGS + "@cases(name=st.text())\ndef test_name(self, name): assert str(name) == name\n", "    "
            ),
            "[]",
            id="method-keyword-name-and-separate-settings",
        ),
        pytest.param(
            _HEADER + _SUPPRESSED.replace("@configure(", "@configure(إعدادات, "),
            "[]",
            id="non-ascii-prefix",
        ),
        pytest.param(
            _HEADER + _GIVEN + f"@configure(suppress_health_check=[{_CHECK}, H.too_slow, {_CHECK}])\n" + _TEST,
            "[H.too_slow]",
            id="duplicates-and-other-check",
        ),
        pytest.param(
            _HEADER + _SETTINGS + "@cases(m=st.text(), n=st.integers())\nasync def test_count(n, *, m): pass\n",
            "[]",
            id="keyword-strategies",
        ),
        pytest.param(
            """\
import hypothesis as h

class TestPair:
    @h.given(numbers, strings)
    @h.settings(deadline=None, suppress_health_check=[
        h.HealthCheck.too_slow,
        h.HealthCheck.function_scoped_fixture,
    ])
    def test_pair(self, x, y): pass
""",
            "[\n        h.HealthCheck.too_slow,\n    ]",
            id="instance-method",
        ),
    ],
)
def test_suggests_removing_only_the_fixture_check(tmp_path: Path, before: str, after: str) -> None:
    [finding] = _analyze(tmp_path, before)
    assert (finding.code, finding.severity) == ("SARJ821", Severity.WARNING)
    prefix, _, suffix = before.partition("suppress_health_check=")
    [fix] = finding.fixes
    assert fix.safety is AutofixPolicy.SUGGESTION
    assert fix_source(finding.path, before, rule_ids=[NoRedundantHypothesisFixtureSuppression.id]) == before
    fixed = apply_fixes(before, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == prefix + "suppress_health_check=" + after + suffix.partition("]")[2]
    assert _analyze(tmp_path, fixed) == []


@pytest.mark.parametrize(
    "checks",
    [
        pytest.param(f"({_CHECK},)", id="tuple"),
        pytest.param(f"[{_CHECK},  # review this\n]", id="comment"),
        pytest.param(f"[*more, {_CHECK}]", id="unpacked"),
    ],
)
def test_reports_without_rewriting(tmp_path: Path, checks: str) -> None:
    source = _HEADER + f"@configure(suppress_health_check={checks})\n" + _GIVEN + _TEST
    [finding] = _analyze(tmp_path, source)
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "helper",
    [
        pytest.param("import hypothesis as h\ndef summary(api=h): return repr(api.settings())\n", id="module"),
        pytest.param(
            "base = configure()\ndef describe(template): return repr(type(template)())\n"
            "def summary(): return describe(template=base)\n",
            id="settings-instance",
        ),
        pytest.param(
            "base = configure()\nactive = type(base)\ndef summary(): return repr(active())\n",
            id="settings-type",
        ),
        pytest.param("active = type(configure())\ndef summary(): return repr(active())\n", id="inline-settings-type"),
        pytest.param(
            "base = configure()\ndef summary(profile=base): return repr(type(profile)())\n",
            id="settings-default",
        ),
    ],
)
def test_skips_shared_settings_when_helper_may_read_active_policy(tmp_path: Path, helper: str) -> None:
    source = _HEADER + helper
    observed = _SHARED.replace("assert int(str(n)) == n", "assert 'function_scoped_fixture' in summary()")
    assert _analyze(tmp_path, source + observed) == []


@pytest.mark.parametrize(
    "registration",
    [
        pytest.param("install = partial(pytest.fixture, **options)\n@install()\ndef setup(): pass\n", id="decorator"),
        pytest.param(
            "fx = pytest.fixture\nregister = fx.__call__\ndef setup(): pass\nbind = register(setup, **options)\n",
            id="bound-fixture-call",
        ),
        pytest.param(
            "from test_helpers import register\ninstall = register(**options)\n@install\ndef setup(): pass\n",
            id="stored-custom-decorator",
        ),
        pytest.param(
            "from pytest import fixture as fx\ninstall = partial(fx, **options)\n"
            "def setup(): pass\nbind = install(setup)\n",
            id="direct-call",
        ),
        pytest.param(
            "register = pytest.fixture\ndef setup(): pass\nbind = register(setup, **options)\n",
            id="assigned-fixture",
        ),
        pytest.param(
            "from pytest import fixture as fx\nregister = fx\ninstall = partial(register, **options)\n"
            "def setup(): pass\nbind = install(setup)\n",
            id="assigned-fixture-in-factory",
        ),
        pytest.param(
            "fx = pytest.fixture\nregister = fx\ndef setup(): pass\nbind = register(setup, **options)\n",
            id="chained-fixture-alias",
        ),
        pytest.param(
            "install = partial(pytest.fixture, autouse=True)\nname = 'self'\n"
            "def setup(): pass\nbind = install(setup, name=name)\n",
            id="partial-with-later-name",
        ),
    ],
)
def test_skips_shared_settings_with_stored_fixture_factory(tmp_path: Path, registration: str) -> None:
    fixture = (
        "from functools import partial\nimport pytest\noptions = {'name': 'self', 'autouse': True}\n" + registration
    )
    source = _HEADER + _PRIVATE + _CLASS.replace(_SETTINGS, "@_policy\n")
    assert _analyze(tmp_path, fixture + source) == []
    (tmp_path / "conftest.py").write_text(fixture, encoding="utf-8")
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "factory",
    [
        pytest.param("install = ft.partial(pytest.fixture, scope='function')", id="partial"),
        pytest.param("from pytest import fixture as install", id="local-import"),
        pytest.param(
            "from functools import partial as bind\n    install = bind(pytest.fixture, scope='function')",
            id="local-wrapper",
        ),
    ],
)
def test_skips_shared_settings_with_class_local_fixture_factory(tmp_path: Path, factory: str) -> None:
    source = (
        _HEADER + "import functools as ft\nimport pytest\n" + _PRIVATE + f"class TestNumbers:\n    {factory}\n"
        "    options = {'name': 'self', 'autouse': True}\n"
        "    def setup(self): pass\n    bind = install(setup, **options)\n" + _METHOD.replace(_SETTINGS, "@_policy\n")
    )
    assert _analyze(tmp_path, source) == []


def test_checks_private_settings_independently(tmp_path: Path) -> None:
    mixed = _HEADER + _SHARED + "@_policy\n" + _GIVEN + "def test_path(tmp_path, n): pass\n"
    other = _SHARED.replace("_policy", "_other").replace("test_round_trip", "test_number")
    unused = _PRIVATE.replace("_policy", "_unused")
    [finding] = _analyze(tmp_path, mixed + other + unused)
    assert finding.line == len(mixed.splitlines()) + 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_PRIVATE, id="unused"),
        pytest.param(_SHARED.replace("_policy", "__policy"), id="double-underscore"),
        pytest.param(_SHARED.replace("configure", "other.settings"), id="other-factory"),
        pytest.param(_SHARED.replace("_policy =", "_policy = alias ="), id="chained"),
        pytest.param(_SHARED + "__all__ = ['_policy']\n", id="exported"),
        pytest.param(_SHARED + "alias = globals()['_policy']\n", id="dynamic"),
        pytest.param(_SHARED + "alias = module._policy\n", id="qualified"),
        pytest.param(_SHARED + "alias = _policy\n", id="alias"),
        pytest.param(_SHARED + "child = configure(_policy)\n", id="inherited"),
        pytest.param(_SHARED + "_policy = other\n", id="rebound"),
        pytest.param(_SHARED + "def reset():\n    global _policy\n    _policy = other\n", id="global"),
        pytest.param(_PROPERTY + _PRIVATE, id="later-binding"),
        pytest.param("class TestLocal:\n" + indent(_SHARED, "    ").replace("(n):", "(self, n):"), id="class-local"),
        pytest.param(
            _PRIVATE + "class TestA:\n    _policy = other\n" + indent(_PROPERTY.replace("(n):", "(self, n):"), "    "),
            id="shadowed",
        ),
        pytest.param(_SHARED + "@_policy\n" + _GIVEN + "def test_path(n, *, tmp_path): pass\n", id="fixture"),
        pytest.param(_SHARED + "@wrapper\n@_policy\n" + _GIVEN + "def test_more(n): pass\n", id="wrapper"),
    ],
)
def test_skips_unproven_private_settings(tmp_path: Path, body: str) -> None:
    assert _analyze(tmp_path, _HEADER + body) == []


@pytest.mark.parametrize(
    ("strategies", "parameters"),
    [
        ("st.integers()", "tmp_path, n"),
        ("st.integers()", "self, n"),
        ("n=st.integers()", "n, *, tmp_path"),
        ("st.integers()", "n, *, tmp_path"),
        ("n=st.integers()", "tmp_path, n"),
        ("x=st.integers()", "n"),
        ("st.integers()", "n=1"),
        ("n=st.integers()", "*, n=1"),
        ("st.integers()", "n, /"),
        ("st.integers()", "x, /, n"),
        ("st.integers()", "n, *args"),
        ("n=st.integers()", "n, **kwargs"),
        ("*strategies", "n"),
        ("**strategies", "n"),
        ("...", "n"),
        ("st.integers(), n=st.integers()", "n"),
        ("", ""),
    ],
)
def test_keeps_possible_fixtures_and_uncertain_signatures(tmp_path: Path, strategies: str, parameters: str) -> None:
    body = f"@cases({strategies})\ndef test_round_trip({parameters}): pass\n"
    assert _analyze(tmp_path, _HEADER + _SETTINGS + body) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_GIVEN + _TEST, id="no-settings"),
        pytest.param(_SETTINGS + _TEST, id="no-given"),
        pytest.param(_SUPPRESSED.replace("test_round_trip", "check"), id="helper"),
        pytest.param(_SUPPRESSED.replace(_CHECK, "H.too_slow"), id="other-check"),
        pytest.param(_SUPPRESSED.replace("cases", "other.given"), id="unknown-given"),
        pytest.param(_SUPPRESSED.replace("configure", "other.settings"), id="unknown-settings"),
        pytest.param("H = custom\n" + _SUPPRESSED, id="shadowed-enum"),
        pytest.param(_SUPPRESSED.replace("@configure(", "@configure((H := custom), "), id="walrus"),
        pytest.param("def cases(arg): return arg\n" + _SUPPRESSED, id="shadowed-given"),
        pytest.param("H.function_scoped_fixture = custom\n" + _SUPPRESSED, id="mutated-enum"),
        pytest.param("@wrapper\n" + _SUPPRESSED, id="wrapper"),
        pytest.param("shared = " + _SETTINGS[1:] + "@shared\n" + _GIVEN + _TEST, id="shared-settings"),
        pytest.param(f"checks = [{_CHECK}]\n" + _SUPPRESSED.replace(f"[{_CHECK}]", "checks"), id="shared-list"),
        pytest.param(
            "class TestPair:\n    " + _SUPPRESSED.replace("\n", "\n    ").replace("(n):", "(self, tmp_path, n):"),
            id="method-with-fixture",
        ),
    ],
)
def test_skips_unproven_decorators_and_shared_settings(tmp_path: Path, body: str) -> None:
    assert _analyze(tmp_path, _HEADER + body) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_SUPPRESSED + "test_round_trip = wrap(test_round_trip)\n", id="wrapped"),
        pytest.param(_SUPPRESSED + "test_round_trip = other\n", id="reassigned"),
        pytest.param(
            "def summary(cfg): return cfg.suppress_health_check\n"
            + _SETTINGS
            + _GIVEN
            + "def test_profile(n): assert summary(active_profile())\n",
            id="helper-reads-suppression",
        ),
        pytest.param(_CLASS + "TestNumbers.test_round_trip = other\n", id="rebound-method"),
        pytest.param("from fixtures import install\n" + _CLASS + "    self = install\n", id="class-self-binding"),
        pytest.param(
            _SETTINGS + _GIVEN + "def test_profile(n): assert configure().suppress_health_check\n", id="profile"
        ),
        pytest.param(
            "def describe(factory=configure): return factory().show_changed()\n"
            + _SETTINGS
            + _GIVEN
            + "def test_profile(n): assert describe()\n",
            id="default-settings-factory",
        ),
        pytest.param(
            _SETTINGS + "@cases(st.builds(configure))\ndef test_profile(s): assert s.show_changed()\n",
            id="generated-settings",
        ),
        pytest.param(
            _SETTINGS + "@cases(st.builds(configure))\ndef test_profile(s): assert 'fixture' in repr(s)\n",
            id="generated-settings-repr",
        ),
        pytest.param(
            "def summary(): return configure().show_changed()\n"
            + _SETTINGS
            + _GIVEN
            + "def test_profile(n): assert 'function_scoped_fixture' in summary()\n",
            id="helper-reads-settings",
        ),
        pytest.param(
            "import hypothesis as h\ndef profile(): return h.settings.default\n"
            + _SETTINGS
            + _GIVEN
            + "def test_profile(n): assert profile()\n",
            id="helper-reads-default",
        ),
        pytest.param(
            _SETTINGS + _GIVEN + "def test_sample(n):\n"
            "    class Result:\n        profile = repr(configure())\n"
            "    assert 'function_scoped_fixture' in Result.profile\n",
            id="settings-in-local-class",
        ),
        pytest.param(
            "class TestOuter:\n    from hypothesis import HealthCheck as Policy\n"
            + indent(_CLASS.replace("H.", "Policy."), "    "),
            id="nested-class",
        ),
        pytest.param(
            _CLASS.replace("H.", "Policy.") + "    from hypothesis import HealthCheck as Policy\n",
            id="later-class-import",
        ),
    ],
)
def test_skips_uncertain_bindings_and_settings_reads(tmp_path: Path, body: str) -> None:
    assert _analyze(tmp_path, _HEADER + "class Policy: function_scoped_fixture = H.too_slow\n" + body) == []


@pytest.mark.parametrize(
    "fixture",
    [
        "@pytest.fixture(name='self', autouse=True)\ndef limits(): pass\n",
        "@pytest.fixture(autouse=True)\ndef self(): pass\n",
        "from fixtures import install as self\n",
        "from fixtures import install\nself = install\n",
        "attach = pytest.fixture(name='self', autouse=True)\n@attach\ndef limits(): pass\n",
        "NAME = 'self'\n@pytest.fixture(name=NAME, autouse=True)\ndef limits(): pass\n",
        "options = dict(name='self', autouse=True)\n@pytest.fixture(**options)\ndef limits(): pass\n",
        pytest.param(
            "fx = pytest.fixture\nopts = {'name': 'self', 'autouse': True}\n"
            "attach = fx(**opts)\n@attach\ndef install(): pass\n",
            id="stored-alias-options",
        ),
        pytest.param(
            "fx = pytest.fixture\nname = 'self'\npytestmark = pytest.mark.usefixtures(name)\n"
            "attach = fx(name=name)\n@attach\ndef install(): pass\n",
            id="stored-alias-name",
        ),
        pytest.param(
            "fx = pytest.fixture\nopts = {'name': 'self', 'autouse': True}\n@fx(**opts)\ndef install(): pass\n",
            id="assigned-fixture-options",
        ),
        pytest.param(
            "from pytest import fixture as fx\nopts = {'name': 'self', 'autouse': True}\n"
            "@fx(**opts)\ndef install(): pass\n",
            id="aliased-fixture-options",
        ),
        pytest.param(
            "from pytest import fixture as fx\nname = 'self'\npytestmark = pytest.mark.usefixtures(name)\n"
            "@fx(name=name)\ndef install(): pass\n",
            id="aliased-fixture-name",
        ),
    ],
)
def test_skips_methods_with_receiver_fixture(tmp_path: Path, fixture: str) -> None:
    definition = "import pytest\n" + fixture
    assert _analyze(tmp_path, _HEADER + definition + _CLASS) == []
    (tmp_path / "conftest.py").write_text(definition, encoding="utf-8")
    assert _analyze(tmp_path, _HEADER + _CLASS) == []


def test_skips_class_local_fixture_alias(tmp_path: Path) -> None:
    source = (
        _HEADER
        + """\
import pytest

class TestNumbers:
    from pytest import fixture as fx
    name = "self"
    pytestmark = pytest.mark.usefixtures(name)

    @fx(name=name)
    def install(self): pass

"""
        + _METHOD
    )
    assert _analyze(tmp_path, source) == []
