from collections import Counter
from dataclasses import replace
from typing import TYPE_CHECKING

from .models import AnalysisReport
from .serialize import to_text


if TYPE_CHECKING:
    from collections.abc import Container


def passing_staged_text(report: AnalysisReport, *, staged_names: Container[str], max_diagnostics: int) -> str:
    def is_listed(path: str) -> bool:
        return path == "." or path in staged_names

    elsewhere = [item for item in report.iter_diagnostics() if not is_listed(item.location.path)]
    if not elsewhere:
        return to_text(report, max_diagnostics=max_diagnostics)
    listed = AnalysisReport.from_tools(
        report.root,
        tuple(
            replace(tool, diagnostics=tuple(item for item in tool.diagnostics if is_listed(item.location.path)))
            for tool in report.tools
        ),
        coverage=report.coverage,
    )
    counts = Counter(item.code for item in elsewhere)
    codes = ", ".join(f"{code} x{count}" for code, count in sorted(counts.items()))
    paths = sorted({item.location.path for item in elsewhere})
    more = f" and {len(paths) - 1} more file(s)" if len(paths) > 1 else ""
    return (
        to_text(listed, max_diagnostics=max_diagnostics)
        + f"code-standards: {len(elsewhere)} more warning(s) or notice(s) on files that are not staged "
        f"({codes} in {paths[0]}{more}); repeat the check with --format json to list them\n"
    )
