from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from sarj_standards.libs.diagnostics import AnalysisReport, initial_import
from sarj_standards.libs.staged_git import index_after_staging

from . import repository_process


def report_as_if_staged(root: Path, changed: Sequence[Path], analyze: Callable[[], AnalysisReport]) -> AnalysisReport:
    if initial_import.locks_index():
        message = "an initial import only checks the exact staged tree"
        raise ValueError(message)
    fixed = _observe(changed)
    with index_after_staging(root, changed), repository_process.started(root):
        report = analyze()
    if _observe(changed) != fixed:
        message = "another process changed them during the check"
        raise ValueError(message)
    return report


def _observe(paths: Sequence[Path]) -> Mapping[Path, tuple[int, ...]]:
    statuses = {path: path.lstat() for path in paths}
    return {path: (status.st_ino, status.st_size, status.st_mtime_ns) for path, status in statuses.items()}
