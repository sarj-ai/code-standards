from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint._hcl import blocks, literal_string, literal_token, tokens
from sarj_iac_lint.rule_base import ExampleOutcome
from sarj_iac_lint.rules.require_pinned_env_secret_version import RequirePinnedEnvSecretVersion


if TYPE_CHECKING:
    from sarj_iac_lint._hcl import Block


_LATEST = '"latest"'
_SERVICE = "google_cloud_run_v2_service"
_SECRET_ID = "google_secret_manager_secret.api_key.secret_id"
_SECRET_RULES = ("no-plaintext-secret-env", "no-secret-value-data-source", "require-pinned-env-secret-version")


def _public_source(example_id: str) -> str:
    example = RequirePinnedEnvSecretVersion.public_examples()[example_id]
    assert example.outcome is ExampleOutcome.NO_MATCH
    assert example.focus_path == "main.tf"
    source = example.focus_source
    assert sum(token in {"secret_key_ref", '"secret_key_ref"'} for token in tokens(source)) == 1
    return source


def _metadata_lookup(top: tuple[Block, ...]) -> Block:
    [lookup] = [b for b in top if b.type == "data" and b.labels[:1] == ("google_secret_manager_secret_version",)]
    assert lookup.attribute("version", "project", "provider", "count", "for_each") is None
    fetch = lookup.attribute("fetch_secret_data")
    assert fetch is not None
    assert literal_token(fetch.value) == "false"
    return lookup


def _service_reference(top: tuple[Block, ...]) -> dict[str, str]:
    [block] = [b for b in top if b.type == "resource" and b.labels[:1] == (_SERVICE,)]
    assert block.attribute("project", "provider") is None
    [template] = [child for child in block.blocks if child.type == "template"]
    [container] = [child for child in template.blocks if child.type == "containers"]
    [env] = [child for child in container.blocks if child.type == "env"]
    name = env.attribute("name")
    assert name is not None
    assert literal_string(name.value)
    assert env.attribute("value") is None
    [source] = [child for child in env.blocks if child.type == "value_source"]
    [reference] = [child for child in source.blocks if child.type == "secret_key_ref"]
    return {attr.name: attr.value for attr in reference.attributes}


@pytest.mark.parametrize("example_id", ["fixed-version", "metadata-lookup"])
def test_public_examples_pass_secret_reference_checks(example_id: str, tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(_public_source(example_id))

    assert not analyze(_SECRET_RULES, [main])


def test_public_fixed_version_reads_the_managed_version() -> None:
    top = blocks(_public_source("fixed-version"))

    fields = _service_reference(top)

    assert len(top) == 1
    assert fields == {
        "secret": _SECRET_ID,
        "version": "google_secret_manager_secret_version.api_key.version",
    }


def test_public_lookup_pins_the_version_without_reading_the_secret() -> None:
    top = blocks(_public_source("metadata-lookup"))
    lookup = _metadata_lookup(top)
    secret = lookup.attribute("secret")
    assert secret is not None

    fields = _service_reference(top)

    assert len(top) == 2
    assert secret.value == _SECRET_ID
    assert fields == {"secret": secret.value, "version": f"data.{'.'.join(lookup.labels)}.version"}


def test_remediation_explains_how_to_avoid_reading_the_secret() -> None:
    documentation = RequirePinnedEnvSecretVersion.documentation

    assert documentation is not None
    assert "fetch_secret_data = false" in documentation.remediation


def _env(version: str) -> str:
    return (
        '      env {\n        name = "API_KEY"\n        value_source {\n          secret_key_ref {\n'
        f'            secret  = "api-key"\n            version = {version}\n          }}\n        }}\n      }}\n'
    )


def _source(version: str = _LATEST, kind: str = _SERVICE, block: str = "resource") -> str:
    return f'{block} "{kind}" "api" {{\n  template {{\n    containers {{\n{_env(version)}    }}\n  }}\n}}\n'


def _positions(source: str, path: str = "main.tf") -> list[tuple[int, int]]:
    return [(found.line, found.col) for found in RequirePinnedEnvSecretVersion().check(Path(path), source)]


def test_names_the_service_and_points_at_the_version() -> None:
    [found] = RequirePinnedEnvSecretVersion().check(Path("main.tf"), _source())

    assert (found.line, found.col) == (9, 13)
    assert found.message == (
        f'{_SERVICE}.api reads a secret into its environment with version = "latest", so a new secret version reaches '
        "only instances that start later; name the version, and change it to roll out a new value"
    )


def test_reports_latest_in_a_long_running_container(subtests: pytest.Subtests) -> None:
    dynamic = (
        f'resource "{_SERVICE}" "api" {{\n  template {{\n    containers {{\n      dynamic "env" {{\n'
        "        for_each = var.secrets\n        content {\n          name = env.key\n          value_source {\n"
        '            secret_key_ref {\n              secret  = env.value\n              version = "latest"\n'
        "            }\n          }\n        }\n      }\n    }\n  }\n}\n"
    )
    for name, source, positions in [
        ("worker pool", _source(kind="google_cloud_run_v2_worker_pool"), [(9, 13)]),
        ("parentheses", _source(version='("latest")'), [(9, 13)]),
        ("dynamic env", dynamic, [(11, 15)]),
        ("two secrets", _source().replace(_env(_LATEST), _env(_LATEST) * 2), [(9, 13), (18, 13)]),
    ]:
        with subtests.test(name):
            assert _positions(source) == positions


def test_stays_silent(subtests: pytest.Subtests) -> None:
    volume = (
        f'resource "{_SERVICE}" "api" {{\n  template {{\n    volumes {{\n      secret {{\n        secret = "api-key"\n'
        '        items {\n          version = "latest"\n          path    = "key"\n        }\n      }\n    }\n  }\n}\n'
    )
    for name, source in [
        ("number", _source(version='"3"')),
        ("reference", _source(version="google_secret_manager_secret_version.api.version")),
        ("variable", _source(version="var.latest")),
        ("name that contains it", _source(version='"latest-approved"')),
        ("job", _source(kind="google_cloud_run_v2_job")),
        ("data source", _source(block="data")),
        ("volume beside a fixed env", volume + _source(version='"3"')),
        ("comment", f"/*\n{_source()}*/\n"),
    ]:
        with subtests.test(name):
            assert not _positions(source)


def test_reads_only_terraform_files() -> None:
    assert not _positions(_source(), "main.tfvars")
