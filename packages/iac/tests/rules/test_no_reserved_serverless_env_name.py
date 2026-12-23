from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_reserved_serverless_env_name import NoReservedServerlessEnvName


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in NoReservedServerlessEnvName().check(Path(path), source)]


def _service(env: str, kind: str = "google_cloud_run_v2_service") -> str:
    return f'resource "{kind}" "api" {{\n  template {{\n    containers {{\n{env}    }}\n  }}\n}}\n'


def _env(name: str) -> str:
    return f'      env {{\n        name  = "{name}"\n        value = "x"\n      }}\n'


def test_documented_examples() -> None:
    verify_native_rule(NoReservedServerlessEnvName, analyze)


@pytest.mark.parametrize("name", ["PORT", "K_SERVICE", "K_REVISION", "K_CONFIGURATION", "X_GOOGLE_PROJECT"])
def test_reports_reserved_service_names(name: str) -> None:
    assert _lines(_service(_env(name))) == [5]


def test_reports_legacy_service_resource() -> None:
    assert _lines(_service(_env("PORT"), "google_cloud_run_service")) == [5]


def test_reports_job_reserved_names() -> None:
    assert _lines(_service(_env("CLOUD_RUN_TASK_INDEX"), "google_cloud_run_v2_job")) == [5]


def test_reports_function_environment_variables_map() -> None:
    source = (
        'resource "google_cloudfunctions2_function" "fn" {\n  service_config {\n    environment_variables = {\n'
        '      FUNCTION_TARGET = "handler"\n      LOG_LEVEL       = "info"\n    }\n  }\n}\n'
    )
    assert _lines(source) == [3]


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        pytest.param("google_cloud_run_v2_service", "APP_PORT", id="prefix-lookalike"),
        pytest.param("google_cloud_run_v2_service", "PGPORT", id="suffix-lookalike"),
        pytest.param("google_cloud_run_v2_service", "port", id="case-sensitive"),
        pytest.param("google_cloud_run_v2_job", "PORT", id="job-may-set-port"),
        pytest.param("google_cloud_run_v2_service", "CLOUD_RUN_JOB", id="service-may-set-job-name"),
    ],
)
def test_accepts_non_reserved_names(kind: str, name: str) -> None:
    assert _lines(_service(_env(name), kind)) == []


def test_ignores_other_resources_and_dynamic_names() -> None:
    kubernetes = 'resource "kubernetes_deployment" "app" {\n  spec {\n' + _env("PORT") + "  }\n}\n"
    dynamic = _service('      env {\n        name  = env.key\n        value = "x"\n      }\n')
    assert _lines(kubernetes) == []
    assert _lines(dynamic) == []


def test_ignores_non_terraform_and_invalid_sources() -> None:
    assert _lines(_service(_env("PORT")), "main.tfvars") == []
    assert _lines('resource "google_cloud_run_v2_service" "api" {\n  env {') == []


def test_reports_literal_name_in_dynamic_env_content() -> None:
    env = (
        '      dynamic "env" {\n        for_each = var.settings\n        content {\n          name  = "PORT"\n'
        "          value = env.value\n        }\n      }\n"
    )
    assert _lines(_service(env)) == [7]


def test_accepts_names_resolved_only_at_plan_time() -> None:
    env = '      env {\n        name  = local.setting_name\n        value = "x"\n      }\n'
    assert _lines(_service(env)) == []
    wrapper = 'module "service" {\n  env = { PORT = "8080" }\n}\n'
    assert _lines(wrapper) == []


def test_reports_resource_with_for_each() -> None:
    source = _service(_env("PORT")).replace('"api" {\n', '"api" {\n  for_each = var.services\n')
    assert _lines(source) == [6]


def _map_function(body: str) -> str:
    return (
        'resource "google_cloudfunctions2_function" "fn" {\n  service_config {\n'
        f"    environment_variables = {body}\n  }}\n}}\n"
    )


def test_ignores_ternary_value_that_looks_like_a_key() -> None:
    assert _lines(_map_function('{\n      MODE = var.p ? "PORT" : "x"\n    }')) == []


def test_reports_reserved_key_in_merged_object() -> None:
    assert _lines(_map_function('merge(local.base, {\n      PORT = "8080"\n    })')) == [3]


def test_reports_reserved_key_written_with_colon() -> None:
    assert _lines(_map_function('{\n      "PORT": "8080"\n    }')) == [3]


def test_reports_dynamic_env_with_inline_for_each() -> None:
    env = (
        '      dynamic "env" {\n        for_each = { PORT = "8080", LOG = "info" }\n        content {\n'
        "          name  = env.key\n          value = env.value\n        }\n      }\n"
    )
    assert _lines(_service(env)) == [5]


def _loop(for_each: str, name: str = "env.key", header: str = "") -> str:
    return _service(
        f'      dynamic "env" {{\n        for_each = {for_each}\n        {header}\n        content {{\n'
        f"          name = {name}\n          value = env.value\n        }}\n      }}\n"
    )


@pytest.mark.parametrize(
    "for_each",
    [
        pytest.param("local.env", id="local"),
        pytest.param("merge({ A = 1 }, var.on ? local.env : {})", id="merged-conditional"),
        pytest.param("{ for key, value in local.env : key => value if value != null }", id="without-nulls"),
    ],
)
def test_follows_maps_through_locals(for_each: str) -> None:
    source = _loop(for_each) + 'locals {\n  env = { PORT = "8080", LOG = "info" }\n}\n'
    assert _lines(source) == [5]


def test_reports_a_custom_iterator_and_a_secret_map() -> None:
    source = _loop("{ PORT = var.secret_id }", "setting.key", "iterator = setting")
    assert _lines(source.replace("value = env.value", "value_source {}")) == [5]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_loop("{ SETTINGS = jsonencode({ PORT = 1 }) }"), id="key-inside-a-value"),
        pytest.param(_loop('{ PORT = "8080" }', "each.key"), id="key-of-the-resource"),
        pytest.param(_loop("{ for key, value in { PORT = null } : key => value if value != null }"), id="null-value"),
        pytest.param(_loop('{ PORT = "8080" }', "upper(env.value)"), id="name-from-the-value"),
        pytest.param(
            _loop('{ for key, value in { PORT = "8080" } : key => value if key != "PORT" }'), id="filtered-out"
        ),
    ],
)
def test_accepts_keys_that_are_not_env_names(source: str) -> None:
    assert _lines(source) == []


def test_reads_the_map_from_another_file_of_the_module(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(_loop("local.env"), encoding="utf-8")
    (tmp_path / "locals.tf").write_text('locals {\n  env = { PORT = "8080" }\n}\n', encoding="utf-8")
    assert [finding.line for finding in analyze([NoReservedServerlessEnvName.id], [main])] == [5]
