from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_literal_over_choice_pattern import PreferLiteralOverChoicePattern


_PYDANTIC = "from typing import Annotated\nfrom pydantic import BaseModel, Field, StringConstraints, constr\n"
_HELPER = (
    "def _choice(*words: str) -> StringConstraints:\n    return StringConstraints(pattern=f\"^({'|'.join(words)})$\")\n"
)


def _check(source: str):
    return PreferLiteralOverChoicePattern().check(Path("app/models.py"), source)


def test_documented_examples() -> None:
    verify_native_rule(PreferLiteralOverChoicePattern, analyze)


@pytest.mark.parametrize(
    ("source", "words"),
    [
        pytest.param(
            _PYDANTIC + "class Lane(BaseModel):\n    gear: str = Field(default='low', pattern=r'^(low|high)$')\n",
            '"low", "high"',
            id="field-default-pattern",
        ),
        pytest.param(
            _PYDANTIC + "type Gear = Annotated[str, StringConstraints(pattern=r'\\A(?:low|mid|high)\\Z')]\n",
            '"low", "mid", "high"',
            id="noncapturing-string-anchors",
        ),
        pytest.param(
            _PYDANTIC + "Gear = constr(pattern='^(low|high)$')\n",
            '"low", "high"',
            id="constr",
        ),
        pytest.param(
            _PYDANTIC + _HELPER + "type Gear = Annotated[str, _choice('low', 'high')]\n",
            '"low", "high"',
            id="vararg-helper-call",
        ),
        pytest.param(
            _PYDANTIC + "_GEARS = ('low', 'high')\nGear = StringConstraints(pattern=f\"^({'|'.join(_GEARS)})$\")\n",
            '"low", "high"',
            id="joined-module-tuple",
        ),
        pytest.param(
            _PYDANTIC + "_GEARS = 'low|high|reverse'\nGear = StringConstraints(pattern=f'^({_GEARS})$')\n",
            '"low", "high", "reverse"',
            id="module-alternation-string",
        ),
        pytest.param(
            "from fastapi import Query\ndef route(gear: str = Query(regex='^(low|high)$')) -> str:\n    return gear\n",
            '"low", "high"',
            id="fastapi-legacy-regex",
        ),
        pytest.param(
            _PYDANTIC + "_PATTERN = r'^(low|high)$'\nclass Lane(BaseModel):\n    gear: str = Field(pattern=_PATTERN)\n",
            '"low", "high"',
            id="module-constant-pattern",
        ),
        pytest.param(
            _PYDANTIC
            + "_GEARS = frozenset({'low', 'high'})\n"
            + "Gear = StringConstraints(pattern=f\"^({'|'.join(sorted(_GEARS))})$\")\n",
            '"low", "high"',
            id="joined-sorted-frozenset",
        ),
        pytest.param(
            _PYDANTIC
            + "def _choice(*words: str) -> StringConstraints:\n"
            + "    return StringConstraints(pattern=f\"^({'|'.join(sorted(words))})$\")\n"
            + "type Gear = Annotated[str, _choice('low', 'high')]\n",
            '"low", "high"',
            id="vararg-sorted-helper-call",
        ),
    ],
)
def test_reports_choice_patterns(source: str, words: str) -> None:
    [finding] = _check(source)

    assert finding.code == "SARJ791"
    assert finding.severity is Severity.ERROR
    assert f"Literal[{words}]" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _PYDANTIC + "Clock = StringConstraints(pattern=r'^([01]\\d|2[0-3]):([0-5]\\d)$')\n", id="structured-clock"
        ),
        pytest.param(
            _PYDANTIC + "Size = StringConstraints(pattern=r'^(?:[1-9][0-9]*[KMG]?|infinity)$')\n",
            id="class-alternative",
        ),
        pytest.param(_PYDANTIC + "Gear = StringConstraints(pattern=r'^low|high$')\n", id="ungrouped-alternation"),
        pytest.param(_PYDANTIC + "Gear = StringConstraints(pattern=r'^(low)$')\n", id="single-word"),
        pytest.param(_PYDANTIC + "Gear = StringConstraints(pattern=r'(?i)^(low|high)$')\n", id="inline-flag"),
        pytest.param(_PYDANTIC + "Gear = StringConstraints(pattern=r'^gear\\.(low|high)$')\n", id="prefix"),
        pytest.param(
            _PYDANTIC
            + "_OPS = ('create', 'edit')\nEvent = StringConstraints(pattern=rf\"^[a-z]+\\.({'|'.join(_OPS)})$\")\n",
            id="joined-words-after-prefix",
        ),
        pytest.param(
            _PYDANTIC + "_SOURCE = 'queued|cut'\n_TRUST = 'platform|model'\n"
            "Ref = StringConstraints(pattern=f'^({_SOURCE}):({_TRUST})$')\n",
            id="composite-pattern",
        ),
        pytest.param(
            _PYDANTIC + _HELPER + "def gear(word: str) -> object:\n    return _choice(word, 'high')\n",
            id="helper-runtime-arg",
        ),
        pytest.param(
            _PYDANTIC + "_GEARS = ['low']\n_GEARS = ['low', 'high']\n"
            "Gear = StringConstraints(pattern=f\"^({'|'.join(_GEARS)})$\")\n",
            id="rebound-word-list",
        ),
        pytest.param("import re\nGEAR = re.compile(r'^(low|high)$')\n", id="re-compile"),
        pytest.param(
            "class StringConstraints:\n    def __init__(self, pattern: str) -> None:\n        self.pattern = pattern\n"
            "Gear = StringConstraints(pattern='^(low|high)$')\n",
            id="local-lookalike-provider",
        ),
        pytest.param(
            _PYDANTIC
            + "type Gear = Annotated[str, StringConstraints(pattern=r'^(low|high)$')]  # sarj-noqa: SARJ791\n",
            id="suppressed",
        ),
    ],
)
def test_ignores_open_or_structured_patterns(source: str) -> None:
    assert _check(source) == []
