from __future__ import annotations

from dataclasses import replace
from datetime import date
import json
import math
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, ValidationError
import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.prefer_model_validate_json import PreferModelValidateJson


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_RULE = PreferModelValidateJson.id


@pytest.fixture
def module(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    return tmp_path / "parser.py"


def _apply_suggestion(source: str, finding: Diagnostic) -> str:
    (fix,) = finding.fixes
    assert fix.safety is AutofixPolicy.SUGGESTION
    return apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])


def test_documented_examples() -> None:
    verify_native_rule(PreferModelValidateJson, analyze)


@pytest.mark.parametrize(
    ("source", "expected_fixed"),
    [
        (
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate(json.loads(raw))\n"
            ),
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate_json(raw)\n"
            ),
        ),
        (
            (
                "from json import loads\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate(loads(raw), strict=True)\n"
            ),
            (
                "from json import loads\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate_json(raw, strict=True)\n"
            ),
        ),
        (
            (
                "import json\nfrom pydantic import TypeAdapter\n\nADAPTER = TypeAdapter(list[int])\n\n"
                "def parse(raw: str) -> list[int]:\n    return ADAPTER.validate_python(json.loads(raw))\n"
            ),
            (
                "import json\nfrom pydantic import TypeAdapter\n\nADAPTER = TypeAdapter(list[int])\n\n"
                "def parse(raw: str) -> list[int]:\n    return ADAPTER.validate_json(raw)\n"
            ),
        ),
        (
            (
                "import orjson\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: bytes) -> Item:\n    return Item.model_validate(orjson.loads(raw))\n"
            ),
            (
                "import orjson\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: bytes) -> Item:\n    return Item.model_validate_json(raw)\n"
            ),
        ),
        (
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item | None:\n    try:\n        return Item.model_validate(json.loads(raw))\n"
                "    except ValueError:\n        return None\n"
            ),
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item | None:\n    try:\n        return Item.model_validate_json(raw)\n"
                "    except ValueError:\n        return None\n"
            ),
        ),
        (
            (
                "import ujson\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate(ujson.loads(raw))\n"
            ),
            (
                "import ujson\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate_json(raw)\n"
            ),
        ),
        (
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate(json.loads(s=raw))\n"
            ),
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate_json(raw)\n"
            ),
        ),
        (
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate(obj=json.loads(raw), strict=True)\n"
            ),
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    return Item.model_validate_json(json_data=raw, strict=True)\n"
            ),
        ),
        (
            (
                "import json\nfrom pydantic import TypeAdapter\n\nADAPTER = TypeAdapter(list[int])\n\n"
                "def parse(raw: str) -> list[int]:\n    return ADAPTER.validate_python(object=json.loads(raw))\n"
            ),
            (
                "import json\nfrom pydantic import TypeAdapter\n\nADAPTER = TypeAdapter(list[int])\n\n"
                "def parse(raw: str) -> list[int]:\n    return ADAPTER.validate_json(data=raw)\n"
            ),
        ),
        (
            (
                "from pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    import json\n    return Item.model_validate(json.loads(raw))\n"
            ),
            (
                "from pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def parse(raw: str) -> Item:\n    import json\n    return Item.model_validate_json(raw)\n"
            ),
        ),
        (
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def outer(raw: str):\n"
                "    try:\n"
                "        def inner(text: str) -> Item:\n"
                "            return Item.model_validate(json.loads(text))\n"
                "        return inner\n"
                "    except json.JSONDecodeError:\n"
                "        return None\n"
            ),
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def outer(raw: str):\n"
                "    try:\n"
                "        def inner(text: str) -> Item:\n"
                "            return Item.model_validate_json(text)\n"
                "        return inner\n"
                "    except json.JSONDecodeError:\n"
                "        return None\n"
            ),
        ),
    ],
)
def test_suggests_direct_json_loads_validation(module: Path, source: str, expected_fixed: str) -> None:
    module.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [module])
    assert len(findings) == 1
    assert findings[0].code == "SARJ713"
    assert findings[0].severity == Severity.ERROR
    assert fix_source(module, source, rule_ids=[_RULE]) == source
    fixed = _apply_suggestion(source, findings[0])
    assert fixed == expected_fixed
    module.write_text(fixed, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


@pytest.mark.parametrize(
    "source",
    [
        (
            "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            "def parse(raw: str) -> Item:\n    return Item.model_validate_json(raw)\n"
        ),
        (
            "import tomllib\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            "def parse(raw: str) -> Item:\n    return Item.model_validate(tomllib.loads(raw))\n"
        ),
        (
            "import hcl2\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            "def parse(raw: str) -> Item:\n    return Item.model_validate(hcl2.loads(raw))\n"
        ),
        (
            "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            "def parse(raw: str) -> Item:\n"
            "    return Item.model_validate(json.loads(raw, object_pairs_hook=dict))\n"
        ),
        (
            "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            "def parse(raw: str) -> Item:\n"
            "    return Item.model_validate(json.loads(raw), from_attributes=True)\n"
        ),
        (
            "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            "def parse(raw: str) -> Item | None:\n    try:\n        return Item.model_validate(json.loads(raw))\n"
            "    except json.JSONDecodeError:\n        return None\n"
        ),
        (
            "from json import JSONDecodeError, loads\nfrom pydantic import BaseModel\n\n"
            "class Item(BaseModel):\n    x: int\n\n"
            "def parse(raw: str) -> Item | None:\n    try:\n        return Item.model_validate(loads(raw))\n"
            "    except (JSONDecodeError, TypeError):\n        return None\n"
        ),
        (
            "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            "def parse(raw: str) -> Item:\n    return Item.model_validate(json.loads(raw))  # sarj-noqa: SARJ713\n"
        ),
        (
            "# Code generated by tool. Do not edit.\nimport json\nfrom pydantic import BaseModel\n\n"
            "class Item(BaseModel):\n    x: int\n\n"
            "def parse(raw: str) -> Item:\n    return Item.model_validate(json.loads(raw))\n"
        ),
    ],
)
def test_skips_non_json_custom_hooks_and_json_decode_error_handlers(module: Path, source: str) -> None:
    module.write_text(source, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


@pytest.mark.parametrize(
    ("source", "expected_fixed"),
    [
        (
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(item: Item) -> str:\n    return json.dumps(item.model_dump())\n"
            ),
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(item: Item) -> str:\n    return item.model_dump_json()\n"
            ),
        ),
        (
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(item: Item) -> str:\n"
                '    return json.dumps(item.model_dump(mode="json", by_alias=True, exclude_none=True))\n'
            ),
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(item: Item) -> str:\n"
                "    return item.model_dump_json(by_alias=True, exclude_none=True)\n"
            ),
        ),
        (
            (
                "from json import dumps\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(item: Item) -> str:\n    return dumps(obj=item.model_dump(mode='json'))\n"
            ),
            (
                "from json import dumps\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(item: Item) -> str:\n    return item.model_dump_json()\n"
            ),
        ),
        (
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(a: Item | None, b: Item) -> str:\n    return json.dumps((a or b).model_dump())\n"
            ),
            (
                "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(a: Item | None, b: Item) -> str:\n    return (a or b).model_dump_json()\n"
            ),
        ),
        (
            (
                "from pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(item: Item) -> str:\n    from json import dumps\n    return dumps(item.model_dump())\n"
            ),
            (
                "from pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
                "def encode(item: Item) -> str:\n    from json import dumps\n    return item.model_dump_json()\n"
            ),
        ),
    ],
)
def test_suggests_direct_json_dumps_model_dump(module: Path, source: str, expected_fixed: str) -> None:
    module.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [module])
    assert len(findings) == 1
    assert findings[0].code == "SARJ713"
    assert findings[0].severity == Severity.ERROR
    assert fix_source(module, source, rule_ids=[_RULE]) == source
    fixed = _apply_suggestion(source, findings[0])
    assert fixed == expected_fixed
    module.write_text(fixed, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


@pytest.mark.parametrize(
    "source",
    [
        (
            "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            'def encode(item: Item) -> str:\n    return json.dumps(item.model_dump(mode="json"), sort_keys=True)\n'
        ),
        (
            "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            'def encode(item: Item) -> str:\n    return json.dumps(item.model_dump(mode="json"), ensure_ascii=False)\n'
        ),
        (
            "import orjson\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            "def encode(item: Item) -> bytes:\n    return orjson.dumps(item.model_dump())\n"
        ),
        (
            "import json\nfrom pydantic import BaseModel\n\nclass Item(BaseModel):\n    x: int\n\n"
            'def encode(item: Item) -> str:\n    return json.dumps(item.model_dump(mode="python"))\n'
        ),
    ],
)
def test_skips_json_dumps_model_dump_with_incompatible_options(module: Path, source: str) -> None:
    module.write_text(source, encoding="utf-8")
    assert analyze([_RULE], [module]) == []


def test_the_suggested_edits_change_what_the_program_does() -> None:
    class Reading(BaseModel):
        model_config = ConfigDict(strict=True)

        name: str = "سارة"
        taken: date = date(2026, 1, 1)
        level: float = math.nan

    reading = Reading()

    assert json.dumps(reading.model_dump(mode="json", include={"name"})) == r'{"name": "\u0633\u0627\u0631\u0629"}'
    assert reading.model_dump_json(include={"name"}) == '{"name":"سارة"}'
    assert json.dumps(reading.model_dump(include={"level"})) == '{"level": NaN}'
    assert reading.model_dump_json(include={"level"}) == '{"level":null}'
    with pytest.raises(ValidationError, match="taken"):
        Reading.model_validate(json.loads('{"taken": "2026-01-01"}'))
    assert Reading.model_validate_json('{"taken": "2026-01-01"}').taken == date(2026, 1, 1)
    with pytest.raises(json.JSONDecodeError) as decoding:
        Reading.model_validate(json.loads("broken input"))
    assert "broken input" not in str(decoding.value)
    with pytest.raises(ValidationError, match="broken input"):
        Reading.model_validate_json("broken input")
