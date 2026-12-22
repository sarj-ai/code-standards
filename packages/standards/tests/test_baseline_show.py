from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, NonNegativeInt
import pytest

from sarj_standards.cli.main import main as cli_main


_ROWS = (
    ("sarj-python-lint", "prefer-injected-dependency-over-monkeypatch", "app/tests/test_a.py", 3),
    ("sarj-python-lint", "prefer-injected-dependency-over-monkeypatch", "app/tests/test_a.py", 2),
    ("sarj-python-lint", "excessive-commentary", "app/service.py", 4),
    ("hadolint", "DL3008", "application/Dockerfile", 1),
)


class _Shown(BaseModel):
    rows: NonNegativeInt
    findings: NonNegativeInt
    diagnostics: list[dict[str, str | int]]


def _write_baseline(root: Path, rows: tuple[tuple[str, str, str, int], ...] = _ROWS) -> Path:
    path = root / "diagnostic-baseline.json"
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "diagnostics": [
                    {"fingerprint": f"{index:064x}", "source": source, "ruleId": rule, "path": name, "count": count}
                    for index, (source, rule, name, count) in enumerate(rows)
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    ("options", "findings", "rows"),
    [
        pytest.param([], 10, 4, id="everything"),
        pytest.param(["app"], 9, 3, id="directory-is-not-a-name-prefix"),
        pytest.param(["./app/tests/"], 5, 2, id="unnormalized-path"),
        pytest.param(["app/service.py", "application"], 5, 2, id="two-paths"),
        pytest.param(["--rule", "SARJ445"], 5, 2, id="rule-code"),
        pytest.param(["--rule", "prefer-injected-dependency-over-monkeypatch"], 5, 2, id="rule-name"),
        pytest.param(["--rule", "python:prefer-injected-dependency-over-monkeypatch"], 5, 2, id="catalog-selector"),
        pytest.param(["--rule", "sarj-python-lint:excessive-commentary"], 4, 1, id="recorded-source"),
        pytest.param(["--rule", "hadolint:DL3008"], 1, 1, id="external-rule"),
        pytest.param(["--rule", "SARJ445", "app/service.py"], 0, 0, id="rule-and-path-both-apply"),
    ],
)
def test_show_counts_rows_and_findings_without_changing_the_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], options: list[str], findings: int, rows: int
) -> None:
    path = _write_baseline(tmp_path)
    before = path.read_bytes()

    assert cli_main(["--root", str(tmp_path), "baseline", "show", *options]) == 0
    text = capsys.readouterr().out
    assert cli_main(["--root", str(tmp_path), "baseline", "show", *options, "--format", "json"]) == 0
    shown = _Shown.model_validate_json(capsys.readouterr().out)

    assert f"{findings} baselined finding(s) in {rows} row(s) match" in text
    assert (shown.findings, shown.rows, len(shown.diagnostics)) == (findings, rows, rows)
    assert path.read_bytes() == before
    assert sorted(item.name for item in tmp_path.iterdir()) == ["diagnostic-baseline.json"]


@pytest.mark.parametrize(
    "rule", ["fastapi-openapi-contract", "python:fastapi-openapi-contract", "sarj-python-lint:fastapi-openapi-contract"]
)
def test_show_accepts_a_former_rule_name(tmp_path: Path, capsys: pytest.CaptureFixture[str], rule: str) -> None:
    _write_baseline(tmp_path, (("sarj-python-lint", "fastapi-explicit-openapi-contract", "app/service.py", 2),))

    assert cli_main(["--root", str(tmp_path), "baseline", "show", "--rule", rule]) == 0
    captured = capsys.readouterr()

    assert "2 baselined finding(s) in 1 row(s) match" in captured.out
    assert not captured.err


def test_show_reads_the_baseline_named_by_the_manifest(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "config").mkdir()
    _write_baseline(tmp_path).rename(tmp_path / "config" / "accepted.json")
    (tmp_path / ".sarj-standards.toml").write_text(
        'schema = 4\nbundle = "1.2.3"\n\n[baseline]\ndiagnostics = "config/accepted.json"\n', encoding="utf-8"
    )

    assert cli_main(["--root", str(tmp_path), "baseline", "show"]) == 0
    assert capsys.readouterr().out.startswith("config/accepted.json: 10 baselined finding(s)")


def test_show_reports_how_much_it_left_out(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_baseline(tmp_path, tuple(("hadolint", "DL3008", f"image-{index}/Dockerfile", 1) for index in range(23)))

    assert cli_main(["--root", str(tmp_path), "baseline", "show"]) == 0
    text = capsys.readouterr().out

    assert text.count("/Dockerfile") == 20
    assert "3 more path(s) not shown" in text


def test_show_names_a_path_or_rule_that_cannot_match(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write_baseline(tmp_path)

    assert cli_main(["--root", str(tmp_path), "baseline", "show", "ap", "--rule", "no-such-rule"]) == 0
    captured = capsys.readouterr()

    assert "0 baselined finding(s) in 0 row(s) match" in captured.out
    assert "note: ap does not exist in" in captured.err
    assert "note: no-such-rule has no row in the baseline" in captured.err


@pytest.mark.parametrize(
    "options",
    [
        pytest.param(["--rule", "SARJ204"], id="catalogued-rule-without-rows"),
        pytest.param(["--rule", "DL3008", "app"], id="external-rule-with-rows-elsewhere"),
        pytest.param(["--rule", "python:*"], id="every-rule-of-an-engine"),
    ],
)
def test_show_does_not_question_a_known_rule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], options: list[str]
) -> None:
    _write_baseline(tmp_path)
    (tmp_path / "app").mkdir()

    assert cli_main(["--root", str(tmp_path), "baseline", "show", *options]) == 0

    assert not capsys.readouterr().err


def test_show_refuses_a_path_outside_the_repository(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _write_baseline(tmp_path)
    before = path.read_bytes()

    with pytest.raises(SystemExit) as raised:
        cli_main(["--root", str(tmp_path), "baseline", "show", ".", "../other"])

    assert raised.value.code == 2
    assert "../other must be inside" in capsys.readouterr().err
    assert path.read_bytes() == before


@pytest.mark.parametrize("content", ["{", '{"schemaVersion": 1}'], ids=["not-json", "no-rows"])
def test_show_fails_without_repairing_an_unusable_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    path = tmp_path / "diagnostic-baseline.json"
    path.write_text(content, encoding="utf-8")

    assert cli_main(["--root", str(tmp_path), "baseline", "show"]) == 2

    assert "error:" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == content


def test_show_does_not_create_a_missing_baseline(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["--root", str(tmp_path), "baseline", "show"]) == 2

    assert "error:" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
