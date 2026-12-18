from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_json_schema_example_values import NoJsonSchemaExampleValues


_PATH = Path("app/models.py")
_RULE_ID = NoJsonSchemaExampleValues.id
_HEAD = (
    "import pydantic\nfrom pydantic import BaseModel, ConfigDict, Field as F\n"
    "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
)


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoJsonSchemaExampleValues().check(path, source)]


@pytest.mark.parametrize(
    ("source", "expect_fix"),
    [
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})\n",
            True,
            id="field-examples",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'example': 'x'})\n",
            False,
            id="field-example",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = pydantic.Field(json_schema_extra=dict(examples=['x']))\n",
            True,
            id="dict-call",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'title': 'a', 'examples': ['x']})\n",
            True,
            id="mixed-keys",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']}, description='d')\n",
            True,
            id="other-arguments",
        ),
    ],
)
def test_reports(source: str, expect_fix: bool) -> None:
    found = NoJsonSchemaExampleValues().check(_PATH, _HEAD + source)
    assert len(found) == 1
    assert found[0].severity is Severity.ERROR
    assert bool(found[0].fixes) is expect_fix


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "class A(BaseModel):\n    model_config = ConfigDict(json_schema_extra={'examples': [{'t': 'x'}]})\n    t: str\n",
            id="model-level-config-call",
        ),
        pytest.param(
            "class A(BaseSettings):\n    model_config = SettingsConfigDict(json_schema_extra={'examples': []})\n",
            id="model-level-settings-config",
        ),
        pytest.param(
            "class A(BaseModel):\n    model_config = {'json_schema_extra': {'examples': []}}\n", id="model-level-dict"
        ),
        pytest.param("class A(BaseModel, json_schema_extra={'examples': []}):\n    t: str\n", id="model-level-keyword"),
        pytest.param(
            "class A(BaseModel):\n    class Config:\n        json_schema_extra = {'examples': []}\n",
            id="model-level-inner-config",
        ),
        pytest.param("class A(BaseModel):\n    t: str = F(examples=['x'])\n", id="field-examples-argument"),
        pytest.param("class A(BaseModel):\n    t: str = F(json_schema_extra={'title': 'a'})\n", id="other-extra"),
        pytest.param("class A(BaseModel):\n    t: str = F(json_schema_extra=add_title)\n", id="callable-extra"),
        pytest.param("class A(BaseModel):\n    t: str = F(json_schema_extra=EXTRA)\n", id="named-extra"),
        pytest.param(
            "class A(BaseModel):\n    model_config = ConfigDict(json_schema_extra={'title': 'a'})\n",
            id="config-other-extra",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = other.Field(json_schema_extra={'examples': ['x']})\n",
            id="unresolved-field",
        ),
        pytest.param(
            "from dataclasses import field\ndef f():\n    return field(json_schema_extra={'examples': []})\n",
            id="not-pydantic",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})  # sarj-noqa: SARJ685 -- wire docs\n",
            id="suppressed",
        ),
    ],
)
def test_near_misses(source: str) -> None:
    assert not _lines(_HEAD + source)


def test_tests_are_excluded() -> None:
    assert not _lines(
        _HEAD + "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})\n",
        Path("tests/test_models.py"),
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})\n",
            "class A(BaseModel):\n    t: str = F(examples=['x'])\n",
            id="single-dict-entry",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': []})\n",
            "class A(BaseModel):\n    t: str = F(examples=[])\n",
            id="empty-examples-list",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = pydantic.Field(json_schema_extra=dict(examples=['x']))\n",
            "class A(BaseModel):\n    t: str = pydantic.Field(examples=['x'])\n",
            id="single-dict-call",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']}, description='d')\n",
            "class A(BaseModel):\n    t: str = F(examples=['x'], description='d')\n",
            id="other-field-kwargs",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'title': 'a', 'examples': ['x']})\n",
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'title': 'a'}, examples=['x'])\n",
            id="multi-dict-last",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'title': 'a', 'examples': ['x'],})\n",
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'title': 'a',}, examples=['x'])\n",
            id="multi-dict-last-trailing-comma",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x'], 'title': 'a'})\n",
            "class A(BaseModel):\n    t: str = F(examples=['x'], json_schema_extra={'title': 'a'})\n",
            id="multi-dict-first",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'a': 1, 'examples': ['x'], 'b': 2})\n",
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'a': 1, 'b': 2}, examples=['x'])\n",
            id="multi-dict-middle",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'title': ('a'), 'examples': (['x'])})\n",
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'title': ('a')}, examples=['x'])\n",
            id="multi-dict-parenthesized-values",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra=dict(title='a', examples=['x']))\n",
            "class A(BaseModel):\n    t: str = F(json_schema_extra=dict(title='a'), examples=['x'])\n",
            id="multi-dict-call-last",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra=dict(examples=['x'], title='a'))\n",
            "class A(BaseModel):\n    t: str = F(examples=['x'], json_schema_extra=dict(title='a'))\n",
            id="multi-dict-call-first",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra=dict(a=1, examples=['x'], b=2))\n",
            "class A(BaseModel):\n    t: str = F(json_schema_extra=dict(a=1, b=2), examples=['x'])\n",
            id="multi-dict-call-middle",
        ),
        pytest.param(
            (
                "class A(BaseModel):\n"
                "    t: str = F(\n"
                "        json_schema_extra={\n"
                "            'title': 'a',\n"
                "            'examples': ['x'],\n"
                "        },\n"
                "    )\n"
            ),
            (
                "class A(BaseModel):\n"
                "    t: str = F(\n"
                "        json_schema_extra={\n"
                "            'title': 'a',\n"
                "        }, examples=['x'],\n"
                "    )\n"
            ),
            id="multiline-multi-dict",
        ),
        pytest.param(
            (
                "class A(BaseModel):\n"
                "    t: str = F(\n"
                "        json_schema_extra={\n"
                "            'examples': [\n"
                "                'hello',\n"
                "                'world',\n"
                "            ],\n"
                "        },\n"
                "    )\n"
            ),
            (
                "class A(BaseModel):\n"
                "    t: str = F(\n"
                "        examples=[\n"
                "                'hello',\n"
                "                'world',\n"
                "            ],\n"
                "    )\n"
            ),
            id="multiline-single-dict",
        ),
        pytest.param(
            "class Modèle(BaseModel):\n    clé: str = F(json_schema_extra={'titré': 'é', 'examples': ['héllo']})\n",
            "class Modèle(BaseModel):\n    clé: str = F(json_schema_extra={'titré': 'é'}, examples=['héllo'])\n",
            id="utf8-non-ascii-offsets",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})  # keep trailing\n",
            "class A(BaseModel):\n    t: str = F(examples=['x'])  # keep trailing\n",
            id="preserves-trailing-comment",
        ),
        pytest.param(
            (
                "class A(BaseModel):\n"
                "    a: str = F(json_schema_extra={'examples': ['one']})\n"
                "    b: str = F(json_schema_extra={'title': 'B', 'examples': ['two']})\n"
            ),
            (
                "class A(BaseModel):\n"
                "    a: str = F(examples=['one'])\n"
                "    b: str = F(json_schema_extra={'title': 'B'}, examples=['two'])\n"
            ),
            id="multiple-findings-in-one-file",
        ),
    ],
)
def test_autofix_rewrites(source: str, expected: str) -> None:
    full_source = _HEAD + source
    full_expected = _HEAD + expected
    fixed = fix_source(_PATH, full_source, rule_ids=[_RULE_ID])
    assert fixed == full_expected
    assert not _lines(fixed)
    assert fix_source(_PATH, fixed, rule_ids=[_RULE_ID]) == fixed
    assert fix_source(_PATH, full_source, rule_ids=[]) == full_source


def test_autofix_preserves_crlf() -> None:
    source = (
        "from pydantic import BaseModel, Field\r\n"
        "class Greeting(BaseModel):\r\n"
        "    text: str = Field(\r\n"
        "        json_schema_extra={\r\n"
        "            'title': 'Greeting',\r\n"
        "            'examples': ['hello'],\r\n"
        "        },\r\n"
        "    )\r\n"
    )
    expected = (
        "from pydantic import BaseModel, Field\r\n"
        "class Greeting(BaseModel):\r\n"
        "    text: str = Field(\r\n"
        "        json_schema_extra={\r\n"
        "            'title': 'Greeting',\r\n"
        "        }, examples=['hello'],\r\n"
        "    )\r\n"
    )
    fixed = fix_source(_PATH, source, rule_ids=[_RULE_ID])
    assert fixed == expected
    assert fix_source(_PATH, fixed, rule_ids=[_RULE_ID]) == fixed


def test_native_fix_handles_physical_line_unicode_separators() -> None:
    source = (
        "from pydantic import BaseModel, Field\n"
        "SENTINEL = 'a\vb\fc\u2028d'\n"
        "class Greeting(BaseModel):\n"
        "    text: str = Field(json_schema_extra={'title': 't', 'examples': ['héllo']})\n"
    )
    expected = (
        "from pydantic import BaseModel, Field\n"
        "SENTINEL = 'a\vb\fc\u2028d'\n"
        "class Greeting(BaseModel):\n"
        "    text: str = Field(json_schema_extra={'title': 't'}, examples=['héllo'])\n"
    )
    found = NoJsonSchemaExampleValues().check(_PATH, source)
    assert len(found) == 1
    assert found[0].fixes
    assert apply_fixes(source, found[0].fixes) == expected


def test_autofix_respects_suppression() -> None:
    source = (
        _HEAD
        + "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})  # sarj-noqa: SARJ685 -- keep\n"
    )
    assert fix_source(_PATH, source, rule_ids=[_RULE_ID]) == source


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'example': 'x'})\n", id="singular-example"
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'example': ['x']})\n", id="singular-example-list"
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra=dict(example='x'))\n",
            id="singular-example-dict-call",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x'], 'example': 'y'})\n",
            id="both-example-and-examples",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ('x',)})\n", id="tuple-not-list"
        ),
        pytest.param(
            "EXAMPLES = ['x']\nclass A(BaseModel):\n    t: str = F(json_schema_extra={'examples': EXAMPLES})\n",
            id="variable-not-list",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': 'x'})\n", id="string-not-list"
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra=dict(examples=('x',)))\n",
            id="dict-call-tuple-not-list",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(examples=['a'], json_schema_extra={'examples': ['b']})\n",
            id="existing-examples-kwarg",
        ),
        pytest.param(
            "EXTRA = {}\nclass A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']}, **EXTRA)\n",
            id="field-kwargs-unpack",
        ),
        pytest.param(
            "BASE = {}\nclass A(BaseModel):\n    t: str = F(json_schema_extra={**BASE, 'examples': ['x']})\n",
            id="dict-unpack",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['a'], 'examples': ['b']})\n",
            id="duplicate-examples-keys",
        ),
        pytest.param(
            "KEY = 'title'\nclass A(BaseModel):\n    t: str = F(json_schema_extra={KEY: 'a', 'examples': ['x']})\n",
            id="dynamic-dict-key",
        ),
        pytest.param(
            "BASE = {}\nclass A(BaseModel):\n    t: str = F(json_schema_extra=dict(BASE, examples=['x']))\n",
            id="dict-call-positional-arg",
        ),
        pytest.param(
            "EXTRA = {}\nclass A(BaseModel):\n    t: str = F(json_schema_extra=dict(examples=['x'], **EXTRA))\n",
            id="dict-call-kwargs-unpack",
        ),
        pytest.param(
            "def dict(**kw):\n    return kw\nclass A(BaseModel):\n    t: str = F(json_schema_extra=dict(examples=['x']))\n",
            id="shadowed-dict-def",
        ),
        pytest.param(
            "from custom import dict\nclass A(BaseModel):\n    t: str = F(json_schema_extra=dict(examples=['x']))\n",
            id="shadowed-dict-import",
        ),
        pytest.param(
            "from custom import *\nclass A(BaseModel):\n    t: str = F(json_schema_extra=dict(examples=['x']))\n",
            id="shadowed-dict-wildcard",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'examples': ['x']})\nEXTRA = A.model_fields\n",
            id="model-fields-attr-access",
        ),
        pytest.param(
            (
                "class A(BaseModel):\n"
                "    t: str = F(json_schema_extra={'examples': ['x']})\n"
                "def read(info):\n"
                "    return info.json_schema_extra\n"
            ),
            id="json-schema-extra-attr-access",
        ),
        pytest.param(
            (
                "class A(BaseModel):\n"
                "    t: str = F(\n"
                "        json_schema_extra={\n"
                "            # keep note\n"
                "            'examples': ['x'],\n"
                "        }\n"
                "    )\n"
            ),
            id="interior-comment-in-dict",
        ),
        pytest.param(
            (
                "class A(BaseModel):\n"
                "    t: str = F(\n"
                "        json_schema_extra=dict(\n"
                "            examples=['x'],  # inline note\n"
                "        )\n"
                "    )\n"
            ),
            id="interior-comment-in-dict-call",
        ),
        pytest.param(
            "class A(BaseModel):\n    t: str = F(json_schema_extra={'a': f(), 'examples': [g()], 'b': h()})\n",
            id="impure-middle-reorder",
        ),
    ],
)
def test_autofix_bail_outs(source: str) -> None:
    full_source = _HEAD + source
    found = NoJsonSchemaExampleValues().check(_PATH, full_source)
    assert len(found) == 1
    assert not found[0].fixes
    assert fix_source(_PATH, full_source, rule_ids=[_RULE_ID]) == full_source


def test_documented_examples() -> None:
    verify_native_rule(NoJsonSchemaExampleValues, analyze)
