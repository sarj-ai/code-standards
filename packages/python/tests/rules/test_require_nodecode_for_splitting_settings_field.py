from __future__ import annotations

from pathlib import Path
from textwrap import dedent, indent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.require_nodecode_for_splitting_settings_field import (
    RequireNoDecodeForSplittingSettingsField,
)


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


def _check(source: str, path: str = "settings.py"):
    return RequireNoDecodeForSplittingSettingsField().check(Path(path), dedent(source))


def _settings_with_config(config: str) -> str:
    config_block = indent(dedent(config).strip(), "    ")
    return f"""\
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
DECODING_ENABLED = False
def make_config(**values):
    return values
class Settings(BaseSettings):
    emails: list[str]
{config_block}
    @field_validator("emails", mode="before")
    @classmethod
    def split_emails(cls, value):
        return value.split(",")
"""


def _settings_class(body: str, *, header: str = "", base: str = "BaseSettings") -> str:
    prefix = f"{dedent(header).strip()}\n" if header else ""
    return (
        f"{prefix}from pydantic import field_validator\n"
        "from pydantic_settings import BaseSettings\n"
        f"class Settings({base}):\n"
        f"{indent(dedent(body).strip(), '    ')}\n"
    )


def _split_emails_settings(
    field_lines: str = "emails: list[str]",
    *,
    header: str = "",
    base: str = "BaseSettings",
) -> str:
    return _settings_class(
        f'{dedent(field_lines).strip()}\n@field_validator("emails", mode="before")\n'
        '@classmethod\ndef split_emails(cls, value):\n    return value.split(",")',
        header=header,
        base=base,
    )


_PUBLIC_EXAMPLES = RequireNoDecodeForSplittingSettingsField.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(RequireNoDecodeForSplittingSettingsField().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_split_emails_settings(), id="direct-imports-list-field"),
        pytest.param(
            """
        import pydantic as pd
        import pydantic_settings as ps
        class Settings(ps.BaseSettings):
            groups: dict[str, str]
            @pd.field_validator("groups", mode="before")
            @classmethod
            def split_groups(cls, raw):
                return dict(item.split("=", 1) for item in raw.split(","))
        """,
            id="aliased-imports-dict-field",
        ),
    ],
)
def test_reports_raw_splitter_without_nodecode(source: str) -> None:
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ424"
    assert findings[0].severity == "error"
    assert "split_" in findings[0].message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _split_emails_settings(
                "emails: Annotated[list[str], NoDecode]",
                header="from typing import Annotated\nfrom pydantic_settings import NoDecode",
            ),
            id="annotated-with-nodecode",
        ),
        pytest.param(
            _settings_class(
                'retries: int\n@field_validator("retries", mode="before")\n'
                "@classmethod\ndef parse_retries(cls, value):\n    return int(value)",
            ),
            id="non-complex-int-field",
        ),
        pytest.param(
            """
        from pydantic import BaseModel, field_validator
        class Payload(BaseModel):
            values: list[str]
            @field_validator("values", mode="before")
            @classmethod
            def split_values(cls, value):
                return value.split(",")
        """,
            id="plain-pydantic-base-model",
        ),
        pytest.param(
            _settings_class(
                'values: list[str]\n@field_validator("values", mode="after")\n'
                "@classmethod\ndef normalize(cls, value):\n    return sorted(value)",
            ),
            id="after-mode-validator",
        ),
    ],
)
def test_ignores_safe_or_unrelated_validators(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "config",
    [
        "model_config = SettingsConfigDict(enable_decoding=False)",
        'model_config = {"enable_decoding": False}',
        "model_config = dict(enable_decoding=False)",
        "class Config:\n    enable_decoding = False",
        "class Config:\n    enable_decoding: bool = False",
    ],
)
def test_ignores_settings_classes_that_statically_disable_decoding(config: str) -> None:
    assert _check(_settings_with_config(config)) == []


@pytest.mark.parametrize(
    "config",
    [
        "model_config = SettingsConfigDict(enable_decoding=True)",
        'model_config = {"enable_decoding": DECODING_ENABLED}',
        "model_config = make_config(enable_decoding=False)",
        "class Config:\n    enable_decoding = DECODING_ENABLED",
    ],
)
def test_does_not_assume_dynamic_or_unrelated_config_disables_decoding(config: str) -> None:
    assert len(_check(_settings_with_config(config))) == 1


def test_ignores_class_with_custom_settings_sources() -> None:
    source = _split_emails_settings(
        "emails: list[str]\n@classmethod\ndef settings_customise_sources(cls, settings_cls, **sources):\n"
        '    return (sources["env_settings"],)',
    )
    assert _check(source) == []


def test_force_decode_retains_finding_when_class_disables_decoding() -> None:
    source = _split_emails_settings(
        "model_config = SettingsConfigDict(enable_decoding=False)\nemails: Annotated[list[str], ForceDecode]",
        header="from typing import Annotated\nfrom pydantic_settings import ForceDecode, SettingsConfigDict",
    )
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ424"


def test_excludes_ambiguous_multi_field_validator() -> None:
    source = _settings_class(
        'emails: list[str]\ngroups: tuple[str, ...]\n@field_validator("emails", "groups", mode="before")\n'
        '@classmethod\ndef split_values(cls, value):\n    return value.split(",")',
    )
    assert _check(source) == []


def test_reports_field_only_once_across_multiple_validators() -> None:
    source = _settings_class(
        'emails: list[str]\n@field_validator("emails", mode="before")\n'
        '@classmethod\ndef split_emails(cls, value):\n    return value.split(",")\n'
        '@field_validator("emails", mode="before")\n'
        '@classmethod\ndef split_emails_again(cls, value):\n    return value.split(";")',
    )
    assert len(_check(source)) == 1


def test_class_keyword_can_disable_decoding() -> None:
    assert _check(_split_emails_settings(base="BaseSettings, enable_decoding=False")) == []


def test_explicit_config_after_unknown_unpack_disables_decoding() -> None:
    config = 'model_config = {**BASE_CONFIG, "enable_decoding": False}'
    assert _check(_settings_with_config(config)) == []


def test_unknown_unpack_after_explicit_config_does_not_prove_decoding_disabled() -> None:
    config = 'model_config = {"enable_decoding": False, **BASE_CONFIG}'
    assert len(_check(_settings_with_config(config))) == 1


def test_nested_force_decode_retains_finding_when_class_disables_decoding() -> None:
    source = _split_emails_settings(
        "model_config = SettingsConfigDict(enable_decoding=False)\n"
        'emails: Annotated[Annotated[list[str], ForceDecode], "documented"]',
        header="from typing import Annotated\nfrom pydantic_settings import ForceDecode, SettingsConfigDict",
    )
    assert len(_check(source)) == 1


def test_value_and_info_signature_uses_first_parameter_as_value() -> None:
    source = _settings_class(
        'emails: list[str]\n@field_validator("emails", mode="before")\n'
        '@staticmethod\ndef split_emails(value, info):\n    return value.split(",")',
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("method_decorator", "signature", "split_target", "expected"),
    [
        ("classmethod", "kls, value", "value", 1),
        ("staticmethod", "cls, info", "cls", 1),
        ("staticmethod", "self", "self", 1),
        ("staticmethod", "context, value", "value", 0),
    ],
)
def test_value_parameter_follows_method_decorator(
    method_decorator: str,
    signature: str,
    split_target: str,
    expected: int,
) -> None:
    source = _settings_class(
        f'emails: list[str]\n@field_validator("emails", mode="before")\n'
        f'@{method_decorator}\ndef split_emails({signature}):\n    return {split_target}.split(",")',
    )
    assert len(_check(source)) == expected


def test_conditional_programmatic_init_splitter_is_excluded() -> None:
    source = _settings_class(
        'values: list[str]\n@field_validator("values", mode="before")\n@classmethod\n'
        'def accept_init_csv(cls, value):\n    if isinstance(value, str) and not value.startswith("["):\n'
        '        return value.split(",")\n    return value',
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "expression",
    [
        'value.split(",") if isinstance(value, str) else value',
        'isinstance(value, str) and value.split(",") or value',
        'next((value.split(",") for _ in ()), value)',
        'False and value.split(",")',
    ],
)
def test_conditional_or_lazy_return_splitter_is_excluded(expression: str) -> None:
    source = _settings_class(
        f'values: list[str]\n@field_validator("values", mode="before")\n'
        f"@classmethod\ndef split_values(cls, value):\n    return {expression}",
    )
    assert _check(source) == []


def test_all_literal_validator_targets_must_name_one_field() -> None:
    source = _settings_class(
        'emails: list[str]\nlabel: str\n@field_validator("emails", "label", mode="before")\n'
        '@classmethod\ndef split_values(cls, value):\n    return value.split(",")',
    )
    assert _check(source) == []


@pytest.mark.parametrize("extra_target", ["OTHER", "*FIELDS"])
def test_dynamic_validator_targets_are_not_assumed_single_field(extra_target: str) -> None:
    source = _settings_class(
        f'emails: list[str]\nlabel: str\n@field_validator("emails", {extra_target}, mode="before")\n'
        '@classmethod\ndef split_values(cls, value):\n    return value.split(",")',
        header='OTHER = "label"\nFIELDS = ("label",)',
    )
    assert _check(source) == []


@pytest.mark.parametrize("attribute", ["value . split"])
def test_split_prefilter_does_not_depend_on_attribute_spacing(attribute: str) -> None:
    source = _settings_class(
        'values: list[str]\n@field_validator("values", mode="before")\n'
        f'@classmethod\ndef split_values(cls, value):\n    return {attribute}(",")',
    )
    assert len(_check(source)) == 1


def test_split_prefilter_allows_explicit_line_continuation() -> None:
    source = _settings_class(
        'values: list[str]\n@field_validator("values", mode="before")\n'
        '@classmethod\ndef split_values(cls, value):\n    return value. \\\n        split(",")',
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize("config_import", ["from pydantic import ConfigDict", "import pydantic as pd"])
def test_pydantic_config_dict_can_disable_decoding(config_import: str) -> None:
    config_call = "pd.ConfigDict" if " as pd" in config_import else "ConfigDict"
    source = _settings_class(
        f"model_config = {config_call}(enable_decoding=False)\nvalues: list[str]\n"
        '@field_validator("values", mode="before")\n'
        '@classmethod\ndef split_values(cls, value):\n    return value.split(",")',
        header=config_import,
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    ("field_suffix", "validator_suffix", "expected"),
    [
        ("  # sarj-noqa: SARJ424", "", 0),
        ("", "  # sarj-noqa: SARJ424", 0),
        ("  # sarj-noqa: SARJ999", "", 1),
        ("", "  # sarj-noqa: SARJ999", 1),
    ],
)
def test_exact_suppression(
    field_suffix: str,
    validator_suffix: str,
    expected: int,
) -> None:
    source = _settings_class(
        f'emails: list[str]{field_suffix}\n@field_validator("emails", mode="before")\n'
        f'@classmethod\ndef split_emails(cls, value):{validator_suffix}\n    return value.split(",")',
    )
    assert len(_check(source)) == expected


def test_abstract_collections_before_validator_and_module_configs(subtests: pytest.Subtests) -> None:
    for case, source, expected in [
        (
            "collections-abc-sequence",
            _split_emails_settings("emails: Sequence[str]", header="from collections.abc import Sequence"),
            1,
        ),
        (
            "optional-mapping-union",
            _settings_class(
                'pairs: Mapping[str, str] | None = None\n@field_validator("pairs", mode="before")\n'
                "@classmethod\ndef split_pairs(cls, value):\n"
                '    return dict(item.split("=") for item in value.split(","))',
                header="from collections.abc import Mapping",
            ),
            1,
        ),
        (
            "annotated-before-validator-helper-without-nodecode",
            """
            from typing import Annotated
            from pydantic import BeforeValidator
            from pydantic_settings import BaseSettings
            def _split_csv(raw: str) -> tuple[str, ...]:
                return tuple(raw.split(","))
            class Settings(BaseSettings):
                emails: Annotated[tuple[str, ...], BeforeValidator(_split_csv)]
            """,
            1,
        ),
        (
            "annotated-before-validator-lambda-without-nodecode",
            """
            from collections.abc import Sequence
            from typing import Annotated
            from pydantic import BeforeValidator
            from pydantic_settings import BaseSettings
            class Settings(BaseSettings):
                emails: Annotated[Sequence[str], BeforeValidator(lambda v: v.split(","))]
            """,
            1,
        ),
        (
            "annotated-before-validator-with-nodecode",
            """
            from typing import Annotated
            from pydantic import BeforeValidator
            from pydantic_settings import BaseSettings, NoDecode
            def _split_csv(raw: str) -> tuple[str, ...]:
                return tuple(raw.split(","))
            class Settings(BaseSettings):
                emails: Annotated[tuple[str, ...], NoDecode, BeforeValidator(_split_csv)]
            """,
            0,
        ),
        (
            "annotated-before-validator-guarded-isinstance",
            """
            from typing import Annotated
            from pydantic import BeforeValidator
            from pydantic_settings import BaseSettings
            def _split_csv(raw: object) -> object:
                return tuple(raw.split(",")) if isinstance(raw, str) else raw
            class Settings(BaseSettings):
                emails: Annotated[tuple[str, ...], BeforeValidator(_split_csv)]
            """,
            0,
        ),
        (
            "module-config-constant-disables-decoding",
            _split_emails_settings(
                "model_config = _NO_DECODE\nemails: list[str]",
                header=(
                    "from pydantic_settings import SettingsConfigDict\n"
                    "_NO_DECODE = SettingsConfigDict(enable_decoding=False)"
                ),
            ),
            0,
        ),
        (
            "dict-union-reenables-decoding",
            _split_emails_settings(
                'model_config = _NO_DECODE | {"enable_decoding": True}\nemails: list[str]',
                header=(
                    "from pydantic_settings import SettingsConfigDict\n"
                    "_NO_DECODE = SettingsConfigDict(enable_decoding=False)"
                ),
            ),
            1,
        ),
    ]:
        with subtests.test(case):
            assert len(_check(source)) == expected
