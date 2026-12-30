from pathlib import Path

import pytest

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules.no_length_assert_before_unpacking import NoLengthAssertBeforeUnpacking


_CHECK = """\
def test_waits(store):
    def check():
        found = store.rows
        assert len(found) == 1
        first = found[0]
        assert first.done
"""
_COUNTED = "assert len(found) == 1"


def _fix(tmp_path: Path, source: str) -> str:
    return fix_source(tmp_path / "test_waits.py", source, rule_ids=[NoLengthAssertBeforeUnpacking.id])


def test_keeps_the_assertion_that_a_caller_may_wait_for(tmp_path: Path, subtests: pytest.Subtests) -> None:
    cases = {
        "passed": _CHECK + "    eventually(check)\n",
        "keyword": _CHECK + "    eventually(until=check)\n",
        "lambda": _CHECK + "    eventually(lambda: check())\n",
        "through_a_function": _CHECK + "    def again():\n        check()\n    eventually(again)\n",
        "assigned": _CHECK + "    store.on_change = check\n",
        "returned": _CHECK + "    return check\n",
        "decorated": _CHECK.replace("    def check", "    @retried\n    def check") + "    check()\n",
        "method": (
            "class TestStore:\n    def check(self):\n        found = self.rows\n        assert len(found) == 1\n"
            "        first = found[0]\n        return first\n\n    def test_waits(self):\n        eventually(self.check)\n"
        ),
        "numbered_attempt": (
            "def test_waits(store):\n    for number, attempt in enumerate(attempts()):\n        with attempt:\n"
            "            found = store.rows\n            assert len(found) == 1\n            first = found[0]\n"
        ),
        "attempt_member": (
            "def test_waits(store):\n    for attempt in attempts():\n        with attempt.wait():\n"
            "            found = store.rows\n            assert len(found) == 1\n            first = found[0]\n"
        ),
        "callable_object": (
            "class HasOne:\n    def __call__(self):\n        found = self.rows\n        assert len(found) == 1\n"
            "        first = found[0]\n        return first\n"
        ),
        "decorated_class": (
            "@retried\nclass TestStore:\n    def test_waits(self):\n        found = self.rows\n"
            "        assert len(found) == 1\n        first = found[0]\n        assert first\n"
        ),
        "attempt": (
            "def test_waits(store):\n    for attempt in eventually():\n        with attempt:\n"
            "            found = store.rows\n            assert len(found) == 1\n            first = found[0]\n"
        ),
    }
    for case, source in cases.items():
        with subtests.test(case):
            assert _COUNTED in source
            assert _fix(tmp_path, source) == source


def test_still_unpacks_where_only_the_test_sees_the_failure(tmp_path: Path, subtests: pytest.Subtests) -> None:
    cases = {
        "called": _CHECK + "    check()\n",
        "unused": _CHECK,
        "called_twice": _CHECK + "    def again():\n        check()\n    again()\n",
        "fixture": _CHECK.replace("def test_waits(", "@pytest.fixture\ndef waits(") + "    check()\n",
        "async_fixture": _CHECK.replace("def test_waits(", "@pytest_asyncio.fixture\nasync def waits("),
        "parametrized": "@pytest.mark.parametrize('store', STORES)\n" + _CHECK + "    check()\n",
        "same_name_outside_the_loop": _CHECK.replace(
            "        found = store.rows\n        assert len(found) == 1\n        first = found[0]\n",
            "        for path in store.paths:\n            path.touch()\n        with path.open():\n"
            "            found = store.rows\n            assert len(found) == 1\n            first = found[0]\n",
        ),
        "other_function_passed": _CHECK + "    check()\n    eventually(store.ready)\n",
        "plain_manager": _CHECK.replace("def test_waits(store):", "def test_waits(store, pool):").replace(
            "        found = store.rows\n        assert len(found) == 1\n        first = found[0]\n",
            "        with pool:\n            found = store.rows\n            assert len(found) == 1\n            first = found[0]\n",
        ),
    }
    for case, source in cases.items():
        with subtests.test(case):
            fixed = _fix(tmp_path, source)
            assert "[first] = found" in fixed
            assert _COUNTED not in fixed
            assert _fix(tmp_path, fixed) == fixed
