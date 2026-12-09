from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language, SourceCatalog
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, check_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._first_party import FirstPartyFacts
from sarj_python_lint.rules._local_source import LOCAL_SOURCE_CACHE_LIMIT, unshadowed_import_namespace
from sarj_python_lint.rules.prefer_precise_object_contract import PreferPreciseObjectContract
from sarj_python_lint.rules.require_pydantic_for_mapping_shape import (
    MappingShapeFacts,
    RequirePydanticForMappingShape,
)


if TYPE_CHECKING:
    import ast
    from collections.abc import Callable


@dataclass(slots=True)
class _CallbackState:
    visits: int = 0


def _check(source: str, path: str = "app/claims.py"):
    return RequirePydanticForMappingShape().check(Path(path), dedent(source))


def test_documented_examples() -> None:
    verify_native_rule(RequirePydanticForMappingShape, analyze)


def test_public_oidc_example_reports_errors() -> None:
    spec = RequirePydanticForMappingShape.native_spec()
    assert spec is not None
    example = spec.examples["oidc-claims-mapping"]
    findings = _check(example.focus_source)
    assert example.public
    assert [(finding.severity, finding.message) for finding in findings] == [
        (Severity.ERROR, "Parse this decoded record once with a named Pydantic model before reading its fields."),
        (Severity.ERROR, "Parse this decoded record once with a named Pydantic model before reading its fields."),
    ]


@pytest.mark.parametrize(
    ("setup", "usage", "severities"),
    [
        ("payload = decode(text)", "payload.get('name'), payload.get('attempts')", [Severity.ERROR, Severity.ERROR]),
        ("payload = decode(text)", "payload.get('name'), payload.get('name')", [Severity.WARNING]),
        ("payload = decode(text)", "payload.get('name'), payload.get('attempts'), payload", [Severity.WARNING] * 2),
        (
            "payload = decode(text)",
            "payload.get('name'), payload.get('attempts'), payload.get(key)",
            [Severity.WARNING] * 2,
        ),
        (
            "payload: dict[str, object] = decode(text, object_hook=normalize)",
            "payload.get('name'), payload.get('attempts')",
            [Severity.WARNING] * 2,
        ),
        ("payload: dict[str, object] = raw", "payload.get('name'), payload.get('attempts')", [Severity.WARNING] * 2),
    ],
)
def test_decoded_record_severity(setup: str, usage: str, severities: list[Severity]) -> None:
    source = f"""
        from json import loads as decode

        def fields(text: str, raw: dict[str, object], key: str, normalize):
            {setup}
            return {usage}
    """
    assert [finding.severity for finding in _check(source)] == severities


def test_local_decoder_module_stays_at_warning(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "json.py").touch()
    findings = _check(
        """
        from json import loads

        def fields(text: str):
            payload = loads(text)
            return payload.get("name"), payload.get("attempts")
        """,
        str(tmp_path / "app.py"),
    )
    assert [finding.severity for finding in findings] == [Severity.WARNING, Severity.WARNING]


def test_per_key_validation_is_grouped_by_mapping_binding() -> None:
    findings = _check("""
        from json import dumps as encode
        from pydantic import RootModel

        def decode(raw: dict[str, object], other: dict[str, object]):
            return (
                RootModel[bool].model_validate_json(encode(raw["flag"])).root,
                RootModel[int].model_validate(raw["count"]).root,
                RootModel[str].model_validate(raw.get("name")).root,
                RootModel[str].model_validate(other["name"]).root,
            )
    """)
    assert [finding.line for finding in findings] == [7, 8, 9]


def test_json_schema_callback_can_inspect_generated_properties() -> None:
    assert (
        _check("""
        from pydantic import BaseModel, ConfigDict, JsonValue

        def require_fields(schema: dict[str, JsonValue]) -> None:
            if isinstance(properties := schema.get("properties"), dict):
                schema["required"] = list(properties)

        class Claim(BaseModel):
            model_config = ConfigDict(json_schema_extra=require_fields)
            limit: int
    """)
        == []
    )


def test_assertion_only_helper_can_inspect_tool_arguments() -> None:
    assert (
        _check(
            """
        def names_time(arguments: dict[str, object]) -> bool:
            return arguments.get("requested_time") is not None or arguments.get("delay_minutes") is not None

        def test_scheduling(arguments: dict[str, object]) -> None:
            assert names_time(arguments)
        """,
            path="tests/test_scheduling.py",
        )
        == []
    )


@pytest.mark.parametrize(("children", "expected"), [("node.values()", 0), ("other.values()", 2)])
def test_open_schema_walk_requires_recursion_over_the_same_values(children: str, expected: int) -> None:
    source = f"""
        from pydantic import JsonValue

        other: dict[str, JsonValue] = {{}}

        def has_keyed_map(node: JsonValue) -> bool:
            match node:
                case dict():
                    if isinstance(node.get("additionalProperties"), dict) and not node.get("properties"):
                        return True
                    return any(has_keyed_map(child) for child in {children})
                case list():
                    return any(has_keyed_map(child) for child in node)
                case _:
                    return False
    """
    assert len(_check(source)) == expected


def test_raw_adapter_can_preserve_a_legacy_payload() -> None:
    assert (
        _check("""
        def backfill(data: object, snapshot_key: str) -> object:
            if not isinstance(data, dict) or data.get("voice_id"):
                return data
            voice_id = legacy_voice_id(data.get(snapshot_key))
            if voice_id is None:
                return data
            return {**data, "voice_id": voice_id}
    """)
        == []
    )


@pytest.mark.parametrize(
    "body",
    [
        "return isinstance(raw.get('flag'), bool)",
        "return isinstance(raw['flag'], bool)",
        "return raw.get('kind') == 'event'",
        "return raw.get('kind') in {'event', 'request'}",
        "return type(raw.get('flag')) is bool",
        "if not isinstance(raw['owner'], str) or not raw['owner']:\n    return False",
        "if raw.get('flag'):\n    return True",
        "return True if raw.get('flag') else False",
        "assert not raw.get('flag')",
        "value = raw.get('flag')\nreturn isinstance(value, bool)",
        "value = raw['kind']\nalias = value\nreturn alias == 'event'",
        "alias = raw\nreturn isinstance(alias.get('flag'), bool)",
        "alias: dict[str, object] = raw\nreturn isinstance(alias['flag'], bool)",
        "return isinstance((value := raw.get('flag')), bool)",
        "match raw.get('value'):\n    case str(value):\n        return value",
        "match raw.get('value'):\n    case {'nested': int()}:\n        return True",
        "match raw.get('value'):\n    case 'x' | 'y':\n        return True",
        "match raw.get('value'):\n    case [int(), int()]:\n        return True",
        "match claim, raw.get('factor_age'):\n    case 'factor', [int(), int(age)] if not isinstance(age, bool):\n        return age >= 0\n    case _:\n        return False",
    ],
)
def test_detects_field_shape_and_discriminator_probes(body: str) -> None:
    source = "def verified(raw: dict[str, object], claim=None):\n" + "\n".join(
        "    " + line for line in body.splitlines()
    )
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].severity is Severity.WARNING


@pytest.mark.parametrize(
    ("prefix", "annotation"),
    [
        ("", "'dict[str, object]'"),
        ("from typing import Any", "dict[str, Any]"),
        ("from typing import Any as Unknown", "dict[str, Unknown]"),
        ("from pydantic import JsonValue", "dict[str, JsonValue]"),
        ("from collections.abc import Mapping", "Mapping[str, object]"),
        ("import collections.abc as abc", "abc.Mapping[str, object]"),
        ("from typing import Dict", "Dict[str, object]"),
        ("from typing import Annotated", "Annotated[dict[str, object], 'raw']"),
        ("from typing import Optional", "Optional[dict[str, object]]"),
        ("", "dict[str, object] | None"),
        ("type Raw = dict[str, object]", "Raw"),
        ("from typing import TypeAlias\nRaw: TypeAlias = dict[str, object]", "Raw"),
        ("type Value = object\ntype Raw = dict[str, Value]", "Raw"),
    ],
)
def test_resolves_opaque_mapping_annotations(prefix: str, annotation: str) -> None:
    assert len(_check(f"{prefix}\ndef verified(raw: {annotation}):\n    return isinstance(raw.get('flag'), bool)")) == 1


@pytest.mark.parametrize(
    "source",
    [
        "def f(raw: dict[str, object]):\n    return consume(raw)",
        "def f(raw: dict[str, object], key: str):\n    return isinstance(raw.get(key), bool)",
        "def f(raw: dict[str, bool]):\n    return isinstance(raw.get('flag'), bool)",
        "def f(raw: dict[str, str | int]):\n    return raw.get('kind') == 'event'",
        "def f(raw: dict[object, object]):\n    return isinstance(raw.get('flag'), bool)",
        "def f(raw: dict[str, list[object]]):\n    return isinstance(raw.get('flag'), list)",
        "def f(raw):\n    return isinstance(raw.get('flag'), bool)",
        "def f(value: object):\n    return isinstance(value, bool)",
        "def f(raw: dict[str, object]):\n    raw = other\n    return isinstance(raw.get('flag'), bool)",
        "from pydantic import JsonValue\ndef f(raw: JsonValue):\n    value = raw['flag']\n    value = other\n    return isinstance(value, bool)",
        "from pydantic import JsonValue\ndef f(raw: JsonValue):\n    return isinstance(transform(raw['flag']), bool)",
        "from pydantic import JsonValue\ndef f(raw: JsonValue):\n    match raw['flag']:\n        case value:\n            return value",
        "from pydantic import JsonValue\ndef f(raw: JsonValue, claim):\n    match claim, raw['flag']:\n        case 'known', value:\n            return value",
        "class dict: pass\ndef f(raw: dict[str, object]):\n    return isinstance(raw.get('flag'), bool)",
        "class object: pass\ndef f(raw: dict[str, object]):\n    return isinstance(raw.get('flag'), bool)",
        "from pydantic import JsonValue\ndef f(raw: JsonValue, isinstance):\n    return isinstance(raw['flag'], bool)",
        "def f(raw: dict[str, object], str):\n    return isinstance(raw['flag'], str)",
        "from custom import Mapping\ndef f(raw: Mapping[str, object]):\n    return isinstance(raw.get('flag'), bool)",
        "from typing import Any\ndef f(raw: dict[str, Any], Any):\n    return isinstance(raw.get('flag'), bool)",
        "type Raw = dict[str, object]\nRaw = Custom\ndef f(raw: Raw):\n    return isinstance(raw.get('flag'), bool)",
        "type Raw = Raw\ndef f(raw: Raw):\n    return isinstance(raw.get('flag'), bool)",
        "def f(raw: dict[str, object]):\n    raw['flag'] = True",
        "# isinstance(raw.get('flag'), bool)\ntext = 'dict[str, object]'",
    ],
)
def test_preserves_non_parsing_and_ambiguous_cases(source: str) -> None:
    assert _check(source) == []


def test_locals_aliases_and_repeated_uses_report_original_read_once() -> None:
    findings = _check("""
        def f(data):
            raw: dict[str, object] = data
            alias = raw
            value = alias.get('flag')
            if isinstance(value, bool):
                return value is True
            return value is None
    """)
    assert len(findings) == 1
    assert findings[0].line == 5


@pytest.mark.parametrize("mode", ["before", "wrap"])
@pytest.mark.parametrize("decorator", ["field_validator", "model_validator"])
@pytest.mark.parametrize("module", ["pydantic", "pydantic.functional_validators"])
def test_pydantic_raw_validator_boundary_is_preserved(mode: str, decorator: str, module: str) -> None:
    source = f"""
        from pydantic import BaseModel
        from {module} import {decorator}
        class Model(BaseModel):
            value: str
            @{decorator}(mode='{mode}')
            @classmethod
            def normalize(cls, raw: dict[str, object]):
                return raw.get('kind') == 'event'
    """
    assert _check(source) == []


@pytest.mark.parametrize("module", ["pydantic", "pydantic.types"])
@pytest.mark.parametrize(
    "registration", ["Discriminator(choose)", "Discriminator(discriminator=choose)", "Discriminator(alias)"]
)
def test_callable_discriminator_raw_boundary_is_preserved(module: str, registration: str) -> None:
    assert (
        _check(f"""
        from {module} import Discriminator
        def choose(raw: dict[str, object]):
            if raw.get('kind') == 'event':
                return 'event'
            return None
        alias = choose
        discriminator = {registration}
    """)
        == []
    )


def test_same_named_non_pydantic_decorator_does_not_hide_probe() -> None:
    assert (
        len(
            _check("""
        from custom import model_validator
        @model_validator(mode='before')
        def f(raw: dict[str, object]):
            return isinstance(raw.get('flag'), bool)
    """)
        )
        == 1
    )


@pytest.mark.parametrize("module", ["pydantic", "pydantic.functional_validators", "custom"])
@pytest.mark.parametrize("metadata", ["BeforeValidator", "WrapValidator"])
@pytest.mark.parametrize("registration", ["Validator(normalize)", "Validator(func=normalize)", "Validator(alias)"])
def test_raw_metadata_callbacks_are_recognized_by_origin(module: str, metadata: str, registration: str) -> None:
    signature = ", handler" if metadata == "WrapValidator" else ""
    result = "handler(value)" if metadata == "WrapValidator" else "value"
    source = f"""
        from typing import Annotated
        from {module} import {metadata} as Validator
        def normalize(raw: dict[str, object]{signature}):
            value = raw.get('name')
            if isinstance(value, str):
                return {result}
            raise ValueError('name is required')
        alias = normalize
        Name = Annotated[str, {registration}]
    """
    assert len(_check(source)) == (1 if module == "custom" else 0)


_CALLABLE_CLASS = """
from pydantic import Discriminator
class Choose:
    __name__ = 'choose'
    def __call__(self, raw: dict[str, object]):
        value = raw.get('kind')
        return value if isinstance(value, str) else None
choose = Choose()
alias = choose
"""


@pytest.mark.parametrize(
    "argument", ["Choose()", "choose", "alias", "choose.__call__", "alias.__call__", "Choose().__call__"]
)
def test_registered_local_callable_discriminator_owns_its_raw_input(argument: str) -> None:
    assert _check(_CALLABLE_CLASS + f"discriminator = Discriminator({argument})") == []


@pytest.mark.parametrize(
    "change",
    [
        "class Choose:",
        "class Choose(External):",
        "class Choose(metaclass=External):",
        "@external\nclass Choose:",
        "class Choose:\n    def __init__(self): pass",
        "class Choose:\n    def __new__(cls): return other",
        "class Choose:\n    def __getattribute__(self, name): return other",
        "class Choose:\n    __call__ = other",
        "class Choose:\n    __init__ = None",
        "class Choose:\n    __slots__ = '__call__'",
    ],
)
def test_ambiguous_callable_class_ownership_does_not_hide_probe(change: str) -> None:
    source = _CALLABLE_CLASS.replace("class Choose:", change)
    if change == "class Choose:":
        source = source.replace("    def __call__", "    @external\n    def __call__")
    assert len(_check(source + "discriminator = Discriminator(choose)")) == 1


@pytest.mark.parametrize(
    "change",
    [
        "Choose = External",
        "Choose.__call__ = other",
        "choose = external",
        "choose.__call__ = other",
        "from elsewhere import Choose",
        "from elsewhere import choose",
    ],
)
def test_rebound_or_directly_mutated_callable_contracts_do_not_hide_probe(change: str) -> None:
    assert len(_check(_CALLABLE_CLASS + change + "\ndiscriminator = Discriminator(choose)")) == 1


def test_same_named_discriminator_and_unregistered_callable_stay_reportable() -> None:
    assert len(_check(_CALLABLE_CLASS)) == 1
    assert (
        len(_check(_CALLABLE_CLASS.replace("from pydantic", "from custom") + "discriminator = Discriminator(choose)"))
        == 1
    )


def test_authored_tests_are_checked_and_exact_suppression_is_honored() -> None:
    source = "def f(raw: dict[str, object]):\n    return isinstance(raw.get('flag'), bool)"
    assert len(_check(source, "tests/test_claims.py")) == 1
    assert _check(f"{source}  # sarj-noqa: SARJ521 -- callback compatibility") == []
    assert len(_check(f"{source}  # sarj-noqa: SARJ411 -- unrelated")) == 1


@pytest.mark.parametrize("assertion", ["assert raw['version'] == 1", "assert isinstance(raw.get('version'), int)"])
def test_asserted_test_oracles_do_not_require_an_input_parser(assertion: str) -> None:
    source = f"def test_result(raw: dict[str, object]):\n    {assertion}"
    assert _check(source, "tests/test_claims.py") == []
    assert len(_check(source)) == 1


def test_vendor_and_generated_sources_are_skipped() -> None:
    source = "def f(raw: dict[str, object]):\n    return isinstance(raw.get('flag'), bool)"
    assert _check(source, "vendor/claims.py") == []
    assert _check(f"# @generated\n{source}") == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "from functools import partial\nfrom typing import Annotated\nfrom pydantic import BaseModel, BeforeValidator, ValidationError\ndef normalize(raw: dict[str, object], *, prefix: str) -> str:\n    value = raw.get('name')\n    if isinstance(value, str):\n        return prefix + value.strip()\n    raise ValueError('string name required')\nName = Annotated[str, BeforeValidator(partial(normalize, prefix='x:'))]\n\nclass Model(BaseModel):\n    name: Name\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == 'x:Ada'\ntry:\n    Model.model_validate({'name': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="before-validator-partial-keyword-adapter",
        ),
        pytest.param(
            "from functools import partial\nfrom typing import Annotated\nfrom pydantic import BaseModel, WrapValidator, ValidationError\ndef normalize(raw: dict[str, object], handler, *, prefix: str) -> str:\n    value = raw.get('name')\n    if isinstance(value, str):\n        return handler(prefix + value.strip())\n    raise ValueError('string name required')\nName = Annotated[str, WrapValidator(partial(normalize, prefix='x:'))]\n\nclass Model(BaseModel):\n    name: Name\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == 'x:Ada'\ntry:\n    Model.model_validate({'name': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="wrap-validator-partial-keyword-adapter",
        ),
        pytest.param(
            "from functools import partial as bind\nfrom typing import Annotated\nfrom pydantic import BaseModel, BeforeValidator, ValidationError\ndef normalize(raw: dict[str, object], *, prefix: str, strip: bool) -> str:\n    value = raw.get('name')\n    if isinstance(value, str):\n        return prefix + (value.strip() if strip else value)\n    raise ValueError('string name required')\nfirst = bind(normalize, prefix='x:')\nconfigured = bind(first, strip=True)\nName = Annotated[str, BeforeValidator(configured)]\n\nclass Model(BaseModel):\n    name: Name\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == 'x:Ada'\ntry:\n    Model.model_validate({'name': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="stable-nested-partial-alias-before-adapter",
        ),
        pytest.param(
            "from typing import Final, Literal\nfrom pydantic import BaseModel, ValidationError, model_validator\nMODE: Final[Literal['before']] = 'before'\nclass Model(BaseModel):\n    name: str\n    @model_validator(mode=MODE)\n    @classmethod\n    def normalize(cls, raw: dict[str, object]):\n        value = raw.get('name')\n        if isinstance(value, str):\n            return {'name': value.strip()}\n        raise ValueError('string name required')\nassert Model.model_validate({'name': ' Ada '}).name == 'Ada'\ntry:\n    Model.model_validate({'name': 3})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="module-final-literal-model-before-mode",
        ),
        pytest.param(
            "from typing import ClassVar, Literal\nfrom pydantic import BaseModel, ValidationError, model_validator\nclass Model(BaseModel):\n    MODE: ClassVar[Literal['wrap']] = 'wrap'\n    name: str\n    @model_validator(mode=MODE)\n    @classmethod\n    def normalize(cls, raw: dict[str, object], handler):\n        value = raw.get('name')\n        if isinstance(value, str):\n            return handler({'name': value.strip()})\n        raise ValueError('string name required')\nassert Model.model_validate({'name': ' Ada '}).name == 'Ada'\ntry:\n    Model.model_validate({'name': 3})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="class-local-literal-model-wrap-mode",
        ),
        pytest.param(
            "from pydantic import BaseModel, ValidationError, field_validator\nBEFORE = 'before'\nMODE = BEFORE\nclass Model(BaseModel):\n    name: str\n    @field_validator('name', mode=MODE)\n    @classmethod\n    def normalize(cls, raw: dict[str, object]):\n        value = raw.get('name')\n        if isinstance(value, str):\n            return value.strip()\n        raise ValueError('string name required')\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == 'Ada'\ntry:\n    Model.model_validate({'name': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="stable-mode-alias-chain-field-before",
        ),
        pytest.param(
            "from typing import Final, Literal\nfrom pydantic import BaseModel, ValidationError, field_validator\nMODE: Final[Literal['after']] = 'after'\nclass Model(BaseModel):\n    data: dict[str, object]\n    @field_validator('data', mode=MODE)\n    @classmethod\n    def verify(cls, raw: dict[str, object]):\n        value = raw.get('name')\n        if isinstance(value, str):\n            return raw\n        raise ValueError('string name required')\nassert Model.model_validate({'data': {'name': 'Ada'}}).data == {'name': 'Ada'}\ntry:\n    Model.model_validate({'data': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            1,
            id="after-mode-constant-remains-shape-candidate",
        ),
        pytest.param(
            "from typing import Annotated\nfrom pydantic import BaseModel, BeforeValidator, ValidationError\nclass Normalizer:\n    def convert(self, raw: dict[str, object]) -> str:\n        value = raw.get('name')\n        if isinstance(value, str):\n            return 'x:' + value.strip()\n        raise ValueError('string name required')\nnormalizer = Normalizer()\nName = Annotated[str, BeforeValidator(normalizer.convert)]\n\nclass Model(BaseModel):\n    name: Name\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == 'x:Ada'\ntry:\n    Model.model_validate({'name': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="registered-bound-instance-before-method",
        ),
        pytest.param(
            "from typing import Annotated\nfrom pydantic import BaseModel, BeforeValidator, ValidationError\nclass Normalizer:\n    @staticmethod\n    def convert(raw: dict[str, object]) -> str:\n        value = raw.get('name')\n        if isinstance(value, str):\n            return 'x:' + value.strip()\n        raise ValueError('string name required')\nName = Annotated[str, BeforeValidator(Normalizer.convert)]\n\nclass Model(BaseModel):\n    name: Name\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == 'x:Ada'\ntry:\n    Model.model_validate({'name': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="registered-static-before-method",
        ),
        pytest.param(
            "from typing import Annotated\nfrom pydantic import BaseModel, BeforeValidator, ValidationError\nclass Normalizer:\n    @classmethod\n    def convert(cls, raw: dict[str, object]) -> str:\n        value = raw.get('name')\n        if isinstance(value, str):\n            return 'x:' + value.strip()\n        raise ValueError('string name required')\nName = Annotated[str, BeforeValidator(Normalizer.convert)]\n\nclass Model(BaseModel):\n    name: Name\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == 'x:Ada'\ntry:\n    Model.model_validate({'name': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="registered-class-before-method",
        ),
        pytest.param(
            "from typing import Annotated, final\nfrom pydantic import BaseModel, BeforeValidator, ValidationError\n@final\nclass Normalizer:\n    def __call__(self, raw: dict[str, object]) -> str:\n        value = raw.get('name')\n        if isinstance(value, str):\n            return 'x:' + value.strip()\n        raise ValueError('string name required')\nName = Annotated[str, BeforeValidator(Normalizer())]\n\nclass Model(BaseModel):\n    name: Name\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == 'x:Ada'\ntry:\n    Model.model_validate({'name': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="typing-final-callable-before-instance",
        ),
        pytest.param(
            "from typing import Annotated\nfrom pydantic import BaseModel, BeforeValidator, ValidationError\nclass Normalizer:\n    __slots__ = ()\n    def __call__(self, raw: dict[str, object]) -> str:\n        value = raw.get('name')\n        if isinstance(value, str):\n            return 'x:' + value.strip()\n        raise ValueError('string name required')\nName = Annotated[str, BeforeValidator(Normalizer())]\n\nclass Model(BaseModel):\n    name: Name\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == 'x:Ada'\ntry:\n    Model.model_validate({'name': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            0,
            id="empty-slots-callable-before-instance",
        ),
        pytest.param(
            "from collections.abc import Callable\nfrom pydantic import BaseModel, model_validator\nhandlers: list[Callable[[dict[str, object]], bool]] = []\nclass Model(BaseModel):\n    name: str\n    @model_validator(mode='before')\n    @classmethod\n    def normalize(cls, raw: dict[str, object]):\n        def is_named(candidate: dict[str, object]) -> bool:\n            return isinstance(candidate.get('name'), str)\n        handlers.append(is_named)\n        return raw\nassert Model.model_validate({'name': 'Ada'}).name == 'Ada'\nassert handlers[0]({'name': 'Ada'}) is True\nassert handlers[0]({'name': 3}) is False\n",
            1,
            id="escaped-nested-helper-does-not-inherit-raw-ownership",
        ),
        pytest.param(
            "from functools import partial\nfrom typing import Annotated\nfrom pydantic import BaseModel, BeforeValidator\ncalls = []\ndef normalize(raw: dict[str, object], *, prefix: str) -> str:\n    calls.append('called')\n    value = raw.get('name')\n    if isinstance(value, str):\n        return prefix + value.strip()\n    raise ValueError('string name required')\ndef partial(function, **kwargs):\n    return lambda raw: raw\nName = Annotated[dict[str, object], BeforeValidator(partial(normalize, prefix='x:'))]\nclass Model(BaseModel):\n    name: Name\nassert Model.model_validate({'name': {'name': ' Ada '}}).name == {'name': ' Ada '}\nassert calls == []\n",
            1,
            id="shadowed-partial-does-not-prove-callback-ownership",
        ),
        pytest.param(
            "from typing import ClassVar, Literal\nfrom pydantic import BaseModel, ValidationError, field_validator\nMODE = 'before'\nclass Model(BaseModel):\n    MODE: ClassVar[Literal['after']] = 'after'\n    data: dict[str, object]\n    @field_validator('data', mode=MODE)\n    @classmethod\n    def verify(cls, raw: dict[str, object]):\n        value = raw.get('name')\n        if isinstance(value, str):\n            return raw\n        raise ValueError('string name required')\nassert Model.model_validate({'data': {'name': 'Ada'}}).data == {'name': 'Ada'}\ntry:\n    Model.model_validate({'data': {'name': 3}})\nexcept ValidationError:\n    pass\nelse:\n    raise AssertionError('non-string name must be rejected')\n",
            1,
            id="class-mode-shadow-does-not-inherit-global-before",
        ),
    ],
)
def test_registered_raw_callback_ownership_and_lexical_decoys(source: str, expected: int) -> None:
    assert len(_check(source)) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('def f[object](raw: dict[str, object]):\n    return isinstance(raw.get("flag"), bool)\n', 0),
        (
            'class Service[object]:\n    def f(self, raw: dict[str, object]):\n        return isinstance(raw.get("flag"), bool)\n',
            0,
        ),
        ('def f[str](raw: dict[str, object]):\n    return isinstance(raw.get("flag"), bool)\n', 0),
        ('from typing import Any\ndef f[Any](raw: dict[str, Any]):\n    return isinstance(raw.get("flag"), bool)\n', 0),
        (
            'def outer[object]():\n    def f(raw: dict[str, object]):\n        return isinstance(raw.get("flag"), bool)\n    return f\n',
            0,
        ),
        ('type Raw = dict[str, object]\ndef f[Raw](raw: Raw):\n    return isinstance(raw.get("flag"), bool)\n', 0),
        ('def f[T](raw: dict[str, object]):\n    return isinstance(raw.get("flag"), bool)\n', 1),
        (
            'from typing import Annotated\ndef f[Any](raw: Annotated[dict[str, object], Any]):\n    return isinstance(raw.get("flag"), bool)\n',
            1,
        ),
        (
            'from typing import Annotated, Any\ndef f[object](raw: Annotated[dict[str, Any], object]):\n    return isinstance(raw.get("flag"), bool)\n',
            1,
        ),
        (
            'def f[object](raw: dict[str, object]):\n    return isinstance(raw.get("flag"), bool)\ndef g(raw: dict[str, object]):\n    return isinstance(raw.get("flag"), bool)\n',
            1,
        ),
        (
            'def outer(raw: dict[str, object]):\n    def inner[isinstance](value=isinstance(raw.get("flag"), bool)):\n        return value\n    return inner\n',
            1,
        ),
        (
            'from pydantic import BaseModel, model_validator\nclass Model(BaseModel):\n    @model_validator(mode="before")\n    @classmethod\n    def normalize[model_validator](cls, raw: dict[str, object]):\n        return raw if isinstance(raw.get("flag"), bool) else {}\n',
            0,
        ),
    ],
)
def test_generic_type_parameters_preserve_lexical_annotation_and_runtime_origins(source: str, expected: int) -> None:
    assert len(_check(source)) == expected


@pytest.mark.parametrize("escape", ["return helper", "handlers.append(helper)", "alias = helper\n    return alias"])
def test_nested_helpers_require_nonescaping_adapter_ownership(escape: str) -> None:
    source = """
from pydantic import BeforeValidator
handlers = []
def normalize(raw: dict[str, object]):
    def helper(candidate: dict[str, object]):
        return isinstance(candidate.get('flag'), bool)
    ESCAPE
adapter = BeforeValidator(normalize)
""".replace("ESCAPE", escape)
    assert len(_check(source)) == 1


def test_local_helper_called_only_inside_raw_adapter_inherits_ownership() -> None:
    assert (
        _check("""
from pydantic import BeforeValidator
def normalize(raw: dict[str, object]):
    def helper(candidate: dict[str, object]):
        return isinstance(candidate.get('flag'), bool)
    return helper(raw)
adapter = BeforeValidator(normalize)
""")
        == []
    )


@pytest.mark.parametrize(
    "registration",
    [
        "partial(normalize, raw={})",
        "partial(normalize, {}, strip=True)",
        "partial(normalize, **configuration)",
    ],
)
def test_partial_cannot_bind_or_obscure_the_raw_parameter(registration: str) -> None:
    source = f"""
from functools import partial
from pydantic import BeforeValidator
configuration = {{'strip': True}}
def normalize(raw: dict[str, object], *, strip: bool):
    return isinstance(raw.get('flag'), bool)
adapter = BeforeValidator({registration})
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "change", ["Normalizer.convert = unknown", "instance.convert = unknown", "Normalizer = unknown"]
)
def test_registered_method_mutation_invalidates_callback_ownership(change: str) -> None:
    source = f"""
from pydantic import BeforeValidator
class Normalizer:
    def convert(self, raw: dict[str, object]):
        return isinstance(raw.get('flag'), bool)
instance = Normalizer()
{change}
adapter = BeforeValidator(instance.convert)
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "declaration", ["class Normalizer:\n    MODE = 'after'", "MODE = 'before'\nMODE = 'after'\nclass Normalizer:"]
)
def test_ambiguous_and_shadowed_modes_do_not_create_raw_ownership(declaration: str) -> None:
    source = f"""
from pydantic import field_validator
MODE = 'before'
{declaration}
    @field_validator('data', mode=MODE)
    @classmethod
    def normalize(cls, raw: dict[str, object]):
        return isinstance(raw.get('flag'), bool)
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize("shadow", ["convert = None", "convert: object = None"])
def test_class_body_cannot_overwrite_a_registered_method(shadow: str) -> None:
    assert (
        len(
            _check(f"""
from pydantic import BeforeValidator
class Normalizer:
    def convert(self, raw: dict[str, object]):
        return isinstance(raw.get('flag'), bool)
    {shadow}
instance = Normalizer()
adapter = BeforeValidator(instance.convert)
""")
        )
        == 1
    )


def test_partial_requires_an_unbound_positional_input() -> None:
    assert (
        len(
            _check("""
from functools import partial
from pydantic import BeforeValidator
def normalize(*, raw: dict[str, object]):
    return isinstance(raw.get('flag'), bool)
adapter = BeforeValidator(partial(normalize, raw={}))
""")
        )
        == 1
    )


@pytest.mark.parametrize(("leaf", "expected"), [("str | int", 0), ("object", 1)])
def test_repeated_mapping_aliases_have_a_bounded_parse_budget(
    monkeypatch: pytest.MonkeyPatch, leaf: str, expected: int
) -> None:
    callback_state = _CallbackState(visits=0)
    original = AnnotationSemantics.parse

    def measured(annotation: ast.expr | None) -> ast.expr | None:
        callback_state.visits += 1
        assert callback_state.visits < 128, "Repeated aliases must reuse their annotation facts"
        return original(annotation)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- measure real parser calls to detect exponential alias expansion.
        AnnotationSemantics, "parse", staticmethod(measured)
    )
    source = f"type A0 = {leaf}\n"
    source += "".join(f"type A{index} = A{index - 1} | A{index - 1}\n" for index in range(1, 13))
    source += "def parse(payload: dict[str, A12]):\n    return isinstance(payload['value'], str)\n"
    assert len(_check(source)) == expected


@pytest.mark.parametrize("annotation", ["JsonValue", "'JsonValue'", "JsonValue | None"])
def test_json_value_field_probes_require_a_declared_record(annotation: str) -> None:
    source = f"from pydantic import JsonValue\ndef read(raw: {annotation}) -> bool:\n    if not isinstance(raw, dict): return False\n    value = raw.get('parts')\n    return isinstance(value, list)\n"
    [finding] = _check(source)
    assert finding.code == "SARJ521"
    assert finding.line == 4


@pytest.mark.parametrize(
    "source",
    [
        "from pydantic import JsonValue\ndef forward(raw: JsonValue):\n    return raw['parts']\n",
        "class JsonValue:\n    def get(self, key): return 1\ndef read(raw: JsonValue):\n    return isinstance(raw.get('parts'), int)\n",
        "from pydantic import JsonValue\ndef read[JsonValue](raw: JsonValue):\n    return isinstance(raw.get('parts'), list)\n",
    ],
    ids=("forward-only", "same-spelled-application-class", "generic-shadow"),
)
def test_json_value_proof_does_not_follow_names_or_plain_forwarding(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    ("declarations", "value_type", "count"),
    [
        ("type Json = str | list[Json] | dict[str, Json] | None", "Json", 1),
        ("from typing import TypeAlias\nJson: TypeAlias = int | dict[str, 'Json']", "Json", 1),
        ("type Json = int | JsonObject\ntype JsonObject = dict[str, Json]", "Json", 1),
        ("type Scalar = str | int | None", "Scalar", 0),
        ("type Tree = dict[str, Tree]", "Tree", 0),
        ("type Tree = str | dict[int, Tree]", "Tree", 0),
        ("type Json = str | dict[str, Json]\nJson = Other", "Json", 0),
    ],
)
def test_open_recursive_json_alias_requires_a_stable_string_keyed_union(
    declarations: str, value_type: str, count: int
) -> None:
    source = f"{declarations}\ndef read(raw: dict[str, {value_type}]):\n    return raw.get('name')\n"
    assert len(_check(source)) == count


def test_recursive_alias_promotion_uses_the_receivers_own_contract() -> None:
    findings = _check("""
        from pydantic import JsonValue

        type Wire = str | list[Wire] | dict[str, Wire] | None

        def fields(raw: dict[str, Wire], other: dict[str, JsonValue], schema: dict[str, Wire]):
            return raw.get("name"), other.get("name"), raw["group"], schema.get("properties")
    """)
    assert [f.severity for f in findings] == [Severity.ERROR, Severity.WARNING, Severity.WARNING, Severity.WARNING]


def test_recursive_union_with_domain_values_stays_advisory() -> None:
    [finding] = _check("""
        class RenderedText: ...

        type Value = str | RenderedText | list[Value] | dict[str, Value] | None

        def text(raw: dict[str, Value]):
            return raw.get("content")
    """)
    assert finding.severity is Severity.WARNING


def test_nested_decoded_assignment_proves_later_read() -> None:
    findings = _check("""
        import json

        def read(text: str, enabled: bool):
            if enabled:
                value = json.loads(text)
                return value.get("name")
    """)
    [finding] = findings
    assert finding.severity is Severity.WARNING


@pytest.mark.parametrize(
    ("annotation", "body", "expected"),
    [
        ("list[dict[str, object]]", "return [row.get('name') for row in rows]", 1),
        ("dict[str, dict[str, object]]", "return [row.get('name') for _, row in rows.items()]", 1),
        ("dict[str, dict[str, object]]", "return [row.get('name') for row in rows.values()]", 1),
        ("dict[str, dict[str, object]]", "return rows['id'].get('name')", 1),
        ("list[dict[str, object]]", "return rows[0].get('name')", 1),
        ("list[dict[str, object]]", "[row] = rows\n    return row.get('name')", 1),
        (
            "list[dict[str, object]]",
            "selected = [row for row in rows if row]\n    return [row.get('name') for row in selected]",
            1,
        ),
        ("list[dict[str, str]]", "return [row.get('name') for row in rows]", 0),
        ("dict[str, dict[str, object]]", "return [key.get('name') for key in rows]", 0),
        ("dict[str, dict[str, object]]", "return [key.get('name') for key, _ in rows.items()]", 0),
        ("tuple[dict[str, object], dict[str, str]]", "return rows[1].get('name')", 0),
    ],
)
def test_element_mapping_proof(annotation: str, body: str, expected: int) -> None:
    source = f"def read(rows: {annotation}):\n    {body}\n"
    assert len(_check(source)) == expected
    assert _check(source, "tests/test_rows.py") == []


@pytest.mark.parametrize(
    ("header", "setup", "body", "expected"),
    [
        ("", "('a', 'b')", "any(isinstance(raw[k], str) for k in keys)", 1),
        ("", "['a', 'b']", "tuple(int(raw.get(k, 0)) for k in keys)", 1),
        ("", "frozenset({'a', 'b'})", "any(raw.get(k) for k in keys)", 0),
        ("", "{'a': 1, 'b': 2}", "any(raw.get(k) != expected for k, expected in keys.items())", 1),
        ("", "('a',)", "any(isinstance(raw[k], str) for k in keys)", 0),
        ("", "('a', dynamic)", "any(isinstance(raw[k], str) for k in keys)", 0),
        ("keys = ('a', 'b')\n", "load()", "any(isinstance(raw[k], str) for k in keys)", 0),
        ("", "('a', 'b')", "{k: raw[k] for k in keys if k in raw}", 0),
        ("", "('a', 'b')", "[raw.get(k) for k in keys]", 0),
        ("", "('a', 'b')", "any('size' in raw.get(k, {}) for k in keys)", 0),
        ("", "('anyOf', 'oneOf')", "any(isinstance(raw[k], list) for k in keys)", 0),
    ],
)
def test_iterated_field_reads_require_literal_names_and_field_use(
    header: str, setup: str, body: str, expected: int
) -> None:
    source = f"{header}keys = {setup}\ndef read(raw: dict[str, object]):\n    return {body}\n"
    assert len(_check(source)) == expected


@pytest.mark.parametrize(
    ("annotation", "body", "expected"),
    [
        ("dict[str, object]", "return raw['name']", 1),
        ("dict[str, object]", "value = raw['name']\n    value = other\n    return isinstance(value, str)", 1),
        ("JsonValue", "return raw['name']", 0),
        ("object", "return raw['name']", 0),
        ("dict[str, str]", "return raw['name']", 0),
        ("dict[str, object]", "raw['name'] = 1", 0),
        ("dict[str, object]", "del raw['name']", 0),
        (
            "dict[str, object]",
            "value = raw.get('name')\n    if isinstance(value, str):\n        raw['name'] = value.strip()",
            0,
        ),
        ("dict[str, object]", "value = raw.get('name')\n    raw['other'] = value", 1),
    ],
)
def test_plain_subscripts_and_in_place_writes(annotation: str, body: str, expected: int) -> None:
    source = f"from pydantic import JsonValue\ndef read(raw: {annotation}):\n    {body}\n"
    assert len(_check(source)) == expected


def test_iterated_shape_read_used_to_remove_same_fields_is_not_parsing() -> None:
    assert not _check("""
        def drop_defaults(raw: dict[str, object]) -> None:
            for key, default in (("interval", 0), ("threshold", 1)):
                if raw.get(key) == default:
                    raw.pop(key)
    """)


@dataclass(slots=True)
class _MappingProofState:
    entries: int = 0


def _mapping_receiver_queries(monkeypatch: pytest.MonkeyPatch) -> Callable[[], int]:
    callback_state = _MappingProofState(entries=0)
    original = MappingShapeFacts.mapping

    def counted(
        facts: MappingShapeFacts,
        node: ast.expr,
        *,
        explicit: bool = False,
        seen: frozenset[ast.AST] = frozenset(),
    ) -> bool:
        callback_state.entries += 1
        return original(facts, node, explicit=explicit, seen=seen)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- count delegated real proof entries without replacing inference or diagnostics.
        MappingShapeFacts, "mapping", counted
    )

    def count() -> int:
        return callback_state.entries

    return count


@pytest.mark.parametrize("depth", [4, 6, 8], ids=["four-levels", "six-levels", "eight-levels"])
def test_shared_return_proofs_avoid_repeated_branch_expansion(monkeypatch: pytest.MonkeyPatch, depth: int) -> None:
    entries = _mapping_receiver_queries(monkeypatch)
    definitions = ["import json\ndef f0(payload): return json.loads(payload)\n"]
    definitions.extend(
        f"def f{index}(payload):\n"
        f"    if payload:\n        return f{index - 1}(payload)\n"
        f"    return f{index - 1}(payload)\n"
        for index in range(1, depth + 1)
    )
    source = "".join(definitions) + f"def read(payload): return f{depth}(payload).get('name')\n"
    findings = RequirePydanticForMappingShape().check(Path("app/state.py"), source)
    assert [finding.code for finding in findings] == ["SARJ521"]
    assert entries() <= 2 * depth + 2


def test_repeated_negative_return_proofs_preserve_cycle_abstention(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = _mapping_receiver_queries(monkeypatch)
    source = (
        "def loop(payload): return loop(payload)\n"
        "def read(payload):\n"
        "    first = loop(payload).get('first')\n"
        "    second = loop(payload).get('second')\n"
        "    return loop(payload).get('third')\n"
    )
    assert RequirePydanticForMappingShape().check(Path("app/state.py"), source) == []
    assert entries() <= 4


@pytest.mark.parametrize("deep_first", [False, True], ids=["shallow-first", "deep-first"])
def test_return_proofs_preserve_the_exact_active_depth_budget(deep_first: bool) -> None:
    definitions = ["import json\ndef f0(payload): return json.loads(payload)\n"]
    definitions.extend(f"def f{index}(payload): return f{index - 1}(payload)\n" for index in range(1, 32))
    calls = ["    shallow = f0(payload).get('name')", "    deep = f31(payload).get('name')"]
    if deep_first:
        calls.reverse()
    source = "".join(definitions) + "def read(payload):\n" + "\n".join(calls) + "\n"
    findings = RequirePydanticForMappingShape().check(Path("app/state.py"), source)
    shallow_line = source.splitlines().index("    shallow = f0(payload).get('name')") + 1
    assert [(finding.line, finding.code) for finding in findings] == [(shallow_line, "SARJ521")]


@pytest.mark.parametrize("precise_first", [False, True], ids=["raw-first", "precise-first"])
def test_identical_helper_asts_keep_their_source_owner(tmp_path: Path, precise_first: bool) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    app = tmp_path / "app"
    app.mkdir()
    (app / "__init__.py").write_text("")
    bridge = "from .producer import parse\ndef decoded(payload): return parse(payload)\n"
    for name, producer in [
        ("raw", "import json\ndef parse(payload): return json.loads(payload)\n"),
        ("precise", "def parse(payload) -> dict[str, str]: return {'name': payload}\n"),
    ]:
        package = app / name
        package.mkdir()
        (package / "__init__.py").write_text("")
        (package / "bridge.py").write_text(bridge)
        (package / "producer.py").write_text(producer)
    calls = ["    raw_value = raw(payload).get('name')", "    precise_value = precise(payload).get('name')"]
    if precise_first:
        calls.reverse()
    source = (
        "from .raw.bridge import decoded as raw\n"
        "from .precise.bridge import decoded as precise\n"
        "def read(payload):\n" + "\n".join(calls) + "\n"
    )
    consumer = app / "consumer.py"
    consumer.write_text(source)
    findings = analyze([RequirePydanticForMappingShape.id], [consumer], jobs=1)
    raw_line = source.splitlines().index("    raw_value = raw(payload).get('name')") + 1
    assert [(finding.line, finding.code) for finding in findings] == [(raw_line, "SARJ521")]


@pytest.mark.parametrize("awaited_first", [True, False], ids=["awaited-first", "unawaited-first"])
def test_cached_async_return_proofs_still_require_await(awaited_first: bool) -> None:
    calls = ["    awaited = (await parse(payload)).get('name')", "    unawaited = parse(payload).get('name')"]
    if not awaited_first:
        calls.reverse()
    source = (
        "import json\nasync def parse(payload): return json.loads(payload)\n"
        "async def read(payload):\n" + "\n".join(calls) + "\n"
    )
    findings = RequirePydanticForMappingShape().check(Path("app/state.py"), source)
    awaited_line = source.splitlines().index("    awaited = (await parse(payload)).get('name')") + 1
    assert [(finding.line, finding.code) for finding in findings] == [(awaited_line, "SARJ521")]


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ("    def inner(): return {'name': 'precise'}\n    return json.loads(payload)\n", 1),
        ("    def inner(): return json.loads(payload)\n    return {'name': 'precise'}\n", 0),
        ("    return json.loads(payload)\n    return {'name': 'precise'}\n", 0),
    ],
    ids=["raw-outer-precise-inner", "precise-outer-raw-inner", "unreachable-precise-return"],
)
def test_return_node_index_preserves_scope_and_conservative_returns(body: str, count: int) -> None:
    source = "import json\ndef parse(payload):\n" + body + "def read(payload): return parse(payload).get('name')\n"
    assert len(RequirePydanticForMappingShape().check(Path("app/state.py"), source)) == count


def test_return_proof_cache_overflow_recomputes_without_losing_findings() -> None:
    count = 513
    definitions = [f"def parse_{index}(payload): return json.loads(payload)\n" for index in range(count)]
    calls = [f"    value_{index} = parse_{index}(payload).get('name')\n" for index in range(count)]
    source = "import json\n" + "".join(definitions) + "def read(payload):\n" + "".join(calls)
    findings = RequirePydanticForMappingShape().check(Path("app/state.py"), source)
    assert len(findings) == count
    assert len({(finding.line, finding.col) for finding in findings}) == count


CASES = (
    ("opaque", "def f(raw: dict[str, object]): return raw.get('name')", 1),
    ("any-values", "from typing import Any\ndef f(raw: dict[str, Any]): return raw.get('name')", 1),
    ("json-values", "from pydantic import JsonValue\ndef f(raw: dict[str, JsonValue]): return raw.get('name')", 1),
    ("mapping", "from collections.abc import Mapping\ndef f(raw: Mapping[str, object]): return raw.get('name')", 1),
    ("bare-dict", "def f(raw: dict): return raw.get('name')", 1),
    ("bare-mapping", "from typing import Mapping\ndef f(raw: Mapping): return raw.get('name')", 1),
    ("any-receiver", "from typing import Any as Unknown\ndef f(raw: Unknown): return raw.get('name')", 1),
    ("object-receiver", "def f(raw: object): return raw.get('name')", 1),
    ("quoted", "def f(raw: 'dict[str, object]'): return raw.get('name')", 1),
    ("type-alias", "type Raw = dict[str, object]\ndef f(raw: Raw): return raw.get('name')", 1),
    ("local-alias", "def f(raw: dict[str, object]):\n    alias = raw\n    return alias.get('name')", 1),
    ("dynamic-key", "def f(raw: dict[str, object], key: str): return raw.get(key)", 0),
    (
        "validated-schema-fragment",
        (
            "from pydantic import JsonValue, RootModel\n"
            "class JsonObject(RootModel[dict[str, JsonValue]]): pass\n"
            "def properties(schema: dict[str, JsonValue]):\n"
            "    return JsonObject.model_validate(schema.get('properties', {})).root"
        ),
        0,
    ),
    (
        "reflective-namespace",
        (
            "import runpy\ndef read(path: str) -> bool:\n"
            "    module: dict[str, object] = runpy.run_path(path)\n"
            "    return isinstance(module['Settings'], type) and bool(module.get('enabled'))"
        ),
        0,
    ),
    ("default", "def f(raw: dict[str, object]): return raw.get('name', '')", 1),
    ("json-loads", "import json\ndef f(text: str):\n    raw = json.loads(text)\n    return raw.get('name')", 1),
    ("json-direct", "from json import loads as parse\ndef f(text: str): return parse(text).get('name')", 1),
    ("json-load", "import json\ndef f(stream):\n    raw = json.load(stream)\n    return raw.get('name')", 1),
    ("nested-get", "def f(raw: dict[str, object]): return raw.get('state').get('name')", 1),
    ("nested-index", "def f(raw: dict[str, object]): return raw['state'].get('name')", 1),
    ("typed-map", "def f(raw: dict[str, str]): return raw.get('name')", 0),
    ("typed-union", "def f(raw: dict[str, str | int]): return raw.get('name')", 0),
    (
        "typed-dict",
        "from typing import TypedDict\nclass State(TypedDict):\n    name: str\ndef f(raw: State): return raw.get('name')",
        0,
    ),
    ("unknown-parameter", "def f(raw): return raw.get('name')", 0),
    (
        "application-get",
        "class Cache:\n    def get(self, key): return key\ndef f(raw: Cache): return raw.get('name')",
        0,
    ),
    ("reassigned", "def f(raw: dict[str, object]):\n    raw = other\n    return raw.get('name')", 0),
    ("shadowed-dict", "class dict: pass\ndef f(raw: dict[str, object]): return raw.get('name')", 0),
    ("shadowed-any", "from typing import Any\ndef f[Any](raw: Any): return raw.get('name')", 0),
    ("json-hook", "import json\ndef f(text): return json.loads(text, object_hook=Record).get('name')", 0),
    ("shadowed-json", "import json\ndef f(json, text): return json.loads(text).get('name')", 0),
    ("custom-loads", "from app import loads\ndef f(text): return loads(text).get('name')", 0),
    (
        "precise-local",
        "import json\nfrom app import State\ndef f(text):\n    raw: State = json.loads(text)\n    return raw.get('name')",
        0,
    ),
    (
        "validation-callback",
        "from pydantic import BaseModel, model_validator\nclass State(BaseModel):\n    name: str\n    @model_validator(mode='before')\n    @classmethod\n    def normalize(cls, raw: dict[str, object]):\n        return {'name': raw.get('name', '')}",
        0,
    ),
    ("wildcard", "from app import *\ndef f(raw: dict[str, object]): return raw.get('name')", 0),
    ("malformed", "def f(:", 0),
    (
        "local-class-shadows-alias",
        "type Raw = dict\ndef outer():\n    class Raw: pass\n    def f(raw: Raw): return raw.get('name')",
        0,
    ),
    (
        "local-value-shadows-alias",
        "type Raw = dict[str, object]\ndef outer():\n    Raw: type[str] = str\n    def f(raw: Raw): return raw.get('name')",
        0,
    ),
    ("alias-definition-scope", "type Raw = dict\ndef f[dict](raw: Raw): return raw.get('name')", 1),
    ("shadowed-type-alias", "type Raw = dict\ndef f[Raw](raw: Raw): return raw.get('name')", 0),
    (
        "local-return",
        "def parse(text: str) -> dict[str, object]: ...\ndef f(text: str): return parse(text).get('name')",
        1,
    ),
    (
        "typed-local-return",
        "def parse(text: str) -> dict[str, str]: ...\ndef f(text: str): return parse(text).get('name')",
        0,
    ),
    (
        "decorated-local-return",
        "@decorate\ndef parse(text: str) -> dict[str, object]: ...\ndef f(text: str): return parse(text).get('name')",
        0,
    ),
)


@pytest.mark.parametrize(("label", "source", "count"), CASES, ids=[case[0] for case in CASES])
def test_mapping_contracts(label: str, source: str, count: int) -> None:
    findings = RequirePydanticForMappingShape().check(Path("app/state.py"), source)
    assert len(findings) == count, label
    assert len({(finding.line, finding.col) for finding in findings}) == len(findings)
    assert all(finding.severity is Severity.WARNING for finding in findings)


_SDK_METADATA_CASES = (
    (
        "annotated",
        'from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        1,
    ),
    (
        "quoted-annotation",
        'from livekit.agents.llm import ChatMessage\ndef read(message: "ChatMessage"):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        1,
    ),
    (
        "class-import-alias",
        'from livekit.agents.llm import ChatMessage as Message\ndef read(message: Message):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        1,
    ),
    (
        "module-import-alias",
        'import livekit.agents.llm as llm\ndef read(message: llm.ChatMessage):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        1,
    ),
    (
        "canonical-submodule",
        'from livekit.agents.llm.chat_context import ChatMessage\ndef read(message: ChatMessage):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        1,
    ),
    (
        "assert-narrowed",
        'from livekit.agents.llm import ChatMessage\ndef read(message):\n    assert isinstance(message, ChatMessage)\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        1,
    ),
    (
        "loop-assert-narrowed",
        'from livekit.agents.llm import ChatMessage\ndef read(context):\n    for message in context.items:\n        assert isinstance(message, ChatMessage)\n        if message.extra.get("flag"):\n            return 1\n    return 0\n',
        1,
    ),
    (
        "default-false",
        'from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    if message.extra.get("flag", False):\n        return 1\n    return 0\n',
        1,
    ),
    (
        "unknown-class",
        'from custom import ChatMessage\ndef read(message: ChatMessage):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "shadowed-class",
        'from livekit.agents.llm import ChatMessage\nclass ChatMessage:\n    extra: dict[str, bool]\ndef read(message: ChatMessage):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "shadowed-isinstance",
        'from livekit.agents.llm import ChatMessage\ndef read(message, isinstance):\n    assert isinstance(message, ChatMessage)\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "class-patched",
        'from livekit.agents.llm import ChatMessage\nChatMessage.extra = typed_metadata\ndef read(message: ChatMessage):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "receiver-reassigned",
        'from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    message = replacement\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "dynamic-key",
        "from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage, key: str):\n    if message.extra.get(key):\n        return 1\n    return 0\n",
        0,
    ),
    (
        "transport-return",
        'from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    return message.extra.get("trace_id")\n',
        0,
    ),
    (
        "transport-log",
        'from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    logger.info(message.extra.get("trace_id"))\n',
        0,
    ),
    (
        "normalization",
        'from livekit.agents.llm import ChatMessage\nfrom pydantic import BaseModel, model_validator\nclass Record(BaseModel):\n    flag: bool\n    @model_validator(mode="before")\n    @classmethod\n    def normalize(cls, message: ChatMessage):\n        if message.extra.get("flag"):\n            return {"flag": True}\n        return {"flag": False}\n',
        0,
    ),
    (
        "suppressed",
        'from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    if message.extra.get("flag"):  # sarj-noqa: SARJ521 -- SDK owns this raw transport flag.\n        return 1\n    return 0\n',
        0,
    ),
    (
        "generated",
        '# Generated by tool. Do not edit.\nfrom livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "assert-not-dominating",
        'from livekit.agents.llm import ChatMessage\ndef read(message, other):\n    if other:\n        assert isinstance(message, ChatMessage)\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "assert-other-object",
        'from livekit.agents.llm import ChatMessage\ndef read(message, other):\n    assert isinstance(other, ChatMessage)\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "precise-subclass",
        'from livekit.agents.llm import ChatMessage\nfrom typing import TypedDict\nclass Flags(TypedDict):\n    flag: bool\nclass Message(ChatMessage):\n    extra: Flags\ndef read(message: Message):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "unregistered-attribute",
        'from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    if message.custom_data.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "class-escaped",
        'from livekit.agents.llm import ChatMessage\nregister(ChatMessage)\ndef read(message: ChatMessage):\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "receiver-escaped",
        'from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    mutate(message)\n    if message.extra.get("flag"):\n        return 1\n    return 0\n',
        0,
    ),
    (
        "parsed-model",
        "from livekit.agents.llm import ChatMessage\nfrom pydantic import BaseModel\nclass Flags(BaseModel):\n    flag: bool = False\ndef read(message: ChatMessage):\n    if Flags.model_validate(message.extra).flag:\n        return 1\n    return 0\n",
        0,
    ),
    (
        "duplicate-flag-reads",
        'from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    if message.extra.get("flag") and message.extra.get("other_flag"):\n        return 1\n    return 0\n',
        1,
    ),
)


@pytest.mark.parametrize(
    ("case_id", "source", "count"), _SDK_METADATA_CASES, ids=[row[0] for row in _SDK_METADATA_CASES]
)
def test_sdk_metadata_contracts(case_id: str, source: str, count: int) -> None:
    findings = RequirePydanticForMappingShape().check(Path("app/messages.py"), source)
    assert len(findings) == count, case_id
    assert len({(finding.line, finding.col) for finding in findings}) == len(findings)
    assert all(finding.severity is Severity.WARNING for finding in findings)


@pytest.mark.parametrize("layout", ["package", "namespace", "ambiguous"], ids=["package", "namespace", "ambiguous"])
def test_sdk_metadata_local_modules_keep_their_own_contract(tmp_path: Path, layout: str) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='local-sdk-contract'\nversion='0.0.0'\n")
    sources = ["livekit/agents/llm.py"]
    if layout == "package":
        sources.extend(["livekit/__init__.py", "livekit/agents/__init__.py"])
    elif layout == "ambiguous":
        sources.append("src/livekit/agents/llm.py")
    for name in sources:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("class ChatMessage:\n    extra: dict[str, bool]\n")
    source = _SDK_METADATA_CASES[0][1]
    focus = tmp_path / "messages.py"
    focus.write_text(source)
    assert RequirePydanticForMappingShape().check(focus, source) == []


def test_sdk_metadata_relative_source_path_retains_local_module_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='local-sdk-contract'\nversion='0.0.0'\n")
    local = tmp_path / "livekit" / "agents" / "llm.py"
    local.parent.mkdir(parents=True)
    local.write_text("class ChatMessage:\n    extra: dict[str, bool]\n")
    monkeypatch.chdir(tmp_path)
    source = _SDK_METADATA_CASES[0][1]
    Path("messages.py").write_text(source, encoding="utf-8")
    assert RequirePydanticForMappingShape().check(Path("messages.py"), source) == []


@pytest.mark.parametrize(
    ("extra", "conversion"),
    [
        ("from builtins import int as convert\n", "convert"),
        ("import builtins\n", "builtins.int"),
        ("from builtins import int\n", "int"),
    ],
    ids=["alias", "qualified", "imported-name"],
)
def test_http_scalar_prefilter_preserves_existing_builtin_import_abstention(extra: str, conversion: str) -> None:
    source = (
        "from fastapi import Request\n"
        + extra
        + "def read(request: Request):\n    return "
        + conversion
        + "(request.headers.get('attempt', '1'))\n"
    )
    assert RequirePydanticForMappingShape().check(Path("app/router.py"), source) == []


def test_sdk_metadata_conditions_report_once_per_observed_message() -> None:
    source = "from livekit.agents.llm import ChatMessage\ndef read(first: ChatMessage, second: ChatMessage):\n    if first.extra.get('enabled') and first.extra.get('active'):\n        return 1\n    if second.extra.get('enabled'):\n        return 2\n    return 0\n"
    assert len(RequirePydanticForMappingShape().check(Path("app/messages.py"), source)) == 2


def test_sdk_metadata_fields_use_mapping_shape_code() -> None:
    source = _SDK_METADATA_CASES[0][1]
    assert [finding.code for finding in RequirePydanticForMappingShape().check(Path("app/messages.py"), source)] == [
        "SARJ521"
    ]


def test_sdk_metadata_malformed_source_and_calls_abstain() -> None:
    assert RequirePydanticForMappingShape().check(Path("app/messages.py"), "def read(:\n") == []
    source = "from livekit.agents.llm import ChatMessage\ndef read(message: ChatMessage):\n    if message.extra.get():\n        return 1\n    return 0\n"
    assert RequirePydanticForMappingShape().check(Path("app/messages.py"), source) == []


@pytest.mark.parametrize("namespace", ["", "../outside", "dotted.name"], ids=["empty", "traversal", "qualified"])
def test_native_namespace_ownership_rejects_non_top_level_inputs(tmp_path: Path, namespace: str) -> None:
    assert not unshadowed_import_namespace(tmp_path / "module.py", namespace, facts=FirstPartyFacts())


def test_native_namespace_ownership_abstains_without_a_project_root(tmp_path: Path) -> None:
    assert not unshadowed_import_namespace(tmp_path / "module.py", "livekit", facts=FirstPartyFacts())


def test_native_namespace_ownership_rejects_dangling_module_symlinks(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='namespace-contract'\nversion='0.0.0'\n")
    (tmp_path / "livekit.py").symlink_to(tmp_path / "missing.py")
    assert not unshadowed_import_namespace(tmp_path / "module.py", "livekit", facts=FirstPartyFacts())


def test_a_get_feeding_a_shape_probe_reports_once() -> None:
    source = "def f(raw: dict[str, object]): return isinstance(raw.get('name'), str)"
    assert [finding.code for finding in RequirePydanticForMappingShape().check(Path("app/state.py"), source)] == [
        "SARJ521"
    ]


def test_exact_suppression_and_generated_source() -> None:
    source = CASES[0][1] + "  # sarj-noqa: SARJ521 -- open plugin metadata is intentionally opaque\n"
    assert check_source([RequirePydanticForMappingShape()], Path("app/state.py"), source) == []
    assert RequirePydanticForMappingShape().check(Path("vendor/state.py"), CASES[0][1]) == []


_PARSER_SOURCE = """
import json
from typing import TypedDict

type Raw = dict[str, object]

def decode(text: str) -> Raw:
    return json.loads(text)

def object_value(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError
    return {str(key): item for key, item in value.items()}

def inferred(text: str):
    return json.loads(text)

def forwarded(text: str):
    return inferred(text)

def precise(text: str) -> dict[str, str]:
    return {"name": text}

class State(TypedDict):
    name: str

def record(text: str) -> State:
    return {"name": text}

def unknown(text: str):
    return custom_parser(text)

async def async_decode(text: str) -> Raw:
    return json.loads(text)

def hooked(text: str):
    return json.loads(text, object_hook=State)

def mixed(text: str, flag: bool):
    if flag:
        return {}
    return json.loads(text)

def recursive(text: str):
    return recursive(text)
"""

_IMPORTED_CASES = (
    ("direct", "from app.parser import decode\ndef read(text): return decode(text).get('name')", True),
    ("alias", "from app.parser import decode as parse\ndef read(text): return parse(text).get('name')", True),
    ("qualified", "import app.parser as wire\ndef read(text): return wire.decode(text).get('name')", True),
    ("relative", "from .parser import decode\ndef read(text): return decode(text).get('name')", True),
    ("reexport", "from app.api import decode\ndef read(text): return decode(text).get('name')", True),
    ("module", "import app.parser\ndef read(text): return app.parser.decode(text).get('name')", True),
    ("from-module", "from app import parser\ndef read(text): return parser.decode(text).get('name')", True),
    ("relative-module", "from . import parser\ndef read(text): return parser.decode(text).get('name')", True),
    (
        "callable-alias",
        "from app.parser import decode\ndef read(text):\n    parse = decode\n    return parse(text).get('name')",
        True,
    ),
    ("inferred", "from app.parser import inferred\ndef read(text): return inferred(text).get('name')", True),
    ("forwarded", "from app.parser import forwarded\ndef read(text): return forwarded(text).get('name')", True),
    (
        "value-alias",
        "from app.parser import decode\ndef read(text):\n    raw = decode(text)\n    alias = raw\n    return alias.get('name', '')",
        True,
    ),
    ("precise", "from app.parser import precise\ndef read(text): return precise(text).get('name')", False),
    ("record", "from app.parser import record\ndef read(text): return record(text).get('name')", False),
    ("unknown", "from app.parser import unknown\ndef read(text): return unknown(text).get('name')", False),
    ("hook", "from app.parser import hooked\ndef read(text): return hooked(text).get('name')", False),
    ("mixed", "from app.parser import mixed\ndef read(text): return mixed(text, True).get('name')", False),
    ("recursive", "from app.parser import recursive\ndef read(text): return recursive(text).get('name')", False),
    (
        "awaited",
        "from app.parser import async_decode\nasync def read(text): return (await async_decode(text)).get('name')",
        True,
    ),
    (
        "coroutine",
        "from app.parser import async_decode\ndef read(text): return async_decode(text).get('name')",
        False,
    ),
    ("unresolved", "from external import decode\ndef read(text): return decode(text).get('name')", False),
    (
        "shadowed",
        "from app.parser import decode\ndef read(decode, text): return decode(text).get('name')",
        False,
    ),
    (
        "rebound-module",
        "import app.parser as wire\nwire = application\ndef read(text): return wire.decode(text).get('name')",
        False,
    ),
    (
        "mutated-import",
        "import app.parser as wire\nwire.decode = application\ndef read(text): return wire.decode(text).get('name')",
        False,
    ),
)


def _write_parser_project(root: Path) -> Path:
    (root / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    package = root / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "parser.py").write_text(_PARSER_SOURCE)
    (package / "api.py").write_text("from .parser import decode\n")
    return package / "consumer.py"


@pytest.mark.parametrize(("case_id", "source", "expected"), _IMPORTED_CASES, ids=[row[0] for row in _IMPORTED_CASES])
def test_imported_mapping_contracts(tmp_path: Path, case_id: str, source: str, *, expected: bool) -> None:
    case = EvaluationCase(
        case_id, Language.PYTHON, source, ExpectedOutcome.MATCH if expected else ExpectedOutcome.NO_MATCH
    )
    consumer = _write_parser_project(tmp_path)
    consumer.write_text(case.source)
    findings = analyze([RequirePydanticForMappingShape.id], [consumer])
    assert len(findings) == int(expected), case.case_id
    assert all(finding.path == consumer and finding.code == "SARJ521" for finding in findings)


def test_imported_decoder_and_object_narrowing_keep_wire_fields_unvalidated(tmp_path: Path) -> None:
    consumer = _write_parser_project(tmp_path)
    source = (
        "from app.parser import decode, object_value\n"
        "def ready(payload: str):\n"
        "    deployment = decode(payload)\n"
        "    status = object_value(deployment.get('status', {}))\n"
        "    return str(status.get('availableReplicas', '')) == '2'\n"
    )
    consumer.write_text(source)
    findings = analyze([RequirePydanticForMappingShape.id], [consumer])
    assert [(finding.line, finding.code) for finding in findings] == [(4, "SARJ521"), (5, "SARJ521")]


@pytest.mark.parametrize("jobs", [1, 2])
def test_prepared_sources_preserve_imported_return_contracts(tmp_path: Path, jobs: int) -> None:
    first = _write_parser_project(tmp_path)
    first.write_text("from app.parser import decode\ndef read(text): return decode(text).get('name')\n")
    second = first.with_name("second.py")
    second.write_text(first.read_text())
    catalog = SourceCatalog()
    helper = first.with_name("parser.py")
    catalog.capture(helper)
    helper.write_text("def decode(text: str) -> dict[str, str]: return {'name': text}\n")
    findings = analyze([RequirePydanticForMappingShape.id], [first, second, helper], sources=catalog, jobs=jobs)
    assert [(finding.path, finding.line, finding.code) for finding in findings] == [
        (first, 2, "SARJ521"),
        (second, 2, "SARJ521"),
    ]


@pytest.mark.parametrize(
    "helper",
    [
        "from .api import decode\n",
        "@decorate\ndef decode(text: str) -> dict[str, object]: ...\n",
        "def decode(text: str) -> dict[str, object]: ...\ndecode = application\n",
        "def decode(text: str) -> dict[str, object]: ...\ndef decode(text: str) -> dict[str, str]: ...\n",
        "def decode(:\n",
    ],
    ids=["reexport-cycle", "decorated", "rebound", "duplicate", "malformed"],
)
def test_imported_uncertain_sources_abstain(tmp_path: Path, helper: str) -> None:
    consumer = _write_parser_project(tmp_path)
    consumer.with_name("parser.py").write_text(helper)
    consumer.write_text("from app.api import decode\ndef read(text): return decode(text).get('name')\n")
    assert analyze([RequirePydanticForMappingShape.id], [consumer]) == []


def test_imported_mapping_exact_suppression_and_validated_model(tmp_path: Path) -> None:
    consumer = _write_parser_project(tmp_path)
    consumer.write_text(
        "from app.parser import decode\ndef read(text):\n"
        "    return decode(text).get('name')  # sarj-noqa: SARJ521 -- opaque plugin metadata\n"
    )
    assert analyze([RequirePydanticForMappingShape.id], [consumer]) == []
    consumer.with_name("parser.py").write_text(
        "from pydantic import BaseModel\nclass State(BaseModel):\n    labels: dict[str, str]\n"
        "def decode(text: str) -> State:\n    return State.model_validate_json(text)\n"
    )
    consumer.write_text("from app.parser import decode\ndef read(text): return decode(text).labels.get('name')\n")
    assert analyze([RequirePydanticForMappingShape.id], [consumer]) == []


@pytest.mark.parametrize("jobs", [1, 2])
def test_imported_contracts_preserve_other_rules_source_budget(tmp_path: Path, jobs: int) -> None:
    first = _write_parser_project(tmp_path)
    readers = [first.with_name(f"consumer_{index:04}.py") for index in range(LOCAL_SOURCE_CACHE_LIMIT + 1)]
    for reader in readers:
        reader.write_text("from app.parser import decode\ndef read(text): return decode(text).get('name')\n")
    first.with_name("guard.py").write_text(
        "from typing import TypeGuard\n"
        "def is_mapping(value: object) -> TypeGuard[dict[object, object]]:\n"
        "    return isinstance(value, dict)\n"
    )
    last = first.with_name("z_validation.py")
    last.write_text(
        "from app.parser import decode\nfrom app.guard import is_mapping\n"
        "def raw(value: object) -> dict[object, object]:\n"
        "    assert is_mapping(value)\n    return value\n"
        "def read(text): return decode(text).get('name')\n"
    )
    findings = analyze([PreferPreciseObjectContract.id, RequirePydanticForMappingShape.id], [*readers, last], jobs=jobs)
    assert [(finding.path, finding.line, finding.code) for finding in findings] == [
        *((reader, 2, "SARJ521") for reader in readers),
        (last, 6, "SARJ521"),
    ]


_HTTP_HEADER_CASES = (
    (
        "fastapi-int",
        'from fastapi import Request\ndef f(request: Request): return int(request.headers.get("count", "0"))\n',
        1,
    ),
    (
        "starlette-float",
        'from starlette.requests import Request as Incoming\ndef f(r: Incoming): return float(r.headers.get("ratio", "0"))\n',
        1,
    ),
    (
        "header-alias",
        'from fastapi import Request\ndef f(r: Request):\n    headers = r.headers\n    return int(headers.get("count", "0"))\n',
        1,
    ),
    (
        "request-alias",
        'from fastapi import Request\ndef f(r: Request):\n    req = r\n    return int(req.headers.get("count", "0"))\n',
        1,
    ),
    (
        "legacy-fallback",
        'from fastapi import Request\ndef f(r: Request):\n    return int(r.headers.get("attempt") or str(int(r.headers.get("retry", "0")) + 1))\n',
        1,
    ),
    (
        "two-fields",
        'from fastapi import Request\ndef f(r: Request):\n    a = int(r.headers.get("a", "0"))\n    b = float(r.headers.get("b", "0"))\n    return a, b\n',
        2,
    ),
    (
        "quoted-request",
        'from fastapi import Request\ndef f(r: "Request"): return int(r.headers.get("count", "0"))\n',
        1,
    ),
    (
        "boolean-coercion",
        'from fastapi import Request\ndef f(r: Request): return bool(r.headers.get("active", "false"))\n',
        1,
    ),
    ("plain-text", 'from fastapi import Request\ndef f(r: Request): return r.headers.get("accept")\n', 0),
    ("signature", 'from fastapi import Request\ndef f(r: Request): return verify(r.headers.get("signature"))\n', 0),
    ("text-display", 'from fastapi import Request\ndef f(r: Request): return str(r.headers.get("trace", ""))\n', 0),
    ("typed-mapping", 'def f(headers: dict[str, str]): return int(headers.get("count", "0"))\n', 0),
    (
        "unresolved-request",
        'from application import Request\ndef f(r: Request): return int(r.headers.get("count", "0"))\n',
        0,
    ),
    ("unannotated", 'def f(r): return int(r.headers.get("count", "0"))\n', 0),
    (
        "shadowed-request",
        'from fastapi import Request\ndef f[Request](r: Request): return int(r.headers.get("count", "0"))\n',
        0,
    ),
    (
        "shadowed-int",
        'from fastapi import Request\ndef f(r: Request, int): return int(r.headers.get("count", "0"))\n',
        0,
    ),
    (
        "dynamic-field",
        'from fastapi import Request\ndef f(r: Request, key: str): return int(r.headers.get(key, "0"))\n',
        0,
    ),
    (
        "opaque-parse-call",
        'from fastapi import Request\ndef f(r: Request): return int(parse(r.headers.get("count", "0")))\n',
        0,
    ),
    (
        "reassigned-request",
        'from fastapi import Request\ndef f(r: Request):\n    r = trusted\n    return int(r.headers.get("count", "0"))\n',
        0,
    ),
    (
        "mutated-headers",
        'from fastapi import Request\ndef f(r: Request):\n    r.headers = trusted\n    return int(r.headers.get("count", "0"))\n',
        0,
    ),
    ("malformed", "def f(:\n", 0),
    (
        "suppressed",
        'from fastapi import Request\ndef f(r: Request):\n    return int(r.headers.get("count", "0"))  # sarj-noqa: SARJ521 -- owned transport adapter\n',
        0,
    ),
)


@pytest.mark.parametrize(("case_id", "source", "count"), _HTTP_HEADER_CASES, ids=[row[0] for row in _HTTP_HEADER_CASES])
def test_http_header_contracts(case_id: str, source: str, count: int) -> None:
    findings = RequirePydanticForMappingShape().check(Path("app/router.py"), source)
    assert len(findings) == count, case_id
    assert len({(finding.line, finding.col) for finding in findings}) == len(findings)
    assert all(finding.severity is Severity.WARNING for finding in findings)


@pytest.mark.parametrize(
    ("local_module", "imported", "count"),
    [
        (None, "fastapi", 1),
        ("fastapi.py", "fastapi", 0),
        ("fastapi/__init__.py", "fastapi", 0),
        ("starlette/requests.py", "starlette.requests", 0),
    ],
)
def test_header_framework_namespace_ownership(
    tmp_path: Path, local_module: str | None, imported: str, count: int
) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='header-owner'\nversion='0.0.0'\n")
    if local_module is not None:
        module = tmp_path / local_module
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_text("class Request:\n    headers: dict[str, str]\n")
        if imported == "starlette.requests":
            (module.parent / "__init__.py").write_text("")
    source = (
        f"from {imported} import Request\n"
        "def read(request: Request):\n    return int(request.headers.get('count', '0'))\n"
    )
    focus = tmp_path / "app.py"
    focus.write_text(source)
    assert len(RequirePydanticForMappingShape().check(focus, source)) == count
