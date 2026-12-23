from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_placeholder_field_default import NoPlaceholderFieldDefault


_PATH = Path("app/players.py")


def test_documented_examples() -> None:
    verify_native_rule(NoPlaceholderFieldDefault, analyze)


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoPlaceholderFieldDefault().check(path, source)]


_FACTORY = (
    "class Mixer(Base):\n"
    "{fields}"
    "    @classmethod\n"
    "    def create(cls, first: Track, second: Track | None = None, *, rate: int = 0) -> Mixer:\n"
    "        mixer = cls([first])\n"
    "{fills}"
    "        return mixer\n"
)


@pytest.mark.parametrize(
    ("fields", "fills"),
    [
        pytest.param("    tracks: tuple[Track, ...] = ()\n", "        mixer.tracks = (first,)\n", id="empty-tuple"),
        pytest.param("    label: str = ''\n", "        mixer.label = first.label\n", id="empty-string"),
        pytest.param(
            "    seen: weakref.WeakSet[Track] | None = None\n", "        mixer.seen = weakref.WeakSet()\n", id="none"
        ),
        pytest.param("    started_at: dict[int, float]\n", "        mixer.started_at = {}\n", id="annotation-only"),
        pytest.param("    lanes: list[int] = list()\n", "        mixer.lanes = [1]\n", id="empty-factory"),
        pytest.param("    gain: float = 0.0\n", "        mixer.gain = first.gain\n", id="zero"),
    ],
)
def test_reports_a_factory_that_fills_placeholders(fields: str, fills: str) -> None:
    assert _lines(_FACTORY.format(fields=fields, fills=fills)) == [5]


def test_reports_a_module_function_that_fills_a_same_file_class() -> None:
    source = (
        "class Mixer(Base):\n"
        "    label: str = ''\n\n"
        "def mixer_for(first: Track) -> Mixer:\n"
        "    mixer = Mixer([first])\n"
        "    mixer.label = first.label\n"
        "    return mixer\n"
    )
    assert _lines(source) == [5]


def test_ignores_fills_that_are_not_placeholders(subtests: pytest.Subtests) -> None:
    for case, fields, fills in [
        ("optional-parameter", "    second: Track | None = None\n", "        mixer.second = second\n"),
        ("parameter-with-placeholder-default", "    rate: int = 0\n", "        mixer.rate = rate\n"),
        ("same-as-default", "    index: int = 0\n", "        mixer.index = 0\n"),
        ("none-fill", "    second: Track | None = None\n", "        mixer.second = None\n"),
        ("bool-state", "    failed: bool = False\n", "        mixer.failed = True\n"),
        ("real-default", "    wait: float = 2.0\n", "        mixer.wait = 3.0\n"),
        ("class-var", "    limit: ClassVar[int] = 0\n", "        mixer.limit = 3\n"),
        ("other-object", "    label: str = ''\n", "        other.label = first.label\n"),
    ]:
        with subtests.test(case):
            assert _lines(_FACTORY.format(fields=fields, fills=fills)) == []


_CONSTRUCTOR = (
    "class Mixer:\n"
    "    def __init__(self, track: Track, loud: bool) -> None:\n"
    "{init}"
    "\n"
    "    @classmethod\n"
    "    def create(cls, track: Track, gain: float | None) -> Mixer:\n"
    "        mixer = cls(track, True)\n"
    "        mixer.gain = {fill}\n"
    "        return mixer\n"
)


@pytest.mark.parametrize(
    "init",
    [
        pytest.param("        self.gain: float | None = None\n", id="annotated"),
        pytest.param("        self.gain = 0.0\n", id="plain"),
        pytest.param("        self.gain = {}\n", id="empty-collection"),
    ],
)
def test_reports_a_factory_that_fills_a_constructor_placeholder(init: str) -> None:
    assert _lines(_CONSTRUCTOR.format(init=init, fill="track.gain")) == [7]


@pytest.mark.parametrize(
    ("init", "fill"),
    [
        pytest.param("        self.gain = track.gain\n", "1.5", id="value-taken-by-constructor"),
        pytest.param("        self.gain = 2.0\n", "track.gain", id="real-default"),
        pytest.param("        self.gain = None\n", "gain", id="optional-parameter"),
        pytest.param(
            "        self.gain = 0.0\n        if loud:\n            self.gain = track.gain\n",
            "track.gain",
            id="constructor-sets-it-again",
        ),
        pytest.param(
            "        if loud:\n            self.gain = 0.0\n", "track.gain", id="placeholder-only-in-a-branch"
        ),
        pytest.param(
            "        self.gain = None\n        self.gain, self.pan = track.levels()\n",
            "track.gain",
            id="unpacked-again",
        ),
        pytest.param("        self.gain = None\n", "Gain(mixer)", id="value-uses-the-new-object"),
    ],
)
def test_ignores_a_constructor_field_that_is_not_a_placeholder(init: str, fill: str) -> None:
    assert _lines(_CONSTRUCTOR.format(init=init, fill=fill)) == []


def test_ignores_a_class_declared_elsewhere() -> None:
    source = "def mixer_for(first: Track) -> Mixer:\n    mixer = Mixer([first])\n    mixer.label = first.label\n    return mixer\n"
    assert _lines(source) == []


_SIBLING = (
    "class Closer:\n"
    "    def __init__(self) -> None:\n"
    "        self._deadline = 0.0\n"
    "        self._task: Task | None = None\n\n"
    "    def close(self, now: float) -> None:\n"
    "        if self._task is None:\n"
    "            self._deadline = now + 5\n"
    "{fill}"
    "{extra}"
)


@pytest.mark.parametrize(
    "fill",
    [
        pytest.param("            self._task = start(self._deadline)\n", id="same-block"),
        pytest.param(
            "            if ready:\n                self._task = start()\n            else:\n                self._task = done()\n",
            id="nested-branches",
        ),
    ],
)
def test_reports_a_placeholder_set_only_with_its_slot(fill: str) -> None:
    assert _lines(_SIBLING.format(fill=fill, extra="")) == [3]


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param("\n    def reset(self) -> None:\n        self._task = None\n", id="slot-reset"),
        pytest.param("\n    def extend(self) -> None:\n        self._deadline += 1\n", id="augmented"),
        pytest.param("\n    def push(self, at: float) -> None:\n        self._deadline = at\n", id="set-outside-guard"),
    ],
)
def test_ignores_a_placeholder_with_its_own_life(extra: str) -> None:
    source = _SIBLING.format(fill="            self._task = start()\n", extra=extra)
    assert _lines(source) == []


def test_ignores_a_guard_that_does_not_fill_the_slot() -> None:
    assert _lines(_SIBLING.format(fill="            log(self._deadline)\n", extra="")) == []


def test_ignores_a_counter_set_before_an_optional_task() -> None:
    source = (
        "class Checker:\n"
        "    def __init__(self) -> None:\n"
        "        self._turn = 0\n"
        "        self._check: Task | None = None\n\n"
        "    def start(self, turn: int) -> None:\n"
        "        if turn <= self._turn:\n"
        "            return\n"
        "        self._turn = turn\n"
        "        self._check = begin(turn)\n"
    )
    assert _lines(source) == []


def test_skips_tests() -> None:
    source = _FACTORY.format(fields="    label: str = ''\n", fills="        mixer.label = first.label\n")
    assert _lines(source, Path("tests/test_players.py")) == []


def test_ignores_fills_after_other_work() -> None:
    source = _FACTORY.format(
        fields="    label: str = ''\n",
        fills="        if not first:\n            return mixer\n        mixer.label = first.label\n",
    )
    assert _lines(source) == []


_COMPANION = (
    "class Session(BaseModel):\n"
    "    member: Member\n"
    "    delegate: Member | None = None\n"
    "    delegate_roles: tuple[Role, ...] = ()\n\n"
    "    @property\n"
    "    def acting_roles(self) -> tuple[Role, ...]:\n"
    "{reader}"
)


@pytest.mark.parametrize(
    "reader",
    [
        pytest.param(
            "        return self.delegate_roles if self.delegate else self.member.roles\n", id="conditional-expression"
        ),
        pytest.param(
            "        if self.delegate is not None:\n            return self.delegate_roles\n        return ()\n",
            id="is-not-none-statement",
        ),
    ],
)
def test_reports_a_companion_read_only_while_its_slot_is_set(reader: str) -> None:
    assert _lines(_COMPANION.format(reader=reader)) == [4]


@pytest.mark.parametrize(
    "reader",
    [
        pytest.param("        return self.member.roles if self.delegate else self.delegate_roles\n", id="else-branch"),
        pytest.param("        return self.delegate_roles\n", id="unguarded"),
        pytest.param("        return self.delegate_roles if self.member else ()\n", id="required-sibling"),
        pytest.param("        return self.delegate_roles if self.delegate_roles else ()\n", id="own-guard"),
        pytest.param("        return self.delegate and self.delegate_roles\n", id="boolean-operation"),
        pytest.param(
            "        self.delegate_roles = ()\n        return self.delegate_roles if self.delegate else ()\n",
            id="assigned-in-method",
        ),
        pytest.param("        return self.member.roles\n", id="never-read"),
    ],
)
def test_ignores_a_field_with_its_own_reads(reader: str) -> None:
    assert _lines(_COMPANION.format(reader=reader)) == []


def test_ignores_two_sibling_guards() -> None:
    source = _COMPANION.format(
        reader=(
            "        if self.delegate is not None:\n            return self.delegate_roles\n"
            "        return self.delegate_roles if self.backup else ()\n"
        )
    ).replace("    delegate_roles", "    backup: Member | None = None\n    delegate_roles")
    assert _lines(source) == []
