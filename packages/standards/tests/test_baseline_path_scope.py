from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Unpack

import pytest

from sarj_standards import api
from sarj_standards.cli.main import main as cli_main
from sarj_standards.libs.diagnostics import (
    AnalysisReport,
    Completion,
    Diagnostic,
    Location,
    Severity,
    ToolReport,
    baseline,
)
from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.linting.analysis import report_from_tools


if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic import JsonValue

    from tests.call_contracts import StandardsAnalyzeOptions


def _finding(path: str, fingerprint: str) -> Diagnostic:
    return Diagnostic(
        "OLD",
        f"finding {fingerprint[0]}",
        Severity.ERROR,
        "ruff",
        Location(path),
        rule_id="OLD",
        fingerprint=fingerprint,
    )


_KEPT = _finding("pkg/kept.py", "a" * 64)
_EDITED = _finding("pkg/edited.py", "b" * 64)
_EDITED_TWICE = _finding("pkg/edited.py", "c" * 64)
_GONE = _finding("pkg/gone.py", "d" * 64)
_ELSEWHERE_GONE = _finding("other/gone.py", "e" * 64)


def _rows(path: Path) -> list[dict[str, JsonValue]]:
    document = parse_unique_json(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    entries = document["diagnostics"]
    assert isinstance(entries, list)
    return [entry for entry in entries if isinstance(entry, dict)]


def _seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *current: Diagnostic) -> Path:
    for name in ("pkg/kept.py", "pkg/edited.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("value = 1\n", encoding="utf-8")
    output = tmp_path / "diagnostic-baseline.json"
    output.write_text(
        baseline.render(
            (_KEPT, _EDITED, _EDITED_TWICE, _GONE, _ELSEWHERE_GONE),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )

    def analyze(
        _self: api.Standards,
        paths: Sequence[str] | None = None,
        **_kwargs: Unpack[StandardsAnalyzeOptions],
    ) -> AnalysisReport:
        scope = [Path(item).relative_to(tmp_path).as_posix() for item in paths or [str(tmp_path)]]
        found = tuple(
            item
            for item in current
            if any(prefix == "." or f"{item.location.path}/".startswith(f"{prefix}/") for prefix in scope)
        )
        return report_from_tools(tmp_path, (ToolReport("ruff", Completion.COMPLETE, diagnostics=found),))

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- controls which findings each analyzed path reports
        api.Standards, "analyze", analyze
    )
    return output


def _update(tmp_path: Path, *args: str) -> None:
    assert cli_main(["--root", str(tmp_path), "baseline", "update", *args]) == 0


def test_subset_update_keeps_every_other_row_byte_identical(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = _seed(tmp_path, monkeypatch, _KEPT, _EDITED, _EDITED_TWICE)
    before = output.read_text(encoding="utf-8").splitlines()

    _update(tmp_path, "pkg/edited.py")

    after = output.read_text(encoding="utf-8").splitlines()
    assert after[after.index('  "diagnostics": [') :] == before[before.index('  "diagnostics": [') :]


@pytest.mark.parametrize(
    ("current", "edited"),
    [pytest.param((_KEPT, _EDITED), ["b" * 64], id="shrink"), pytest.param((_KEPT,), [], id="remove")],
)
def test_subset_update_shrinks_or_removes_rows_in_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, current: tuple[Diagnostic, ...], edited: list[str]
) -> None:
    output = _seed(tmp_path, monkeypatch, *current)

    _update(tmp_path, "pkg/edited.py")

    rows = _rows(output)
    assert [row["fingerprint"] for row in rows if row["path"] == "pkg/edited.py"] == edited
    assert sorted(str(row["path"]) for row in rows if row["path"] != "pkg/edited.py") == [
        "other/gone.py",
        "pkg/gone.py",
        "pkg/kept.py",
    ]


def test_subset_update_prunes_a_deleted_file_inside_a_requested_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = _seed(tmp_path, monkeypatch, _KEPT, _EDITED, _EDITED_TWICE)

    _update(tmp_path, "pkg")

    assert sorted(str(row["path"]) for row in _rows(output)) == [
        "other/gone.py",
        "pkg/edited.py",
        "pkg/edited.py",
        "pkg/kept.py",
    ]


def test_full_update_still_prunes_deleted_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = _seed(tmp_path, monkeypatch, _KEPT, _EDITED)

    _update(tmp_path)

    assert sorted(str(row["path"]) for row in _rows(output)) == ["pkg/edited.py", "pkg/kept.py"]


def test_rule_and_path_scope_replace_only_rows_matching_both(tmp_path: Path) -> None:
    other_rule = Diagnostic(
        "NEW", "new", Severity.ERROR, "ruff", Location("pkg/edited.py"), rule_id="NEW", fingerprint="f" * 64
    )
    path = tmp_path / "baseline.json"
    path.write_text(baseline.render((_KEPT, _EDITED, other_rule)), encoding="utf-8")

    merged = baseline.merge_scoped(
        path,
        (),
        selectors=("ruff:OLD",),
        paths=("pkg/edited.py",),
        bundle_version="9.0.0",
        consumer_base_sha="d" * 40,
        catalog_digest="e" * 64,
    )

    assert merged.count('"fingerprint":') == 2
    assert f'"fingerprint": "{"a" * 64}"' in merged
    assert f'"fingerprint": "{"f" * 64}"' in merged


def test_ruff_rule_update_prunes_only_the_selected_diagnostic(tmp_path: Path) -> None:
    (tmp_path / "ruff.toml").write_text(
        'preview = true\n[lint]\nselect = ["F401", "shared-clock-mock"]\n',
        encoding="utf-8",
    )
    source = tmp_path / "clock.py"
    source.write_text(
        "import time\nfrom unittest.mock import patch\n\n"
        'def test_retry():\n    with patch("asyncio.sleep"):\n        pass\n',
        encoding="utf-8",
    )
    output = tmp_path / "diagnostic-baseline.json"
    output.write_text(
        baseline.render(
            (),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    _update(tmp_path, "--rule", "ruff:F401", source.name)
    other_rows = _rows(output)
    assert [row["ruleId"] for row in other_rows] == ["F401"]

    _update(tmp_path, "--rule", "ruff:shared-clock-mock", source.name)
    assert [row["ruleId"] for row in _rows(output)] == ["F401", "shared-clock-mock"]

    source.write_text("import time\n", encoding="utf-8")
    _update(tmp_path, "--rule", "ruff:shared-clock-mock", source.name)
    assert _rows(output) == other_rows
