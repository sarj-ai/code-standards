from itertools import product
from pathlib import Path
import subprocess
import sys

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules.prefer_single_parametrize_contract import PreferSingleParametrizeContract


_PATH = Path("tests/test_value.py")
_RULE = PreferSingleParametrizeContract.id
_BEFORE = next(iter(PreferSingleParametrizeContract.public_examples().values())).focus_source
_AFTER = tuple(PreferSingleParametrizeContract.public_examples().values())[1].focus_source
_NO_PRODUCT_IMPORT = _BEFORE.replace("from itertools import product\n", "")


def test_documented_examples() -> None:
    verify_native_rule(
        PreferSingleParametrizeContract,
        analyze,
        fix=lambda _root, path, source: fix_source(path, source, rule_ids=[_RULE]),
    )


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("['a', 'b']", "modes"),
        ("['a', 'b']", "[pytest.param('a', marks=pytest.mark.slow), 'b']"),
        ("['a', 'b'])", "['a', 'b'], ids=['a', 'b'])"),
        ("['a', 'b'])", "['a', 'b'], indirect=True)"),
        ("'mode'", "'kind'"),
        ("'mode'", "'invalid,name'"),
        ("[1, 2]", "[]"),
        ("[1, 2]", "list(range(1000))"),
        ("import pytest", "import other as pytest"),
        ("def test_value", "@pytest.mark.asyncio\ndef test_value"),
        ("@pytest.mark.parametrize('kind', [1, 2])", "@pytest.mark.slow\n@pytest.mark.parametrize('kind', [1, 2])"),
    ],
)
def test_collection_options_dynamic_and_malformed_axes_remain_allowed(old: str, new: str) -> None:
    source = _BEFORE.replace(old, new)
    assert PreferSingleParametrizeContract().check(_PATH, source) == []
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


def test_native_pytest_collects_the_same_order_ids_and_cardinality(tmp_path: Path) -> None:
    path = tmp_path / "test_value.py"
    collected: list[list[str]] = []
    for source in (_BEFORE, _AFTER, fix_source(_PATH, _NO_PRODUCT_IMPORT, rule_ids=[_RULE])):
        path.write_text(source)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-o", "addopts=", str(path)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        collected.append([line for line in result.stdout.splitlines() if "::test_value[" in line])
    assert collected[0] == collected[1] == collected[2]
    assert len(collected[0]) == 4


def test_one_warning_covers_the_complete_stack_and_honors_suppression() -> None:
    findings = PreferSingleParametrizeContract().check(_PATH, _BEFORE)
    assert len(findings) == 1
    assert len(findings[0].fixes) == 1
    lines = _BEFORE.splitlines()
    lines[findings[0].line - 1] += "  # sarj-noqa: SARJ583 -- Separate collection contract."
    suppressed = "\n".join(lines) + "\n"
    assert PreferSingleParametrizeContract().check(_PATH, suppressed) == []
    assert fix_source(_PATH, suppressed, rule_ids=[_RULE]) == suppressed


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("[1, 2]", "[[1], [2]]"),
        ("[1, 2]", "[1, 1]"),
        ("[1, 2]", "[1, '1']"),
        ("[1, 2]", "[None, 'None']"),
        ("[1, 2]", "[b'a', b'b']"),
        ("[1, 2]", r"[b'\\n', '\n']"),
        ("[1, 2]", r"[b'\\xe9', 'é']"),
    ],
    ids=[
        "composite-placeholder",
        "duplicate-scalar",
        "mixed-ID-collision",
        "none-ID-collision",
        "bytes",
        "bytes-newline-ID-collision",
        "bytes-unicode-ID-collision",
    ],
)
def test_native_axis_id_changes_are_not_recommended(old: str, new: str) -> None:
    assert PreferSingleParametrizeContract().check(_PATH, _BEFORE.replace(old, new)) == []


def test_colliding_joined_ids_are_not_recommended() -> None:
    source = _BEFORE.replace("[1, 2]", "['a-b', 'a']").replace("['a', 'b']", "['c', 'b-c']")
    assert PreferSingleParametrizeContract().check(_PATH, source) == []


@pytest.mark.parametrize(
    "source",
    [
        "__test__ = False\n" + _BEFORE,
        _BEFORE + "test_value.__test__ = False\n",
        _BEFORE + "def pytest_make_parametrize_id(config, value, argname): return 'custom'\n",
        _BEFORE.replace("import pytest\n", "import pytest\nclass TestValue:\n    __test__ = False\n")
        .replace("@pytest", "    @pytest")
        .replace("def test_value(kind, mode):", "    def test_value(self, kind, mode):")
        .replace("    assert kind", "        assert kind"),
    ],
    ids=["disabled-module", "disabled-function", "visible-ID-hook", "disabled-class"],
)
def test_native_uncollected_owners_and_id_hooks_abstain(source: str) -> None:
    assert PreferSingleParametrizeContract().check(_PATH, source) == []


def test_signed_scalar_axes_keep_one_explicit_contract() -> None:
    source = _BEFORE.replace("[1, 2]", "[-1, +2]")
    assert len(PreferSingleParametrizeContract().check(_PATH, source)) == 1
    expected = _AFTER.replace("[1, 2]", "[-1, +2]")
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_BEFORE, _AFTER),
        (
            (
                "import itertools\nimport pytest\n"
                "@pytest.mark.parametrize('mode', ['a', 'b'])\n"
                "@pytest.mark.parametrize('kind', [1, 2])\n"
                "def test_value(kind, mode):\n    assert kind and mode\n"
            ),
            (
                "import itertools\nimport pytest\n"
                "@pytest.mark.parametrize(('kind', 'mode'), list(itertools.product([1, 2], ['a', 'b'])))\n"
                "def test_value(kind, mode):\n    assert kind and mode\n"
            ),
        ),
        (
            (
                "from itertools import product as cartesian\nimport pytest\n"
                "@pytest.mark.parametrize('mode', ['a', 'b'])\n"
                "@pytest.mark.parametrize('kind', [1, 2])\n"
                "def test_value(kind, mode):\n    assert kind and mode\n"
            ),
            (
                "from itertools import product as cartesian\nimport pytest\n"
                "@pytest.mark.parametrize(('kind', 'mode'), list(cartesian([1, 2], ['a', 'b'])))\n"
                "def test_value(kind, mode):\n    assert kind and mode\n"
            ),
        ),
        (
            (
                "import itertools as it\nimport pytest\n"
                "@pytest.mark.parametrize('mode', ['a', 'b'])\n"
                "@pytest.mark.parametrize('kind', [1, 2])\n"
                "def test_value(kind, mode):\n    assert kind and mode\n"
            ),
            (
                "import itertools as it\nimport pytest\n"
                "@pytest.mark.parametrize(('kind', 'mode'), list(it.product([1, 2], ['a', 'b'])))\n"
                "def test_value(kind, mode):\n    assert kind and mode\n"
            ),
        ),
        (
            (
                "from itertools import product\nimport pytest\n"
                "@pytest.mark.parametrize('tier', ['x', 'y'])\n"
                "@pytest.mark.parametrize('flag', (True, False))\n"
                "@pytest.mark.parametrize('kind', [1, 2])\n"
                "def test_three(kind, flag, tier):\n    assert kind and tier or not flag\n"
            ),
            (
                "from itertools import product\nimport pytest\n"
                "@pytest.mark.parametrize(('kind', 'flag', 'tier'), list(product([1, 2], (True, False), ['x', 'y'])))\n"
                "def test_three(kind, flag, tier):\n    assert kind and tier or not flag\n"
            ),
        ),
        (
            (
                "from itertools import product\nimport pytest as pt\n"
                "@pt.mark.parametrize('mode', ['#a', '#b'])\n"
                "@pt.mark.parametrize('kind', (1, 2))\n"
                "def test_alias(kind, mode):\n    assert kind and mode\n"
            ),
            (
                "from itertools import product\nimport pytest as pt\n"
                "@pt.mark.parametrize(('kind', 'mode'), list(product((1, 2), ['#a', '#b'])))\n"
                "def test_alias(kind, mode):\n    assert kind and mode\n"
            ),
        ),
        (
            (
                "from itertools import product\nimport pytest\n"
                "class TestSuite:\n"
                "    @pytest.mark.parametrize('mode', ['a', 'b'])\n"
                "    @pytest.mark.parametrize('kind', [1, 2])\n"
                "    async def test_method(self, kind, mode):\n"
                "        assert kind and mode\n"
            ),
            (
                "from itertools import product\nimport pytest\n"
                "class TestSuite:\n"
                "    @pytest.mark.parametrize(('kind', 'mode'), list(product([1, 2], ['a', 'b'])))\n"
                "    async def test_method(self, kind, mode):\n"
                "        assert kind and mode\n"
            ),
        ),
        (
            (
                "from itertools import product\nimport pytest\n"
                "@pytest.mark.parametrize(\n    'mode',\n    ['a', 'b'],\n)\n"
                "@pytest.mark.parametrize(\n    'kind',\n    [1, 2],\n)\n"
                "def test_multiline(kind, mode):\n    assert kind and mode\n"
            ),
            (
                "from itertools import product\nimport pytest\n"
                "@pytest.mark.parametrize(('kind', 'mode'), list(product([1, 2], ['a', 'b'])))\n"
                "def test_multiline(kind, mode):\n    assert kind and mode\n"
            ),
        ),
        (
            _BEFORE.replace("\n", "\r\n"),
            _AFTER.replace("\n", "\r\n"),
        ),
        (
            (
                "from itertools import product\nimport pytest\n"
                "@pytest.mark.parametrize('mode', ['a', 'b'])\n"
                "@pytest.mark.parametrize('kind', [1, 2])\n"
                "def test_first(kind, mode):\n    assert kind and mode\n\n"
                "@pytest.mark.parametrize('tier', ['x', 'y'])\n"
                "@pytest.mark.parametrize('code', [3, 4])\n"
                "def test_second(code, tier):\n    assert code and tier\n"
            ),
            (
                "from itertools import product\nimport pytest\n"
                "@pytest.mark.parametrize(('kind', 'mode'), list(product([1, 2], ['a', 'b'])))\n"
                "def test_first(kind, mode):\n    assert kind and mode\n\n"
                "@pytest.mark.parametrize(('code', 'tier'), list(product([3, 4], ['x', 'y'])))\n"
                "def test_second(code, tier):\n    assert code and tier\n"
            ),
        ),
    ],
    ids=[
        "public-example",
        "module-itertools",
        "aliased-product",
        "aliased-itertools",
        "three-axes-innermost-first",
        "aliased-pytest-and-hash-literal",
        "indented-async-method-and-mark",
        "multiline-decorators",
        "crlf-line-endings",
        "multiple-findings",
    ],
)
def test_safe_autofix_rewrites_and_is_idempotent(source: str, expected: str) -> None:
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert PreferSingleParametrizeContract().check(_PATH, fixed) == []
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed
    assert fix_source(_PATH, source, rule_ids=[]) == source


def test_autofix_matches_pytest_three_axis_collection_and_params(tmp_path: Path) -> None:
    stacked = (
        "from itertools import product\nimport pytest\n"
        "@pytest.mark.parametrize('tier', ['x', 'y'])\n"
        "@pytest.mark.parametrize('flag', (True, False))\n"
        "@pytest.mark.parametrize('kind', [1, 2])\n"
        "def test_three(kind, flag, tier):\n    assert kind and tier or not flag\n"
    )
    collapsed = fix_source(_PATH, stacked, rule_ids=[_RULE])
    (tmp_path / "conftest.py").write_text(
        "def pytest_collection_modifyitems(items):\n"
        "    for item in items:\n"
        "        print('CASE:', item.nodeid, sorted(item.callspec.params.items()))\n"
    )
    observed: list[list[str]] = []
    for source in (stacked, collapsed):
        (tmp_path / "test_three.py").write_text(source)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-s", "-q", "-o", "addopts=", "test_three.py"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        observed.append([line for line in result.stdout.splitlines() if line.startswith("CASE:")])
    assert observed[0] == observed[1]
    assert len(observed[0]) == 8


@pytest.mark.parametrize(
    "source",
    [
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from itertools import product\n" + _NO_PRODUCT_IMPORT,
        _NO_PRODUCT_IMPORT + "from itertools import product\n",
        "if True:\n    from itertools import product\n" + _NO_PRODUCT_IMPORT,
        "from itertools import product\nproduct = lambda *axes: axes\n" + _NO_PRODUCT_IMPORT,
        "import itertools\nitertools.product = lambda *axes: axes\n" + _NO_PRODUCT_IMPORT,
        "from itertools import product\ndef helper():\n    global product\n    product = tuple\n" + _NO_PRODUCT_IMPORT,
        (
            "from itertools import product\nimport pytest\nclass TestValue:\n    product = tuple\n"
            "    @pytest.mark.parametrize('mode', ['a', 'b'])\n"
            "    @pytest.mark.parametrize('kind', [1, 2])\n"
            "    def test_value(self, kind, mode):\n        assert kind and mode\n"
        ),
        (
            "import itertools\nimport pytest\nclass TestValue:\n    itertools = object()\n"
            "    @pytest.mark.parametrize('mode', ['a', 'b'])\n"
            "    @pytest.mark.parametrize('kind', [1, 2])\n"
            "    def test_value(self, kind, mode):\n        assert kind and mode\n"
        ),
        "list = tuple\n" + _BEFORE,
        (
            "from itertools import product\nimport pytest\nclass TestValue:\n    list = tuple\n"
            "    @pytest.mark.parametrize('mode', ['a', 'b'])\n"
            "    @pytest.mark.parametrize('kind', [1, 2])\n"
            "    def test_value(self, kind, mode):\n        assert kind and mode\n"
        ),
        "import builtins\n" + _BEFORE,
        _BEFORE.replace("['a', 'b'])", "['a', 'b'])  # outer axis"),
        _BEFORE.replace("@pytest.mark.parametrize('kind'", "# between\n@pytest.mark.parametrize('kind'"),
        _BEFORE.replace("[1, 2])", "[1, 2])  # inner axis"),
        (
            "from itertools import product\nimport pytest\n"
            "@pytest.mark.parametrize(\n    'mode',  # inline\n    ['a', 'b'],\n)\n"
            "@pytest.mark.parametrize('kind', [1, 2])\n"
            "def test_value(kind, mode):\n    assert kind and mode\n"
        ),
        _BEFORE.replace("'mode'", "['mode']"),
        _BEFORE.replace(
            "@pytest.mark.parametrize('mode', ['a', 'b'])", "@(pytest.mark.parametrize('mode', ['a', 'b']))"
        ),
        (
            "from itertools import product\nimport pytest\n"
            "@pytest.mark\\\n.parametrize('mode', ['a', 'b'])\n"
            "@pytest.mark.parametrize('kind', [1, 2])\n"
            "def test_value(kind, mode):\n    assert kind and mode\n"
        ),
    ],
    ids=[
        "type-checking-product-import",
        "late-product-import",
        "conditional-product-import",
        "shadowed-module-product",
        "mutated-itertools-attribute",
        "global-product-mutation",
        "shadowed-class-product",
        "shadowed-class-itertools",
        "shadowed-module-list",
        "shadowed-class-list",
        "builtins-imported",
        "comment-on-first-decorator",
        "comment-between-decorators",
        "comment-on-last-decorator",
        "comment-inside-multiline-decorator",
        "list-argname-not-scalar-string",
        "parenthesized-decorator",
        "multiline-callee",
    ],
)
def test_bail_outs_report_diagnostic_without_modifying_source(source: str) -> None:
    findings = PreferSingleParametrizeContract().check(_PATH, source)
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


def test_mixed_file_fixes_safe_stack_and_leaves_commented_stack_unchanged() -> None:
    source = (
        "from itertools import product\nimport pytest\n"
        "@pytest.mark.parametrize('mode', ['a', 'b'])  # keep\n"
        "@pytest.mark.parametrize('kind', [1, 2])\n"
        "def test_commented(kind, mode):\n    assert kind and mode\n\n"
        "@pytest.mark.parametrize('tier', ['x', 'y'])\n"
        "@pytest.mark.parametrize('code', [3, 4])\n"
        "def test_clean(code, tier):\n    assert code and tier\n"
    )
    expected = source.replace(
        "@pytest.mark.parametrize('tier', ['x', 'y'])\n@pytest.mark.parametrize('code', [3, 4])",
        "@pytest.mark.parametrize(('code', 'tier'), list(product([3, 4], ['x', 'y'])))",
    )
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed


@pytest.mark.parametrize("separator", ["\v", "\f", "\u2028", "\u2029"])
def test_native_fix_handles_physical_line_unicode_separators(separator: str) -> None:
    prefix = f"SENTINEL = 'a{separator}b'\n"
    source = prefix + _BEFORE
    findings = PreferSingleParametrizeContract().check(_PATH, source)
    assert len(findings) == 1
    assert apply_fixes(source, findings[0].fixes) == prefix + _AFTER


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_missing_product_import_uses_literal_comprehension(newline: str) -> None:
    header = '#!/usr/bin/env python\n"""Test module."""\nfrom __future__ import annotations\n\n'
    source = (header + _NO_PRODUCT_IMPORT).replace("\n", newline)
    expected = (
        header
        + "import pytest\n"
        + "@pytest.mark.parametrize(('kind', 'mode'), [(kind, mode) for kind in [1, 2] for mode in ['a', 'b']]\n)\n"
        + "def test_value(kind, mode):\n    assert kind in (1, 2) and mode in ('a', 'b')\n"
    ).replace("\n", newline)
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed


@pytest.mark.parametrize("apply_fix", [False, True])
def test_literal_comprehension_does_not_introduce_or_overwrite_module_names(tmp_path: Path, apply_fix: bool) -> None:
    source = (
        "kind = 'old'\nmode = 'old'\n"
        + _NO_PRODUCT_IMPORT
        + "\nassert kind == 'old'\nassert mode == 'old'\n"
        + "assert not any(name.startswith('_i') for name in dir())\n"
    )
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed != source
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed
    path = tmp_path / "test_namespace.py"
    path.write_text(fixed if apply_fix else source)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-o", "addopts=", str(path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert "4 passed" in result.stdout


def _assert_diagnostic_without_fix(source: str) -> None:
    findings = PreferSingleParametrizeContract().check(_PATH, source)
    assert len(findings) == 1
    assert not findings[0].fixes
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    ("fixture_name", "observation"),
    [
        ("context", "len(list(context.node.iter_markers('parametrize'))) == 2"),
        ("context", "context.node.get_closest_marker('parametrize').args[0] == 'mode'"),
        ("context", "len(context.node.own_markers) == 2"),
        ("context", "len(getattr(getattr(context, 'node'), 'own_markers')) == 2"),
        ("request", "check_metadata(request)"),
    ],
)
def test_fix_abstains_for_visible_collection_metadata_observation(fixture_name: str, observation: str) -> None:
    source = _BEFORE.replace("def test_value(kind, mode)", f"def test_value(kind, mode, {fixture_name})").replace(
        "assert kind in (1, 2) and mode in ('a', 'b')", f"assert {observation}"
    )
    _assert_diagnostic_without_fix(source)
    _assert_diagnostic_without_fix(source.replace("from itertools import product\n", ""))


@pytest.mark.parametrize(
    ("imports", "observation"),
    [
        ("from operator import attrgetter\n", "len(attrgetter('pytestmark')(test_value)) == 2"),
        ("from operator import attrgetter as read\n", "len(read('pytest' + 'mark')(test_value)) == 2"),
        ("from _operator import methodcaller as call\n", "call('iter_' + 'markers', 'parametrize')(test_value)"),
        ("from _pytest.mark.structures import get_unpacked_marks\n", "len(get_unpacked_marks(test_value)) == 2"),
        ("", "observe_attribute(test_value, 'pytestmark')"),
        ("", "inspect_contract(test_value)"),
    ],
)
def test_fix_abstains_for_reflective_collection_observation(imports: str, observation: str) -> None:
    source = imports + _BEFORE.replace("assert kind in (1, 2) and mode in ('a', 'b')", f"assert {observation}")
    _assert_diagnostic_without_fix(source)
    _assert_diagnostic_without_fix(source.replace("from itertools import product\n", ""))


@pytest.mark.parametrize(
    "observation",
    [
        "len(next(iter(request.function.__getstate__().values())))",
        "[name for name in request.module.__dir__() if name.startswith('_')]",
        "inspect_fixture_contract(request)",
    ],
)
def test_fix_abstains_for_request_parameters_in_a_fixture(observation: str) -> None:
    fixture = f"@pytest.fixture\ndef marker_state(request):\n    return {observation}\n"
    source = _NO_PRODUCT_IMPORT.replace(
        "@pytest.mark.parametrize('mode'", fixture + "@pytest.mark.parametrize('mode'", 1
    )
    source = source.replace("def test_value(kind, mode)", "def test_value(kind, mode, marker_state)")
    _assert_diagnostic_without_fix(source)
    _assert_diagnostic_without_fix("from itertools import product\n" + source)


def test_fix_abstains_when_module_declares_a_pytest_fixture() -> None:
    source = _NO_PRODUCT_IMPORT.replace(
        "@pytest.mark.parametrize('mode'",
        "@pytest.fixture\ndef marker_state():\n    return 1\n@pytest.mark.parametrize('mode'",
        1,
    ).replace("def test_value(kind, mode)", "def test_value(kind, mode, marker_state)")
    _assert_diagnostic_without_fix(source)
    _assert_diagnostic_without_fix("from itertools import product\n" + source)


@pytest.mark.parametrize(
    ("instrumentation", "product_import"),
    list(
        product(
            [
                "import sys\nsys.setprofile(lambda frame, event, arg: None)\n",
                "from sys import settrace as trace_calls\ntrace_calls(None)\n",
                "import threading\nthreading.setprofile(None)\n",
                "from cProfile import Profile\nprofiler = Profile()\n",
            ],
            ["", "from itertools import product\n"],
        )
    ),
)
def test_fix_abstains_when_decorator_execution_may_be_observed(instrumentation: str, product_import: str) -> None:
    source = product_import + instrumentation + _NO_PRODUCT_IMPORT
    findings = PreferSingleParametrizeContract().check(_PATH, source)
    assert len(findings) == 1
    assert not findings[0].fixes
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize("name", ["__debug__", "class", "𝑥"])
def test_literal_comprehension_abstains_for_fixture_axes_that_are_not_safe_binding_names(name: str) -> None:
    source = (
        f"import pytest\npytestmark = pytest.mark.usefixtures({name!r})\n"
        f"@pytest.mark.parametrize({name!r}, [1, 2])\n"
        "@pytest.mark.parametrize('x', [3, 4])\n"
        "def test_value(x):\n    assert x in (3, 4)\n"
    )
    findings = PreferSingleParametrizeContract().check(_PATH, source)
    assert len(findings) == 1
    assert not findings[0].fixes
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    ("imports", "observation"),
    [
        ("", "error.__traceback__.tb_lineno == 6"),
        ("import traceback\n", "traceback.format_exc()"),
        ("", "info.getrepr(style='short').reprcrash"),
        ("", "info.traceback"),
        ("from pathlib import Path\n", "Path(__file__).read_text()"),
        ("from pathlib import Path\n", "Path(__spec__.origin).read_text()"),
        ("from pathlib import Path\n", "Path('test_' + 'value.py').read_text()"),
        ("from io import open as read_file\n", "read_file('test_' + 'value.py')"),
        (
            "from io import FileIO as read_file\n",
            "sum(line.startswith(b'@pytest.mark.parametrize(') for line in read_file('test_' + 'value.py'))",
        ),
        ("", "observed_lines(b'@pytest.mark.parametrize(')"),
        ("import filecmp\n", "filecmp.cmp('tests/test_' + 'value.py', 'fixtures/expected.py', shallow=False)"),
        ("import numpy as np\n", "(np.memmap('tests/test_' + 'value.py', dtype='uint8', mode='r') == 64).sum() == 2"),
        ("", "__loader__.get_source(__name__)"),
        ("import asyncio\n", "asyncio.coroutines.inspect.findsource(asyncio.coroutines.inspect.currentframe())"),
        ("from asyncio.coroutines import inspect as reflect\n", "reflect.findsource(reflect.currentframe())"),
        (
            "import subprocess\n",
            "subprocess.check_output(['grep', '-c', '^@.*parametrize', 'tests/test_' + 'value.py'], text=True).strip() == '2'",
        ),
        (
            "from asyncio import create_subprocess_exec as start_process\n",
            "start_process('grep', 'parametrize', 'test_value.py')",
        ),
        ("", "read_source('test_value.py')"),
    ],
)
def test_fix_abstains_for_visible_source_location_observation(imports: str, observation: str) -> None:
    source = imports + _NO_PRODUCT_IMPORT.replace(
        "assert kind in (1, 2) and mode in ('a', 'b')", f"assert {observation}"
    )
    _assert_diagnostic_without_fix(source)
    _assert_diagnostic_without_fix("from itertools import product\n" + source)


def test_literal_comprehension_abstains_for_sys_import() -> None:
    source = "import sys\n" + _NO_PRODUCT_IMPORT.replace(
        "assert kind in (1, 2) and mode in ('a', 'b')", "assert isinstance(sys.executable, str)"
    )
    _assert_diagnostic_without_fix(source)


def test_literal_comprehension_preserves_raw_physical_source_positions() -> None:
    source = (
        "import pytest\n"
        "@pytest.mark.parametrize(\n    'mode',\n    ['a', 'b'],\n)\n"
        "@pytest.mark.parametrize('kind', [1, 2])\n"
        "def test_value(kind, mode):\n    assert kind in (1, 2) and mode in ('a','b')\n"
    )
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed != source
    assert fixed.splitlines().index("def test_value(kind, mode):") == source.splitlines().index(
        "def test_value(kind, mode):"
    )
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed


@pytest.mark.parametrize(
    "body",
    [
        (
            "from test_value import test_value as decorated\n"
            "    match decorated:\n"
            "        case object(pytestmark=[_, _]): return\n"
            "    raise AssertionError('unexpected marks')"
        ),
        (
            "try:\n"
            "        raise ValueError\n"
            "    except ValueError as exc:\n"
            "        match exc:\n"
            "            case object(__traceback__=object(tb_lineno=7)): return\n"
            "    raise AssertionError('position changed')"
        ),
        "from test_value import test_value as decorated\n    inspect_contract(decorated)",
    ],
)
def test_fix_abstains_for_self_import_and_class_pattern_observation(body: str) -> None:
    source = _NO_PRODUCT_IMPORT.replace("assert kind in (1, 2) and mode in ('a', 'b')", body)
    _assert_diagnostic_without_fix(source)
    _assert_diagnostic_without_fix("from itertools import product\n" + source)


@pytest.mark.parametrize("parameter", ["pytestconfig", "custom_fixture"])
def test_literal_fallback_abstains_for_additional_observable_fixture_parameters(parameter: str) -> None:
    source = _NO_PRODUCT_IMPORT.replace("def test_value(kind, mode)", f"def test_value(kind, mode, {parameter})")
    _assert_diagnostic_without_fix(source)


def test_fix_abstains_for_builtin_pytestconfig_metadata_observation() -> None:
    source = _NO_PRODUCT_IMPORT.replace("def test_value(kind, mode)", "def test_value(kind, mode, pytestconfig)")
    source = source.replace(
        "assert kind in (1, 2) and mode in ('a', 'b')",
        "case = pytestconfig.pluginmanager.get_plugin('session').items[0]\n"
        "    assert len(str(case.repr_failure(None))) > 0",
    )
    _assert_diagnostic_without_fix(source)
    _assert_diagnostic_without_fix("from itertools import product\n" + source)
