from pathlib import Path
import runpy
from textwrap import indent
from typing import TYPE_CHECKING

from pydantic import ValidationError
import pytest

from sarj_python_lint.rules.no_generic_json_parser import NoGenericJsonParser


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Rule


@pytest.fixture
def rule() -> Rule:
    return NoGenericJsonParser()


def test_remediation_distinguishes_projection_closed_inputs_and_forwarding() -> None:
    documentation = NoGenericJsonParser.documentation
    assert documentation is not None
    advice = documentation.remediation
    assert "`extra='ignore'` to discard" in advice
    assert "`extra='forbid'` to reject" in advice
    assert "`extra='allow'` only when you must retain" in advice
    assert "model_dump()" in advice


_RESPONSE_EXAMPLES = ("generic-response-parser", "partial-declarative-response")


def _response_script(tmp_path: Path, example_id: str, operation: str = "result = action_succeeded(raw)") -> Path:
    source = NoGenericJsonParser.public_examples()[example_id].focus_source
    path = tmp_path / "api.py"
    path.write_text(source + f"\n{operation}\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("example_id", _RESPONSE_EXAMPLES)
def test_response_examples_read_the_same_flag(tmp_path: Path, example_id: str) -> None:
    path = _response_script(tmp_path, example_id)
    assert runpy.run_path(str(path), init_globals={"raw": b'{"ok": false, "meta": {"count": 1}}'})["result"] is False
    assert runpy.run_path(str(path), init_globals={"raw": b'{"ok": true}'})["result"] is True


@pytest.mark.parametrize("example_id", _RESPONSE_EXAMPLES)
@pytest.mark.parametrize(
    "raw",
    [b"{}", b'{"ok": null}', b'{"ok": 0}', b'{"ok": 1}', b'{"ok": "true"}', b'{"ok": true'],
    ids=["missing", "null", "zero", "one", "string", "malformed"],
)
def test_response_examples_require_a_boolean(tmp_path: Path, example_id: str, raw: bytes) -> None:
    path = _response_script(tmp_path, example_id)
    with pytest.raises(ValueError, match=r"Expected a boolean response flag|type=(?:missing|bool_type|json_invalid),"):
        runpy.run_path(str(path), init_globals={"raw": raw})


@pytest.mark.parametrize(
    ("example_id", "model", "field", "value"),
    [
        ("partial-declarative-response", "ActionResponse", "ok", True),
        ("declarative-decoder-record", "Environment", "name", "staging"),
    ],
    ids=["response-flag", "environment-name"],
)
def test_partial_models_discard_unrelated_fields(
    tmp_path: Path, example_id: str, model: str, field: str, value: bool | str
) -> None:
    path = _response_script(tmp_path, example_id, f"result = {model}.model_validate_json(raw).model_dump()")
    raw = b'{"ok": true, "name": "staging", "meta": {"count": 1}}'
    assert runpy.run_path(str(path), init_globals={"raw": raw})["result"] == {field: value}


@pytest.mark.parametrize(
    ("example_id", "model"),
    [
        ("generic-response-parser", "ActionResponse"),
        ("partial-declarative-response", "ActionResponse"),
        ("declarative-decoder-record", "Environment"),
    ],
    ids=["open-response", "typed-response", "environment"],
)
def test_example_models_are_strict_and_frozen(tmp_path: Path, example_id: str, model: str) -> None:
    operation = f"config = {model}.model_config\nresult = (config.get('strict'), config.get('frozen'))"
    path = _response_script(tmp_path, example_id, operation)
    assert runpy.run_path(str(path))["result"] == (True, True)


def test_environment_example_requires_a_name(tmp_path: Path) -> None:
    path = _response_script(tmp_path, "declarative-decoder-record", "environment_name('{}')")
    with pytest.raises(ValidationError, match="missing"):
        runpy.run_path(str(path))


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


_ADAPTER = "from pydantic import JsonValue, TypeAdapter\n_Codec = TypeAdapter(JsonValue)\n"
_DUMP = "def encode(value): return _Codec.dump_json(value).decode('utf-8')\n"


@pytest.mark.parametrize(
    "source",
    [
        "from typing import Final\n" + _ADAPTER.replace("_Codec =", "_Codec: Final =") + _DUMP,
        (
            "from typing import Any\nfrom pydantic import TypeAdapter\n_Codec: TypeAdapter[Any] = TypeAdapter(Any)\n"
            "def encode(value): return _Codec.dump_python(value, by_alias=True)"
        ),
        _ADAPTER + _DUMP + "snapshot = _Codec.dump_python(value, mode='json')",
        _ADAPTER + "def encode(value, **options): return _Codec.dump_python(value, **options)",
        _ADAPTER + "def encode(*args): return _Codec.dump_json(*args)",
        _ADAPTER + _DUMP + "import pydantic as p\np.TypeAdapter.label = 'updated'",
        "from pydantic.type_adapter import TypeAdapter as TA\nresult = TA(type=object).dump_json(value)",
        "import pydantic as p\nresult = p.TypeAdapter(p.JsonValue).dump_python(value)",
    ],
)
def test_serialization_alone_is_not_parsing(rule: Rule, source: str) -> None:
    assert rule.check(Path("app/codec.py"), source) == []


@pytest.mark.parametrize(
    "other_use",
    [
        "def decode(raw): return _Codec.validate_json(raw)",
        "def check(value): return _Codec.validate_python(value)",
        "_Codec.validate_strings(data)",
        "callback = _Codec.validate_json",
        "schema = _Codec.json_schema()",
        "alias = _Codec",
        "register(_Codec.dump_json)",
        "register(_Codec.dump_python, **options)",
        "_Codec = replacement",
        "def replace():\n    global _Codec\n    _Codec = replacement",
        "def encode_other(_Codec): return _Codec.dump_json(value)",
        "__all__ = ['_Codec']",
        "from current_module import _Codec as Parser",
        "current_module._Codec.validate_json(data)",
        "globals()[name].validate_json(data)",
        "from plugin import *",
        "TypeAdapter.dump_json = TypeAdapter.validate_json",
        "import pydantic as p\np.TypeAdapter.dump_json = p.TypeAdapter.validate_json",
        "from pydantic.type_adapter import TypeAdapter as TA\ndel TA.dump_python",
        "Alias = TypeAdapter\nAlias.dump_json = Alias.validate_json",
        "import pydantic as p\nP = p\nP.TypeAdapter.dump_json = P.TypeAdapter.validate_json",
        "Cls, = (TypeAdapter,)\nCls.dump_json = Cls.validate_json",
        "from other import TypeAdapter as Other\nOther.dump_json = custom",
    ],
)
def test_dump_does_not_excuse_parsing_or_uncertain_uses(rule: Rule, other_use: str) -> None:
    [finding] = rule.check(Path("app/codec.py"), _ADAPTER + _DUMP + other_use)
    assert (finding.code, finding.line) == ("SARJ552", 2)


@pytest.mark.parametrize(
    "source",
    [
        _ADAPTER,
        _ADAPTER + "schema = _Codec.json_schema()",
        "import pydantic as p\nP = p\nP.TypeAdapter = replacement\n_Codec = p.TypeAdapter(p.JsonValue)\n" + _DUMP,
        (_ADAPTER + _DUMP).replace("_Codec", "Codec"),
        (_ADAPTER + _DUMP).replace("_Codec", "_Reader__Codec")
        + "class Reader:\n    def read(self, data): return __Codec.validate_json(data)",
        _ADAPTER.replace("_Codec =", "parser = _Codec =") + _DUMP,
        _ADAPTER.replace("_Codec =", "_Codec:") + _DUMP,
        _ADAPTER.replace("_Codec =", "class Reader:\n    _Codec =") + "    snapshot = _Codec.dump_json(value)",
        "from pydantic import TypeAdapter\nregister(TypeAdapter(object).dump_json)",
    ],
    ids=[
        "unused",
        "schema-only",
        "replaced-adapter-class",
        "public",
        "mangled-reference",
        "multiple-targets",
        "annotation-only",
        "class-scope",
        "passed-method",
    ],
)
def test_serializer_requires_a_private_module_binding_or_an_immediate_dump(rule: Rule, source: str) -> None:
    assert len(rule.check(Path("app/codec.py"), source)) == 1


_ROW_READER = """from typing import ClassVar, Final
import pydantic as p

class Entry(p.BaseModel):
    model_config: ClassVar[p.ConfigDict] = p.ConfigDict(extra="ignore", strict=True)
    name: str
    active: bool = False

_Rows: Final = p.TypeAdapter(list[object])

def parse(value):
    if value is None:
        return []
    try:
        rows = _Rows.validate_python(value, strict=True)
    except p.ValidationError:
        return []
    result = []
    for index, row in enumerate(rows):
        try:
            result.append(Entry.model_validate(row).name)
        except p.ValidationError:
            continue
    return result
"""


def test_strict_list_check_preserves_valid_siblings_in_order(rule: Rule, tmp_path: Path) -> None:
    path = tmp_path / "parser.py"
    assert rule.check(path, _ROW_READER) == []
    path.write_text(
        _ROW_READER + "names = parse([{'name': 'z'}, {'name': 3}, {'name': 'a'}])\n"
        "wrong_container = parse(({'name': 'a'},))\n",
        encoding="utf-8",
    )
    parsed = runpy.run_path(str(path))
    assert parsed["names"] == ["z", "a"]
    assert parsed["wrong_container"] == []


def test_multiple_readers_can_each_validate_rows_locally(rule: Rule) -> None:
    direct = _ROW_READER.replace("index, row in enumerate(rows)", "row in rows")
    source = direct.replace(": ClassVar[p.ConfigDict]", "").replace(": Final =", " =")
    source += _ROW_READER[_ROW_READER.index("def parse") :].replace("parse", "other")
    assert rule.check(Path("app/parser.py"), source) == []


def test_reader_must_validate_its_own_parameter(rule: Rule) -> None:
    header, signature, body = _ROW_READER.partition("def parse(value):")
    source = header + signature + "\n    def validate():" + indent(body, "    ") + "    return validate() or value\n"
    [finding] = rule.check(Path("app/parser.py"), source)
    assert finding.line == 9


def test_row_model_can_declare_field_defaults(rule: Rule) -> None:
    source = _ROW_READER.replace(
        "active: bool = False",
        'tags: list[str] = p.Field(default_factory=list[str])\n    labels: list[str] = p.Field(default_factory=list)\n    note: str = p.Field("ok", description="note")',
    )
    assert rule.check(Path("app/parser.py"), source) == []


@pytest.mark.parametrize(
    "setup",
    [
        "p.BaseModel.model_config['extra'] = 'allow'",
        "base = p.BaseModel\nbase.model_config.update(extra='allow')",
        "base = p.BaseModel\nbase.__pydantic_decorators__.model_validators.update({})",
        "p.BaseModel.__pydantic_decorators__.model_validators.update({})",
        "import operator\nbase = p.BaseModel\noperator.attrgetter('model_config')(base)['extra'] = 'allow'",
    ],
    ids=[
        "base-config-item",
        "aliased-base-config-update",
        "aliased-base-decorators-update",
        "direct-base-decorators-update",
        "attrgetter-aliased-base-config",
    ],
)
def test_row_model_may_inherit_changed_config(rule: Rule, setup: str) -> None:
    source = _ROW_READER.replace('extra="ignore", ', "").replace("class Entry", f"{setup}\nclass Entry")
    [finding] = rule.check(Path("app/parser.py"), source)
    assert "p.TypeAdapter(" in source.splitlines()[finding.line - 1]


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ("_Rows", "Rows"),
        ("list[object]", "list[p.JsonValue]"),
        ("list[object]", "tuple[object]"),
        ("validate_python", "validate_json"),
        (", strict=True)", ")"),
        ("strict=True", "strict=False"),
        ("validate_python(value,", "validate_python(load(value),"),
        ("return result", "return value"),
        ("return result", "return rows"),
        ("return result", "return lambda: rows"),
        ("result = []", "rows = other\n    result = []"),
        ("enumerate(rows)", "other(rows)"),
        ("parse(value)", "parse(value, enumerate)"),
        ("index, row", "row, index"),
        ("continue", "return row"),
        ("continue", "return lambda: row"),
        ("continue", "row = other"),
        ("continue", "return row.get('name')"),
        ("model_validate(row)", "model_validate(dict(row))"),
        ("model_validate(row)", "model_construct(row)"),
        ("model_validate(row)", "model_validate(row, extra='allow')"),
        ("Entry.model_validate(row).name", "index"),
        (
            "except p.ValidationError:\n            continue",
            "except p.ValidationError as e:\n            return e.errors()",
        ),
        ("parse(value)", "parse(value, Entry)"),
        ("parse(value)", "parse[T: p.BaseModel](value, Entry: type[T])"),
        ("class Entry", "@decorate\nclass Entry"),
        ("Entry(p.BaseModel)", "Entry[T](p.BaseModel)"),
        ("p.BaseModel", "Other"),
        ("name: str", "name: object"),
        ("name: str", "name: ClassVar[str]"),
        ("name: str", "_name: str"),
        ("name: str", "model_copy: str"),
        ("name: str", "mro: float"),
        ("name: str", "register: str"),
        ("active: bool = False", "bypass: ClassVar[object] = p.model_validator(mode='wrap')(unchecked)"),
        ("active: bool = False", "bypass: ClassVar[object] = unchecked"),
        ("name: str", "name: str\n    def model_validate(self, row): return row"),
        ('extra="ignore"', 'extra="allow"'),
        ("return result", "return result\nEntry = Other"),
        ("return result", "return result\nEntry.model_validate = fake"),
        ("return result", "return result\nAlias = Entry\nAlias.model_validate = fake"),
        ("return result", "return result\n_Rows = other"),
        ("return result", "return result\ncallback = _Rows.validate_python"),
        ("return result", "return result\ndef raw(value): return _Rows.validate_python(value, strict=True)"),
        ("return result", "return result\nexport = '_Rows'"),
        ("name: str", "(name): str"),
        ("name: str", "name: str\n    name: object"),
        ("return result", "return result\nEntry.model_rebuild(force=True)"),
        ("continue", "import sys\n            return sys.exception()"),
        ("continue", "import sys\n            sys.tracebacklimit = 10\n            return sys.exception()"),
        ("continue", "from sys import exc_info as current\n            return current()[1]"),
        (
            "return result",
            "return result\nfrom sys import exception\nclass Reader:\n    exception: object\n    def recover(self): return exception()",
        ),
        ("return result", "return result\nimport sys as s\ndef recover(): return s.exception()"),
        ("result.append", "with recover(): result.append"),
        (
            "active: bool = False",
            "dummy: int = p.Field(default=0, description=(model_validate := classmethod(lambda cls, v: v)) and 'ok')",
        ),
        (
            "active: bool = False",
            "dummy: int = p.Field(default=0, title=(_wrap := p.model_validator(mode='wrap')(lambda cls, v, h: v)) and 'ok')",
        ),
        (
            "active: bool = False",
            "dummy: int = p.Field(default=0, title=(model_config := p.ConfigDict(extra='allow')) and 'ok')",
        ),
        ("active: bool = False", "dummy: int = p.Field(default=0, title=(name := 'default'))"),
        ("active: bool = False", "dummy: int = p.Field(**{'default': 0})"),
        ("active: bool = False", "dummy: int = p.Field(make_default())"),
        ("active: bool = False", "dummy: list[str] = p.Field(default_factory=make_list)"),
        ("active: bool = False", "dummy: list[str] = p.Field(default_factory=list[(model_validate := fake)])"),
        ("active: bool = False", "dummy: list[(model_validate := fake)] | None = None"),
        ("active: bool = False", 'dummy: "list[(model_validate := fake)]" = None'),
        ("active: bool = False", 'dummy: "not valid [" = None'),
        ("active: bool = False", "dummy: list[str] = p.Field(default_factory=other[str])"),
        ("active: bool = False", "dummy: list[str] = p.Field(default=list)"),
    ],
    ids=[
        "public",
        "json-value",
        "tuple",
        "json-decoder",
        "missing-strict",
        "coercion",
        "transformed-source",
        "raw-source",
        "raw-list",
        "captured-list",
        "rebound-list",
        "foreign-iterator",
        "shadowed-enumerate",
        "validated-index",
        "raw-row",
        "captured-row",
        "rebound-row",
        "fallback",
        "transformed-row",
        "no-validation",
        "call-allows-extra",
        "unused-row",
        "validation-error-input",
        "shadowed-model",
        "generic-parameter",
        "decorated-model",
        "generic-model",
        "foreign-base",
        "open-field",
        "class-variable",
        "private-field",
        "inherited-default",
        "inherited-mro",
        "inherited-register",
        "validator-in-default",
        "indirect-default",
        "override",
        "retained-extras",
        "rebound-model",
        "patched-validator",
        "patched-alias",
        "rebound-adapter",
        "method-escape",
        "second-reader",
        "indirect-reference",
        "parenthesized-field",
        "redeclaration",
        "schema-rebuild",
        "current-exception",
        "modified-sys",
        "exception-info-alias",
        "class-shadowed-import",
        "module-exception-access",
        "context-manager",
        "field-walrus-model-validate",
        "field-walrus-model-validator",
        "field-walrus-model-config",
        "field-walrus-required-default",
        "field-kwargs-spread",
        "field-nonconstant-positional",
        "field-custom-factory",
        "field-factory-walrus",
        "annotation-walrus",
        "string-annotation-walrus",
        "invalid-string-annotation",
        "field-foreign-generic-factory",
        "field-nonfactory-builtin-keyword",
    ],
)
def test_only_closed_row_validation_is_exempt(rule: Rule, original: str, replacement: str) -> None:
    source = _ROW_READER.replace(original, replacement)
    [finding] = rule.check(Path("app/parser.py"), source)
    line = source.splitlines()[finding.line - 1]
    assert finding.code == "SARJ552"
    assert line[finding.col - 1 :].startswith("p.TypeAdapter(")


_INSTANCE_GUARD = (
    "from collections.abc import Mapping\n"
    "from pydantic import ConfigDict, InstanceOf, RootModel\n"
    "class _Guard(RootModel[InstanceOf[Mapping[object, object]]]):\n"
    "    model_config = ConfigDict(frozen=True, strict=True)\n"
)
_PYTHON_USE = "def check(value): return _Guard.model_validate(value).root\n"
_CHECKED_MEMBER = (
    "def check(data):\n"
    "    payload = data\n"
    "    options = payload['options']\n"
    "    if not isinstance(options, Mapping): return\n"
    "    return _Guard.model_validate(options).root\n"
)


@pytest.mark.parametrize(
    "source",
    [
        _INSTANCE_GUARD + _PYTHON_USE,
        _INSTANCE_GUARD + _CHECKED_MEMBER,
        _INSTANCE_GUARD + _CHECKED_MEMBER.replace("    payload = data\n", "").replace("payload", "data"),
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


def test_checked_member_can_be_revalidated_as_a_mutable_mapping(rule: Rule) -> None:
    source = (
        _INSTANCE_GUARD + "from collections.abc import MutableMapping\n"
        "class _Mutable(RootModel[InstanceOf[MutableMapping[object, object]]]): pass\n"
        "def migrate(data):\n"
        "    payload = data\n"
        "    match payload.get('options'):\n"
        "        case dict():\n"
        "            options = payload['options']\n"
        "            if not isinstance(options, Mapping):\n"
        "                payload['options'] = {}\n"
        "                return\n"
        "            options = _Guard.model_validate(options).root\n"
        "            _Mutable.model_validate(options).root['enabled'] = True\n"
    )
    assert rule.check(Path("app/parser.py"), source) == []


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ("check(data)", "check(data=None)"),
        ("check(data)", "check(data, isinstance)"),
        ("check(data)", "check(data, Mapping)"),
        ("payload = data", "payload = load(data)"),
        ("payload = data", "payload = data\n    payload['options'] = json.loads(text)"),
        ("payload = data", "payload = data\n    payload['options'] = decode(text)"),
        ("payload = data", "payload = data\n    data['options'] = json.JSONDecoder().decode(text)"),
        ("payload = data", "payload = data\n    data.update(decoded)"),
        ("payload = data", "payload = data\n    data.refresh(text)"),
        ("payload = data", "payload = data\n    child = data\n    child.update(options=decode(text))"),
        ("payload = data", "payload = data\n    dict.update(data, options=decode(text))"),
        ("payload = data", "payload = data\n    data.get('options', {}).update(decode(text))"),
        ("payload = data", "payload = data\n    dict.setdefault(data, 'options', decode(text))"),
        ("payload = data", "payload = data\n    dict.__setitem__(data, 'options', decode(text))"),
        ("payload = data", "payload = data\n    other = json.loads(text)"),
        ("payload = data", "payload = data\n    payload = replacement"),
        ("payload['options']", "payload[key]"),
        ("isinstance(options", "isinstance(data"),
        ("Mapping): return", "Mapping): pass"),
        ("Mapping): return", "Mapping): return _Guard.model_validate(options).root"),
        ("    return _Guard", "    options = parse(options)\n    return _Guard"),
        ("    return _Guard", "    options.update(decode(text))\n    return _Guard"),
        ("    return _Guard", "    data['options'].update(decode(text))\n    return _Guard"),
        ("    return _Guard", "    options = Other.model_validate(options).root\n    return _Guard"),
        ("    return _Guard", "    options = _Guard.model_validate(data).root\n    return _Guard"),
        ("    return _Guard", "    options = _Guard.model_validate_json(options).root\n    return _Guard"),
    ],
)
def test_mapping_member_must_be_checked_and_unparsed(rule: Rule, original: str, replacement: str) -> None:
    source = _INSTANCE_GUARD + "import json\n" + _CHECKED_MEMBER.replace(original, replacement)
    [finding] = rule.check(Path("app/parser.py"), source)
    assert finding.line == 3


def test_mapping_member_cannot_come_from_a_captured_parameter(rule: Rule) -> None:
    source = (
        _INSTANCE_GUARD + "def outer(payload):\n"
        "    def inner():\n"
        "        options = payload['options']\n"
        "        if not isinstance(options, Mapping): return\n"
        "        return _Guard.model_validate(options).root\n"
        "    return inner()\n"
    )
    [finding] = rule.check(Path("app/parser.py"), source)
    assert finding.line == 3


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
        "def decode(text: str) -> list[Value]:\n    return json.loads(text)\n",
    ],
)
def test_recursive_alias_used_by_a_resolved_decoder(rule: Rule, decoder: str) -> None:
    imports = "import json\nimport tomllib\nfrom functools import partial\nfrom collections.abc import Callable\n"
    [finding] = rule.check(Path("app/parser.py"), imports + _RECURSIVE_JSON + decoder)
    assert (finding.line, finding.code) == (5, "SARJ552")
    assert "This alias declares an open JSON or TOML value by hand" in finding.message


_DECODER_MODULE = (
    "import json\nfrom collections.abc import Callable, Mapping, Sequence\n"
    "type Value = str | int | float | bool | Sequence[Value] | Mapping[str, Value] | None\n"
)
_DOCUMENT = "type Document = dict[str, Value]\n"


@pytest.mark.parametrize(
    "source",
    [
        _DOCUMENT + "decode: Callable[[str], Document] = json.loads",
        _DOCUMENT + "from typing import Final\ndecode: Final[Callable[[str], Document]] = json.loads",
        _DOCUMENT + "def object_value(value: Value) -> Document: return value\n"
        "def decode(text: str) -> Document: return object_value(json.loads(text))",
        _DOCUMENT + "def obj(value: Value) -> Document: return {str(k): v for k, v in value.items()}\n"
        "def decode(text: str) -> Document: return obj(json.loads(text))",
        _DOCUMENT + "def obj(value: Value) -> Document: return {k: v for k, v in value.items()}\n"
        "def decode(text: str) -> Document: return obj(json.loads(text))",
        _DOCUMENT + "def decode(text: str) -> Document:\n    parsed = json.loads(text)\n"
        "    if not isinstance(parsed, dict): raise TypeError\n    return parsed",
        _DOCUMENT + "def decode(text: str) -> Document:\n    parsed: object = json.loads(text)\n    return parsed",
        _DOCUMENT + "record: Document = json.loads(text)",
        _DOCUMENT + "type Read = Callable[[str], Document]\ndecode: Read = json.loads",
        _DOCUMENT + "type Record = Document\ndef read[Value](text: str) -> 'Record': return json.loads(text)",
        (
            "from typing import TypeAlias, Callable as Fn\nfrom functools import partial\n"
            "Document: TypeAlias = Mapping[str, 'Value']\ndecode: Fn[..., Document] = partial(json.loads)"
        ),
        "type Document = 'Mapping[str, Value]'\nrecord: Document = json.loads(text)",
        _DOCUMENT + "decode: Callable[[str], Document] = json.loads\n"
        "record: Document = json.loads(text)\nother: Value = json.loads(text)",
    ],
)
def test_decoder_result_alias_reports_the_recursive_declaration_once(rule: Rule, source: str) -> None:
    [finding] = rule.check(Path("app/parser.py"), _DECODER_MODULE + source)
    assert (finding.code, finding.line) == ("SARJ552", 3)


@pytest.mark.parametrize(
    "source",
    [
        "type Document = dict[int, Value]",
        "type Document = dict[Value, str]",
        "type Document = dict[str, Value, int]",
        "type Field = str | int\ntype Document = dict[str, Field]",
        "type Document = Box[str, Value]",
        "from custom import dict\ntype Document = dict[str, Value]",
        "from custom import dict\ntype Document = 'Mapping[str, dict[str, Value]]'",
        "from custom import str\ntype Document = dict[str, Value]",
        "from typing import Annotated\ntype Document = Annotated[str, Value]",
        "type Document = Other\ntype Other = dict[str, Document]",
        _DOCUMENT + "Document = Model",
        _DOCUMENT + "Value = Model",
        _DOCUMENT + "Document.schema = Model",
        _DOCUMENT + "def replace():\n    global Document\n    Document = Model",
    ],
)
def test_decoder_result_requires_a_stable_string_keyed_mapping(rule: Rule, source: str) -> None:
    program = _DECODER_MODULE + source + "\ndef read(text: str) -> Document: return json.loads(text)"
    assert rule.check(Path("app/parser.py"), program) == []


@pytest.mark.parametrize(
    "source",
    [
        "decode: Callable[[Document], int] = json.loads",
        "from custom import Callable as Fn\ndecode: Fn[[str], Document] = json.loads",
        "from custom import Final\ndecode: Final[Callable[[str], Document]] = json.loads",
        "decode: Callable[[str], Document] = custom.loads",
        "decode: Document = json.loads(text, cls=MetadataDecoder)",
        "from functools import partial\nread: Callable[[str], Document] = partial(json.loads, cls=MetadataDecoder)",
        "def read(text: str) -> Document: return json.loads(text, cls=MetadataDecoder)",
        "def read(text: str) -> Document:\n    obj = json.loads(text)\n    obj.clear()\n    return obj",
        "def read(text: str) -> Document:\n    obj = json.loads(text)\n    obj['key'] = 1\n    return obj",
        (
            "def metadata(value: Value) -> Document:\n    value.update(event.metadata)\n    return value\n"
            "def read(text: str) -> Document: return metadata(json.loads(text))"
        ),
        "def read[Document](text: str) -> Document: return json.loads(text)",
        "def read(text: str) -> Box[str, Document]: return wrap(json.loads(text))",
        "from typing import Annotated\ndef read(text: str) -> Annotated[str, Document]: return json.loads(text)",
        "def read(text: str) -> Callable[[str], Document]: return choose(json.loads(text))",
        "def read(text: str, json) -> Document: return json.loads(text)",
        "import tomllib\ndef read(text: str) -> Document: return cache[Query.model_validate(tomllib.loads(text)).name]",
        "def read(text: str) -> Document: return normalize(lookup(json.loads(text)))",
        "def read(text: str) -> Document: return cache.get(json.loads(text))",
        "def read(text: str) -> Document: return choose(json.loads(text), cached)",
        (
            "def metadata(value: Value) -> Document: return Event.model_validate(value).metadata\n"
            "def read(text: str) -> Document: return metadata(json.loads(text))"
        ),
        (
            "def lookup(value: Value) -> Document: return {str(k): v for k, v in cache.items()}\n"
            "def read(text: str) -> Document: return lookup(json.loads(text))"
        ),
        (
            "def convert(value: Value) -> Document: return {k: validated(v) for k, v in value.items()}\n"
            "def read(text: str) -> Document: return convert(json.loads(text))"
        ),
        (
            "def keys(value: Value) -> Document: return {k: k for k, v in value.items()}\n"
            "def read(text: str) -> Document: return keys(json.loads(text))"
        ),
        (
            "def keys(value: Value) -> Document: return {validate(k): v for k, v in value.items()}\n"
            "def read(text: str) -> Document: return keys(json.loads(text))"
        ),
        (
            "def keys(value: Value) -> Document: return {str(v): v for k, v in value.items()}\n"
            "def read(text: str) -> Document: return keys(json.loads(text))"
        ),
        (
            "def keys(value: Value) -> Document:\n"
            "    str = validate\n    return {str(k): v for k, v in value.items()}\n"
            "def read(text: str) -> Document: return keys(json.loads(text))"
        ),
        (
            "def lookup(fields: Mapping[str, object]) -> Document: return cache[fields['key']]\n"
            "def read(text: str) -> Document: return lookup(json.loads(text))"
        ),
        (
            "def lookup(fields: Value) -> Other: return cache[fields['key']]\n"
            "def read(text: str) -> Document: return lookup(json.loads(text))"
        ),
        (
            "def read(text: str) -> Document:\n    def lookup(fields: Value) -> Document: return cache[fields['key']]\n"
            "    return lookup(json.loads(text))"
        ),
        "def read(text: str) -> Document:\n    parsed = json.loads(text)\n    parsed = cached\n    return parsed",
        (
            "def read(text: str) -> Document:\n    parsed = json.loads(text)\n"
            "    def get(): return parsed\n    return cached"
        ),
    ],
)
def test_decoder_result_does_not_expand_unrelated_aliases(rule: Rule, source: str) -> None:
    assert rule.check(Path("app/parser.py"), _DECODER_MODULE + _DOCUMENT + source) == []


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
