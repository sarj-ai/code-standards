from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_standards import api
from sarj_standards.cli.main import main
from sarj_standards.libs.adoption import exclusions, manifest
from sarj_standards.libs.linting.policy import Policy


if TYPE_CHECKING:
    from pathlib import Path


def _adopt(root: Path, *, verify_paths: tuple[str, ...] = (".",), auxiliary_policy: bool = False) -> Path:
    adopted = manifest.Manifest(
        version="1.0.0",
        configs=manifest.ALL_CONFIGS,
        python_dest=".",
        typescript_dest=".",
        verify_paths=verify_paths,
        durable_artifacts=("evidence/**",) if auxiliary_policy else manifest.DEFAULT_DURABLE_ARTIFACTS,
        text_excluded_paths=("templates/**",) if auxiliary_policy else (),
        doctor_excluded_paths=("tests/fixtures/**",) if auxiliary_policy else (),
    )
    path = manifest.manifest_path(root)
    path.write_text(adopted.render(), encoding="utf-8")
    return path


def test_mocked_terraform_test_can_be_excluded_by_path_rule_or_override(tmp_path: Path) -> None:
    source = tmp_path / "vendor" / "routing.tftest.hcl"
    source.parent.mkdir()
    source.write_text(
        'override_module {\n  target = module.fixture\n  outputs = { arn = "fixture-arn" }\n}\n'
        'run "routing" {\n  assert {\n    condition = module.fixture.arn == "fixture-arn"\n'
        '    error_message = "ARN mismatch"\n  }\n}\n',
        encoding="utf-8",
    )
    adopted = manifest.Manifest(
        version=api.__version__,
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
        excluded_paths=("vendor/**",),
        excluded_rules=("iac:no-mocked-terraform-test-oracle",),
        exclusion_overrides=(
            manifest.ExclusionOverride(
                ("vendor/**",),
                ("iac:no-mocked-terraform-test-oracle",),
                "Document a reviewed module-fixture exception.",
            ),
        ),
    )
    manifest.manifest_path(tmp_path).write_text(adopted.render(), encoding="utf-8")

    raw = api.Standards(tmp_path).analyze([str(source)], mode=api.AnalysisMode.RAW)
    corpus = api.Standards(tmp_path).analyze([str(source)], mode=api.AnalysisMode.CORPUS)
    report = api.Standards(tmp_path).analyze([str(source)])

    assert [item.code for item in raw.diagnostics] == ["SARJ206"]
    assert corpus.diagnostics == ()
    assert report.diagnostics == ()


def test_tracked_terraform_test_is_checked_outside_verify_paths(tmp_path: Path) -> None:
    source = tmp_path / "outside" / "ROUTING.TFTEST.HCL"
    source.parent.mkdir()
    source.write_text(
        'override_module {\n  target = module.fixture\n  outputs = { arn = "fixture-arn" }\n}\n'
        'run "routing" {\n  assert {\n    condition = module.fixture.arn == "fixture-arn"\n'
        '    error_message = "ARN mismatch"\n  }\n}\n',
        encoding="utf-8",
    )
    selected = tmp_path / "src"
    selected.mkdir()
    adopted = manifest.Manifest(
        version=api.__version__,
        configs=(),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
        verify_paths=("src",),
    )
    manifest.manifest_path(tmp_path).write_text(adopted.render(), encoding="utf-8")
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True)
    subprocess.run(("git", "add", "outside/ROUTING.TFTEST.HCL"), cwd=tmp_path, check=True)

    report = api.Standards(tmp_path).analyze()

    assert [item.code for item in report.diagnostics] == ["SARJ206"]


def test_add_and_remove_are_atomic_idempotent_manifest_operations(tmp_path: Path) -> None:
    path = _adopt(tmp_path, verify_paths=("src", "tests"), auxiliary_policy=True)

    added = exclusions.add(tmp_path, "path", "generated\\clients/**")
    first = path.read_bytes()
    duplicate = exclusions.add(tmp_path, "path", "generated/clients/**")

    assert added.changed
    assert not duplicate.changed
    assert path.read_bytes() == first
    adopted = manifest.load(tmp_path)
    assert adopted is not None
    assert adopted.excluded_paths == ("generated/clients/**",)
    assert adopted.verify_paths == ("src", "tests")
    assert adopted.durable_artifacts == ("evidence/**",)
    assert adopted.text_excluded_paths == ("templates/**",)
    assert adopted.doctor_excluded_paths == ("tests/fixtures/**",)

    removed = exclusions.remove(tmp_path, "path", "generated/clients/**")
    absent = exclusions.remove(tmp_path, "path", "generated/clients/**")
    assert removed.changed
    assert not absent.changed
    remaining = manifest.load(tmp_path)
    assert remaining is not None
    assert remaining.excluded_paths == ()


@pytest.mark.parametrize("value", ["**", "../generated/**", "/outside/**", ".sarj-standards.toml"])
def test_path_exclusions_cannot_escape_or_disable_the_repository(tmp_path: Path, value: str) -> None:
    path = _adopt(tmp_path)
    before = path.read_bytes()

    with pytest.raises(ValueError, match="exclusion"):
        exclusions.add(tmp_path, "path", value)

    assert path.read_bytes() == before


def test_rule_exclusions_require_an_exact_known_engine_selector(tmp_path: Path) -> None:
    _adopt(tmp_path)

    with pytest.raises(ValueError, match="engine:rule"):
        exclusions.add(tmp_path, "rule", "no-explicit-any")
    with pytest.raises(ValueError, match="engine:rule"):
        exclusions.add(tmp_path, "rule", "unknown:no-explicit-any")
    with pytest.raises(ValueError, match="unknown Standards rule"):
        exclusions.add(tmp_path, "rule", "python:this-rule-does-not-exist")
    with pytest.raises(ValueError, match="unknown Standards rule"):
        exclusions.add(tmp_path, "rule", "eslint:@sarj/this-rule-does-not-exist")
    with pytest.raises(ValueError, match="unknown Standards rule"):
        exclusions.add(tmp_path, "rule", "eslint:this-rule-does-not-exist")

    assert exclusions.add(tmp_path, "rule", "eslint:@typescript-eslint/no-explicit-any").changed
    assert exclusions.add(tmp_path, "rule", "eslint:no-console").changed
    assert exclusions.add(tmp_path, "rule", "python:no-comment-cruft").changed
    assert exclusions.add(tmp_path, "rule", "python:LIB001").changed


def test_cli_exposes_one_concise_exclusion_workflow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _adopt(tmp_path)

    assert main(["--root", str(tmp_path), "exclude", "list"]) == 0
    assert "all rules apply to all paths" in capsys.readouterr().out
    assert main(["--root", str(tmp_path), "exclude", "add", "path", "generated/**"]) == 0
    assert "excluded path: generated/**" in capsys.readouterr().out
    assert main(["--root", str(tmp_path), "exclude", "add", "path", "generated/**"]) == 0
    assert "already excluded path: generated/**" in capsys.readouterr().out
    assert main(["--root", str(tmp_path), "exclude", "list"]) == 0
    assert capsys.readouterr().out == "path  generated/**\n"
    assert main(["--root", str(tmp_path), "exclude", "remove", "path", "generated/**"]) == 0
    assert "included path: generated/**" in capsys.readouterr().out


def _adopt_with_overrides(root: Path) -> Path:
    adopted = manifest.Manifest(
        version="1.0.0",
        configs=manifest.ALL_CONFIGS,
        python_dest=".",
        typescript_dest=".",
        excluded_paths=("generated/**",),
        excluded_rules=("python:no-comment-cruft",),
        exclusion_overrides=(
            manifest.ExclusionOverride(("app/*.py",), ("python:LIB001",), "The app layer owns this."),
            manifest.ExclusionOverride(("app/store.py",), ("python:excessive-commentary",), "Documented locks."),
        ),
    )
    path = manifest.manifest_path(root)
    path.write_text(adopted.render(), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("path", "shown"),
    [
        ("app/store.py", {"python:no-comment-cruft", "python:LIB001", "python:excessive-commentary"}),
        ("./app/other.py", {"python:no-comment-cruft", "python:LIB001"}),
        ("app/api/route.py", {"python:no-comment-cruft"}),
    ],
)
def test_list_for_a_path_agrees_with_the_policy_that_checks_use(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], path: str, shown: set[str]
) -> None:
    target = _adopt_with_overrides(tmp_path)
    before = target.read_bytes()

    assert main(["--root", str(tmp_path), "exclude", "list", path]) == 0
    listed = {word for word in capsys.readouterr().out.split() if word.startswith("python:")}

    policy = Policy.from_manifest(tmp_path, manifest.load(tmp_path))
    assert listed == shown == {f"python:{rule}" for rule in policy.excluded_rule_ids(path, "python")}
    assert target.read_bytes() == before


def test_list_names_an_excluded_path(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _adopt_with_overrides(tmp_path)

    assert main(["--root", str(tmp_path), "exclude", "list", "generated/client.py"]) == 0

    assert capsys.readouterr().out == (
        "generated/client.py is excluded from check and analyze by [exclude].paths, except for required policies\n"
    )


def test_list_shows_reasons_and_counts_what_it_leaves_out(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _adopt_with_overrides(tmp_path)

    assert main(["--root", str(tmp_path), "exclude", "list", "app/store.py"]) == 0
    text = capsys.readouterr().out
    assert "reason: Documented locks." in text
    assert "required policy protects is reported anyway" in text
    assert main(["--root", str(tmp_path), "exclude", "list"]) == 0
    assert "2 path override(s) not shown" in capsys.readouterr().out


def test_list_refuses_a_directory(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _adopt_with_overrides(tmp_path)
    (tmp_path / "generated").mkdir()

    with pytest.raises(SystemExit) as raised:
        main(["--root", str(tmp_path), "exclude", "list", "generated/"])

    assert raised.value.code == 2
    assert "generated is a directory; name one file" in capsys.readouterr().err


def test_list_refuses_a_path_outside_the_repository(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _adopt_with_overrides(tmp_path)

    assert main(["--root", str(tmp_path), "exclude", "list", "../other.py"]) == 2

    assert "outside repository root" in capsys.readouterr().err


def test_cli_requires_adoption_before_mutating(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--root", str(tmp_path), "exclude", "add", "path", "generated/**"]) == 2
    assert "run `code-standards setup` first" in capsys.readouterr().err
