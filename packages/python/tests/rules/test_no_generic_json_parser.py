from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.no_generic_json_parser import NoGenericJsonParser


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Rule


@pytest.fixture
def rule() -> Rule:
    return NoGenericJsonParser()


@pytest.mark.parametrize(
    "source",
    [
        "from pydantic import TypeAdapter, JsonValue\nparser = TypeAdapter(dict[str, JsonValue])\n",
        "from pydantic import RootModel, JsonValue\nclass Response(RootModel[JsonValue]): pass\n",
        "from pydantic import TypeAdapter as Parser\nfrom typing import Any\nparser = Parser(type=dict[str, Any])\n",
        "import pydantic as p\ntype Payload = dict[str, p.JsonValue]\nparser = p.TypeAdapter(Payload)\n",
        "from pydantic import RootModel\nclass Response(RootModel[dict[str, object]]): pass\n",
        "import builtins\nfrom pydantic import RootModel\nclass Response(RootModel[dict[str, builtins.object]]): pass\n",
        "from typing import TypeAlias\nfrom pydantic import JsonValue, TypeAdapter\nPayload: TypeAlias = dict[str, JsonValue]\nparser = TypeAdapter(Payload)\n",
    ],
)
def test_open_parsers(rule: Rule, source: str) -> None:
    assert len(rule.check(Path("tests/test_api.py"), source)) == 1


_INSTANCE_GUARD = (
    "from collections.abc import Mapping\n"
    "from pydantic import ConfigDict, InstanceOf, RootModel\n"
    "class _Guard(RootModel[InstanceOf[Mapping[object, object]]]):\n"
    "    model_config = ConfigDict(frozen=True, strict=True)\n"
)
_PYTHON_USE = "def check(value): return _Guard.model_validate(value).root\n"


@pytest.mark.parametrize(
    "source",
    [
        _INSTANCE_GUARD + _PYTHON_USE,
        _INSTANCE_GUARD + _PYTHON_USE + "def label(name): return 'guard: ' + name\n",
        _INSTANCE_GUARD.replace("Mapping", "MutableMapping") + _PYTHON_USE,
        _INSTANCE_GUARD
        + 'def check(value):\n    """Use _Guard in place."""\n    return _Guard.model_validate(obj=value, strict=True).root\n',
        "import pydantic as p\nclass _Guard(p.RootModel[p.InstanceOf[list[object]]]): pass\n"
        + _PYTHON_USE
        + "def other(items): return [item for item in _Guard.model_validate(items).root]\n",
        "from pydantic import RootModel as Root, InstanceOf as Check\nfrom typing import Mapping as Map\n"
        "class _Guard(Root[Check[Map[object, object]]]): ...\n" + _PYTHON_USE,
    ],
)
def test_private_python_container_guards(rule: Rule, source: str) -> None:
    assert rule.check(Path("app/parser.py"), source) == []


@pytest.mark.parametrize(
    "other_use",
    [
        "def read(raw): return _Guard.model_validate_json(raw).root",
        "def read(raw): return _Guard.model_validate_strings(raw).root",
        "def read(raw): return _Guard.model_validate(json.loads(raw)).root",
        "def read(raw): return _Guard.model_validate_json(obj=raw).root",
        "def read(raw): return callback(_Guard.model_validate, raw).root",
        "def read(raw): return _Guard.model_validate(raw)",
        "def read(raw): _Guard.model_validate(raw).root = value",
        "def read(raw): return _Guard.model_validate(raw).model_dump()",
        "def read(value=json.loads(raw)): return _Guard.model_validate(value).root",
        "def read(*, value=json.loads(raw)): return _Guard.model_validate(value).root",
        "(lambda value: _Guard.model_validate(value).root)(json.loads(raw))",
        (
            "def read(value, raw):\n"
            "    def load():\n"
            "        nonlocal value\n"
            "        value = json.loads(raw)\n"
            "    load()\n"
            "    return _Guard.model_validate(value).root"
        ),
        "parser = _Guard",
        "class Envelope(BaseModel): field: _Guard",
        "class Envelope(BaseModel): field: 'list[_Guard]'",
        "class Envelope(BaseModel): field: 'list[_' + 'Guard]'",
        "__all__ = ['_Guard']",
        "parser = current_module._Guard",
        "from current_module import _Guard as Parser",
        "parser = globals()[name]",
    ],
)
def test_guard_cannot_also_parse_json_or_escape(rule: Rule, other_use: str) -> None:
    [finding] = rule.check(Path("app/parser.py"), _INSTANCE_GUARD + _PYTHON_USE + other_use)
    assert (finding.code, finding.line) == ("SARJ552", 3)


@pytest.mark.parametrize(
    "source",
    [
        _INSTANCE_GUARD + "class Reader:\n    def read(self, raw, __value):\n"
        "        _Reader__value = json.loads(raw)\n        return _Guard.model_validate(__value).root\n",
        _INSTANCE_GUARD + "class Reader:\n    def read(self, raw, _Reader__value):\n"
        "        __value = json.loads(raw)\n        return _Guard.model_validate(_Reader__value).root\n",
        (_INSTANCE_GUARD + _PYTHON_USE).replace("_Guard", "_Reader__Guard")
        + "class Reader:\n    def read(self, raw): return __Guard.model_validate_json(raw).root\n",
    ],
)
def test_mangling_can_hide_parameter_writes_and_json_calls(rule: Rule, source: str) -> None:
    assert len(rule.check(Path("app/parser.py"), source)) == 1


@pytest.mark.parametrize(
    ("statement", "name"),
    [
        ("value = json.loads(value)", "value"),
        ("decoded = json.loads(value)", "decoded"),
        ("decoded = value", "decoded"),
        ("decoded = value['items']", "decoded"),
    ],
)
def test_instance_guard_keeps_parsers_of_locals_and_reassigned_parameters(
    rule: Rule, statement: str, name: str
) -> None:
    source = _INSTANCE_GUARD + f"def read(value):\n    {statement}\n    return _Guard.model_validate({name}).root\n"
    assert len(rule.check(Path("app/parser.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        _INSTANCE_GUARD,
        (_INSTANCE_GUARD + _PYTHON_USE).replace("_Guard", "Guard"),
        _INSTANCE_GUARD.replace("class _Guard", "@register\nclass _Guard") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("class _Guard(", "class _Guard(Mixin, ") + _PYTHON_USE,
        _INSTANCE_GUARD + "    root: dict[str, object]\n" + _PYTHON_USE,
        _INSTANCE_GUARD + _PYTHON_USE.replace("check(value)", "check(value, _Guard)"),
        _INSTANCE_GUARD + "_Guard = Other\n" + _PYTHON_USE,
        _INSTANCE_GUARD.replace("InstanceOf[Mapping[object, object]]", "Mapping[object, object]") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("Mapping[object, object]", "dict[object, object]") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("object, object", "str, object") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("object, object", "object, str") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("object, object", "object") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("Mapping[object, object]", "list[dict[str, object]]") + _PYTHON_USE,
        "from custom import list\n" + _INSTANCE_GUARD.replace("Mapping[object, object]", "list[object]") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("Mapping[object, object]", "Sequence[object]") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("collections.abc", "custom") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("class _Guard", "Mapping = Other\nclass _Guard") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("class _Guard", "InstanceOf = Other\nclass _Guard") + _PYTHON_USE,
        _INSTANCE_GUARD.replace("class _Guard", "from plugin import *\nclass _Guard") + _PYTHON_USE,
    ],
    ids=[
        "unused",
        "public",
        "decorated",
        "mixin",
        "redeclared-root",
        "shadowed-guard",
        "rebound-guard",
        "plain-mapping",
        "dict",
        "string-key",
        "string-value",
        "wrong-arity",
        "nested-list",
        "custom-list",
        "sequence",
        "custom-mapping",
        "rebound-mapping",
        "rebound-instance-of",
        "wildcard-import",
    ],
)
def test_guard_requires_private_plain_class_exact_schema_and_proven_use(rule: Rule, source: str) -> None:
    assert len(rule.check(Path("app/parser.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "from pydantic import BaseModel, JsonValue\nclass Response(BaseModel):\n    metadata: JsonValue\n",
        "from pydantic import TypeAdapter\nparser = TypeAdapter(dict[str, int])\n",
        "from custom import TypeAdapter\nparser = TypeAdapter(dict[str, object])\n",
        "from pydantic import TypeAdapter, JsonValue\ndef make(TypeAdapter):\n    return TypeAdapter(JsonValue)\n",
        "from pydantic import TypeAdapter\nobject = Domain\nparser = TypeAdapter(dict[str, object])\n",
        "from pydantic import TypeAdapter, JsonValue\nparser = TypeAdapter(JsonValue)  # sarj-noqa: SARJ552 -- validates a schema-agnostic document transport\n",
        "# Generated by protoc. Do not edit.\nfrom pydantic import TypeAdapter, JsonValue\nparser = TypeAdapter(JsonValue)\n",
    ],
)
def test_models_domain_values_shadowing_and_exceptions(rule: Rule, source: str) -> None:
    assert rule.check(Path("app/parser.py"), source) == []


def test_recursive_alias_and_malformed_source_are_bounded(rule: Rule) -> None:
    source = "from pydantic import TypeAdapter\ntype First = Second\ntype Second = First\nparser = TypeAdapter(First)\n"
    assert rule.check(Path("app/parser.py"), source) == []
    assert rule.check(Path("app/parser.py"), "class Parser(:") == []


_RECURSIVE_JSON = "type Value = bool | str | list[Value] | dict[str, Value] | None\n"


@pytest.mark.parametrize(
    "decoder",
    [
        "record: Value = json.loads(text)\n",
        "decoder: Callable[[str], Value] = json.loads\n",
        "decoder: Callable[[str], Value] = partial(json.loads, object_hook=dict)\n",
        "def decode(text: str) -> dict[str, Value]:\n    return object_value(json.loads(text))\n",
        "def decode(text: str, *, decoder=json) -> Value:\n    return decoder.loads(text)\n",
        "def decode(text: str, decoder=json) -> Value:\n    return decoder.loads(text)\n",
        "def decode(text: str) -> dict[str, Value]:\n    return tomllib.loads(text)\n",
    ],
)
def test_recursive_alias_used_by_a_resolved_decoder(rule: Rule, decoder: str) -> None:
    imports = "import json\nimport tomllib\nfrom functools import partial\nfrom collections.abc import Callable\n"
    [finding] = rule.check(Path("app/parser.py"), imports + _RECURSIVE_JSON + decoder)
    assert (finding.line, finding.code) == (5, "SARJ552")
    assert "This alias declares an open JSON or TOML value by hand" in finding.message


def test_recursive_decoder_alias_can_reach_a_plain_userdict_class(rule: Rule) -> None:
    [finding] = rule.check(
        Path("app/parser.py"),
        "import json\nfrom collections import UserDict\nfrom typing import TypeAlias, Union\n"
        "Value: TypeAlias = Union[str, Node, None]\nclass Node(UserDict[str, 'Value']): pass\n"
        "payload: Value = json.loads(text)\n",
    )
    assert finding.line == 4


@pytest.mark.parametrize(
    "suffix",
    [
        "raw = json.loads(text)\ndef echo(raw: Value) -> Value: return raw\n",
        "def decode(text: str, json) -> Value: return json.loads(text)\n",
        "def decode(text: str, *, decoder=custom) -> Value: return decoder.loads(text)\n",
        "Value = Replacement\npayload: Value = json.loads(text)\n",
    ],
)
def test_decoder_must_own_the_recursive_alias(rule: Rule, suffix: str) -> None:
    assert rule.check(Path("app/parser.py"), "import json\n" + _RECURSIVE_JSON + suffix) == []


_OPTIONAL_RECORD = (
    "from typing import TypedDict\nfrom pydantic import RootModel, TypeAdapter, JsonValue\n"
    "class Fields(TypedDict, total=False):\n    id: JsonValue\n    status: JsonValue\n"
)


@pytest.mark.parametrize(
    "parser",
    [
        "RootModel[Fields].model_validate(value)",
        "RootModel[Fields].model_validate_json(value)",
        "RootModel[Fields].model_validate_strings(value)",
        "RootModel[Fields](value)",
        "TypeAdapter(Fields)",
        "TypeAdapter(type=Fields)",
    ],
)
def test_optional_open_record_at_actual_parser_use(rule: Rule, parser: str) -> None:
    findings = rule.check(Path("app/parser.py"), _OPTIONAL_RECORD + f"parsed = {parser}\n")
    assert len(findings) == 1
    assert findings[0].code == "SARJ552"
    assert findings[0].line == 6


def test_open_record_root_base_is_one_parser_definition(rule: Rule) -> None:
    source = _OPTIONAL_RECORD + "class Parser(RootModel[Fields]):\n    pass\n"
    assert len(rule.check(Path("app/parser.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        _OPTIONAL_RECORD,
        _OPTIONAL_RECORD + "def read(value: Fields) -> Fields:\n    return value\n",
        _OPTIONAL_RECORD.replace("total=False", "total=True") + "TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD.replace("TypedDict, total=False", "TypedDict") + "TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD.replace("id: JsonValue", "id: str") + "TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD.replace("id: JsonValue", "id: list[JsonValue]") + "TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD.replace("total=False", "total=False, closed=True") + "TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD.replace("class Fields", "@configure\nclass Fields") + "TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD.replace("class Fields(TypedDict", "class Fields(Parent") + "TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD.replace("    id: JsonValue\n    status: JsonValue", "    pass") + "TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD + "def parse(Fields):\n    return TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD + "def parse[Fields]():\n    return TypeAdapter(Fields)\n",
        _OPTIONAL_RECORD + "def parse[RootModel]():\n    return RootModel[Fields].model_validate(value)\n",
        _OPTIONAL_RECORD + "Fields = custom\nTypeAdapter(Fields)\n",
        _OPTIONAL_RECORD + "RootModel = custom\nRootModel[Fields].model_validate(value)\n",
        _OPTIONAL_RECORD + "parser: RootModel[Fields]\n",
        "from pydantic import RootModel\ndef parse[object]():\n    return RootModel[dict[str, object]].model_validate(value)\n",
        _OPTIONAL_RECORD
        + "RootModel[Fields].model_validate(value)  # sarj-noqa: SARJ552 -- schema-agnostic transport\n",
    ],
)
def test_record_shape_configuration_shadowing_and_annotation_boundaries(rule: Rule, source: str) -> None:
    assert rule.check(Path("app/parser.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        "from pydantic import RootModel, JsonValue\nRootModel[dict[str, JsonValue]].model_validate(value)\n",
        "from pydantic import RootModel, JsonValue\nparsed = HTTPValidationError.from_dict(RootModel[dict[str, JsonValue]].model_validate_json(content).root)\n",
        "from pydantic import RootModel, JsonValue\nassert event.model_dump(mode='json') == RootModel[dict[str, JsonValue]].model_validate_json(raw).root\n",
    ],
)
def test_inline_transport_and_raw_wire_oracles_remain_outside_the_extension(rule: Rule, source: str) -> None:
    assert rule.check(Path("tests/test_wire.py"), source) == []
