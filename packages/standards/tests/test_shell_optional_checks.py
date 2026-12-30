from __future__ import annotations

from typing import TYPE_CHECKING

from sarj_standards.libs.diagnostics import TrustMode
from sarj_standards.libs.linting.external import analyze_external


if TYPE_CHECKING:
    from pathlib import Path


def test_enabled_optional_checks_report_findings(tmp_path: Path) -> None:
    script = tmp_path / "script.sh"
    script.write_text(
        "#!/bin/bash\n"
        'name="${1:-}"\n'
        "count=3\n"
        'if [ "$name" ]; then printf "named\\n"; fi\n'
        'if [ ! "$name" = "x" ]; then printf "other\\n"; fi\n'
        "which git\n"
        "cat input.txt | sort\n"
        'printf "%s\\n" $count\n'
        "sed 's/^/- /' <<<\"$name\"\n",
        encoding="utf-8",
    )

    [report] = analyze_external(
        (str(script),), root=tmp_path, trust=TrustMode.SAFE, capabilities=frozenset({"shellcheck"})
    )

    codes = {item.rule_id for item in report.diagnostics}
    assert {"SC2002", "SC2230", "SC2244", "SC2248", "SC2335"} <= codes
    assert "SC2001" not in codes
