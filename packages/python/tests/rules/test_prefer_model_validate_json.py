from __future__ import annotations

from dataclasses import replace
from datetime import date
import json
import math
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, ValidationError
import pytest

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


def test_direct_validation_refuses_half_an_emoji() -> None:
    class Message(BaseModel):
        sent: object

    half_an_emoji = r'{"sent": "\ud83d"}'

    assert Message.model_validate(json.loads(half_an_emoji)).sent == "\ud83d"
    with pytest.raises(ValidationError, match="json_invalid"):
        Message.model_validate_json(half_an_emoji)


_REQUEST_HANDLER = """\
from contextlib import suppress
import json

from fastapi import HTTPException, Request
import pydantic
from pydantic import BaseModel, TypeAdapter, ValidationError

_REFUSED = (ValidationError, ValueError)
ADAPTER = TypeAdapter(list[int])


class Item(BaseModel):
    x: int


async def read(request: Request) -> object:
    try:
        return Item.model_validate(await request.json())
    except ValidationError as error:
        raise HTTPException(status_code=422) from error
"""
_REQUEST_CALL = "Item.model_validate(await request.json())"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("status_code=422", "status_code=400"),
        ("except ValidationError", "except pydantic.ValidationError"),
        ("except ValidationError", "except (ValidationError, KeyError)"),
        (
            "from fastapi import HTTPException, Request",
            "from fastapi import HTTPException\nfrom starlette.requests import Request",
        ),
        (_REQUEST_CALL, "Item.model_validate(obj=await request.json(), strict=True)"),
        (_REQUEST_CALL, "ADAPTER.validate_python(await request.json())"),
    ],
)
def test_warns_when_broken_request_json_escapes_the_validation_handler(module: Path, old: str, new: str) -> None:
    source = _REQUEST_HANDLER.replace(old, new)
    assert source != _REQUEST_HANDLER
    module.write_text(source, encoding="utf-8")
    (finding,) = analyze([_RULE], [module])
    assert (finding.severity, finding.fixes) == (Severity.WARNING, ())


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("except ValidationError as", "except (ValidationError, ValueError) as"),
        ("except ValidationError as", "except (ValidationError, json.JSONDecodeError) as"),
        ("except ValidationError as", "except _REFUSED as"),
        ("except ValidationError as", "except KeyError as"),
        ("    except ValidationError as", "    except ValueError:\n        return None\n    except ValidationError as"),
        (
            f"        return {_REQUEST_CALL}\n",
            f"        try:\n            return {_REQUEST_CALL}\n        except Exception:\n            return None\n",
        ),
        (
            f"        return {_REQUEST_CALL}\n",
            f"        with suppress(ValueError):\n            return {_REQUEST_CALL}\n",
        ),
        (f"        return {_REQUEST_CALL}\n", f"        pass\n    except KeyError:\n        return {_REQUEST_CALL}\n"),
        ("request: Request", "request"),
        ("from fastapi import HTTPException, Request", "from fastapi import HTTPException\nfrom httpx import Request"),
        ("    try:\n", "    request = object()\n    try:\n"),
        (_REQUEST_CALL, "Item.model_validate(await request.form())"),
        (_REQUEST_CALL, "Item.model_validate(await request.json(), from_attributes=True)"),
        (_REQUEST_CALL, f"{_REQUEST_CALL}  # sarj-noqa: SARJ713"),
    ],
)
def test_accepts_request_json_whose_decode_error_is_handled_or_unproven(module: Path, old: str, new: str) -> None:
    source = _REQUEST_HANDLER.replace(old, new)
    assert source != _REQUEST_HANDLER
    module.write_text(source, encoding="utf-8")
    assert analyze([_RULE], [module]) == []
