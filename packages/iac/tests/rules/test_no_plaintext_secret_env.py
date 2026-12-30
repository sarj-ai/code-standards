from pathlib import Path
import re
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint._hcl import blocks, literal_string, object_members, tokens
from sarj_iac_lint.rule_base import ExampleOutcome
from sarj_iac_lint.rules._env_maps import env_loops
from sarj_iac_lint.rules._literal_policy import local_collections, resolve_local_tokens
from sarj_iac_lint.rules.no_plaintext_secret_env import NoPlaintextSecretEnv


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block


_SECRET_RULES = ("no-plaintext-secret-env", "no-secret-value-data-source", "require-pinned-env-secret-version")


def _example_source(example_id: str) -> str:
    example = NoPlaintextSecretEnv.public_examples()[example_id]
    assert example.outcome is ExampleOutcome.NO_MATCH
    assert example.focus_path == "main.tf"
    source = example.focus_source
    assert sum(token in {"secret_key_ref", '"secret_key_ref"'} for token in tokens(source)) == 1
    return source


def _only_container(top: tuple[Block, ...]) -> Block:
    [service] = [b for b in top if b.type == "resource" and b.labels[:1] == ("google_cloud_run_v2_service",)]
    template = service.child("template")
    assert template is not None
    container = template.child("containers")
    assert container is not None
    return container


def _reference_fields(env: Block) -> dict[str, str]:
    assert env.attribute("value") is None
    source = env.child("value_source")
    assert source is not None
    reference = source.child("secret_key_ref")
    assert reference is not None
    return {attr.name: attr.value for attr in reference.attributes}


def _is_pinned_secret(secret: str, version: str) -> bool:
    return bool(
        re.fullmatch(r"google_secret_manager_secret\.[\w-]+\.secret_id", secret)
        and re.fullmatch(r"[1-9][0-9]*", literal_string(version) or "")
    )


def _static_env(container: Block) -> Block:
    env = container.child("env")
    assert env is not None
    name = env.attribute("name")
    assert name is not None
    assert literal_string(name.value)
    return env


def _map_entries(top: tuple[Block, ...]) -> dict[str, tuple[str, ...]]:
    [loop] = env_loops(_only_container(top))
    fields = _reference_fields(loop.content)
    assert (fields["secret"], fields["version"]) == (f"{loop.item}.value.secret", f"{loop.item}.value.version")
    entries = object_members(resolve_local_tokens(tokens(loop.entries.value), local_collections(top)) or ())
    assert entries
    return entries


def _is_pinned_entry(entry: tuple[str, ...]) -> bool:
    members = object_members(entry)
    assert members
    return _is_pinned_secret(" ".join(members["secret"]), " ".join(members["version"]))


@pytest.mark.parametrize("example_id", ["secret-reference", "secret-references-in-map"])
def test_public_cloud_run_examples_pass_secret_reference_checks(example_id: str, tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(_example_source(example_id))

    assert not analyze(_SECRET_RULES, [main])


def test_public_static_example_pins_its_secret() -> None:
    top = blocks(_example_source("secret-reference"))

    fields = _reference_fields(_static_env(_only_container(top)))

    assert _is_pinned_secret(fields["secret"], fields["version"])


def test_public_map_example_pins_each_secret() -> None:
    entries = _map_entries(blocks(_example_source("secret-references-in-map")))

    assert not [name for name, entry in entries.items() if not _is_pinned_entry(entry)]


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in NoPlaintextSecretEnv().check(Path(path), source)]


def _service(env: str) -> str:
    return f'resource "google_cloud_run_v2_service" "api" {{\n  template {{\n    containers {{\n{env}    }}\n  }}\n}}\n'


@pytest.mark.parametrize(
    ("name", "value"),
    [
        pytest.param("API_KEY", "var.api_key", id="api-key"),
        pytest.param("LIVEKIT_API_SECRET", "var.livekit_secret", id="secret-suffix"),
        pytest.param("DATABASE_PASSWORD", '"hunter2"', id="literal-password"),
        pytest.param("ADMIN_PASSWORD", '"123456"', id="numeric-password"),
        pytest.param("GITHUB_TOKEN", "local.github_token", id="token"),
        pytest.param("SIGNING_PRIVATE_KEY", '"${var.private_key}"', id="private-key"),
    ],
)
def test_reports_plain_secret_values(name: str, value: str) -> None:
    env = f'      env {{\n        name  = "{name}"\n        value = {value}\n      }}\n'
    assert _lines(_service(env)) == [6]


def test_reports_kubernetes_container_env() -> None:
    source = (
        'resource "kubernetes_deployment" "worker" {\n  spec {\n    template {\n      spec {\n        container {\n'
        '          env {\n            name  = "WEBHOOK_SECRET"\n            value = var.webhook_secret\n'
        "          }\n        }\n      }\n    }\n  }\n}\n"
    )
    assert _lines(source) == [8]


@pytest.mark.parametrize(
    "env",
    [
        pytest.param(
            '      env {\n        name  = "OTEL_ENABLED"\n        value = "false"\n      }\n', id="plain-setting"
        ),
        pytest.param(
            '      env {\n        name  = "TOKEN_TTL_SECONDS"\n        value = "300"\n      }\n', id="metadata"
        ),
        pytest.param('      env {\n        name  = "API_KEY"\n        value = ""\n      }\n', id="empty"),
        pytest.param(
            '      env {\n        name = "API_KEY"\n        value_source {\n          secret_key_ref {\n'
            '            secret = "api-key"\n          }\n        }\n      }\n',
            id="secret-reference",
        ),
        pytest.param("      env {\n        name  = each.key\n        value = each.value\n      }\n", id="dynamic-name"),
    ],
)
def test_allows_references_and_non_secret_settings(env: str) -> None:
    assert _lines(_service(env)) == []


def test_reads_heredoc_values_in_env_blocks() -> None:
    env = 'env {{\n name = "{}"\n value = trimspace(<<EOT\nabc\nEOT\n )\n}}\n'
    assert not _lines(_service(env.format("CONFIG")))
    assert _lines(_service(env.format("API_KEY")))


def test_ignores_malformed_and_non_terraform_sources() -> None:
    env = '      env {\n        name  = "API_KEY"\n        value = var.api_key\n      }\n'
    assert _lines(_service(env)[:-3]) == []
    assert _lines(_service(env), path="values.tfvars") == []


@pytest.mark.parametrize(
    ("name", "value"),
    [
        pytest.param("SLACK_TOKEN_SECRET", "google_secret_manager_secret.slack.secret_id", id="secret-name-reference"),
        pytest.param("ALLOW_TOKEN", '"true"', id="boolean-flag"),
    ],
)
def test_allows_secret_names_and_non_secret_literals(name: str, value: str) -> None:
    env = f'      env {{\n        name  = "{name}"\n        value = {value}\n      }}\n'
    assert _lines(_service(env)) == []


@pytest.mark.parametrize(
    "value",
    [
        'format("projects/%s", google_secret_manager_secret.api.name)',
        "var.use_name ? google_secret_manager_secret.api.name : google_secret_manager_secret.api.secret_id",
    ],
)
def test_composed_public_metadata_remains_inert(value: str) -> None:
    env = f'      env {{\n        name = "API_KEY"\n        value = {value}\n      }}\n'
    assert _lines(_service(env)) == []


def test_metadata_cannot_hide_secret_material(subtests: pytest.Subtests) -> None:
    for value in [
        'format("%s/%s", google_secret_manager_secret.api.name, var.api_key)',
        "var.use_name ? google_secret_manager_secret.api.name : var.api_key",
        '"${google_secret_manager_secret.api.name}/${var.api_key}"',
        '"google_secret_manager_secret.api.name"',
        '"$${google_secret_manager_secret.api.name}"',
        "var.api_key /* google_secret_manager_secret.api.name */",
        'format("google_secret_manager_secret.api.name:%s", var.api_key)',
        "google_secret_manager_secret.api.name_suffix",
    ]:
        with subtests.test(value=value):
            env = f'      env {{\n        name = "API_KEY"\n        value = {value}\n      }}\n'
            assert _lines(_service(env)) == [6]


@pytest.mark.parametrize(
    "value",
    [
        "((google_secret_manager_secret.api.id))",
        '"projects/${google_secret_manager_secret.api.name}"',
        '"${google_secret_manager_secret.api.name}/${google_secret_manager_secret.api.secret_id}"',
        'format("%s", var.use_name ? google_secret_manager_secret.api.id : google_secret_manager_secret.api.name)',
    ],
)
def test_public_metadata_composition_is_not_secret_material(value: str) -> None:
    env = f'      env {{\n        name = "API_KEY"\n        value = {value}\n      }}\n'
    assert _lines(_service(env)) == []


_VARIABLES = (
    'variable "database_url" {\n  type      = string\n  sensitive = true\n}\n\n'
    'variable "region" {\n  type = string\n}\n\n'
    'variable "legacy" {\n  type      = string\n  sensitive = false\n}\n\n'
)


@pytest.mark.parametrize(
    "value",
    [
        "var.database_url",
        '"${var.database_url}"',
        '"postgresql://app:${urlencode(var.database_url)}@db/app"',
        (
            'var.region == "x" ? "postgresql://app:${urlencode(var.database_url)}@a/app" '
            ': "postgresql://app:${urlencode(var.database_url)}@b/app"'
        ),
        'format("%s?sslmode=require", var.database_url)',
    ],
)
def test_reports_sensitive_variable_values(value: str) -> None:
    env = f'      env {{\n        name = "DATABASE_URL"\n        value = {value}\n      }}\n'
    assert _lines(_VARIABLES + _service(env)) == [20]


def test_allows_values_without_consuming_sensitive_variables(subtests: pytest.Subtests) -> None:
    for value in [
        "var.region",
        "var.legacy",
        '"${var.region}-db"',
        "local.database_url",
        "var.database_url_suffix",
        "var.database_url.password",
        '"postgresql://db/app"',
        "module.database.url",
        "data.google_sql_database_instance.database.connection_name",
        "sha256(var.database_url)",
        "length(var.database_url)",
        'var.database_url == "" ? "off" : "on"',
    ]:
        with subtests.test(value=value):
            env = f'      env {{\n        name = "DATABASE_URL"\n        value = {value}\n      }}\n'
            assert _lines(_VARIABLES + _service(env)) == []


@pytest.mark.parametrize(("sensitive", "attribute"), [(True, "  sensitive = true\n"), (False, "")])
def test_runner_resolves_sensitive_variables_in_sibling_file(
    tmp_path: Path, attribute: str, *, sensitive: bool
) -> None:
    declaration = 'variable "database_url" {\n  type = string\n' + attribute
    (tmp_path / "variables.tf").write_text(declaration + "}\n", encoding="utf-8")
    main = tmp_path / "main.tf"
    main.write_text(
        _service('      env {\n        name = "DATABASE_URL"\n        value = var.database_url\n      }\n'),
        encoding="utf-8",
    )
    findings = analyze(["no-plaintext-secret-env"], [main])
    assert [(finding.code, finding.line) for finding in findings] == ([("SARJ214", 6)] if sensitive else [])


def _loop(for_each: str, content: str = "name = env.key\n value = env.value", header: str = "") -> str:
    return _service(f'dynamic "env" {{\n for_each = {for_each}\n {header}\n content {{\n {content}\n }}\n}}\n')


def test_reports_plain_secrets_in_env_maps(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("inline", _loop("{ API_KEY = var.api_key }")),
        ("local", 'locals {\n env = { API_KEY = "hunter2" }\n}\n' + _loop("local.env")),
        ("merge", _loop('merge({ MODE = "a" }, { API_KEY = var.key })')),
        ("conditional", _loop("var.on ? { API_KEY = var.key } : {}")),
        (
            "nested-locals",
            "locals {\n extra = { API_KEY = var.key }\n env = merge({}, var.on ? local.extra : {})\n}\n"
            + _loop("local.env"),
        ),
        ("sensitive-variable", 'variable "url" {\n sensitive = true\n}\n' + _loop("{ DATABASE_URL = var.url }")),
        ("iterator", _loop("{ API_KEY = var.key }", "name = item.key\n value = item.value", "iterator = item")),
        ("beside-heredoc", _loop("{ API_KEY = var.on ? var.key : trimspace(<<EOT\nabc\nEOT\n ) }")),
        ("overridden-value-is-still-plain", _loop('merge({ API_KEY = var.key }, { API_KEY = "" })')),
        ("filtered-by-setting", _loop('{ for k, v in { API_KEY = var.key } : k => v if var.on && v != "" }')),
        ("beside-a-for-map", _loop("{ for k, v in var.x : k => v if v != null } == {} ? { API_KEY = var.key } : {}")),
        ("tomap", _loop("tomap({ API_KEY = var.key })")),
        ("filtered-copy", _loop("{ for k, v in { API_KEY = var.key } : k => v if v != null }")),
        ("copy-of-a-bare-conditional", _loop("{ for k, v in var.on ? { API_KEY = var.key } : {} : k => v }")),
        (
            "copy-of-a-conditional",
            _loop("merge({}, { for k, v in (var.on ? { API_KEY = var.key } : {}) : k => tostring(v) })"),
        ),
    ]:
        with subtests.test(case):
            findings = NoPlaintextSecretEnv().check(Path("main.tf"), source)
            assert [(finding.line, "from this map" in finding.message) for finding in findings] == [
                (source.splitlines().index(next(line for line in source.splitlines() if "for_each" in line)) + 1, True)
            ]


def test_allows_env_maps_without_plain_secrets(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("settings", _loop('{ LOG_LEVEL = "info", REGION = var.region }')),
        ("empty", _loop('{ API_KEY = "" }')),
        ("bare-constants", _loop("{ API_KEY = null, REQUIRE_TOKEN = true }")),
        ("heredoc-in-call", _loop("{ CONFIG = trimspace(<<EOT\nabc\nEOT\n ) }")),
        ("cycle", "locals {\n env = merge(local.env, local.env)\n}\n" + _loop("local.env")),
        ("secret-id", _loop("{ API_KEY = google_secret_manager_secret.api.secret_id }")),
        (
            "secret-reference",
            _loop(
                "{ API_KEY = var.api_key_secret_name }",
                "name = env.key\n value_source {\n secret_key_ref {\n secret = env.value\n }\n }",
            ),
        ),
        ("nested", _loop("{ API_KEY = { value = var.key } }", "name = env.key\n value = env.value.value")),
        ("input-map", _loop("var.extra_env")),
        ("filter-by-name", _loop('{ for k, v in { API_KEY = var.key } : k => v if k != "API_KEY" }')),
        (
            "filter-by-name-template",
            _loop('{ for k, v in { API_KEY = var.key } : k => v if "${k}_ON" != "API_KEY_ON" }'),
        ),
        (
            "filter-by-value",
            _loop('{ for k, v in { API_KEY = "projects/p/secrets/k" } : k => v if !startswith(v, "projects/") }'),
        ),
        ("filter-by-sensitivity", _loop("{ for k, v in { API_KEY = var.key } : k => v if !issensitive(v) }")),
        (
            "for-map-in-a-condition",
            _loop('{ for k, v in { API_KEY = var.key } : k => v if v != null } == {} ? {} : { MODE = "a" }'),
        ),
        ("computed-value", _loop("{ for k, v in { API_KEY = var.key } : k => v.name }")),
        ("computed-name", _loop('{ for k, v in { API_KEY = var.key } : "${k}_FILE" => v }')),
        ("swapped", _loop("{ for k, v in { API_KEY = var.key } : v => k }")),
        ("module-output", _loop("module.other.env")),
        ("other-block", _loop("{ API_KEY = var.key }").replace('dynamic "env"', 'dynamic "label"')),
    ]:
        with subtests.test(case):
            assert not _lines(source)


def test_follows_a_local_in_a_sibling_file(tmp_path: Path) -> None:
    (tmp_path / "locals.tf").write_text("locals {\n  env = { API_KEY = var.key }\n}\n", encoding="utf-8")
    main = tmp_path / "main.tf"
    main.write_text(_loop("local.env"), encoding="utf-8")
    assert [finding.line for finding in analyze(["no-plaintext-secret-env"], [main])] == [5]


def _instance(metadata: str, resource: str = "google_compute_instance") -> str:
    return f'resource "{resource}" "vm" {{\n  metadata = {metadata}\n}}\n'


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'variable "database_password" {\n  sensitive = true\n}\n'
            + _instance("{\n    db-password = var.database_password\n  }"),
            id="kebab-password",
        ),
        pytest.param(
            _instance(
                "merge({\n    cloudflared-tunnel-token = data.google_secret_manager_secret_version.t.secret_data\n"
                '  }, var.canary ? { canary = "true" } : {})'
            ),
            id="merged-token",
        ),
        pytest.param(
            'variable "grafana_admin_password" {\n  sensitive = true\n}\n'
            + _instance(
                "{\n    grafana_admin_password = var.grafana_admin_password\n  }", "google_compute_instance_template"
            ),
            id="template-snake-password",
        ),
        pytest.param(
            'variable "slack_webhook_url" {\n  sensitive = true\n}\n'
            + _instance("{\n    slack-webhook-url = var.slack_webhook_url\n  }"),
            id="sensitive-variable",
        ),
    ],
)
def test_reports_plain_secret_instance_metadata(source: str) -> None:
    assert len(_lines(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _instance("{\n    grafana-admin-password-secret-id = google_secret_manager_secret.g.secret_id\n  }"),
            id="secret-id",
        ),
        pytest.param(_instance('{\n    block-project-ssh-keys = "TRUE"\n  }'), id="plain-setting"),
        pytest.param(_instance("{\n    tunnel-secret = var.tunnel_token_secret\n  }"), id="secret-name-variable"),
        pytest.param(_instance("{\n    startup-script = local.startup\n  }"), id="startup-script"),
        pytest.param(
            'resource "google_compute_project_metadata" "m" {\n  metadata = {\n    db-password = var.pw\n  }\n}\n',
            id="other-resource",
        ),
        pytest.param(_instance("local.metadata"), id="unresolved-metadata"),
    ],
)
def test_allows_public_instance_metadata(source: str) -> None:
    assert _lines(source) == []
