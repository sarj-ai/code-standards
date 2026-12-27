from dataclasses import replace
from textwrap import indent
from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules._pytest_config import PytestConfigFacts
from sarj_python_lint.rules.no_redundant_hypothesis_max_examples import (
    NoRedundantHypothesisMaxExamples,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_HEADER: Final = "from hypothesis import given, settings, strategies as st\n\n"
_GIVEN: Final = "@given(st.text())\n"
_TEST: Final = "def test_round_trip(text: str) -> None:\n    assert text == text\n"


def _analyze(root: Path, source: str, *, filename: str = "test_sample.py") -> list[Diagnostic]:
    path = root / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return analyze([NoRedundantHypothesisMaxExamples.id], [path])


def test_documented_examples_verify() -> None:
    verify_native_rule(NoRedundantHypothesisMaxExamples, analyze)


@pytest.mark.parametrize(
    ("before", "expected"),
    [
        pytest.param(
            _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST,
            _HEADER + "@settings(deadline=None)\n" + _GIVEN + _TEST,
            id="a1-a4-direct-first-arg",
        ),
        pytest.param(
            "from hypothesis import given, settings as hyp_settings, strategies as st\n\n"
            "@hyp_settings(deadline=None, max_examples=1_00, derandomize=True)\n" + _GIVEN + _TEST,
            "from hypothesis import given, settings as hyp_settings, strategies as st\n\n"
            "@hyp_settings(deadline=None, derandomize=True)\n" + _GIVEN + _TEST,
            id="a1-a4-aliased-middle-underscore-int",
        ),
        pytest.param(
            "import hypothesis as h\n\n@h.settings(deadline=None, max_examples=100)\n@h.given(h.strategies.text())\n"
            + _TEST,
            "import hypothesis as h\n\n@h.settings(deadline=None)\n@h.given(h.strategies.text())\n" + _TEST,
            id="a1-a4-module-qualified-last-arg",
        ),
        pytest.param(
            "import hypothesis\nimport hypothesis.strategies\n\n"
            "@hypothesis.settings(deadline=None, max_examples=100,)\n"
            "@hypothesis.given(hypothesis.strategies.text())\n" + _TEST,
            "import hypothesis\nimport hypothesis.strategies\n\n"
            "@hypothesis.settings(deadline=None,)\n"
            "@hypothesis.given(hypothesis.strategies.text())\n" + _TEST,
            id="a1-dual-import-last-arg-trailing-comma",
        ),
        pytest.param(
            "import pytest\nfrom hypothesis import example, given, settings, strategies as st\n\n"
            "@pytest.mark.timeout(120)\n"
            '@example("")\n'
            "@settings(max_examples=100, deadline=None)\n"
            "@given(st.text())\n" + _TEST,
            "import pytest\nfrom hypothesis import example, given, settings, strategies as st\n\n"
            "@pytest.mark.timeout(120)\n"
            '@example("")\n'
            "@settings(deadline=None)\n"
            "@given(st.text())\n" + _TEST,
            id="a2-extra-decorators-timeout-and-example",
        ),
        pytest.param(
            "from hypothesis import example, given, settings, strategies as st\n\n"
            '@example("").via("manual")\n'
            "@settings(max_examples=100)\n"
            "@given(st.text())\n" + _TEST,
            "from hypothesis import example, given, settings, strategies as st\n\n"
            '@example("").via("manual")\n'
            "@settings()\n"
            "@given(st.text())\n" + _TEST,
            id="a2-a4-sole-arg-and-example-chain",
        ),
        pytest.param(
            _HEADER
            + "class TestClamp:\n"
            + "    @given(st.text())\n"
            + "    @settings(\n"
            + "        max_examples=100,\n"
            + "        deadline=None,\n"
            + "    )\n"
            + "    def test_clamp(self, text: str) -> None:\n"
            + "        assert text == text\n",
            _HEADER
            + "class TestClamp:\n"
            + "    @given(st.text())\n"
            + "    @settings(\n"
            + "        deadline=None,\n"
            + "    )\n"
            + "    def test_clamp(self, text: str) -> None:\n"
            + "        assert text == text\n",
            id="a4-multiline-first-arg",
        ),
        pytest.param(
            _HEADER
            + "@settings(\n"
            + "    deadline=None,\n"
            + "    max_examples=100,\n"
            + "    derandomize=True,\n"
            + ")\n"
            + _GIVEN
            + _TEST,
            _HEADER + "@settings(\n" + "    deadline=None,\n" + "    derandomize=True,\n" + ")\n" + _GIVEN + _TEST,
            id="a4-multiline-middle-arg",
        ),
        pytest.param(
            _HEADER + "@settings(\n" + "    deadline=None,\n" + "    max_examples=100,\n" + ")\n" + _GIVEN + _TEST,
            _HEADER + "@settings(\n" + "    deadline=None,\n" + ")\n" + _GIVEN + _TEST,
            id="a4-multiline-last-arg-with-trailing-comma",
        ),
        pytest.param(
            _HEADER + "@settings(\n" + "    deadline=None,\n" + "    max_examples=100\n" + ")\n" + _GIVEN + _TEST,
            _HEADER + "@settings(\n" + "    deadline=None\n" + ")\n" + _GIVEN + _TEST,
            id="a4-multiline-last-arg-without-trailing-comma",
        ),
        pytest.param(
            _HEADER + "@settings(max_examples=100)\n" + _GIVEN + _TEST,
            _HEADER + "@settings()\n" + _GIVEN + _TEST,
            id="a4-sole-arg-keeps-settings-import-used",
        ),
        pytest.param(
            "import hypothesis as h\n\n@h.settings(\n    max_examples=(100),\n)\n"
            "@h.seed(42)\n@h.given(h.strategies.text())\n" + _TEST,
            "import hypothesis as h\n\n@h.settings()\n@h.seed(42)\n@h.given(h.strategies.text())\n" + _TEST,
            id="sole-arg-keeps-settings-over-seed",
        ),
        pytest.param(
            _HEADER
            + "class TestText:\n"
            + indent("@settings(max_examples=100)\n" + _GIVEN + _TEST.replace("(text:", "(self, text:"), "    "),
            _HEADER
            + "class TestText:\n"
            + indent("@settings()\n" + _GIVEN + _TEST.replace("(text:", "(self, text:"), "    "),
            id="a4-sole-arg-method-keeps-decorator",
        ),
        pytest.param(
            "from typing import Final\n"
            + _HEADER
            + "_PROP_SETTINGS: Final = settings(max_examples=100, deadline=None)\n\n"
            + "@_PROP_SETTINGS\n"
            + _GIVEN
            + _TEST,
            "from typing import Final\n"
            + _HEADER
            + "_PROP_SETTINGS: Final = settings(deadline=None)\n\n"
            + "@_PROP_SETTINGS\n"
            + _GIVEN
            + _TEST,
            id="a3-private-annotated-shared-settings",
        ),
        pytest.param(
            _HEADER
            + "_PROP = settings(deadline=None, max_examples=100)\n\n"
            + "@_PROP\n"
            + _GIVEN
            + _TEST
            + "\nclass TestMore:\n"
            + "    @_PROP\n"
            + "    @given(st.text())\n"
            + "    def test_more(self, text: str) -> None:\n"
            + "        assert text == text\n",
            _HEADER
            + "_PROP = settings(deadline=None)\n\n"
            + "@_PROP\n"
            + _GIVEN
            + _TEST
            + "\nclass TestMore:\n"
            + "    @_PROP\n"
            + "    @given(st.text())\n"
            + "    def test_more(self, text: str) -> None:\n"
            + "        assert text == text\n",
            id="a3-private-shared-settings-multiple-tests",
        ),
        pytest.param(
            "from hypothesis import settings\n"
            "from hypothesis.stateful import RuleBasedStateMachine, rule\n\n"
            "class CounterMachine(RuleBasedStateMachine):\n"
            "    @rule()\n"
            "    def step(self) -> None:\n"
            "        pass\n\n"
            "CounterMachine.TestCase.settings = settings(max_examples=100, deadline=None)\n",
            "from hypothesis import settings\n"
            "from hypothesis.stateful import RuleBasedStateMachine, rule\n\n"
            "class CounterMachine(RuleBasedStateMachine):\n"
            "    @rule()\n"
            "    def step(self) -> None:\n"
            "        pass\n\n"
            "CounterMachine.TestCase.settings = settings(deadline=None)\n",
            id="a5-state-machine-inline-testcase-settings",
        ),
        pytest.param(
            "from hypothesis import settings\n"
            "from hypothesis.stateful import RuleBasedStateMachine, rule\n\n"
            "class CounterMachine(RuleBasedStateMachine):\n"
            "    @rule()\n"
            "    def step(self) -> None:\n"
            "        pass\n\n"
            "_SM_SETTINGS = settings(deadline=None, max_examples=100)\n"
            "CounterMachine.TestCase.settings = _SM_SETTINGS\n",
            "from hypothesis import settings\n"
            "from hypothesis.stateful import RuleBasedStateMachine, rule\n\n"
            "class CounterMachine(RuleBasedStateMachine):\n"
            "    @rule()\n"
            "    def step(self) -> None:\n"
            "        pass\n\n"
            "_SM_SETTINGS = settings(deadline=None)\n"
            "CounterMachine.TestCase.settings = _SM_SETTINGS\n",
            id="a5-state-machine-private-testcase-settings",
        ),
        pytest.param(
            _HEADER + "@settings(deadline=(None), max_examples=(100))\n" + _GIVEN + _TEST,
            _HEADER + "@settings(deadline=(None))\n" + _GIVEN + _TEST,
            id="parenthesized-values",
        ),
        pytest.param(
            _HEADER + "# مرحبا\n@settings(deadline=None, max_examples=100, derandomize=True)\n" + _GIVEN + _TEST,
            _HEADER + "# مرحبا\n@settings(deadline=None, derandomize=True)\n" + _GIVEN + _TEST,
            id="non-ascii-before-settings",
        ),
    ],
)
def test_matches_and_suggests_clean_edits(tmp_path: Path, before: str, expected: str) -> None:
    [finding] = _analyze(tmp_path, before)
    assert (finding.code, finding.severity) == ("SARJ822", Severity.WARNING)
    [fix] = finding.fixes
    assert fix.safety is AutofixPolicy.SUGGESTION
    assert fix_source(finding.path, before, rule_ids=[NoRedundantHypothesisMaxExamples.id]) == before
    fixed = apply_fixes(before, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == expected
    assert _analyze(tmp_path, fixed) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _HEADER + "@settings(max_examples=100)  # keep explicit\n" + _GIVEN + _TEST,
            id="inline-comment-on-sole-decorator",
        ),
        pytest.param(
            _HEADER + "@settings(\n    max_examples=100,  # explicit\n    deadline=None,\n)\n" + _GIVEN + _TEST,
            id="comment-inside-multiline-settings",
        ),
        pytest.param(
            _HEADER + "_ONLY = settings(max_examples=100)\n\n@_ONLY\n" + _GIVEN + _TEST,
            id="private-sole-arg-omits-fix",
        ),
        pytest.param(
            "from hypothesis import settings\n"
            "from hypothesis.stateful import RuleBasedStateMachine, rule\n\n"
            "class CounterMachine(RuleBasedStateMachine):\n"
            "    @rule()\n"
            "    def step(self) -> None:\n"
            "        pass\n\n"
            "CounterMachine.TestCase.settings = settings(max_examples=100)\n",
            id="state-machine-sole-arg-omits-fix",
        ),
    ],
)
def test_reports_without_suggestion_when_unsafe_or_commented(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert (finding.code, finding.severity) == ("SARJ822", Severity.WARNING)
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _HEADER + "BASE = settings(max_examples=50)\n@settings(BASE, max_examples=100)\n" + _GIVEN + _TEST,
            id="a6-positional-parent",
        ),
        pytest.param(
            _HEADER + "BASE = settings(max_examples=50)\n@settings(parent=BASE, max_examples=100)\n" + _GIVEN + _TEST,
            id="a6-keyword-parent",
        ),
        pytest.param(
            _HEADER + "ARGS = ()\n@settings(*ARGS, max_examples=100)\n" + _GIVEN + _TEST,
            id="a6-starred-args",
        ),
        pytest.param(
            _HEADER + "OPTS = {}\n@settings(max_examples=100, **OPTS)\n" + _GIVEN + _TEST,
            id="a6-double-star-kwargs",
        ),
        pytest.param(
            _HEADER + 'settings.register_profile("baseline", max_examples=100)\n',
            id="a7-register-profile",
        ),
        pytest.param(
            _HEADER
            + 'settings.register_profile("ci", max_examples=500)\n'
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="a8-same-module-register-profile",
        ),
        pytest.param(
            _HEADER + 'settings.load_profile("ci")\n' + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST,
            id="a8-same-module-load-profile",
        ),
        pytest.param(
            _HEADER
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + "def test_reads_attr(text: str) -> None:\n    assert settings.default.max_examples == 100\n",
            id="a11-reads-max-examples-attr",
        ),
        pytest.param(
            _HEADER
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + "def test_reads_internal(text: str) -> None:\n"
            + "    assert test_reads_internal._hypothesis_internal_use_settings\n",
            id="a11-reads-internal-settings",
        ),
        pytest.param(
            _HEADER
            + "def describe(cfg):\n    return cfg.show_changed()\n"
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="a11-reads-show-changed",
        ),
        pytest.param(
            _HEADER
            + "def helper() -> object:\n    return settings()\n"
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="a11-calls-settings-in-function-body",
        ),
        pytest.param(
            "import hypothesis as h\n"
            "def inspect(mod=h):\n    return mod\n"
            "@h.settings(max_examples=100, deadline=None)\n"
            "@h.given(h.strategies.text())\n" + _TEST,
            id="a11-exposes-hypothesis-module",
        ),
        pytest.param(
            _HEADER
            + "base = settings(deadline=None)\n"
            + "def inspect(cfg=base):\n    return cfg\n"
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="a11-exposes-settings-to-helper",
        ),
        pytest.param(
            _HEADER
            + "POLICIES = [settings(deadline=None)]\n"
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="container-wrapped-settings-list",
        ),
        pytest.param(
            _HEADER
            + "base = settings(deadline=None)\n"
            + 'POLICIES = {"default": base}\n'
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="container-wrapped-settings-dict",
        ),
        pytest.param(
            _HEADER
            + "POLICIES = (settings(deadline=None),)\n"
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="container-wrapped-settings-tuple",
        ),
        pytest.param(
            _HEADER
            + "POLICIES = {settings(deadline=None)}\n"
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="container-wrapped-settings-set",
        ),
        pytest.param(
            "from pydantic_settings import BaseSettings\n\n"
            "class settings(BaseSettings):\n    max_examples: int = 100\n\n"
            "s = settings(max_examples=100)\n",
            id="a12-non-hypothesis-settings",
        ),
        pytest.param(
            _HEADER + "with settings(max_examples=100):\n    pass\n",
            id="a12-context-manager",
        ),
        pytest.param(
            "from hypothesis import settings\n"
            "from hypothesis.stateful import RuleBasedStateMachine, rule\n\n"
            "class BaseMachine(RuleBasedStateMachine):\n"
            "    @rule()\n"
            "    def step(self) -> None:\n"
            "        pass\n\n"
            "BaseMachine.TestCase.settings = settings(max_examples=50)\n\n"
            "class ChildMachine(BaseMachine):\n"
            "    pass\n\n"
            "ChildMachine.TestCase.settings = settings(max_examples=100)\n",
            id="a13-subclass-of-another-state-machine",
        ),
        pytest.param(
            _HEADER
            + "class TestMixin:\n"
            + "    __test__ = False\n"
            + "    @settings(max_examples=100, deadline=None)\n"
            + "    @given(st.text())\n"
            + "    def test_mixin(self, text: str) -> None:\n"
            + "        assert text == text\n",
            id="a13-test-mixin-dunder-test-false",
        ),
        pytest.param(
            _HEADER + "__test__ = False\n@settings(max_examples=100)\n" + _GIVEN + _TEST,
            id="a13-module-dunder-test-false",
        ),
        pytest.param(
            _HEADER + "@settings(max_examples=100.0, deadline=None)\n" + _GIVEN + _TEST,
            id="a15-float-100",
        ),
        pytest.param(
            _HEADER + "@settings(max_examples=200, deadline=None)\n" + _GIVEN + _TEST,
            id="non-default-200",
        ),
        pytest.param(
            _HEADER + "@settings(max_examples=50, deadline=None)\n" + _GIVEN + _TEST,
            id="non-default-50",
        ),
        pytest.param(
            _HEADER + "SHARED = settings(max_examples=100, deadline=None)\n@SHARED\n" + _GIVEN + _TEST,
            id="public-shared-settings-not-private",
        ),
        pytest.param(
            "from hypothesis import settings\n"
            "from hypothesis.stateful import RuleBasedStateMachine, rule\n\n"
            "SHARED = settings(max_examples=100, deadline=None)\n"
            "class CounterMachine(RuleBasedStateMachine):\n"
            "    @rule()\n"
            "    def step(self) -> None:\n"
            "        pass\n\n"
            "CounterMachine.TestCase.settings = SHARED\n",
            id="public-state-machine-settings-may-have-external-consumers",
        ),
        pytest.param(
            _HEADER
            + "__all__ = ['_PROP']\n"
            + "_PROP = settings(max_examples=100, deadline=None)\n"
            + "@_PROP\n"
            + _GIVEN
            + _TEST,
            id="private-settings-with-dunder-all",
        ),
        pytest.param(
            _HEADER + "@custom_wrapper\n@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST,
            id="unknown-wrapper-decorator",
        ),
    ],
)
def test_abstains_on_non_redundant_or_guarded_cases(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_abstains_when_ancestor_conftest_configures_profile(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "conftest.py").write_text(
        'from hypothesis import settings\nsettings.register_profile("ci", max_examples=500)\n',
        encoding="utf-8",
    )
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="sub/test_sample.py") == []


def test_resolves_local_pytest_plugins_and_abstains_on_profile_or_unresolvable(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "clean_plugin.py").write_text("import pytest\n", encoding="utf-8")
    (tmp_path / "tests" / "conftest.py").write_text('pytest_plugins = ["clean_plugin"]\n', encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert len(_analyze(tmp_path, source, filename="tests/test_sample.py")) == 1

    (tmp_path / "tests" / "profile_plugin.py").write_text(
        'from hypothesis import settings\nsettings.load_profile("workspace")\n',
        encoding="utf-8",
    )
    (tmp_path / "tests" / "conftest.py").write_text(
        'pytest_plugins = ["clean_plugin", "profile_plugin"]\n',
        encoding="utf-8",
    )
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []

    (tmp_path / "tests" / "conftest.py").write_text(
        'pytest_plugins = ["nonexistent_external_plugin"]\n',
        encoding="utf-8",
    )
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []


def test_resolves_uv_workspace_member_pytest_plugins(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["common", "agent"]\n\n[tool.pytest.ini_options]\naddopts = ["-ra"]\n',
        encoding="utf-8",
    )
    stores = tmp_path / "common" / "pkg" / "fixtures" / "stores.py"
    stores.parent.mkdir(parents=True)
    stores.write_text("import pytest\n", encoding="utf-8")
    agent_conftest = tmp_path / "agent" / "tests" / "conftest.py"
    agent_conftest.parent.mkdir(parents=True)
    agent_conftest.write_text('pytest_plugins = ["pkg.fixtures.stores"]\n', encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert len(_analyze(tmp_path, source, filename="agent/tests/test_sample.py")) == 1


@pytest.mark.parametrize(
    ("config_name", "config_body"),
    [
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = ["--hypothesis-profile=ci"]\n',
            id="pyproject-hypothesis-profile-eq",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = ["--hypothesis-profile", "ci"]\n',
            id="pyproject-hypothesis-profile-split",
        ),
        pytest.param(
            "pytest.ini",
            "[pytest]\naddopts = --hypothesis-profile=fast\n",
            id="pytest-ini-hypothesis-profile",
        ),
        pytest.param(
            "setup.cfg",
            "[tool:pytest]\naddopts = -p hypothesis\n",
            id="setup-cfg-plugin-hypothesis",
        ),
        pytest.param(
            "tox.ini",
            "[pytest]\naddopts = -p unknown_third_party_plugin\n",
            id="tox-ini-unresolvable-plugin",
        ),
    ],
)
def test_abstains_on_addopts_hypothesis_profile_or_unresolvable_plugin(
    tmp_path: Path, config_name: str, config_body: str
) -> None:
    (tmp_path / config_name).write_text(config_body, encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []


def test_abstains_on_test_module_pytest_plugins_and_nested_workspace_profile_plugin(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["apps/api"]\n\n[tool.pytest.ini_options]\npythonpath = ["apps/api"]\n',
        encoding="utf-8",
    )
    tests_dir = tmp_path / "apps" / "api" / "pkg" / "tests"
    tests_dir.mkdir(parents=True)
    (tests_dir / "service_fixtures.py").write_text("import pytest\n", encoding="utf-8")
    (tests_dir / "workspace_fixtures.py").write_text(
        "from hypothesis import settings as hs\n"
        'pytest_plugins = ("pkg.tests.service_fixtures",)\n'
        'hs.register_profile("workspace", max_examples=50)\n'
        'hs.load_profile("workspace")\n',
        encoding="utf-8",
    )
    (tests_dir / "conftest.py").write_text('pytest_plugins = ("pkg.tests.workspace_fixtures",)\n', encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="apps/api/pkg/tests/test_api.py") == []

    module_plugin_source = 'pytest_plugins = ["unknown_plugin"]\n' + source
    assert _analyze(tmp_path, module_plugin_source, filename="other/test_module_plugin.py") == []


@pytest.mark.parametrize(
    "conftest_body",
    [
        pytest.param(
            'def pytest_configure(config):\n    config.option.hypothesis_profile = "fast"\n',
            id="r2-1-conftest-sets-hypothesis-profile-option",
        ),
        pytest.param(
            'from importlib import import_module as load\nload("unknown_setup")\n',
            id="unresolved-dynamic-import",
        ),
        pytest.param(
            "import importlib\nimportlib.import_module(module_name)\n",
            id="nonliteral-dynamic-import",
        ),
        pytest.param(
            "def pytest_configure(config):\n    config.pluginmanager.register(object())\n",
            id="r2-1-conftest-registers-dynamic-plugin",
        ),
        pytest.param(
            "def pytest_collection_modifyitems(items):\n"
            "    for item in items:\n"
            "        _ = getattr(item.obj, '_hypothesis_internal_use_settings', None)\n",
            id="r2-5-conftest-inspects-internal-settings",
        ),
        pytest.param(
            "def pytest_collection_modifyitems(items):\n"
            "    for item in items:\n"
            "        assert getattr(item.obj, '_hypothesis_internal_settings_applied', False)\n",
            id="conftest-checks-explicit-settings",
        ),
        pytest.param(
            "def pytest_collection_modifyitems(items):\n    for item in items:\n        _ = item.obj.max_examples\n",
            id="r2-5-conftest-inspects-max-examples",
        ),
        pytest.param(
            "def pytest_collection_modifyitems(items):\n    for item in items:\n        _ = item.obj.show_changed()\n",
            id="r2-5-conftest-inspects-show-changed",
        ),
    ],
)
def test_abstains_on_conftest_profile_option_pluginmanager_or_inspection(tmp_path: Path, conftest_body: str) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "conftest.py").write_text(conftest_body, encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []


def test_abstains_when_plugin_inspects_settings_attributes(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "inspector_plugin.py").write_text(
        "def pytest_collection_modifyitems(items):\n"
        "    for item in items:\n"
        "        _ = item.obj._hypothesis_internal_use_settings\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "conftest.py").write_text('pytest_plugins = ["inspector_plugin"]\n', encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []


def test_abstains_when_locally_imported_helper_configures_profile(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "hyp_setup.py").write_text(
        'from hypothesis import settings\n\ndef configure() -> None:\n    settings.load_profile("fast")\n',
        encoding="utf-8",
    )
    (tmp_path / "tests" / "conftest.py").write_text(
        "from tests.hyp_setup import configure\n\nconfigure()\n",
        encoding="utf-8",
    )
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_from_conftest.py") == []

    (tmp_path / "tests" / "conftest.py").unlink()
    direct_import_source = "from tests.hyp_setup import configure\n" + source
    assert _analyze(tmp_path, direct_import_source, filename="tests/test_from_module.py") == []


def test_abstains_when_ancestor_or_plugin_package_init_loads_profile(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    pkg = tmp_path / "pkg" / "sub"
    pkg.mkdir(parents=True)
    (tmp_path / "pkg" / "__init__.py").write_text(
        'from hypothesis import settings\nsettings.load_profile("ci")\n',
        encoding="utf-8",
    )
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="pkg/sub/test_sample.py") == []

    other = tmp_path / "suite"
    other.mkdir()
    (tmp_path / "pkg" / "sub" / "plugin.py").write_text("import pytest\n", encoding="utf-8")
    (other / "conftest.py").write_text('pytest_plugins = ["pkg.sub.plugin"]\n', encoding="utf-8")
    assert _analyze(tmp_path, source, filename="suite/test_via_plugin_init.py") == []


@pytest.mark.parametrize(
    ("config_name", "config_body", "extra_files"),
    [
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\nenv = ["HYPOTHESIS_PROFILE=fast"]\n',
            {},
            id="r2-3-pyproject-ini-options-env",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest]\nenv = ["HYPOTHESIS_PROFILE=fast"]\n',
            {},
            id="r2-3-pyproject-native-toml-env",
        ),
        pytest.param(
            "pytest.ini",
            "[pytest]\nenv =\n    HYPOTHESIS_PROFILE=fast\n",
            {},
            id="r2-3-pytest-ini-env",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\nenv_files = [".env.test"]\n',
            {".env.test": "HYPOTHESIS_PROFILE=fast\n"},
            id="r2-3-env-files-sets-hypothesis-profile",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\nenv_files = [".env.test"]\n',
            {".env.test": "OTHER=1\n"},
            id="env-files-contents-unknown-to-linter",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\nenv_files = [".env.missing"]\n',
            {},
            id="r2-3-env-files-missing-abstains",
        ),
        pytest.param(
            "pytest.toml",
            '[pytest]\naddopts = ["--hypothesis-profile=fast"]\n',
            {},
            id="r2-3-pytest-toml-direct-table",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest]\naddopts = ["-ra"]\n\n[tool.pytest.ini_options]\nasyncio_mode = "auto"\n',
            {},
            id="r2-3-conflicting-tool-pytest-and-ini-options",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest_env]\nHYPOTHESIS_PROFILE = "fast"\n',
            {},
            id="r3-1-standalone-tool-pytest-env",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = ["-ra"]\n\n[tool.pytest_env]\nHYPOTHESIS_PROFILE = {value = "fast", skip_if_set = true}\n',
            {},
            id="r3-1-tool-pytest-env-alongside-ini-options",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest_env]\nenv_files = [".env.hyp"]\n',
            {".env.hyp": "HYPOTHESIS_PROFILE=ci\n"},
            id="r3-1-tool-pytest-env-files",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = ["-o", "env=HYPOTHESIS_PROFILE=fast"]\n',
            {},
            id="r3-1-addopts-override-ini-env",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = ["--override-ini=env=HYPOTHESIS_PROFILE=fast"]\n',
            {},
            id="r3-1-addopts-long-override-ini-env",
        ),
    ],
)
def test_abstains_on_pytest_env_and_toml_config_overrides(
    tmp_path: Path, config_name: str, config_body: str, extra_files: dict[str, str]
) -> None:
    (tmp_path / config_name).write_text(config_body, encoding="utf-8")
    for rel, content in extra_files.items():
        (tmp_path / rel).write_text(content, encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []


@pytest.mark.parametrize(
    "conftest_body",
    [
        pytest.param(
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    pass\nelse:\n"
            "    from tests.hyp_setup import configure\n    configure()\n",
            id="runtime-else-of-type-checking",
        ),
        pytest.param(
            "from importlib import import_module\n"
            'def pytest_configure():\n    import_module("tests.hyp_setup").configure()\n',
            id="dynamic-import-in-conftest",
        ),
        pytest.param(
            "class _Setup:\n    from tests.hyp_setup import configure\n    configure()\n",
            id="r3-2-import-in-class-body",
        ),
        pytest.param(
            "for _ in range(1):\n    from tests.hyp_setup import configure\n    configure()\n",
            id="r3-2-import-in-for-loop",
        ),
        pytest.param(
            "async def _boot() -> None:\n    async for _ in items:\n        from tests.hyp_setup import configure\n",
            id="r3-2-import-in-async-for-loop",
        ),
        pytest.param(
            "while False:\n    from tests.hyp_setup import configure\n",
            id="r3-2-import-in-while-loop",
        ),
        pytest.param(
            "match 1:\n    case 1:\n        from tests.hyp_setup import configure\n        configure()\n",
            id="r3-2-import-in-match-case",
        ),
    ],
)
def test_abstains_when_local_import_is_inside_nested_control_flow_or_class(tmp_path: Path, conftest_body: str) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "hyp_setup.py").write_text(
        'from hypothesis import settings\n\ndef configure() -> None:\n    settings.load_profile("fast")\n',
        encoding="utf-8",
    )
    (tmp_path / "tests" / "conftest.py").write_text(conftest_body, encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []


def test_standalone_tool_pytest_env_in_child_dir_abstains_without_shadowing_parent_pytest_config(
    tmp_path: Path,
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\nasyncio_mode = "auto"\n',
        encoding="utf-8",
    )
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "pyproject.toml").write_text(
        '[tool.pytest_env]\nHYPOTHESIS_PROFILE = "fast"\n',
        encoding="utf-8",
    )
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="sub/tests/test_sample.py") == []


def test_skips_non_test_paths_and_non_test_prefix_functions(tmp_path: Path) -> None:
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="src/mylib/contracts.py") == []

    non_test_fn = (
        _HEADER
        + "@settings(max_examples=100, deadline=None)\n"
        + _GIVEN
        + "def testable_invariant(text: str) -> None:\n    assert text == text\n"
    )
    assert _analyze(tmp_path, non_test_fn, filename="tests/test_sample.py") == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _HEADER
            + "settings(max_examples=10).__enter__()\n"
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="same-module-settings-enter",
        ),
        pytest.param(
            _HEADER
            + "settings._assign_default_internal(settings(max_examples=10))\n"
            + "@settings(max_examples=100, deadline=None)\n"
            + _GIVEN
            + _TEST,
            id="same-module-assign-default-internal",
        ),
    ],
)
def test_abstains_on_same_module_settings_enter_or_internal_default(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []


@pytest.mark.parametrize(
    "conftest_body",
    [
        pytest.param(
            "from hypothesis import settings\nwith settings(max_examples=10):\n    pass\n",
            id="conftest-with-settings",
        ),
        pytest.param(
            "from hypothesis import settings\nsettings(max_examples=10).__enter__()\n",
            id="conftest-settings-enter",
        ),
        pytest.param(
            "from hypothesis import settings\nsettings._assign_default_internal(settings(max_examples=10))\n",
            id="conftest-assign-default-internal",
        ),
        pytest.param(
            'import os\nos.environ["HYPOTHESIS_" "PROFILE"] = "fast"\n',
            id="conftest-implicit-concat-hypothesis-profile",
        ),
        pytest.param(
            'def pytest_configure(config):\n    config.pluginmanager.import_plugin("some_plugin")\n',
            id="conftest-pluginmanager-import-plugin",
        ),
        pytest.param(
            'def pytest_configure(config):\n    config.pluginmanager.load_setuptools_entrypoints("pytest11")\n',
            id="conftest-pluginmanager-load-entrypoints",
        ),
    ],
)
def test_abstains_on_conftest_settings_context_concat_or_pluginmanager_hooks(
    tmp_path: Path, conftest_body: str
) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "conftest.py").write_text(conftest_body, encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []


def test_abstains_on_conftest_delegated_inspection_and_malformed_init(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "hook_helpers.py").write_text(
        "def inspect_items(items):\n    return [item.obj.max_examples for item in items]\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "unit" / "conftest.py").write_text(
        "from hook_helpers import inspect_items\n\ndef pytest_collection_modifyitems(items):\n    inspect_items(items)\n",
        encoding="utf-8",
    )
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/unit/test_sample.py") == []

    (tmp_path / "tests" / "unit" / "conftest.py").unlink()
    (tmp_path / "tests" / "__init__.py").write_text("def broken(:\n", encoding="utf-8")
    assert _analyze(tmp_path, source, filename="tests/unit/test_malformed_init.py") == []


def test_visited_revisits_depth_diamond_at_shallower_depth(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "leaf.py").write_text(
        'from hypothesis import settings\nsettings.load_profile("ci")\n',
        encoding="utf-8",
    )
    (tmp_path / "tests" / "shared.py").write_text("import tests.leaf\n", encoding="utf-8")
    (tmp_path / "tests" / "hop2.py").write_text("import tests.shared\n", encoding="utf-8")
    (tmp_path / "tests" / "hop1.py").write_text("import tests.hop2\n", encoding="utf-8")
    (tmp_path / "tests" / "conftest.py").write_text(
        "import tests.hop1\nimport tests.shared\n",
        encoding="utf-8",
    )
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_diamond.py") == []


def test_visited_upgrades_check_inspection_from_init_to_conftest(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "shared_inspector.py").write_text(
        "def check(obj):\n    return obj.max_examples\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "__init__.py").write_text("import tests.shared_inspector\n", encoding="utf-8")
    (tmp_path / "tests" / "conftest.py").write_text("import tests.shared_inspector\n", encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_upgrade.py") == []


def _write_plugin_project(root: Path, pythonpath_entry: str, plugin_dir: Path, plugin_body: str) -> Path:
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "clean_mod.py").write_text(plugin_body, encoding="utf-8")
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        f'[tool.pytest.ini_options]\npythonpath = ["{pythonpath_entry}"]\n',
        encoding="utf-8",
    )
    (root / "tests" / "conftest.py").write_text('pytest_plugins = ["clean_mod"]\n', encoding="utf-8")
    test_file = root / "tests" / "test_case.py"
    test_file.write_text(_HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST, encoding="utf-8")
    return test_file


def test_plugin_cache_isolated_across_configs_in_same_session(tmp_path: Path) -> None:
    a_test = _write_plugin_project(tmp_path / "proj_a", "../shared_pkg", tmp_path / "shared_pkg", "import pytest\n")
    b_test = _write_plugin_project(
        tmp_path / "proj_b",
        "alt_pkg",
        tmp_path / "proj_b" / "alt_pkg",
        'from hypothesis import settings\nsettings.load_profile("ci")\n',
    )
    findings = analyze([NoRedundantHypothesisMaxExamples.id], [a_test, b_test])
    assert [finding.path for finding in findings] == [a_test]


def test_addopts_plugin_scan_does_not_poison_ancestor_cache(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = ["-p", "boot_plugin"]\npythonpath = ["."]\n',
        encoding="utf-8",
    )
    (tmp_path / "boot_plugin.py").write_text("import pytest\n", encoding="utf-8")
    (tmp_path / "tests" / "conftest.py").write_text("from boot_plugin import *\n", encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    t1 = tmp_path / "tests" / "test_one.py"
    t2 = tmp_path / "tests" / "test_two.py"
    t1.write_text(source, encoding="utf-8")
    t2.write_text(source, encoding="utf-8")
    assert len(analyze([NoRedundantHypothesisMaxExamples.id], [t1, t2])) == 2


def test_resolves_symlinked_package_directory_in_src(tmp_path: Path) -> None:
    real_pkg = tmp_path / "real_ext_pkg"
    real_pkg.mkdir()
    (real_pkg / "__init__.py").write_text("", encoding="utf-8")
    (real_pkg / "prof.py").write_text(
        'from hypothesis import settings\nsettings.load_profile("ci")\n',
        encoding="utf-8",
    )
    sym = tmp_path / "symlink_case"
    (sym / "src").mkdir(parents=True)
    (sym / "src" / "ext_pkg").symlink_to(real_pkg, target_is_directory=True)
    (sym / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (sym / "tests").mkdir()
    (sym / "tests" / "conftest.py").write_text('pytest_plugins = ["ext_pkg.prof"]\n', encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(sym, source, filename="tests/test_symlink.py") == []


@pytest.mark.parametrize(
    ("config_name", "config_body"),
    [
        pytest.param(
            "pytest.ini",
            "[pytest]\naddopts = -o pythonpath=hooks\n",
            id="addopts-pythonpath-override",
        ),
        pytest.param(
            "pytest.ini",
            "[pytest]\naddopts = @suite.args\n",
            id="addopts-argument-file",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = ["-c", "other.ini"]\n',
            id="addopts-short-config-file",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = ["--config-file=other.ini"]\n',
            id="addopts-long-config-file",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = ["-o", "env_files = .env.test"]\n',
            id="addopts-spaced-env-files",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest]\naddopts = ["-ra"]\n\n[tool.pytest.ini_options]\n',
            id="tool-pytest-plus-empty-ini-options",
        ),
    ],
)
def test_abstains_on_config_file_addopts_and_ambiguous_tool_pytest(
    tmp_path: Path, config_name: str, config_body: str
) -> None:
    (tmp_path / config_name).write_text(config_body, encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="tests/test_sample.py") == []


def test_empty_tool_pytest_falls_through_to_parent_hypothesis_profile_config(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = ["--hypothesis-profile=fast"]\n',
        encoding="utf-8",
    )
    (tmp_path / "child").mkdir()
    (tmp_path / "child" / "pyproject.toml").write_text("[tool.pytest]\n", encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100, deadline=None)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source, filename="child/tests/test_sample.py") == []


def test_pytest_toml_does_not_unwrap_ini_options_and_standalone_unused_settings_stays_clean(tmp_path: Path) -> None:
    (tmp_path / "pytest.toml").write_text(
        '[pytest.ini_options]\naddopts = ["--hypothesis-profile=fast"]\n',
        encoding="utf-8",
    )
    source = (
        _HEADER
        + "UNUSED = settings(max_examples=50)\n"
        + "@settings(max_examples=100, deadline=None)\n"
        + _GIVEN
        + _TEST
    )
    assert len(_analyze(tmp_path, source, filename="tests/test_sample.py")) == 1


@pytest.mark.parametrize("member", ["/synthetic/*", "**/nested", "../sibling"])
def test_unsupported_workspace_skips_only_hypothesis_scan(tmp_path: Path, member: str) -> None:
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.uv.workspace]\nmembers = ["{member}"]\n[tool.pytest.ini_options]\nasyncio_mode = "auto"\n',
        encoding="utf-8",
    )
    config = PytestConfigFacts().nearest(tmp_path / "test_sample.py")
    assert config is not None
    assert config.asyncio_auto
    assert config.workspace_dirs == ()
    source = _HEADER + "@settings(max_examples=100)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source) == []


def test_asyncio_named_plugin_can_change_the_profile(tmp_path: Path) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -p asyncio_policy\n", encoding="utf-8")
    plugin = tmp_path / "asyncio_policy.py"
    plugin.write_text("import pytest\n", encoding="utf-8")
    source = _HEADER + "@settings(max_examples=100)\n" + _GIVEN + _TEST
    assert len(_analyze(tmp_path, source)) == 1
    plugin.write_text('from hypothesis import settings\nsettings.load_profile("ci")\n', encoding="utf-8")
    assert _analyze(tmp_path, source) == []


def test_literal_dynamic_import_of_clean_setup_keeps_finding(tmp_path: Path) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "setup_pkg").mkdir()
    (tmp_path / "setup_pkg" / "__init__.py").write_text("import logging\n", encoding="utf-8")
    (tmp_path / "conftest.py").write_text(
        'from importlib import import_module\nimport_module("setup_pkg")\n', encoding="utf-8"
    )
    source = _HEADER + "@settings(max_examples=100)\n" + _GIVEN + _TEST
    assert len(_analyze(tmp_path, source)) == 1


_DYNAMIC_SETUP: Final = 'from importlib import import_module\nimport_module("setup_profile")\n'


@pytest.mark.parametrize(
    ("test_setup", "init_setup", "conftest_setup"),
    [
        pytest.param(_DYNAMIC_SETUP, "", "", id="test-module"),
        pytest.param("", _DYNAMIC_SETUP, "", id="package-init"),
        pytest.param("", "", 'from builtins import __import__ as load\nload("setup_profile")\n', id="builtin-alias"),
    ],
)
def test_dynamic_profile_setup_uses_local_imports(
    tmp_path: Path, test_setup: str, init_setup: str, conftest_setup: str
) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "setup_profile.py").write_text(
        'from hypothesis import settings\nsettings.load_profile("smoke")\n', encoding="utf-8"
    )
    (tmp_path / "__init__.py").write_text(init_setup, encoding="utf-8")
    (tmp_path / "conftest.py").write_text(conftest_setup, encoding="utf-8")
    source = test_setup + _HEADER + "@settings(max_examples=100)\n" + _GIVEN + _TEST
    assert _analyze(tmp_path, source) == []
