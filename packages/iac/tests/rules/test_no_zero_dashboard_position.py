from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_zero_dashboard_position import NoZeroDashboardPosition
from sarj_iac_lint.terraform import TerraformSession


_DASHBOARD = 'resource "google_monitoring_dashboard" "load" {\n  dashboard_json = jsonencode(local.layout)\n}\n'


def _positions(tiles: str, *, dashboard: str = _DASHBOARD) -> list[str]:
    source = f"{dashboard}locals {{\n  tiles = {tiles}\n}}\n"
    return [
        f"{finding.line} {finding.message.partition('zero ')[2][:4]}"
        for finding in NoZeroDashboardPosition().check(Path("main.tf"), source)
    ]


def test_documented_examples() -> None:
    verify_native_rule(NoZeroDashboardPosition, analyze)


def test_reports_a_position_that_is_zero(subtests: pytest.Subtests) -> None:
    for tile in (
        "{ xPos = 0, width = 6 }",
        '{ "xPos" : 0 }',
        "{ width = 6, xPos = (0) }",
        "{\n    width = 6\n    xPos  = 0\n  }",
        "[for i, name in local.names : { xPos = i % 2 * 6 }]",
        "[for i, name in local.names : { at = { xPos = floor(i / 2) * 4 } }]",
        "[for i in range(4) : { xPos = i * 3 }]",
        "[for i in range(0, 12, 3) : { xPos = i }]",
        "[for row, names in local.rows : [for i, name in names : { xPos = (row + i) * 4 }]]",
        "{ for i, name in local.names : name => { xPos = 2 * i } }",
        "{ xPos = 6 - 6 }",
    ):
        with subtests.test(tile):
            (position,) = _positions(tile)
            assert position.endswith(" xPos")


def test_keeps_other_positions(subtests: pytest.Subtests) -> None:
    for tile in (
        "{ xPos = 6 }",
        "{ xPos = 0.5 }",
        "{ width = 0, xPosition = 0 }",
        "{ xPos = var.column }",
        "{ xPos = null }",
        '{ title = "xPos = 0" }',
        "{ hidden = local.xPos == 0 }",
        "[for i, name in local.names : { xPos = 1 + i % 2 * 6 }]",
        "[for i, name in local.names : { xPos = (i + 1) * 4 }]",
        "[for i, name in local.names : { xPos = name * 4 }]",
        "[for i, name in local.names : { xPos = i * local.width }]",
        "[for i, name in local.names : { xPos = i % 2 == 0 ? 3 : 6 }]",
        "[for i, name in local.names : { xPos = i * 4 } if i > 0]",
        "[for i, name in local.names : merge({ width = 6 }, i == 0 ? {} : { xPos = i * 4 })]",
        "[for i, names in local.rows : [for name in names : { xPos = i * 4 } if i > 0]]",
        '[for i, name in { "1" = "a", "2" = "b" } : { xPos = i * 4 }]',
        "[for i, name in local.names : { xPos = (i - 1) % 4 - 3 }]",
        f"{{ xPos = {'0 + ' * 2000}0 }}",
        "[for i in [3, 6] : { xPos = i }]",
        "[for i in range(3, 12, 3) : { xPos = i }]",
        "[for i, names in local.rows : [for i in names : { xPos = i }]]",
        "[for i, name in local.names : { xPos = 4 / i }]",
        "[for i, name in local.names : merge({ width = 6 }, i == 0 ? {} : { xPos = 6 })]",
    ):
        with subtests.test(tile):
            assert _positions(tile) == []


def test_reports_both_axes_where_they_are_written() -> None:
    assert _positions("[\n    { xPos = 0, yPos = 4 },\n    { xPos = 6, yPos = 0 },\n  ]") == ["6 xPos", "7 yPos"]


def test_needs_a_dashboard_in_the_same_module() -> None:
    assert _positions("{ xPos = 0 }", dashboard="") == []
    assert _positions("{ xPos = 0 }", dashboard='resource "google_monitoring_group" "load" {}\n') == []
    tiles = Path("module/tiles.tf")
    source = "locals {\n  tiles = [{ xPos = 0 }]\n}\n"
    beside, elsewhere = (
        NoZeroDashboardPosition(session=TerraformSession({tiles: source, Path(folder, "main.tf"): _DASHBOARD}))
        for folder in ("module", "other")
    )
    assert len(beside.check(tiles, source)) == 1
    assert elsewhere.check(tiles, source) == []


def test_skips_dashboards_whose_changes_are_ignored(subtests: pytest.Subtests) -> None:
    for ignored, count in (("[dashboard_json]", 0), ("all", 0), ("[project]", 1)):
        dashboard = _DASHBOARD.replace("\n}\n", f"\n  lifecycle {{\n    ignore_changes = {ignored}\n  }}\n}}\n")
        with subtests.test(ignored):
            assert len(_positions("{ xPos = 0 }", dashboard=dashboard)) == count
            assert len(_positions("{ xPos = 0 }", dashboard=dashboard + _DASHBOARD)) == 1


def test_survives_unfinished_source(subtests: pytest.Subtests) -> None:
    for tiles in (
        "[for i, name in",
        "{ xPos = ",
        "[for",
        "{ xPos = 1 +* }",
    ):
        with subtests.test(tiles):
            assert _positions(tiles) == []
