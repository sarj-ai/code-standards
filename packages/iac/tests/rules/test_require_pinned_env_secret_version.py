from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_pinned_env_secret_version import RequirePinnedEnvSecretVersion


_LATEST = '"latest"'
_SERVICE = "google_cloud_run_v2_service"


def _env(version: str) -> str:
    return (
        '      env {\n        name = "API_KEY"\n        value_source {\n          secret_key_ref {\n'
        f'            secret  = "api-key"\n            version = {version}\n          }}\n        }}\n      }}\n'
    )


def _source(version: str = _LATEST, kind: str = _SERVICE, block: str = "resource") -> str:
    return f'{block} "{kind}" "api" {{\n  template {{\n    containers {{\n{_env(version)}    }}\n  }}\n}}\n'


def _positions(source: str, path: str = "main.tf") -> list[tuple[int, int]]:
    return [(found.line, found.col) for found in RequirePinnedEnvSecretVersion().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequirePinnedEnvSecretVersion, analyze)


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
