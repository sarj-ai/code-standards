from datetime import timedelta
from operator import attrgetter
from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.no_timedelta_seconds import NoTimedeltaSeconds


_IMPORTS = "import datetime as dt\nfrom datetime import UTC, datetime, timedelta\n"
_REPORTED = {
    "constant-is-a-limit-in-a-function": "LIMIT = timedelta(hours=1)\ntext = LIMIT.seconds\ndef late(age):\n    return age > LIMIT\n",
    "days-only-build-the-value": "def size():\n    return timedelta(days=30).seconds\n",
    "days-build-another-value": "def size(seen: datetime):\n    return now - timedelta(days=7), (now - seen).seconds\n",
    "another-value-is-divided": "def size(age: timedelta, other):\n    return other // DAY, age.seconds\n",
    "checked-for-none-only": "def size(age: timedelta | None):\n    return None if age == None else age.seconds\n",
    "difference-with-a-known-right-side": "def size(end, grace: timedelta):\n    return (end - grace).seconds\n",
    "difference-from-a-timestamp": "def size(end):\n    return (end - datetime.fromtimestamp(3)).seconds\n",
    "attribute-of-its-own-class-body": "class Read:\n    age = timedelta(hours=1)\n    size = age.seconds\n",
    "module-constant": "WINDOW = timedelta(hours=30)\nsize = WINDOW.seconds\n",
    "final-constant": "WINDOW: Final = timedelta(hours=30)\nsize = WINDOW.seconds\n",
    "annotated-constant": "WINDOW: dt.timedelta = load()\nsize = WINDOW.seconds\n",
    "constant-in-comprehension": "WINDOW = timedelta(hours=30)\ndef size():\n    return [WINDOW.seconds for _ in range(2)]\n",
    "parameter": "def size(age: timedelta):\n    return age.seconds\n",
    "optional-parameter": "def size(age: timedelta | None):\n    return age.seconds if age else 0\n",
    "local-variable": "def size():\n    age = dt.timedelta(hours=30)\n    return age.seconds\n",
    "call": "size = timedelta(hours=30).seconds\n",
    "difference": "def size(end: datetime, start):\n    return (end - start).seconds\n",
    "difference-from-now": "def size(start):\n    return (datetime.now(UTC) - start).seconds\n",
    "named-difference": "def size(start):\n    age = datetime.now(UTC) - start\n    return age.seconds\n",
    "chained-assignment": "first = second = timedelta(hours=30)\nsize = first.seconds\n",
    "days-in-another-function": "def size(age: timedelta):\n    return age.seconds\ndef days(age: timedelta):\n    return age.days\n",
    "module-constant-of-days": "RETENTION = timedelta(days=30)\nsize = RETENTION.seconds\n",
    "days-in-another-method": "class Age:\n    def size(self, age: timedelta):\n        return age.seconds\n    def days(self, age: timedelta):\n        return age.days\n",
}
_SILENT = {
    "days-in-another-module-statement": "WINDOW = timedelta(hours=30)\ndays = WINDOW.days\nrest = WINDOW.seconds\n",
    "days-by-a-named-day": "DAY = timedelta(days=1)\ndef size(age: timedelta):\n    return age // DAY, age.seconds\n",
    "days-by-divmod": "def size(age: timedelta):\n    return divmod(age, DAY), age.seconds\n",
    "size-is-checked": "def size(age: timedelta):\n    if timedelta(0) <= age < DAY:\n        return age.seconds\n",
    "length-is-read-too": "def size(age: timedelta):\n    return age.total_seconds() // 86400, age.seconds\n",
    "days-in-the-outer-function": "async def size(age: timedelta):\n    days = age.days\n    def rest():\n        return age.seconds\n    return days, rest\n",
    "packed-keywords": "def size(**age: timedelta):\n    return age.seconds\n",
    "other-constructor": "def size(start):\n    return (timedelta.now() - start).seconds\n",
    "whole-length": "def size(age: timedelta):\n    return age.total_seconds()\n",
    "taken-apart": "def size(age: timedelta):\n    return age.days * 86400 + age.seconds\n",
    "days-by-division": "def size(age: timedelta):\n    return age // timedelta(days=1), age.seconds\n",
    "parts-across-functions": "def size(age: timedelta):\n    days = age.days\n    return days, lambda: age.seconds\n",
    "unknown-difference": "def size(start, end):\n    return (end - start).seconds\n",
    "sum": "def size(age: timedelta, more):\n    return (age + more).seconds\n",
    "fraction": "def size(age: timedelta, clock):\n    return age.microseconds + clock.seconds\n",
    "packed-parameter": "def size(*age: timedelta):\n    return age.seconds\n",
    "class-attribute-is-not-in-scope": "age = Duration(3)\nclass Read:\n    age = timedelta(hours=1)\n    def size(self):\n        return age.seconds\n",
    "unknown-parameter": "def size(age):\n    return age.seconds\n",
    "other-type": "def size(age: Duration):\n    return age.seconds\n",
    "union-with-other-type": "def size(age: timedelta | Duration):\n    return age.seconds\n",
    "assigned-twice": "age = timedelta(hours=1)\nage = Duration(3)\nsize = age.seconds\n",
    "parameter-hides-the-constant": "age = timedelta(hours=1)\ndef size(age):\n    return age.seconds\n",
    "changed-through-global": "age = timedelta(hours=1)\ndef load():\n    global age\n    age = Duration(3)\ndef size():\n    return age.seconds\n",
    "unpacked": "age, other = timedelta(hours=1), 2\nsize = age.seconds\n",
    "loop-variable": "for age in (timedelta(hours=1),):\n    size = age.seconds\n",
    "written": "def reset(age: timedelta):\n    age.seconds = 4\n",
}


def _findings(source: str) -> list[Diagnostic]:
    return NoTimedeltaSeconds().check(Path("app/cleanup.py"), _IMPORTS + source)


def test_warning_is_registered() -> None:
    rule = DEFAULT_REGISTRY["no-timedelta-seconds"]
    assert rule is NoTimedeltaSeconds
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.WARNING


def test_seconds_leave_out_the_days() -> None:
    assert [attrgetter("seconds")(span) for span in (timedelta(days=1), timedelta(seconds=-1))] == [0, 86_399]
    assert timedelta(days=1) // timedelta(seconds=1) == 86_400


def test_reports_seconds_read_as_the_length(subtests: pytest.Subtests) -> None:
    for name, source in _REPORTED.items():
        with subtests.test(name):
            [finding] = _findings(source)
            assert (finding.code, finding.severity) == ("SARJ890", Severity.WARNING)


def test_stays_silent(subtests: pytest.Subtests) -> None:
    for name, source in _SILENT.items():
        with subtests.test(name):
            assert _findings(source) == []


def test_ignores_another_timedelta() -> None:
    source = "from app.time import timedelta\n\nsize = timedelta(hours=30).seconds\n"
    assert NoTimedeltaSeconds().check(Path("app/cleanup.py"), source) == []


@pytest.mark.parametrize(
    ("limits", "sender", "expected"),
    [
        pytest.param("WINDOW = timedelta(minutes=30)", "", 1, id="timedelta"),
        pytest.param("WINDOW: timedelta = load()", "", 1, id="annotated"),
        pytest.param("WINDOW = Duration(1800)\nOTHER = timedelta(minutes=30)", "", 0, id="other-value"),
        pytest.param("WINDOW = timedelta(minutes=30)\nif X:\n    WINDOW = Duration(3)", "", 0, id="assigned-twice"),
        pytest.param(
            "WINDOW = timedelta(minutes=30)\ndef load():\n    global WINDOW\n    WINDOW = Duration(3)",
            "",
            0,
            id="changed-through-global",
        ),
        pytest.param(
            "WINDOW = timedelta(minutes=30)",
            "def size():\n    from app.other import WINDOW as LIMIT\n    return LIMIT.seconds\n",
            1,
            id="only-the-module-import",
        ),
    ],
)
def test_follows_an_imported_constant(tmp_path: Path, limits: str, sender: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "test-package"\nversion = "0.1.0"\n')
    package = tmp_path / "app"
    package.mkdir()
    sources = {
        package / "__init__.py": "",
        package / "limits.py": f"from datetime import timedelta\n\n{limits}\n",
        package / "other.py": "WINDOW = 3\n",
        package / "sender.py": f"from app.limits import WINDOW as LIMIT\n\nlength = LIMIT.seconds\n{sender}",
    }
    for path, source in sources.items():
        path.write_text(source)
    rule = NoTimedeltaSeconds()
    rule.prepare(ProjectIndexSet.build(list(sources), sources))
    assert len(rule.check(package / "sender.py", sources[package / "sender.py"])) == expected


def test_an_import_without_an_index_is_unknown() -> None:
    assert _findings("from app.limits import WINDOW\nsize = WINDOW.seconds\n") == []


def test_message_keeps_the_parentheses() -> None:
    [finding] = _findings("def size(end: datetime, start):\n    return (end - start).seconds\n")
    assert "use `(end - start) // timedelta(seconds=1)`" in finding.message


def test_malformed_source_is_ignored() -> None:
    assert _findings("size = age.seconds +\n") == []
