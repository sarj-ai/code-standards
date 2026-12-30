from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze, main
from sarj_python_lint.rule_base import Diagnostic, RuleExample, Severity
from sarj_python_lint.rules.no_hidden_constructor_fallback import (
    NoHiddenConstructorFallback,
)


@dataclass(slots=True)
class _CallbackState:
    parse_calls: int = 0


def _check(source: str, path: Path = Path("service.py")) -> list[Diagnostic]:
    return NoHiddenConstructorFallback().check(path, source)


_PUBLIC_EXAMPLES = NoHiddenConstructorFallback.public_examples()


@pytest.mark.parametrize(("example_id", "example"), tuple(_PUBLIC_EXAMPLES.items()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(tmp_path: Path, example_id: str, example: RuleExample) -> None:
    root = tmp_path / example_id
    for item_path, item_source in example.files.items():
        target = root / item_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item_source, encoding="utf-8")
    focus = root / example.focus_path

    findings = NoHiddenConstructorFallback().check(focus, example.focus_source)

    assert len(findings) == example.expected_count


def test_ignores_branch_local_settings_binding() -> None:
    source = """
from app.config import settings

class Service:
    def __init__(self, *, model: str | None = None):
        if use_override():
            settings = override_settings()
        self.model = model or settings.MODEL
"""

    assert _check(source) == []


_AMBIENT_SETTINGS_CLASS = (
    "from pydantic_settings import BaseSettings\nclass Settings(BaseSettings):\n    MODEL: str='ambient'\n"
)
_AMBIENT_SETTINGS_INSTANCE = f"{_AMBIENT_SETTINGS_CLASS}settings=Settings()\n"
_GENERATOR_AND_RUN_SOURCE = (
    "from app.config import settings\n"
    "class Generator:\n"
    "    def __init__(self, *, model: str | None = None):\n"
    "        self.model=model or settings.MODEL\n"
    "def run(model=None):\n"
    "    return model or settings.MODEL\n"
)


def _generator_source(
    body: str = "self.model = model or settings.MODEL",
    *,
    imports: str = "from app.config import settings",
    signature: str = "*, model: str | None = None",
) -> str:
    indented = "\n".join(f"        {line}" for line in body.splitlines())
    return f"{imports}\n\nclass Generator:\n    def __init__(self, {signature}) -> None:\n{indented}\n"


def _settings_project(tmp_path: Path, service_source: str, *, include_caller: bool = True) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "config.py").write_text(
        "from pydantic_settings import BaseSettings\n"
        "class Settings(BaseSettings):\n"
        "    MODEL: str = 'model'\n"
        "settings = Settings()\n"
    )
    service = package / "service.py"
    caller = "\ngenerator = Generator(model='explicit')\n" if include_caller else "\n"
    service.write_text(f"{service_source}{caller}")
    return service


def test_reused_rule_observes_dependency_edits_without_a_prepared_session(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source())
    config = service.with_name("config.py")
    settings_source = config.read_text()
    service_source = service.read_text()
    rule = NoHiddenConstructorFallback()

    assert len(rule.check(service, service_source)) == 1
    config.write_text(
        "from dataclasses import dataclass\n"
        "@dataclass\n"
        "class Settings:\n"
        "    MODEL: str = 'model'\n"
        "settings = Settings()\n"
    )
    assert rule.check(service, service_source) == []
    config.write_text(settings_source)
    assert len(rule.check(service, service_source)) == 1


@pytest.mark.parametrize(
    "provider",
    [
        f"{_AMBIENT_SETTINGS_INSTANCE}class State:\n    MODEL='explicit'\nsettings=State()\n",
        f"{_AMBIENT_SETTINGS_CLASS}class Settings:\n    MODEL='explicit'\nsettings=Settings()\n",
        f"{_AMBIENT_SETTINGS_INSTANCE}if enabled:\n    settings=explicit_state\n",
        f"{_AMBIENT_SETTINGS_INSTANCE}match explicit_state:\n    case settings:\n        pass\n",
        f"{_AMBIENT_SETTINGS_INSTANCE}def replace():\n    global settings\n    settings=explicit_state\n",
        (
            "from pydantic_settings import BaseSettings\nif enabled:\n    from application import State as BaseSettings\n"
            "class Settings(BaseSettings):\n    MODEL: str='ambient'\nsettings=Settings()\n"
        ),
        f"{_AMBIENT_SETTINGS_CLASS}Settings=ExplicitState\nclass Derived(Settings):\n    pass\nsettings=Derived()\n",
        f"{_AMBIENT_SETTINGS_INSTANCE}def configure(unused=(settings := explicit_state)):\n    pass\n",
        f"{_AMBIENT_SETTINGS_INSTANCE}replacements=[(settings := explicit_state) for _ in range(1)]\n",
        f"{_AMBIENT_SETTINGS_INSTANCE}from application import *\n",
        (
            "from pydantic_settings import BaseSettings\ndef replace(cls):\n    return ExplicitState\n@replace\n"
            "class Settings(BaseSettings):\n    MODEL: str='ambient'\nsettings=Settings()\n"
        ),
        (
            "from pydantic_settings import BaseSettings\nclass ParentSettings(BaseSettings):\n    MODEL: str='ambient'\n"
            "def replace(cls):\n    return ExplicitState\n@replace\nclass Settings(ParentSettings):\n    pass\nsettings=Settings()\n"
        ),
    ],
    ids=(
        "instance-replaced",
        "class-replaced",
        "conditional-state",
        "pattern-state",
        "global-writer",
        "settings-base-replaced",
        "inherited-base-rebound",
        "default-walrus-replaces-instance",
        "comprehension-walrus-replaces-instance",
        "wildcard-replaces-instance",
        "decorator-replaces-class",
        "decorator-replaces-derived-class",
    ),
)
def test_unstable_provider_keeps_constructor_warning_ownership(tmp_path: Path, provider: str) -> None:
    service = _settings_project(tmp_path, _GENERATOR_AND_RUN_SOURCE)
    service.with_name("config.py").write_text(
        f"class ExplicitState:\n    MODEL='explicit'\nexplicit_state=ExplicitState()\nenabled=True\n{provider}"
    )
    (tmp_path / "application.py").write_text("State=type('State', (), {'MODEL': 'explicit'})\nsettings=State()\n")
    findings = analyze(["no-hidden-constructor-fallback", "no-nullable-dependency-fallback"], [service])
    assert findings == []


@pytest.mark.parametrize(
    "decorator",
    [
        "",
        "from typing import final\n@final\n",
        "import typing as hints\n@hints.final\n",
        "from typing_extensions import final as keep_class\n@keep_class\n",
    ],
    ids=("undecorated", "final", "qualified-final", "extensions-final"),
)
def test_stable_provider_preserves_existing_diagnostics(tmp_path: Path, decorator: str) -> None:
    service = _settings_project(tmp_path, _GENERATOR_AND_RUN_SOURCE)
    config = service.with_name("config.py")
    config.write_text(
        config.read_text().replace("class Settings(BaseSettings):", f"{decorator}class Settings(BaseSettings):")
        + "settings: Settings\ndef observe():\n    global settings\n    return settings.MODEL\n"
    )
    findings = analyze(["no-hidden-constructor-fallback", "no-nullable-dependency-fallback"], [service])
    assert [finding.code for finding in findings] == ["SARJ095", "SARJ469"]


@pytest.mark.parametrize(
    "fallback",
    [
        "os.getenv('API_KEY')",
        "os.environ.get('API_KEY')",
        "os.environ['API_KEY']",
        "operating_system.getenv('API_KEY')",
        "environment.get('API_KEY')",
        "read_env('API_KEY')",
    ],
)
def test_environment_fallbacks_are_library_api_and_stay_quiet(fallback: str) -> None:
    if fallback.startswith("operating_system"):
        imports = "import os as operating_system"
    elif fallback.startswith("environment"):
        imports = "from os import environ as environment"
    elif fallback.startswith("read_env"):
        imports = "from os import getenv as read_env"
    else:
        imports = "import os"
    assert (
        _check(
            f"""{imports}

class Client:
    def __init__(self, *, api_key: str | None = None) -> None:
        self.api_key = api_key or {fallback}

client = Client(api_key="explicit")
"""
        )
        == []
    )


@pytest.mark.parametrize(
    ("imports", "fallback"),
    [
        ("from app.config import settings", "settings.MODEL"),
        ("from app.config import settings as app_settings", "app_settings.MODEL"),
        ("import app.config as config", "config.settings.MODEL"),
    ],
)
def test_proven_pydantic_settings_fallbacks_warn(tmp_path: Path, imports: str, fallback: str) -> None:
    service = _settings_project(tmp_path, _generator_source(f"self.model = model or {fallback}", imports=imports))
    findings = _check(service.read_text(), service)
    assert len(findings) == 1
    assert findings[0].line == 4


def test_positional_or_keyword_optional_parameter_warns(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source(signature="model: str | None = None"))
    assert len(_check(service.read_text(), service)) == 1


def test_none_branch_assigning_receiver_field_warns(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source("if model is None:\n    self.model = settings.MODEL"))
    assert len(_check(service.read_text(), service)) == 1


def test_none_branch_assigning_unrelated_field_stays_quiet(tmp_path: Path) -> None:
    service = _settings_project(
        tmp_path, _generator_source("if model is None:\n    self.telemetry_label = settings.MODEL")
    )
    assert _check(service.read_text(), service) == []


@pytest.mark.parametrize(
    ("imports", "reexport_file", "reexport_source"),
    [
        ("from app.public_config import settings", "public_config.py", "from app.config import settings\n"),
        ("from app import settings", "__init__.py", "from .config import settings\n"),
    ],
    ids=("module-reexport", "package-relative-reexport"),
)
def test_reexported_settings_instance_is_resolved(
    tmp_path: Path, imports: str, reexport_file: str, reexport_source: str
) -> None:
    service = _settings_project(tmp_path, _generator_source(imports=imports))
    (service.parent / reexport_file).write_text(reexport_source)
    assert len(_check(service.read_text(), service)) == 1


@pytest.mark.parametrize(
    ("imports", "fallback"),
    [
        ("import app.config", "app.config.settings.MODEL"),
        ("from app import config", "config.settings.MODEL"),
    ],
)
def test_imported_settings_modules_are_resolved(tmp_path: Path, imports: str, fallback: str) -> None:
    service = _settings_project(tmp_path, _generator_source(f"self.model = model or {fallback}", imports=imports))
    assert len(_check(service.read_text(), service)) == 1


def test_imported_base_settings_subclass_is_resolved(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source())
    (service.parent / "base.py").write_text(
        "from pydantic_settings import BaseSettings\nclass AppSettings(BaseSettings):\n    MODEL: str = 'model'\n"
    )
    (service.parent / "config.py").write_text("from app.base import AppSettings\nsettings = AppSettings()\n")
    assert len(_check(service.read_text(), service)) == 1


def test_shadowed_settings_import_stays_quiet(tmp_path: Path) -> None:
    service = _settings_project(
        tmp_path, _generator_source(imports="from app.config import settings\nsettings = object()")
    )
    assert _check(service.read_text(), service) == []


@pytest.mark.parametrize("shadow", ["settings: object", "tenant: object"])
def test_constructor_scope_shadowing_stays_quiet(tmp_path: Path, shadow: str) -> None:
    prefix = "settings = tenant\n" if shadow.startswith("tenant") else "pass\n"
    service = _settings_project(
        tmp_path,
        _generator_source(
            f"{prefix}self.model = model or settings.MODEL", signature=f"{shadow}, *, model: str | None = None"
        ),
    )
    assert _check(service.read_text(), service) == []


def test_same_module_settings_instance_is_resolved(tmp_path: Path) -> None:
    path = tmp_path / "service.py"
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    source = (
        _generator_source(
            imports='from pydantic_settings import BaseSettings\n\nclass Settings(BaseSettings):\n    MODEL: str = "model"\n\nsettings = Settings()'
        )
        + '\ngenerator = Generator(model="explicit")\n'
    )
    path.write_text(source)
    assert len(_check(source, path)) == 1


def test_distribution_root_can_also_be_the_package_root(tmp_path: Path) -> None:
    package = tmp_path / "dashboard"
    package.mkdir()
    (package / "pyproject.toml").write_text("[project]\nname = 'dashboard'\nversion = '0.1.0'\n")
    (package / "__init__.py").write_text("")
    core = package / "core"
    core.mkdir()
    (core / "__init__.py").write_text("")
    (core / "config.py").write_text(
        "from pydantic_settings import BaseSettings\n"
        "class Settings(BaseSettings):\n"
        "    MODEL: str = 'model'\n"
        "settings: Settings = Settings()\n"
    )
    service = package / "service.py"
    source = (
        _generator_source(imports="from dashboard.core.config import settings")
        + '\ngenerator = Generator(model="explicit")\n'
    )
    service.write_text(source)
    assert len(_check(source, service)) == 1


def test_absolute_imports_resolve_in_src_layout(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    package = tmp_path / "src" / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "config.py").write_text(
        "from pydantic_settings import BaseSettings\n"
        "class Settings(BaseSettings):\n"
        "    MODEL: str = 'model'\n"
        "settings = Settings()\n"
    )
    service = package / "service.py"
    source = _generator_source() + '\ngenerator = Generator(model="explicit")\n'
    service.write_text(source)
    assert len(_check(source, service)) == 1


def test_aliased_constructor_call_is_a_composition_root(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source(), include_caller=False)
    (service.parent / "composition.py").write_text(
        "from app.service import Generator as ModelGenerator\ngenerator = ModelGenerator(model='explicit')\n"
    )
    assert len(_check(service.read_text(), service)) == 1


def test_reexported_constructor_call_is_a_composition_root(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source(), include_caller=False)
    (service.parent / "__init__.py").write_text("from .service import Generator\n")
    (service.parent / "composition.py").write_text(
        "from app import Generator\ngenerator = Generator(model='explicit')\n"
    )
    assert len(_check(service.read_text(), service)) == 1


def test_unrelated_same_named_call_is_not_a_composition_root(tmp_path: Path) -> None:
    service = _settings_project(
        tmp_path,
        _generator_source(
            imports="from app.config import settings\nfrom third_party import Generator as ThirdPartyGenerator"
        ),
        include_caller=False,
    )
    (service.parent / "composition.py").write_text(
        "from third_party import Generator\ngenerator = Generator(model='explicit')\n"
    )
    assert _check(service.read_text(), service) == []


def test_lexically_shadowed_call_is_not_a_composition_root(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source(), include_caller=False)
    (service.parent / "composition.py").write_text(
        "from app.service import Generator\ndef build(Generator):\n    return Generator()\n"
    )
    assert _check(service.read_text(), service) == []


def test_class_binding_does_not_shadow_import_inside_method(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source(), include_caller=False)
    (service.parent / "composition.py").write_text(
        "from app.service import Generator\n"
        "class Factory:\n"
        "    Generator = object\n"
        "    def build(self):\n"
        "        return Generator(model='explicit')\n"
    )
    assert len(_check(service.read_text(), service)) == 1


def test_comprehension_target_does_not_shadow_later_call(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source(), include_caller=False)
    (service.parent / "composition.py").write_text(
        "from app.service import Generator\n"
        "def build(items):\n"
        "    values = [Generator for Generator in items]\n"
        "    return Generator(model='explicit')\n"
    )
    assert len(_check(service.read_text(), service)) == 1


def test_comprehension_target_shadows_call_inside_comprehension(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source(), include_caller=False)
    (service.parent / "composition.py").write_text(
        "from app.service import Generator\ndef build(items):\n    return [Generator() for Generator in items]\n"
    )
    assert _check(service.read_text(), service) == []


def test_generated_call_is_not_a_composition_root(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source(), include_caller=False)
    (service.parent / "generated_composition.py").write_text(
        "# Generated by example-codegen. Do not edit.\n"
        "from app.service import Generator\n"
        "generator = Generator(model='explicit')\n"
    )
    assert _check(service.read_text(), service) == []


def test_composition_scan_parses_only_files_that_name_the_class(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _settings_project(tmp_path, _generator_source().replace("class Generator:", "class RareGenerator:"))
    service.write_text(service.read_text().replace("Generator(model='explicit')", "RareGenerator(model='explicit')"))
    for index in range(200):
        (service.parent / f"decoy_{index}.py").write_text("value = make_value()\n")

    callback_state = _CallbackState(parse_calls=0)
    original_parse = ast.parse

    def counting_parse(source: str, filename: str = "<unknown>") -> ast.Module:
        callback_state.parse_calls += 1
        return original_parse(source, filename=filename)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the test counts process-global parser calls.
        ast, "parse", counting_parse
    )
    assert len(_check(service.read_text(), service)) == 1
    assert callback_state.parse_calls < 10


def test_a_new_analysis_observes_a_new_project_composition_call(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source(), include_caller=False)
    source = service.read_text()

    assert _check(source, service) == []

    (service.parent / "composition.py").write_text(
        "from app.service import Generator\ngenerator = Generator(model='explicit')\n"
    )

    assert len(_check(source, service)) == 1


def test_last_duplicate_constructor_definition_wins(tmp_path: Path) -> None:
    service = _settings_project(
        tmp_path,
        _generator_source() + "\n    def __init__(self, *, model: str) -> None:\n        self.model = model\n",
    )
    assert _check(service.read_text(), service) == []


@pytest.mark.parametrize(
    "body",
    [
        "self.model = model or settings.MODEL",
        "self.model = model if model is not None else settings.MODEL",
        "self.model = settings.MODEL if model is None else model",
        "if model is None:\n    model = settings.MODEL\nself.model = model",
    ],
)
def test_each_supported_normalization_form_warns(tmp_path: Path, body: str) -> None:
    service = _settings_project(tmp_path, _generator_source(body))
    assert len(_check(service.read_text(), service)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "self.model = model if model is not None else settings.MODEL",
        "self.model = settings.MODEL if model is None else model",
        "if model is None:\n    model = settings.MODEL\nself.model = model",
    ],
)
def test_none_aware_fallbacks_do_not_claim_falsey_values_are_omitted(tmp_path: Path, body: str) -> None:
    service = _settings_project(tmp_path, _generator_source(body))
    findings = _check(service.read_text(), service)
    assert len(findings) == 1
    assert "falsey" not in findings[0].message


def test_boolean_or_fallback_explains_falsey_value_behavior(tmp_path: Path) -> None:
    service = _settings_project(tmp_path, _generator_source())
    findings = _check(service.read_text(), service)
    assert len(findings) == 1
    assert "falsey" in findings[0].message


def test_one_warning_lists_every_hidden_parameter(tmp_path: Path) -> None:
    service = _settings_project(
        tmp_path,
        _generator_source(
            "resolved_project = project or settings.MODEL\nself.model = model or settings.MODEL",
            signature="*, project: str | None = None, model: str | None = None",
        ),
    )
    findings = _check(service.read_text(), service)
    assert len(findings) == 1
    assert "`project`, `model`" in findings[0].message
    assert findings[0].severity is Severity.ERROR
    assert "call site or composition root" in findings[0].message
    assert "falsey" in findings[0].message


@pytest.mark.parametrize(
    "fallback",
    [
        "Client()",
        "PromptAssemblyConfig()",
        "Path('./recordings')",
        "DEFAULT_MODEL",
        "Language.AR",
        "other_model",
        "self.default_model",
        "[]",
        "{}",
        "set()",
        "[item for item in items]",
    ],
)
def test_non_runtime_configuration_fallbacks_stay_quiet(fallback: str) -> None:
    source = _generator_source(
        f"self.model = model or {fallback}",
        imports="",
        signature="other_model=None, *, model: str | None = None",
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "signature",
    [
        "model: str | None = None",
        "model: str | None = None, /",
        "*, model: str | None",
        "*, model: str = 'model'",
    ],
)
def test_only_omittable_keyword_only_parameters_are_in_scope(signature: str) -> None:
    assert (
        _check(_generator_source('self.model = model or os.getenv("MODEL")', imports="import os", signature=signature))
        == []
    )


@pytest.mark.parametrize(
    "assignment",
    [
        "self.model = model",
        "self.model = model or 'literal'",
        "self.model = model or other_model or os.getenv('MODEL')",
        "self.model = model if model else os.getenv('MODEL')",
        "if not model:\n    model = os.getenv('MODEL')",
        "if model is None:\n    model = os.getenv('MODEL')\nelse:\n    model = model.strip()",
    ],
)
def test_near_miss_control_flow_stays_quiet(assignment: str) -> None:
    source = _generator_source(
        assignment,
        imports="import os",
        signature='*, model: str | None = None, other_model: str = "x"',
    )
    assert _check(source) == []


def test_if_fallback_must_assign_back_to_the_checked_parameter(tmp_path: Path) -> None:
    service = _settings_project(
        tmp_path, _generator_source("if model is None:\n    self.metrics_backend = settings.MODEL")
    )
    assert _check(service.read_text(), service) == []


def test_reassigned_parameter_is_not_treated_as_the_omission_sentinel() -> None:
    source = _generator_source(
        'model = normalize(model)\nself.model = model or os.getenv("MODEL")', imports="import os"
    )
    assert _check(source) == []


def test_nested_scope_is_not_constructor_normalization() -> None:
    source = _generator_source(
        'def resolve() -> str | None:\n    return model or os.getenv("MODEL")\nself.model = resolve()',
        imports="import os",
    )
    assert _check(source) == []


def test_public_convenience_constructor_without_a_local_composition_root_stays_quiet() -> None:
    source = _generator_source(
        'self.api_key = api_key or os.getenv("API_KEY")',
        imports="import os",
        signature="*, api_key: str | None = None",
    ).replace("class Generator:", "class PublicClient:")
    assert _check(source) == []


@pytest.mark.parametrize("decorator", ["staticmethod", "classmethod"])
def test_descriptor_init_lookalikes_stay_quiet(decorator: str) -> None:
    source = f"""import os

class Generator:
    @{decorator}
    def __init__(*, model: str | None = None) -> None:
        value = model or os.getenv("MODEL")
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "path",
    [
        Path("tests/service.py"),
        Path("test_service.py"),
        Path("migrations/001_service.py"),
        Path("alembic/versions/001_service.py"),
        Path("generated/service.py"),
        Path("vendor/service.py"),
    ],
    ids=["tests-dir", "test-module", "migration", "alembic", "generated", "vendor"],
)
def test_non_production_paths_are_exempt(path: Path) -> None:
    source = (
        _generator_source('self.model = model or os.getenv("MODEL")', imports="import os", signature="*, model=None")
        + '\ngenerator = Generator(model="explicit")\n'
    )
    assert _check(source, path) == []


def test_generated_header_is_exempt() -> None:
    source = (
        "# Generated by example-codegen. Do not edit.\n"
        + _generator_source('self.model = model or os.getenv("MODEL")', imports="import os", signature="*, model=None")
        + '\ngenerator = Generator(model="explicit")\n'
    )
    assert _check(source) == []


def test_syntax_errors_stay_quiet() -> None:
    assert _check("class Broken(") == []


def test_cli_prints_blocking_error_and_supports_suppression(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    service = _settings_project(tmp_path, _generator_source(signature="*, model=None"))
    assert main(["check", "--rule", "no-hidden-constructor-fallback", str(service)]) == 1
    assert "SARJ095 warning:" not in capsys.readouterr().out

    service.write_text(
        """from app.config import settings
class Generator:
    def __init__(
        self,
        *,
        model=None,  # sarj-noqa: SARJ095 — intentional convenience
    ):
        self.model = model or settings.MODEL

generator = Generator(model="explicit")
"""
    )
    assert main(["check", "--rule", "no-hidden-constructor-fallback", str(service)]) == 0
    assert not capsys.readouterr().out


@pytest.mark.parametrize("signature", ["model=settings.MODEL", "*, model=settings.MODEL"])
def test_constructor_captures_settings_default(tmp_path: Path, signature: str) -> None:
    service = _settings_project(tmp_path, _generator_source("self.model = model", signature=signature))
    assert len(NoHiddenConstructorFallback().check(service, service.read_text())) == 1


def test_default_settings_name_is_resolved_outside_parameter_scope(tmp_path: Path) -> None:
    service = _settings_project(
        tmp_path, _generator_source("self.model = model", signature="settings, *, model=settings.MODEL")
    )
    assert len(NoHiddenConstructorFallback().check(service, service.read_text())) == 1


def test_class_local_settings_default_is_not_ambient_config(tmp_path: Path) -> None:
    service = _settings_project(
        tmp_path,
        "from app.config import settings\nclass Generator:\n"
        "    settings = custom\n    def __init__(self, *, model=settings.MODEL):\n        self.model = model\n",
    )
    assert NoHiddenConstructorFallback().check(service, service.read_text()) == []


@pytest.mark.parametrize("preserved", [False, True], ids=("replacement-decorator", "class-preserving-final"))
def test_imported_settings_subclass_decorator_preserves_provenance(tmp_path: Path, preserved: bool) -> None:
    service = _settings_project(
        tmp_path,
        _GENERATOR_AND_RUN_SOURCE.replace("from app.config import settings", "from app.public_config import settings"),
    )
    service.with_name("base_settings.py").write_text(
        "from pydantic_settings import BaseSettings\nclass ParentSettings(BaseSettings):\n    MODEL: str='ambient'\n"
    )
    decorators = (
        "from typing import final\n@final\n"
        if preserved
        else "class ExplicitState:\n    MODEL='explicit'\ndef replace(cls):\n    return ExplicitState\n@replace\n"
    )
    service.with_name("config.py").write_text(
        "from app.base_settings import ParentSettings\n" + decorators + "class Settings(ParentSettings):\n    pass\n"
    )
    service.with_name("public_config.py").write_text("from app.config import Settings\nsettings=Settings()\n")
    findings = analyze(["no-hidden-constructor-fallback", "no-nullable-dependency-fallback"], [service])
    assert [finding.code for finding in findings] == (["SARJ095", "SARJ469"] if preserved else [])
