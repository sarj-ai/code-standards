from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Final

import pytest
from sarj_iac_lint.__main__ import main as iac_main

from sarj_standards.api import Standards
from sarj_standards.cli.main import main
from sarj_standards.libs.linting import autofix, external, terraform_format
from sarj_standards.libs.staged_git import isolated_environment


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_standards.libs.linting.process import ProcessOutput


_HASHES_ITSELF: Final = 'locals {fingerprint=filesha256("${path.module}/main.tf")}\n'


def test_real_cli_formats_native_terraform_and_converges(tmp_path: Path) -> None:
    assert Standards(tmp_path).setup(configs=("yamllint",), install=False).exit_code == 0
    path = tmp_path / "main.tf"
    path.write_text("locals {answer=1+2}\n")

    assert main(["--root", str(tmp_path), "fix", str(path)]) == 0
    assert path.read_text() == "locals { answer = 1 + 2 }\n"
    original = path.read_bytes()
    assert main(["--root", str(tmp_path), "fix", str(path)]) == 0
    assert path.read_bytes() == original


@pytest.mark.parametrize("notice", ["SPDX-License-Identifier: MIT", "sarj-noqa: SARJ212 -- approved scope"])
def test_native_formatter_cannot_delete_legal_notices_or_directives(tmp_path: Path, notice: str) -> None:
    path = tmp_path / "variables.tf"
    original = f'variable /* {notice} */ "sample" {{\n  type=string\n}}\n'.encode()
    path.write_bytes(original)

    with pytest.raises(ValueError, match="would change nonempty comments"):
        autofix.fix_paths(tmp_path, [str(path)], terraform=True)

    assert path.read_bytes() == original


def test_formatter_retains_ordinary_comments_and_literal_comment_markers(tmp_path: Path) -> None:
    path = tmp_path / "main.tf"
    source = '# SPDX-License-Identifier: MIT\nlocals {\n  endpoint="https://example.invalid/#fragment"\n}\n'
    path.write_text(source)

    assert autofix.fix_paths(tmp_path, [str(path)], terraform=True) == (path,)
    assert path.read_text().startswith("# SPDX-License-Identifier: MIT\n")
    assert '"https://example.invalid/#fragment"' in path.read_text()
    assert autofix.fix_paths(tmp_path, [str(path)], terraform=True) == ()


@pytest.mark.parametrize("engine", ["core", "iac"])
def test_source_observation_refuses_even_a_literal_gate_fix(tmp_path: Path, engine: str) -> None:
    path = tmp_path / "main.tf"
    source = (
        'resource "terraform_data" "this" {\n  count = true ? 2 : 0\n}\n'
        'locals { fingerprint = filesha256("${path.module}/main.tf") }\n'
    )
    path.write_text(source)

    if engine == "core":
        assert autofix.apply_native_fixes(tmp_path, [str(path)]) == autofix.NativeFixes((), (tmp_path,))
    else:
        assert iac_main(["check", "--fix", "--rule", "conditional-resource-presence", str(path)]) == 2
    assert path.read_text() == source


def test_source_observation_refuses_formatting(tmp_path: Path) -> None:
    path = tmp_path / "main.tf"
    original = 'locals {fingerprint=filesha256("${path.module}/main.tf")}\n'
    path.write_text(original)

    fixed = autofix.apply_native_fixes(tmp_path, [str(path)], terraform=True)

    assert fixed == autofix.NativeFixes((), (tmp_path,))
    assert path.read_text() == original


_MIXED_SOURCES: Final = {
    "iac/hashed/main.tf": _HASHES_ITSELF.encode(),
    "iac/plain/main.tf": b"locals {answer=1+2}\n",
    "app/limits.py": b"LIMIT = 1000000\n",
}
_MIXED_FIXED: Final = _MIXED_SOURCES | {
    "iac/plain/main.tf": b"locals { answer = 1 + 2 }\n",
    "app/limits.py": b"LIMIT = 1_000_000\n",
}


@pytest.fixture
def mixed_repository(tmp_path: Path) -> Path:
    git = ("git", "-C", str(tmp_path))
    environment = isolated_environment()
    subprocess.run((*git, "init", "--quiet", "--template="), check=True, env=environment)
    assert Standards(tmp_path).setup(configs=("yamllint",), install=False).exit_code == 0
    for name, source in _MIXED_SOURCES.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True)
        path.write_bytes(source)
    subprocess.run((*git, "add", "."), check=True, env=environment)
    return tmp_path


@pytest.mark.parametrize(
    "arguments", [pytest.param(["--staged"], id="staged"), pytest.param(list(_MIXED_SOURCES), id="named-files")]
)
def test_real_cli_fixes_the_rest_when_one_module_is_refused(
    mixed_repository: Path, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    assert main(["--root", str(mixed_repository), "fix", *arguments]) == 1

    assert {name: (mixed_repository / name).read_bytes() for name in _MIXED_SOURCES} == _MIXED_FIXED
    assert "not fixed: Terraform module iac/hashed: its .tf files read other files" in capsys.readouterr().err


def test_the_check_still_reports_a_refused_unformatted_module(
    mixed_repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--root", str(mixed_repository), "check", "--fix", "iac/hashed/main.tf"]) > 0

    output = capsys.readouterr()
    assert "not fixed: Terraform module iac/hashed" in output.err
    assert "iac/hashed/main.tf: error fmt" in output.out


def test_a_module_that_hashes_itself_keeps_every_file_while_another_moves_declarations(tmp_path: Path) -> None:
    refused = tmp_path / "hashed"
    fixed = tmp_path / "plain"
    main_source = 'variable "region" { type = string }\n\nlocals { region = var.region }\n'
    for module in (refused, fixed):
        module.mkdir()
        (module / "main.tf").write_text(main_source)
        (module / "variables.tf").write_text('variable "project" { type = string }\n')
    (refused / "hash.tf").write_text(_HASHES_ITSELF)
    before = {path: path.read_bytes() for path in refused.iterdir()}

    result = autofix.apply_native_fixes(tmp_path, [str(path) for path in tmp_path.glob("*/*.tf")], terraform=True)

    assert {path: path.read_bytes() for path in refused.iterdir()} == before
    assert (result.changed, result.refused_modules) == ((fixed / "main.tf", fixed / "variables.tf"), (refused,))
    assert [(kept.path, kept.name) for kept in result.kept_declarations] == [(refused / "main.tf", "variable region")]
    assert 'variable "region"' in (fixed / "variables.tf").read_text()


def test_the_api_names_a_refused_module(tmp_path: Path) -> None:
    path = tmp_path / "main.tf"
    path.write_text(_HASHES_ITSELF)

    result = Standards(tmp_path).fix(["main.tf"])

    assert result.exit_code == 1
    assert [(finding.id, finding.message) for finding in result.findings] == [
        ("fix.terraform.refused", autofix.REFUSED_MODULE)
    ]


def test_formatter_is_planned_before_any_write_and_preserves_concurrent_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = tmp_path / "a.tf"
    second = tmp_path / "b.tf"
    original = "locals {a=1}\n"
    concurrent = "locals { b = 3 }\n"
    first.write_text(original)
    second.write_text("locals {b=2}\n")
    native = external.run_process_input
    calls: list[ProcessOutput] = []

    def edit_after_native(argv: tuple[str, ...], *, cwd: Path, source: str) -> ProcessOutput:
        result = native(argv, cwd=cwd, source=source)
        calls.append(result)
        if len(calls) == 1:
            second.write_text(concurrent)
        return result

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- keep the real pinned formatter and inject only a concurrent source edit after native computation.
        terraform_format, "run_process_input", edit_after_native
    )
    with pytest.raises(OSError, match="changed"):
        autofix.fix_paths(tmp_path, [str(first), str(second)], terraform=True)

    assert first.read_text() == original
    assert second.read_text() == concurrent


def test_json_is_not_sent_to_the_native_hcl_formatter(tmp_path: Path) -> None:
    path = tmp_path / "main.tf.json"
    source = '{"locals":{"answer":3}}'
    path.write_text(source)

    assert autofix.fix_paths(tmp_path, [str(path)], terraform=True) == ()
    assert path.read_text() == source


def test_generated_provenance_requires_generator_review_before_formatting(tmp_path: Path) -> None:
    path = tmp_path / "main.tf"
    source = "# Code generated by compiler. DO NOT EDIT.\nlocals {a=1}\n"
    path.write_text(source)

    with pytest.raises(ValueError, match="generated Terraform"):
        autofix.fix_paths(tmp_path, [str(path)], terraform=True)

    assert path.read_text() == source
