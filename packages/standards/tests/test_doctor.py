# sarj-doctor-ignore-retired-rules -- this module intentionally embeds retired
# identifiers to prove that doctor diagnoses consumer repositories correctly.
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
from typing import TYPE_CHECKING, Unpack

import pytest

import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption import doctor, lifecycle, manifest, scaffold
from sarj_standards.libs.adoption.doctor import Level, check_pyright_deprecated, check_ruff_policy_authority
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.repository import ledger


if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic import JsonValue

    from tests.call_contracts import SubprocessOptions


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("profile", ["standard", "application"])
def test_doctor_has_no_legacy_profile_library_policy_exclusions(tmp_path: Path, profile: manifest.Profile) -> None:
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=("ruff", "typescript"),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
        profile=profile,
    )
    _write(tmp_path / manifest.MANIFEST_NAME, adopted.render())
    findings = [
        item for item in doctor.diagnose_adoption_health(tmp_path) if item.id == "doctor.profile.library-policy"
    ]
    assert not findings
    assert "profile" not in tomllib.loads(adopted.render())


@pytest.mark.parametrize(
    ("name", "setting"),
    [
        pytest.param("pyrightconfig.json", '"reportDeprecated": false,', id="json-false"),
        pytest.param(".pyright-strict.json", '"reportDeprecated": "warning",', id="json-warning"),
        pytest.param("pyproject.toml", 'reportDeprecated = "none"', id="toml-none"),
    ],
)
def test_doctor_reports_deprecated_api_protection_that_is_not_an_error(tmp_path: Path, name: str, setting: str) -> None:
    _write(tmp_path / name, f"{setting}\n")

    findings = list(check_pyright_deprecated(tmp_path))

    assert [finding.level for finding in findings] == [Level.DRIFT]
    assert "reportDeprecated" in findings[0].where
    assert "restore it to keep deprecated APIs visible" in findings[0].detail


@pytest.mark.parametrize(
    ("name", "setting"),
    [
        pytest.param("pyrightconfig.json", '"reportDeprecated": "error",', id="json"),
        pytest.param("pyproject.toml", 'reportDeprecated = "error"', id="toml"),
        pytest.param("pyproject.toml", "reportDeprecated = 'error'", id="toml-single-quoted"),
    ],
)
def test_doctor_accepts_deprecated_api_protection_at_error(tmp_path: Path, name: str, setting: str) -> None:
    _write(tmp_path / name, f"{setting}\n")

    assert not list(check_pyright_deprecated(tmp_path))


@pytest.fixture
def python_adoption(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=("pyright",),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    _write(root / manifest.MANIFEST_NAME, adopted.render())
    _write(root / ".basedpyright-strict.json", "{}")
    return root


@pytest.mark.parametrize(
    ("files", "wired"),
    [
        ({"pyrightconfig.json": '{"extends":".basedpyright-strict.json"}'}, True),
        ({"pyrightconfig.json": json.dumps({"extends": r".\.basedpyright-strict.json"})}, True),
        ({"pyrightconfig.json": '{"extends":"./.basedpyright-strict.json","reportUnknownMemberType":false,}'}, True),
        ({"pyrightconfig.json": '// .basedpyright-strict.json\n{"typeCheckingMode":"off"}'}, False),
        ({"pyrightconfig.json": '{"exclude":[".basedpyright-strict.json"]}'}, False),
        ({"pyrightconfig.json": '{"extends":[".basedpyright-strict.json"]}'}, False),
        ({"pyrightconfig.json": '{"extends":".basedpyright-strict.json","strictListInference":tr/*c*/ue}'}, False),
        ({"pyrightconfig.json": '{"extends":".basedpyright-strict.json","other":"/*\n*/"}'}, False),
        ({"pyrightconfig.jsonc": '{"extends":".basedpyright-strict.json"}'}, False),
        ({"pyrightconfig.json": "{}", "pyrightconfig.jsonc": '{"extends":".basedpyright-strict.json"}'}, False),
        ({"pyrightconfig.json": '{"extends":"missing.json"}'}, False),
        ({"pyrightconfig.json": '{"extends":".basedpyright-strict.json","extends":"missing.json"}'}, False),
        ({"pyrightconfig.json": '{"extends":"missing.json","extends":".basedpyright-strict.json"}'}, True),
        (
            {
                "pyrightconfig.json": '{"extends":"configs/python.json"}',
                "configs/python.json": '{"extends":"../.basedpyright-strict.json"}',
            },
            True,
        ),
        (
            {
                "pyrightconfig.json": '{"extends":"configs/.basedpyright-strict.json"}',
                "configs/.basedpyright-strict.json": "{}",
            },
            False,
        ),
        (
            {
                "pyrightconfig.json": '{"extends":"../outside.json"}',
                "../outside.json": '{"extends":"project/.basedpyright-strict.json"}',
            },
            False,
        ),
        (
            {
                "pyrightconfig.json": '{"extends":"parent.json"}',
                "parent.json": '{"extends":"pyrightconfig.json"}',
            },
            False,
        ),
        *(
            (
                {
                    "pyrightconfig.json": '{"extends":"base.toml"}',
                    "base.toml": f'[tool.{tool}]\nextends=".basedpyright-strict.json"\n',
                },
                True,
            )
            for tool in ("pyright", "basedpyright")
        ),
        (
            {
                "pyrightconfig.json": '{"extends":"base.toml"}',
                "base.toml": '[tool.pyright]\nextends=".basedpyright-strict.json"\n[tool.basedpyright]\n',
            },
            False,
        ),
    ],
)
def test_python_wiring_requires_discovered_config_and_real_managed_inheritance(
    python_adoption: Path, files: dict[str, str], *, wired: bool
) -> None:
    root = python_adoption
    for name, source in files.items():
        _write(root / name, source)

    findings = [item for item in doctor.diagnose_adoption_health(root) if item.id == "doctor.pyright.wiring"]

    assert [(item.level, item.where) for item in findings] == [
        (Level.OK if wired else Level.DRIFT, "pyrightconfig.json")
    ]


def test_python_wiring_keeps_a_symlinked_parent_relative_to_its_lexical_directory(python_adoption: Path) -> None:
    root = python_adoption
    (root / "configs").mkdir()
    physical = root / "storage" / "nested"
    physical.mkdir(parents=True)
    _write(root / "pyrightconfig.json", '{"extends":"configs/alias.json"}')
    parent = _write(physical / "base.json", '{"extends":"../.basedpyright-strict.json"}')
    try:
        (root / "configs" / "alias.json").symlink_to(parent)
    except OSError:
        pytest.skip("symlinks are unavailable")

    findings = [item for item in doctor.diagnose_adoption_health(root) if item.id == "doctor.pyright.wiring"]

    assert [item.level for item in findings] == [Level.OK]


def test_python_wiring_allows_a_finite_chain_through_aliases_of_one_physical_file(python_adoption: Path) -> None:
    root = python_adoption
    (root / "configs" / "deep").mkdir(parents=True)
    _write(root / "pyrightconfig.json", '{"extends":"configs/deep/alias.json"}')
    _write(root / "alias.json", '{"extends":".basedpyright-strict.json"}')
    shared = _write(root / "shared.json", '{"extends":"../alias.json"}')
    try:
        for parent in (root / "configs" / "deep", root / "configs"):
            (parent / "alias.json").symlink_to(shared)
    except OSError:
        pytest.skip("symlinks are unavailable")

    findings = [item for item in doctor.diagnose_adoption_health(root) if item.id == "doctor.pyright.wiring"]

    assert [item.level for item in findings] == [Level.OK]


@pytest.mark.parametrize(("parents", "wired"), [(30, True), (31, False)])
def test_python_wiring_bounds_its_inheritance_walk(python_adoption: Path, parents: int, *, wired: bool) -> None:
    root = python_adoption
    _write(root / "pyrightconfig.json", '{"extends":"base0.json"}')
    for index in range(parents):
        parent = f"base{index + 1}.json" if index + 1 < parents else ".basedpyright-strict.json"
        _write(root / f"base{index}.json", json.dumps({"extends": parent}))

    findings = [item for item in doctor.diagnose_adoption_health(root) if item.id == "doctor.pyright.wiring"]

    assert [item.level for item in findings] == [Level.OK if wired else Level.DRIFT]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("reportAny", "none"),
        ("reportUnknownMemberType", "warning"),
        ("reportUnknownParameterType", False),
        ("typeCheckingMode", "standard"),
        ("strictListInference", False),
        ("strictGenericNarrowing", False),
        ("enableTypeIgnoreComments", True),
        ("ignore", ["src/legacy"]),
    ],
)
def test_doctor_reports_each_weaker_managed_pyright_setting(python_adoption: Path, key: str, value: JsonValue) -> None:
    _write(python_adoption / "pyrightconfig.json", json.dumps({"extends": ".basedpyright-strict.json", key: value}))

    findings = [
        item for item in doctor.diagnose_adoption_health(python_adoption) if item.id == "doctor.pyright.weakens-policy"
    ]

    assert [(item.level, item.where) for item in findings] == [(Level.DRIFT, f"pyrightconfig.json: {key}")]


def test_doctor_checks_pyright_policy_at_each_level_of_a_jsonc_chain(python_adoption: Path) -> None:
    _write(python_adoption / "pyrightconfig.json", '{"extends":"base.jsonc", "reportAny":"error"}')
    _write(
        python_adoption / "base.jsonc",
        '// Shared settings\n{"extends":".basedpyright-strict.json", "reportAny":"none",}',
    )

    findings = [
        item.where
        for item in doctor.diagnose_adoption_health(python_adoption)
        if item.id == "doctor.pyright.weakens-policy"
    ]

    assert findings == ["base.jsonc: reportAny"]


@pytest.mark.parametrize("table", ["basedpyright", "pyright"])
def test_doctor_checks_discovered_toml_without_counting_a_shadowed_table(python_adoption: Path, table: str) -> None:
    _write(
        python_adoption / "pyproject.toml",
        f'[tool.{table}]\nextends = ".basedpyright-strict.json"\nreportAny = "none"\n',
    )
    assert [
        item.where
        for item in doctor.diagnose_adoption_health(python_adoption)
        if item.id == "doctor.pyright.weakens-policy"
    ] == ["pyproject.toml: reportAny"]

    _write(python_adoption / "pyrightconfig.json", '{"extends":".basedpyright-strict.json"}')

    assert all(item.id != "doctor.pyright.weakens-policy" for item in doctor.diagnose_adoption_health(python_adoption))


def test_doctor_reports_distinct_overrides_in_pyright_execution_environments(python_adoption: Path) -> None:
    _write(
        python_adoption / "pyrightconfig.json",
        json.dumps(
            {
                "extends": ".basedpyright-strict.json",
                "executionEnvironments": [
                    {"root": "src", "reportAny": "hint", "enableTypeIgnoreComments": True},
                    {"root": "tests", "reportAny": "hint", "extraPaths": ["src"]},
                ],
            }
        ),
    )

    findings = [
        item.where
        for item in doctor.diagnose_adoption_health(python_adoption)
        if item.id == "doctor.pyright.weakens-policy"
    ]

    assert findings == [
        "pyrightconfig.json: executionEnvironments[0].enableTypeIgnoreComments",
        "pyrightconfig.json: executionEnvironments[0].reportAny",
        "pyrightconfig.json: executionEnvironments[1].reportAny",
    ]


def test_doctor_allows_pyright_project_settings_and_equal_or_stronger_policy(python_adoption: Path) -> None:
    _write(
        python_adoption / "pyrightconfig.json",
        json.dumps(
            {
                "extends": ".basedpyright-strict.json",
                "include": ["src"],
                "exclude": ["src/generated"],
                "pythonVersion": "3.15",
                "venvPath": "envs",
                "reportAny": "error",
                "reportUnknownMemberType": True,
                "reportUnusedCallResult": "warning",
                "reportExplicitAny": "invalid",
                "typeCheckingMode": "strict",
                "strictListInference": True,
                "enableTypeIgnoreComments": False,
                "ignore": [],
                "executionEnvironments": [{"root": ".", "reportAny": "error"}, None],
            }
        ),
    )

    assert all(item.id != "doctor.pyright.weakens-policy" for item in doctor.diagnose_adoption_health(python_adoption))


def test_machine_check_fails_on_pyright_policy_drift_once_per_key(
    python_adoption: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(
        python_adoption / "pyrightconfig.json",
        '{\n  "extends": ".basedpyright-strict.json",\n  "reportDeprecated": false\n}',
    )

    assert cli.main(["--root", str(python_adoption), "check", "--format", "json"]) == 1
    report = manifest.as_table(parse_json(capsys.readouterr().out))
    diagnostics = [manifest.as_table(item) for item in manifest.list_field(report, "diagnostics")]
    pyright = [
        item
        for item in diagnostics
        if manifest.text_field(item, "ruleId") in {"doctor.pyright.weakens-policy", "doctor.pyright.report-deprecated"}
    ]
    assert [(item["ruleId"], item["severity"]) for item in pyright] == [("doctor.pyright.weakens-policy", "error")]


def test_doctor_rejects_non_string_manifest_destinations_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path / ".sarj-standards.toml", 'version = "0.48.0"\nconfigs = []\n[dest]\npython = 3\ntypescript = []\n')

    assert cli.main(["--root", str(tmp_path), "doctor"]) == 2
    assert "schema" in capsys.readouterr().out


def test_staged_adoption_health_does_not_walk_unrelated_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged = _write(tmp_path / "src" / "changed.py", "value = 1\n")

    def unexpected_walk(_root: Path) -> tuple[Path, ...]:
        raise AssertionError

    monkeypatch.setattr(doctor, "_walk", unexpected_walk)  # sarj-noqa: SARJ445 -- intercepts doctor environment probes

    findings = doctor.diagnose_adoption_health(tmp_path, (staged,))

    assert [finding.id for finding in findings] == ["doctor.manifest.absent"]


def test_staged_relative_paths_are_resolved_from_the_repository_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = _write(
        tmp_path / "deep" / "nested" / "project" / "pyproject.toml",
        '[tool.ruff]\nextend = ".ruff-strict.toml"\n[tool.ruff.lint]\nselect = ["ALL"]\n',
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    findings = doctor.diagnose_adoption_health(tmp_path, (selected.relative_to(tmp_path),))

    assert "doctor.ruff.replaces-policy" in {finding.id for finding in findings}


@pytest.mark.parametrize("agent_root", [".agents", ".claude"])
def test_authored_files_exclude_skill_payloads_but_keep_agent_tools(tmp_path: Path, agent_root: str) -> None:
    _write(tmp_path / agent_root / "skills" / "sarj-build" / "shared" / "helper.py", "raise RuntimeError\n")
    tool = _write(tmp_path / agent_root / "tools" / "render.py", "VALUE = 1\n")

    assert doctor.authored_files(tmp_path) == (tool,)


def test_authored_files_git_walk_excludes_skills_but_keeps_agent_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / ".agents" / "skills" / "sarj-build" / "helper.py", "raise RuntimeError\n")
    tool = _write(tmp_path / ".agents" / "tools" / "render.py", "VALUE = 1\n")

    def which(_name: str) -> str:
        return "/usr/bin/git"

    def run(*_args: Sequence[str], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(
            args=(),
            returncode=0,
            stdout=b".agents/skills/sarj-build/helper.py\0.agents/tools/render.py\0",
            stderr=b"",
        )

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts doctor environment probes
        "sarj_standards.libs.adoption.doctor.shutil.which", which
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts doctor environment probes
        "sarj_standards.libs.adoption.doctor.subprocess.run",
        run,
    )

    assert doctor.authored_files(tmp_path) == (tool,)


@pytest.mark.parametrize("timed_out_argument", ["--is-inside-work-tree", "--git-path"])
def test_git_discovery_timeouts_are_nonfatal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    timed_out_argument: str,
) -> None:
    _write(tmp_path / ".pre-commit-config.yaml", f"repos:\n{scaffold.precommit_block()}")

    def run(command: tuple[str, ...], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        if timed_out_argument in command:
            raise subprocess.TimeoutExpired(command, 5)
        return subprocess.CompletedProcess(command, 0, "true\n", "")

    def which(_name: str) -> str:
        return "/usr/bin/git"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts doctor environment probes
        "sarj_standards.libs.adoption.doctor.shutil.which", which
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts doctor environment probes
        "sarj_standards.libs.adoption.doctor.subprocess.run", run
    )

    assert doctor.diagnose_adoption_health(tmp_path)


@pytest.mark.parametrize("key", ["ignore", "select"])
def test_doctor_rejects_replacement_rule_policy_in_extending_ruff_config(tmp_path: Path, key: str) -> None:
    _write(
        tmp_path / "pyproject.toml", f'[tool.ruff]\nextend = ".ruff-strict.toml"\n\n[tool.ruff.lint]\n{key} = ["ALL"]\n'
    )

    findings = list(check_ruff_policy_authority(tmp_path))

    assert [finding.level for finding in findings] == [Level.DRIFT]
    assert findings[0].where == f"pyproject.toml: [tool.ruff.lint].{key}"
    assert f"use `extend-{key}`" in findings[0].detail


def test_doctor_rejects_replacement_per_file_ignore_table(tmp_path: Path) -> None:
    _write(
        tmp_path / "pyproject.toml",
        '[tool.ruff]\nextend = ".ruff-strict.toml"\n\n[tool.ruff.lint.per-file-ignores]\n"tests/**" = ["S101"]\n',
    )

    findings = list(check_ruff_policy_authority(tmp_path))

    assert [finding.level for finding in findings] == [Level.DRIFT]
    assert findings[0].where == "pyproject.toml: [tool.ruff.lint].per-file-ignores"
    assert "use `extend-per-file-ignores`" in findings[0].detail


def test_doctor_rejects_local_banned_api_table_that_replaces_canonical_bans(tmp_path: Path) -> None:
    _write(
        tmp_path / "pyproject.toml",
        '[tool.ruff]\nextend = ".ruff-strict.toml"\n\n'
        "[tool.ruff.lint.flake8-tidy-imports.banned-api]\n"
        '"os.getenv".msg = "Use typed settings."\n',
    )

    findings = list(check_ruff_policy_authority(tmp_path))

    assert [finding.level for finding in findings] == [Level.DRIFT]
    assert findings[0].where == "pyproject.toml: [tool.ruff.lint.flake8-tidy-imports.banned-api]"
    assert "silently re-enable canonical bans" in findings[0].detail


def test_doctor_rejects_an_empty_local_banned_api_table(tmp_path: Path) -> None:
    _write(tmp_path / "ruff.toml", 'extend = ".ruff-strict.toml"\n\n[lint.flake8-tidy-imports.banned-api]\n')

    findings = list(check_ruff_policy_authority(tmp_path))

    assert [finding.id for finding in findings] == ["doctor.ruff.replaces-policy"]


def test_doctor_accepts_additive_per_file_ignores_in_extending_ruff_config(tmp_path: Path) -> None:
    _write(
        tmp_path / "pyproject.toml",
        '[tool.ruff]\nextend = ".ruff-strict.toml"\n\n'
        "[tool.ruff.lint.extend-per-file-ignores]\n"
        '"tests/**" = ["S101"]\n',
    )

    assert not list(check_ruff_policy_authority(tmp_path))


def test_doctor_accepts_additive_rule_policy_in_extending_ruff_config(tmp_path: Path) -> None:
    _write(
        tmp_path / "ruff.toml",
        'extend = ".ruff-strict.toml"\n\n[lint]\nextend-select = ["B904"]\nextend-ignore = ["D417"]\n',
    )

    assert not list(check_ruff_policy_authority(tmp_path))


def test_doctor_warns_on_ruff_settings_that_restate_the_managed_preset(tmp_path: Path) -> None:
    _write(
        tmp_path / ".ruff-strict.toml",
        'target-version = "py314"\nline-length = 120\n\n[lint]\npreview = true\n\n[lint.isort]\nlines-after-imports = 2\n',
    )
    _write(
        tmp_path / "pyproject.toml",
        '[tool.ruff]\nextend = ".ruff-strict.toml"\ntarget-version = "py314"\nline-length = 120\n\n'
        "[tool.ruff.lint]\npreview = false\n\n[tool.ruff.lint.isort]\nlines-after-imports = 2\n",
    )

    findings = list(check_ruff_policy_authority(tmp_path))

    assert [(finding.level, finding.where) for finding in findings] == [
        (Level.WARN, "pyproject.toml: tool.ruff.line-length"),
        (Level.WARN, "pyproject.toml: tool.ruff.lint.isort.lines-after-imports"),
    ]


def test_doctor_rejects_a_ruff_chain_that_never_reaches_strict(tmp_path: Path) -> None:
    _write(tmp_path / "python" / "pyproject.toml", "[tool.ruff]\nline-length = 100\n")
    _write(tmp_path / "python" / "agent" / "pyproject.toml", '[tool.ruff]\nextend = "../pyproject.toml"\n')

    findings = list(check_ruff_policy_authority(tmp_path))

    assert [finding.where for finding in findings] == ["python/agent/pyproject.toml: Ruff config"]
    assert "canonical .ruff-strict.toml" in findings[0].detail
    assert findings[0].id == "doctor.ruff.authority"


def test_doctor_accepts_a_monorepo_ruff_chain_that_terminates_at_strict(tmp_path: Path) -> None:
    _write(tmp_path / "python" / "pyproject.toml", '[tool.ruff]\nextend = "../.ruff-strict.toml"\n')
    _write(tmp_path / "python" / "agent" / "pyproject.toml", '[tool.ruff]\nextend = "../pyproject.toml"\n')

    assert not list(check_ruff_policy_authority(tmp_path))


def test_doctor_accepts_symlinked_canonical_ruff_config(tmp_path: Path) -> None:
    generated = _write(tmp_path / "generated" / "ruff.strict.toml", '[lint]\nselect = ["ALL"]\n')
    (tmp_path / ".ruff-strict.toml").symlink_to(generated)
    _write(tmp_path / "pyproject.toml", '[tool.ruff]\nextend = ".ruff-strict.toml"\n')

    assert not list(check_ruff_policy_authority(tmp_path))


def test_doctor_rejects_a_cyclic_ruff_chain(tmp_path: Path) -> None:
    first = tmp_path / "ruff.toml"
    second = tmp_path / "nested" / "ruff.toml"
    second.parent.mkdir()
    _write(first, 'extend = "nested/ruff.toml"\n')
    _write(second, 'extend = "../ruff.toml"\n')

    findings = list(check_ruff_policy_authority(tmp_path))

    assert len(findings) == 2
    assert all(finding.id == "doctor.ruff.authority" for finding in findings)


def test_doctor_accepts_one_standalone_ruff_config(tmp_path: Path) -> None:
    _write(tmp_path / "ruff.toml", '[lint]\nselect = ["ALL"]\n')

    assert not list(check_ruff_policy_authority(tmp_path))


def test_doctor_honors_gitignore_when_scanning_rule_references(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    subprocess.run(("git", "init", "-q", str(tmp_path)), check=True, env={})
    _write(tmp_path / ".gitignore", "generated/\n")
    generated = tmp_path / "generated"
    generated.mkdir()
    (generated / "fixture.py").write_text("# sarj-noqa: SARJ061\n", encoding="utf-8")
    monkeypatch.setenv("GIT_DIR", "/wrong/repository/.git")
    monkeypatch.setenv("GIT_PREFIX", "nested/")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.bare")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")

    findings = doctor.diagnose(tmp_path)

    assert not [finding for finding in findings if finding.id == "doctor.rule.retired"]


def test_doctor_rejects_consumer_config_that_reenables_conflicting_docstring_rules(tmp_path: Path) -> None:
    _write(
        tmp_path / "pyproject.toml",
        '[tool.ruff]\nextend = ".ruff-strict.toml"\n\n[tool.ruff.lint]\nselect = ["ALL"]\nignore = ["D417"]\n',
    )

    findings = list(check_ruff_policy_authority(tmp_path))

    assert {finding.where for finding in findings} == {
        "pyproject.toml: [tool.ruff.lint].ignore",
        "pyproject.toml: [tool.ruff.lint].select",
    }
    assert all(finding.level is Level.DRIFT for finding in findings)
    assert all("canonical config remains authoritative" in finding.detail for finding in findings)


def test_doctor_honors_explicit_fixture_exclusions(tmp_path: Path) -> None:
    _write(
        tmp_path / "tests" / "fixtures" / "retired.ts",
        "// eslint-disable-next-line @sarj/no-implicit-attribute-access\n",
    )
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=(),
        python_dest=".",
        typescript_dest=".",
    )
    _write(tmp_path / manifest.MANIFEST_NAME, f'{adopted.render()}\n[doctor]\nexclude = ["tests/fixtures/**"]\n')

    findings = doctor.diagnose(tmp_path)

    assert not [finding for finding in findings if finding.id == "doctor.rule.retired"]


def test_doctor_honors_explicit_retired_rule_fixture_directive(tmp_path: Path) -> None:
    fixture = tmp_path / "test_rule_history.py"
    fixture.write_text(
        "# sarj-doctor-ignore-retired-rules -- intentional compatibility fixture\n# sarj-noqa: SARJ061\n",
        encoding="utf-8",
    )

    findings = doctor.diagnose(tmp_path)

    assert not [finding for finding in findings if finding.id == "doctor.rule.retired"]


def test_retired_rule_scan_reads_one_ledger_and_refreshes_between_scans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy = tmp_path / "ledger.json"
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Injecting parsed entries would bypass the default global lookup whose freshness is under test.
        ledger, "LEDGER_JSON", policy
    )
    entry = {"id": "SARJ061", "kind": "code", "status": "removed", "note": "fixture"}
    _write(policy, json.dumps({"retired": [entry]}))
    paths = (tmp_path / "first.py", tmp_path / "second.tf", tmp_path / "diagnostic-baseline.json")
    for path in paths:
        path.write_text("# sarj-noqa: SARJ061\n")
    for path in paths:
        assert doctor.retired_rule_counts(path, path.read_text(), configured=True) == {"SARJ061": 1}
    read = Path.read_bytes

    def read_and_change_ledger(path: Path) -> bytes:
        if path in paths:
            _write(policy, '{"retired": []}')
        return read(path)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Intercept the real read to change policy mid-scan; parsed-input injection would remove that boundary.
        Path, "read_bytes", read_and_change_ledger
    )
    findings = list(doctor.check_retired_rules(tmp_path, paths))

    assert {finding.where for finding in findings} == {f"{path.name}: SARJ061 x1" for path in paths}
    assert list(doctor.check_retired_rules(tmp_path, paths)) == []

    for path in paths:
        assert doctor.retired_rule_counts(path, path.read_text(), configured=True) == {}


def test_doctor_deduplicates_indistinguishable_pin_findings(tmp_path: Path) -> None:
    _write(tmp_path / "requirements.txt", "sarj-standards==0.0.1\nsarj-standards==0.0.1\n")

    findings = [finding for finding in doctor.diagnose(tmp_path) if finding.id == "doctor.version.pin"]

    assert len(findings) == 1


def test_doctor_reports_a_legacy_bootstrap_launcher(tmp_path: Path) -> None:
    _write(
        tmp_path / ".github" / "workflows" / "standards.yml",
        "steps:\n"
        "  - run: uvx --no-config --isolated --python 3.14 "
        "--from sarj-standards-bootstrap==2.0.0 code-standards check\n",
    )

    findings = [finding for finding in doctor.diagnose(tmp_path) if finding.id == "doctor.launcher.legacy"]

    assert len(findings) == 1
    assert findings[0].level is doctor.Level.DRIFT
    assert findings[0].where == ".github/workflows/standards.yml"


def test_doctor_ignores_malformed_unrelated_nested_package_json(tmp_path: Path) -> None:
    _write(tmp_path / "tests" / "fixtures" / "broken" / "package.json", "{\n")

    findings = doctor.diagnose(tmp_path)

    assert not [finding for finding in findings if finding.id == "doctor.package-json.invalid"]


def test_doctor_reports_malformed_nested_package_json_that_names_the_plugin(tmp_path: Path) -> None:
    _write(tmp_path / "packages" / "broken" / "package.json", '{"devDependencies":{"@sarj/eslint-plugin":\n')

    findings = doctor.diagnose(tmp_path)

    assert [finding for finding in findings if finding.id == "doctor.package-json.invalid"]


def test_doctor_reports_excessively_nested_package_json_without_recursing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "packages" / "broken" / "package.json", '{"devDependencies":{"@sarj/eslint-plugin":"1"}}')

    def too_deep(_text: str) -> str | None:
        raise RecursionError

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts doctor environment probes
        doctor, "_package_json_pin_text", too_deep
    )

    findings = doctor.diagnose(tmp_path)

    assert [finding for finding in findings if finding.id == "doctor.package-json.invalid"]


def test_doctor_reports_invalid_adoption_and_missing_commit_policy_manifest(tmp_path: Path) -> None:
    _write(
        tmp_path / manifest.MANIFEST_NAME,
        f'version = "{manifest.adopted_version()}"\n'
        'configs = ["unknown-config", "ruff"]\n'
        '[dest]\npython = ".."\ntypescript = "."\n'
        '[hooks]\nmanager = "none"\n',
    )

    findings = doctor.diagnose(tmp_path)

    assert {finding.id for finding in findings} == {
        "doctor.commit-policy.manifest",
        "doctor.manifest.invalid",
    }


def test_doctor_falls_back_to_bounded_filesystem_walk_when_git_times_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write(tmp_path / "requirements.txt", "sarj-standards==0.0.1\n")

    def timed_out(*_args: Sequence[str], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[bytes]:
        command = "git"
        raise subprocess.TimeoutExpired(command, 5)

    monkeypatch.setattr(doctor.subprocess, "run", timed_out)  # pyright: ignore[reportPrivateLocalImportUsage]  # sarj-noqa: SARJ445 -- intercepts doctor environment probes

    findings = doctor.diagnose(tmp_path)

    assert [finding for finding in findings if finding.id == "doctor.version.pin"]


@pytest.mark.parametrize("legacy_installed", [False, True])
@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("hook_type", ["pre-commit", "commit-msg"])
def test_doctor_reports_native_git_ignoring_nonexecutable_managed_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linked: bool, hook_type: str, legacy_installed: bool
) -> None:
    primary = tmp_path / "primary"
    primary.mkdir()
    empty_template = tmp_path / "empty-template"
    empty_template.mkdir()
    subprocess.run(("git", "init", "-q", "-b", "main", f"--template={empty_template}"), cwd=primary, check=True)
    subprocess.run(("git", "config", "user.name", "Public fixture"), cwd=primary, check=True)
    subprocess.run(("git", "config", "user.email", "fixture@example.invalid"), cwd=primary, check=True)
    _write(primary / ".pre-commit-config.yaml", "repos: []\n")
    subprocess.run(("git", "add", "."), cwd=primary, check=True)
    subprocess.run(("git", "commit", "-qm", "fixture"), cwd=primary, check=True)
    root = primary
    if linked:
        root = tmp_path / "linked checkout"
        subprocess.run(("git", "worktree", "add", "-q", "-b", "linked", str(root)), cwd=primary, check=True)
    subprocess.run((sys.executable, "-m", "pre_commit", "install", "--hook-type", hook_type), cwd=root, check=True)
    hook = Path(
        subprocess.run(
            ("git", "rev-parse", "--git-path", f"hooks/{hook_type}"),
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    )
    if not hook.is_absolute():
        hook = root / hook
    lines = hook.read_text(encoding="utf-8").splitlines()
    _write(
        hook,
        "\n".join(
            "INSTALL_PYTHON=/missing/public-fixture/python" if line.startswith("INSTALL_PYTHON=") else line
            for line in lines
        )
        + "\n",
    )
    binaries = tmp_path / "capture bin"
    uvx = _write(binaries / "uvx", "#!/bin/sh\nexit 0\n")
    uvx.chmod(0o755)
    original_which = shutil.which

    def select_binary(name: str, mode: int = os.F_OK | os.X_OK, path: str | None = None) -> str | None:
        return str(uvx) if name == "uvx" else original_which(name, mode=mode, path=path)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the package runner so native Git dispatch cannot install or execute consumer tooling.
        shutil, "which", select_binary
    )
    lifecycle.harden_precommit_hook(root, hook_type=hook_type)
    _write(root / ".pre-commit-config.yaml", f"repos:\n{scaffold.precommit_block()}")
    adopted = manifest.Manifest(version=manifest.adopted_version(), configs=(), python_dest=".", typescript_dest=".")
    _write(root / manifest.MANIFEST_NAME, adopted.render())
    expected = "doctor.hooks.precommit-install" if hook_type == "pre-commit" else "doctor.hooks.commit-message-install"
    assert not any(finding.id == expected for finding in doctor.diagnose_adoption_health(root))
    env = {"PATH": f"{binaries}{os.pathsep}/usr/bin:/bin"}
    assert subprocess.run(("git", "hook", "run", hook_type), cwd=root, env=env, check=False).returncode == 0
    if legacy_installed:
        legacy = hook.with_name(f"{hook.name}.legacy")
        legacy.write_bytes(hook.read_bytes())
        legacy.chmod(0o755)
    hook.chmod(0o644)
    assert subprocess.run(("git", "hook", "run", hook_type), cwd=root, env=env, check=False).returncode != 0
    assert any(
        finding.id == expected and finding.level is Level.WARN for finding in doctor.diagnose_adoption_health(root)
    )
