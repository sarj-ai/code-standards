from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from sarj_standards.libs.linting.textlint import fix_source


if TYPE_CHECKING:
    import pytest


def _fix(name: str, source: str) -> str:
    return fix_source(Path(name), source, rule_ids=["commented-out-config"])


def test_a_comment_that_explains_a_setting_is_kept(subtests: pytest.Subtests) -> None:
    for name, comment, setting in [
        ("values.yaml", "# replicas: 5 was too expensive", "replicas: 3"),
        ("values.yaml", "# replicas: 5  # production", "replicas: 3"),
        ("values.yaml", "# image: keep in step with the chart", "image: app"),
        ("values.yaml", "# low: drops frames under load\n# high: needs a GPU node", "quality: low"),
        ("values.yaml", "# cpu: millicores\n# memory: bytes", "limits: 3"),
        ("values.yaml", "# timeout: seconds", "timeout: 30"),
        ("values.yaml", "# cpu: 0.5-2", "cpu: 1"),
        ("values.yaml", "# timeout: seconds", "timeout: 1h30m"),
        ("values.yaml", "# owner: team-payments\n# since: 2026-01", "replicas: 3"),
        ("app.toml", "# timeout = 30 # too slow in CI", "timeout = 10"),
        ("app.toml", '# timeout = "seconds, not ms"', "timeout = 30"),
    ]:
        with subtests.test(comment=comment):
            source = f"{comment}\n{setting}\n"

            assert _fix(name, source) == source


def test_a_disabled_setting_is_removed(subtests: pytest.Subtests) -> None:
    for name, comment, setting in [
        ("values.yaml", "# replicas: 5", "replicas: 3"),
        ("values.yaml", "# size: large", "size: small"),
        ("values.yaml", "# mode: read-only", "mode: read-write"),
        ("values.yaml", "# timeout: 1h30m", "timeout: 30s"),
        ("values.yaml", "# version: 1.2.3", "version: 1.2"),
        ("values.yaml", "# debug: true\n# port: 8080\n# image: app:v2", "replicas: 3"),
        ("values.yaml", "# name: 'old name'", "name: app"),
        ("app.toml", '# mode = "fast"', 'mode = "safe"'),
    ]:
        with subtests.test(comment=comment):
            cleared = "\n" * (comment.count("\n") + 1)

            assert _fix(name, f"{comment}\n{setting}\n") == f"{cleared}{setting}\n"


def test_a_disabled_setting_below_the_active_one_is_removed() -> None:
    assert _fix("values.yaml", "size: small\n# size: large\n") == "size: small\n\n"
