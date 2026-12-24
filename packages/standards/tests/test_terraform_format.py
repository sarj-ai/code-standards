from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_iac_lint.__main__ import main as iac_main

from sarj_standards.api import Standards
from sarj_standards.cli.main import main
from sarj_standards.libs.linting import autofix, external, terraform_format


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_standards.libs.linting.process import ProcessOutput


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
        assert autofix.fix_paths(tmp_path, [str(path)]) == ()
    else:
        assert iac_main(["check", "--fix", "--rule", "conditional-resource-presence", str(path)]) == 2
    assert path.read_text() == source


def test_a_module_that_hashes_itself_is_named_and_does_not_stop_the_other_fixes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert Standards(tmp_path).setup(configs=("yamllint",), install=False).exit_code == 0
    refused = tmp_path / "hashed" / "main.tf"
    formatted = tmp_path / "plain" / "main.tf"
    reader = tmp_path / "reader" / "main.tf"
    source = 'locals {fingerprint=filesha256("${path.module}/main.tf")}\n'
    for path, text in (
        (refused, source),
        (formatted, "locals {answer=1+2}\n"),
        (reader, 'locals {stack=jsondecode(file("${path.module}/envs.json"))}\n'),
    ):
        path.parent.mkdir()
        path.write_text(text)

    assert main(["--root", str(tmp_path), "fix", *map(str, (refused, formatted, reader))]) == 1

    assert "no Terraform file in hashed was fixed: hashed/main.tf:1 may read" in capsys.readouterr().err
    assert refused.read_text() == source
    assert formatted.read_text() == "locals { answer = 1 + 2 }\n"
    assert reader.read_text() == 'locals { stack = jsondecode(file("${path.module}/envs.json")) }\n'
    result = Standards(tmp_path).fix([str(refused.relative_to(tmp_path))])
    assert [finding.id for finding in result.findings] == ["fix.module.refused"]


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
