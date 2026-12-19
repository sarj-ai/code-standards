from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts import Severity
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.require_hidden_settings_input import RequireHiddenSettingsInput


_RULE = RequireHiddenSettingsInput.id
_PATH = Path("app/settings.py")
_HEADER = (
    "from pathlib import Path\n"
    "from typing import Annotated, ClassVar, Optional\n"
    "from pydantic import AliasChoices, BaseModel, ConfigDict, Field, SecretBytes, SecretStr\n"
    "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
)
_HIDDEN = "    model_config = SettingsConfigDict(hide_input_in_errors=True)\n"
_HIDDEN_MIXIN = "class HiddenInputs(BaseModel):\n    model_config = ConfigDict(hide_input_in_errors=True)\n"
_SHOWN_MIXIN = "class ShownInputs(BaseModel):\n    model_config = ConfigDict(hide_input_in_errors=False)\n"


def _findings(source: str) -> list[tuple[int, str]]:
    return [(finding.line, finding.message) for finding in RequireHiddenSettingsInput().check(_PATH, _HEADER + source)]


def _flagged_lines(source: str) -> list[int]:
    offset = _HEADER.count("\n")
    return [line - offset for line, _ in _findings(source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireHiddenSettingsInput, analyze)


@pytest.mark.parametrize(
    "field",
    [
        "api_token: SecretStr",
        "signing_key: SecretBytes",
        "anything: SecretStr | None = None",
        "anything: Optional[SecretStr] = None",
        "anything: Annotated[SecretStr, Field(min_length=8)]",
        "client_secret: str",
        "webhook_secret: str | None = None",
        "openai_api_key: str = ''",
        "value: str = Field(alias='ZOHO_CLIENT_SECRET')",
        "value: str | None = Field(default=None, validation_alias=AliasChoices('TELEPHONY_API_KEY', 'LEGACY'))",
        "value: Annotated[str, Field(alias='METRICS_BEARER_TOKEN')]",
        "raw_password: bytes",
    ],
)
def test_reports_secret_fields_without_hidden_inputs(field: str) -> None:
    findings = RequireHiddenSettingsInput().check(_PATH, _HEADER + f"class Settings(BaseSettings):\n    {field}\n")
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert "Settings" in findings[0].message
    assert "hide_input_in_errors=True" in findings[0].message


@pytest.mark.parametrize(
    "field",
    [
        "google_application_credentials: Path | None = Field(default=None, alias='GOOGLE_APPLICATION_CREDENTIALS')",
        "credentials: dict[str, str] = {}",
        "password_retries: int = 3",
        "token_enabled: bool = False",
        "api_key_id: str",
        "has_secret: bool = False",
        "public_key: str | None = None",
        "region: str = Field(alias='AWS_REGION')",
        "_cached_token: str = ''",
        "default_token: ClassVar[str] = 'x'",
    ],
)
def test_ignores_fields_that_hold_no_secret_text(field: str) -> None:
    assert _findings(f"class Settings(BaseSettings):\n    {field}\n") == []


def test_names_every_exposed_field_in_one_class_diagnostic() -> None:
    findings = _findings(
        "class Settings(BaseSettings):\n    client_secret: str\n    api_token: SecretStr\n    region: str\n"
    )
    assert len(findings) == 1
    assert "(api_token, client_secret)" in findings[0][1]


@pytest.mark.parametrize(
    "config",
    [
        "    model_config = SettingsConfigDict(hide_input_in_errors=True)\n",
        "    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(frozen=True, hide_input_in_errors=True)\n",
        "    model_config = ConfigDict(hide_input_in_errors=True)\n",
        "    model_config = {'hide_input_in_errors': True}\n",
        "    model_config = dict(hide_input_in_errors=True)\n",
        "    model_config = {**SettingsConfigDict(env_prefix='APP_'), 'hide_input_in_errors': True}\n",
    ],
)
def test_accepts_every_literal_configuration_form(config: str) -> None:
    assert _findings(f"class Settings(BaseSettings):\n{config}    api_token: SecretStr\n") == []


def test_accepts_the_flag_as_a_class_keyword() -> None:
    assert _findings("class Settings(BaseSettings, hide_input_in_errors=True):\n    api_token: SecretStr\n") == []


@pytest.mark.parametrize(
    "source",
    [
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(hide_input_in_errors=False)\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = {'hide_input_in_errors': True, 'hide_input_in_errors': False}\n    api_token: SecretStr\n",
        "class Base(BaseSettings):\n" + _HIDDEN + "class Settings(Base):\n"
        "    model_config = SettingsConfigDict(hide_input_in_errors=False)\n    api_token: SecretStr\n",
        "class Base(BaseSettings):\n"
        + _HIDDEN
        + "class Settings(Base, hide_input_in_errors=False):\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n" + _HIDDEN + "    model_config = SettingsConfigDict(env_prefix='APP_')\n"
        "    model_config = SettingsConfigDict(hide_input_in_errors=False)\n    api_token: SecretStr\n",
    ],
)
def test_reports_an_explicit_false_that_overrides_the_flag(source: str) -> None:
    assert len(_findings(source)) == 1


def test_inherits_the_flag_through_multiple_levels() -> None:
    source = (
        "class Root(BaseSettings):\n"
        + _HIDDEN
        + "class Middle(Root):\n    model_config = SettingsConfigDict(env_prefix='APP_')\n"
        + "class Leaf(Middle):\n    client_secret: str\n"
    )
    assert _findings(source) == []


def test_reports_the_leaf_that_adds_a_secret_below_unflagged_levels() -> None:
    source = (
        "class Root(BaseSettings):\n    region: str = 'x'\n"
        "class Middle(Root):\n    model_config = SettingsConfigDict(env_prefix='APP_')\n"
        "class Leaf(Middle):\n    client_secret: str\n"
    )
    assert _flagged_lines(source) == [5]


def test_reports_an_exposure_once_at_the_class_that_declares_it() -> None:
    source = (
        "class Base(BaseSettings):\n    client_secret: str\n"
        "class Inherits(Base):\n    region: str = 'x'\n"
        "class AddsSecret(Base):\n    api_token: SecretStr\n"
    )
    findings = _findings(source)
    offset = _HEADER.count("\n")
    assert [line - offset for line, _ in findings] == [1, 5]
    assert "(api_token)" in findings[1][1]


def test_reports_an_inherited_secret_once_its_owner_is_fixed_but_the_child_reopens_it() -> None:
    source = (
        "class Base(BaseSettings):\n" + _HIDDEN + "    client_secret: str\n"
        "class Child(Base):\n    model_config = SettingsConfigDict(hide_input_in_errors=False)\n"
    )
    assert _flagged_lines(source) == [4]


def test_drops_an_inherited_secret_that_a_child_redeclares_as_non_secret() -> None:
    source = (
        "class Base(BaseSettings):\n" + _HIDDEN + "    client_secret: str\n"
        "class Child(Base):\n    model_config = SettingsConfigDict(hide_input_in_errors=False)\n"
        "    client_secret: Path\n"
    )
    assert _findings(source) == []


@pytest.mark.parametrize(
    "bases",
    ["HiddenInputs, BaseSettings", "BaseSettings, HiddenInputs", "ShownInputs, HiddenInputs, BaseSettings"],
)
def test_accepts_a_mixin_that_supplies_the_flag_last(bases: str) -> None:
    source = _HIDDEN_MIXIN + _SHOWN_MIXIN + f"class Settings({bases}):\n    api_token: SecretStr\n"
    assert _findings(source) == []


def test_reports_when_a_later_mixin_turns_the_flag_off() -> None:
    source = (
        _HIDDEN_MIXIN
        + _SHOWN_MIXIN
        + "class Settings(HiddenInputs, ShownInputs, BaseSettings):\n    api_token: SecretStr\n"
    )
    assert _flagged_lines(source) == [5]


def test_reports_a_secret_declared_on_a_plain_model_mixin() -> None:
    source = "class Credentials(BaseModel):\n    api_token: str\nclass Settings(Credentials, BaseSettings):\n    region: str\n"
    assert _flagged_lines(source) == [3]


@pytest.mark.parametrize(
    "source",
    [
        "class Settings(BaseModel):\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    region: str\n    enabled: bool = False\n",
        "class Settings:\n    api_token: str\n",
    ],
)
def test_ignores_models_and_settings_without_both_conditions(source: str) -> None:
    assert _findings(source) == []


@pytest.mark.parametrize(
    "header",
    [
        "from pydantic_settings import BaseSettings as AppSettings\nfrom pydantic import SecretStr\n",
        "import pydantic_settings as ps\nimport pydantic\n",
        "from pydantic_settings.main import BaseSettings as AppSettings\nfrom pydantic.types import SecretStr\n",
    ],
)
def test_resolves_aliased_provider_imports(header: str) -> None:
    base = "ps.BaseSettings" if "as ps" in header else "AppSettings"
    secret = "pydantic.SecretStr" if "import pydantic\n" in header else "SecretStr"
    source = header + f"class Settings({base}):\n    api_token: {secret}\n"
    assert len(RequireHiddenSettingsInput().check(_PATH, source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "from pydantic.v1 import BaseSettings\nclass Settings(BaseSettings):\n    api_token: str\n",
        "class BaseSettings:\n    pass\nclass Settings(BaseSettings):\n    api_token: str\n",
        "from vendor import SharedSettings\nclass Settings(SharedSettings):\n    api_token: str\n",
        "from pydantic_settings import BaseSettings\nfrom vendor import Mixin\nclass Settings(Mixin, BaseSettings):\n    api_token: str\n",
        "from pydantic_settings import *\nclass Settings(BaseSettings):\n    api_token: str\n",
    ],
)
def test_abstains_without_a_provable_settings_identity(source: str) -> None:
    assert RequireHiddenSettingsInput().check(_PATH, source) == []


@pytest.mark.parametrize(
    "source",
    [
        "class Settings(BaseSettings):\n    model_config = build_config()\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = {'hide_input_in_errors': True, **shared}\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(hide_input_in_errors=HIDE)\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(**shared)\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict()\n    model_config |= shared\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    class Config:\n        hide_input_in_errors = True\n    api_token: SecretStr\n",
        "class Settings(BaseSettings, metaclass=Meta):\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    api_token: SecretStr\nSettings.model_config['hide_input_in_errors'] = True\n",
        "@decorate\nclass Settings(BaseSettings):\n    api_token: SecretStr\n",
        "class Base(BaseSettings):\n    model_config = build_config()\nclass Settings(Base):\n    api_token: SecretStr\n",
    ],
)
def test_abstains_on_opaque_configuration(source: str) -> None:
    assert _findings(source) == []


def test_terminates_on_cyclic_ancestry() -> None:
    assert _findings("class A(B):\n    api_token: str\nclass B(A):\n    api_token: str\n") == []


@pytest.mark.parametrize(("code", "expected"), [("SARJ575", 0), ("SARJ574", 1)])
def test_respects_only_exact_suppressions(code: str, expected: int) -> None:
    source = f"class Settings(BaseSettings):  # sarj-noqa: {code} -- Local fixture uses dummy values.\n    api_token: SecretStr\n"
    assert len(_findings(source)) == expected


def test_skips_generated_sources() -> None:
    source = _HEADER + "class Settings(BaseSettings):\n    api_token: SecretStr\n"
    assert RequireHiddenSettingsInput().check(Path("generated/settings.py"), source) == []


def _project_findings(tmp_path: Path, base_source: str, source: str) -> int:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "test-package"\nversion = "0.1.0"\n')
    base = tmp_path / "base.py"
    path = tmp_path / "settings.py"
    rule = RequireHiddenSettingsInput()
    rule.prepare(ProjectIndexSet.build([base, path], {base: base_source, path: source}))
    return len(rule.check(path, source))


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ("    model_config = SettingsConfigDict(hide_input_in_errors=True)\n", 0),
        ("    model_config = SettingsConfigDict(env_prefix='APP_')\n", 1),
    ],
)
def test_follows_imported_settings_bases(tmp_path: Path, config: str, expected: int) -> None:
    base_source = (
        "from pydantic_settings import BaseSettings, SettingsConfigDict\nclass GroupedSettings(BaseSettings):\n"
        + config
    )
    source = (
        "from pydantic_settings import SettingsConfigDict\nfrom base import GroupedSettings\n"
        "class AgentSettings(GroupedSettings):\n    model_config = SettingsConfigDict(env_prefix='AGENT_')\n"
        "    api_key: str\n"
    )
    assert _project_findings(tmp_path, base_source, source) == expected


def test_abstains_for_a_shadowed_imported_settings_base(tmp_path: Path) -> None:
    base_source = (
        "from pydantic_settings import BaseSettings\nBaseSettings = object\nclass Shared(BaseSettings):\n    pass\n"
    )
    source = "from base import Shared\nclass Settings(Shared):\n    api_key: str\n"
    assert _project_findings(tmp_path, base_source, source) == 0


@pytest.mark.parametrize(
    ("body", "expected_body"),
    [
        (
            "class Settings(BaseSettings):\n    api_token: SecretStr\n    region: str\n",
            "class Settings(BaseSettings):\n" + _HIDDEN + "    api_token: SecretStr\n    region: str\n",
        ),
        (
            "class Settings(BaseSettings):\n    '''App settings.'''\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n    '''App settings.'''\n" + _HIDDEN + "    api_token: SecretStr\n",
        ),
        (
            "class Settings(BaseSettings):\n    '''App settings.\n\n    Loaded from env.\n    '''\n\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n    '''App settings.\n\n    Loaded from env.\n    '''\n\n"
            + _HIDDEN
            + "    api_token: SecretStr\n",
        ),
        (
            "class Settings(\n    BaseSettings,\n):\n    api_token: SecretStr\n",
            "class Settings(\n    BaseSettings,\n):\n" + _HIDDEN + "    api_token: SecretStr\n",
        ),
        (
            "class Settings(BaseSettings):\n    @property\n    def label(self) -> str:\n        return 'x'\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n"
            + _HIDDEN
            + "    @property\n    def label(self) -> str:\n        return 'x'\n    api_token: SecretStr\n",
        ),
        (
            "class Settings(BaseSettings):\n    model_config = SettingsConfigDict()\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n" + _HIDDEN + "    api_token: SecretStr\n",
        ),
        (
            "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='APP_')\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='APP_', hide_input_in_errors=True)\n    api_token: SecretStr\n",
        ),
        (
            "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='APP_',)\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='APP_', hide_input_in_errors=True)\n    api_token: SecretStr\n",
        ),
        (
            "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='APP_', )\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='APP_', hide_input_in_errors=True)\n    api_token: SecretStr\n",
        ),
        (
            "class Settings(BaseSettings):\n    model_config = ConfigDict(frozen=True)\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)\n    api_token: SecretStr\n",
        ),
        (
            "class Settings(BaseSettings):\n    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(env_prefix='APP_')\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(env_prefix='APP_', hide_input_in_errors=True)\n    api_token: SecretStr\n",
        ),
        (
            "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='αβγ_')  # keep\n    api_token: SecretStr\n",
            "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='αβγ_', hide_input_in_errors=True)  # keep\n    api_token: SecretStr\n",
        ),
    ],
)
def test_autofix_rewrites_safe_direct_settings_classes(body: str, expected_body: str) -> None:
    source = _HEADER + body
    expected = _HEADER + expected_body
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert RequireHiddenSettingsInput().check(_PATH, fixed) == []
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed
    assert fix_source(_PATH, source, rule_ids=[]) == source


def test_autofix_supports_neutral_bases() -> None:
    source = (
        "from abc import ABC\n"
        "from pydantic import SecretStr\n"
        "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
        "class Settings(BaseSettings, ABC):\n"
        "    api_token: SecretStr\n"
    )
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert _HIDDEN in fixed
    assert RequireHiddenSettingsInput().check(_PATH, fixed) == []


def test_autofix_preserves_crlf_line_endings() -> None:
    source = (
        _HEADER + "class First(BaseSettings):\n    api_token: SecretStr\n"
        "class Second(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='S_')\n    client_secret: str\n"
    ).replace("\n", "\r\n")
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert "\n" not in fixed.replace("\r\n", "")
    assert "    model_config = SettingsConfigDict(hide_input_in_errors=True)\r\n" in fixed
    assert "SettingsConfigDict(env_prefix='S_', hide_input_in_errors=True)\r\n" in fixed
    assert RequireHiddenSettingsInput().check(_PATH, fixed) == []


def test_autofix_handles_multiple_findings_in_one_file() -> None:
    source = (
        _HEADER
        + "class First(BaseSettings):\n    api_token: SecretStr\n"
        + "class Second(BaseSettings):\n    model_config = ConfigDict(frozen=True)\n    client_secret: str\n"
    )
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert RequireHiddenSettingsInput().check(_PATH, fixed) == []
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed


def test_autofix_leaves_unicode_line_separator_source_unchanged() -> None:
    source = _HEADER + "MARKER = 'a\u2028b'\nclass Settings(BaseSettings):\n    api_token: SecretStr\n"
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed == source


def test_autofix_respects_suppression_as_noop() -> None:
    source = (
        _HEADER
        + "class Settings(BaseSettings):  # sarj-noqa: SARJ575 -- Fixture uses dummy token.\n    api_token: SecretStr\n"
    )
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "body",
    [
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(hide_input_in_errors=False)\n    api_token: SecretStr\n",
        "class Settings(BaseSettings, hide_input_in_errors=False):\n    api_token: SecretStr\n",
        "class Settings(BaseSettings, frozen=True):\n    api_token: SecretStr\n",
        "class Base(BaseSettings):\n    region: str = 'us'\nclass Settings(Base):\n    api_token: SecretStr\n",
        "class Credentials(BaseModel):\n    api_token: str\nclass Settings(Credentials, BaseSettings):\n    region: str\n",
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix='A_')\n    model_config = SettingsConfigDict(env_prefix='B_')\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = {'env_prefix': 'APP_'}\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = {**SettingsConfigDict(env_prefix='APP_'), 'hide_input_in_errors': False}\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = dict(env_prefix='APP_')\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(\n        env_prefix='APP_',\n    )\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(\n        env_prefix='APP_',  # keep prefix\n    )\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    # Secret loaded from env\n    api_token: SecretStr\n",
        "class Settings(BaseSettings):\n    '''Doc.'''\n    # Secret loaded from env\n    api_token: SecretStr\n",
        "class Settings(BaseSettings): api_token: SecretStr\n",
        "class Settings(BaseSettings): model_config = SettingsConfigDict(); api_token: SecretStr\n",
    ],
)
def test_autofix_bails_out_on_unsafe_shapes_while_keeping_diagnostic(body: str) -> None:
    source = _HEADER + body
    findings = RequireHiddenSettingsInput().check(_PATH, source)
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "path",
    [
        pytest.param(Path("tests/test_settings.py"), id="test-file"),
        pytest.param(Path("tests/conftest.py"), id="conftest"),
    ],
)
def test_autofix_bails_out_on_test_and_test_support_paths(path: Path) -> None:
    source = _HEADER + "class Settings(BaseSettings):\n    api_token: SecretStr\n"
    findings = RequireHiddenSettingsInput().check(path, source)
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(path, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "source",
    [
        "from pydantic import SecretStr\nfrom pydantic_settings import BaseSettings\nclass Settings(BaseSettings):\n    api_token: SecretStr\n",
        "from pydantic import SecretStr\nimport pydantic_settings\nclass Settings(pydantic_settings.BaseSettings):\n    api_token: SecretStr\n",
        "from pydantic import SecretStr\nfrom pydantic_settings import BaseSettings, SettingsConfigDict as AppConfig\nclass Settings(BaseSettings):\n    api_token: SecretStr\n",
        "from pydantic import SecretStr\nfrom pydantic_settings import BaseSettings\nclass Settings(BaseSettings):\n    api_token: SecretStr\nfrom pydantic_settings import SettingsConfigDict\n",
    ],
)
def test_autofix_bails_out_when_settings_config_dict_is_unavailable_at_runtime(source: str) -> None:
    findings = RequireHiddenSettingsInput().check(_PATH, source)
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


def test_autofix_is_noop_when_settings_config_dict_is_type_checking_only() -> None:
    source = (
        "from __future__ import annotations\n"
        "from typing import TYPE_CHECKING\n"
        "from pydantic import SecretStr\n"
        "from pydantic_settings import BaseSettings\n"
        "if TYPE_CHECKING:\n"
        "    from pydantic_settings import SettingsConfigDict\n"
        "class Settings(BaseSettings):\n"
        "    api_token: SecretStr\n"
    )
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            (
                "BASE = SettingsConfigDict(env_prefix='APP_')\n"
                "class Settings(BaseSettings):\n"
                "    model_config = BASE\n"
                "    api_token: SecretStr\n"
            ),
            1,
        ),
        (
            (
                "BASE = SettingsConfigDict(env_prefix='APP_', hide_input_in_errors=True)\n"
                "class Settings(BaseSettings):\n"
                "    model_config = BASE\n"
                "    api_token: SecretStr\n"
            ),
            0,
        ),
        (
            (
                "BASE = SettingsConfigDict(hide_input_in_errors=True)\n"
                "class Settings(BaseSettings):\n"
                "    model_config = BASE | {'env_prefix': 'APP_'}\n"
                "    api_token: SecretStr\n"
            ),
            0,
        ),
        (
            (
                "BASE = SettingsConfigDict(hide_input_in_errors=True)\n"
                "class Settings(BaseSettings):\n"
                "    model_config = BASE | {'hide_input_in_errors': False}\n"
                "    api_token: SecretStr\n"
            ),
            1,
        ),
        (
            (
                "BASE = SettingsConfigDict(env_prefix='APP_')\n"
                "class Settings(BaseSettings):\n"
                "    model_config = BASE | {'hide_input_in_errors': True}\n"
                "    api_token: SecretStr\n"
            ),
            0,
        ),
        (
            (
                "BASE = SettingsConfigDict(env_prefix='APP_')\n"
                "BASE['hide_input_in_errors'] = True\n"
                "class Settings(BaseSettings):\n"
                "    model_config = BASE\n"
                "    api_token: SecretStr\n"
            ),
            0,
        ),
        (
            (
                "BASE = SettingsConfigDict(env_prefix='APP_')\n"
                "BASE.update({'hide_input_in_errors': True})\n"
                "class Settings(BaseSettings):\n"
                "    model_config = BASE\n"
                "    api_token: SecretStr\n"
            ),
            0,
        ),
    ],
)
def test_module_config_constants_and_dict_unions(body: str, expected: int) -> None:
    source = _HEADER + body
    findings = RequireHiddenSettingsInput().check(_PATH, source)
    assert len(findings) == expected
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("api_token: Secret[str]", 1),
        ("signing_key: Secret[bytes] | None = None", 1),
        ("api_token: StrictStr", 1),
        ("client_secret: StrictBytes", 1),
        ("webhook_secret_url: AnyHttpUrl", 1),
        ("db_password_dsn: PostgresDsn", 1),
        ("public_base_url: HttpUrl", 0),
        ("database_url: PostgresDsn", 0),
    ],
)
def test_generic_secret_and_pydantic_text_types(declaration: str, expected: int) -> None:
    source = (
        "from pydantic import AnyHttpUrl, HttpUrl, PostgresDsn, Secret, StrictBytes, StrictStr\n"
        "from pydantic_settings import BaseSettings\n"
        f"class Settings(BaseSettings):\n    {declaration}\n"
    )
    assert len(RequireHiddenSettingsInput().check(_PATH, source)) == expected
