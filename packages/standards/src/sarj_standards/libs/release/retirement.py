from __future__ import annotations

import ast
from collections import Counter, defaultdict
import os
import re
import stat
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_standards import __version__
from sarj_standards.libs.adoption import doctor, manifest, retired_suppressions
from sarj_standards.libs.diagnostics import Completion, baseline
from sarj_standards.libs.linting import analysis, old_file_fixes
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.rules import RuleEngine, RuleId, RuleSelection, RuleSelector


if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from pathlib import Path


_UNUSED_SUPPRESSION: Final = "no-unused-suppression"
_PYTHON_SOURCE: Final = "sarj-python-lint"
_SARJ_CODE: Final = re.compile(r"\bSARJ\d+\b", re.IGNORECASE)
_SECOND_DIRECTIVE: Final = re.compile(r"sarj-noqa\b.*#\s*[a-z]", re.IGNORECASE)


class NativePinRewrite(NamedTuple):
    contents: bytes
    mode: str


def expected_rewrites(
    root: Path, managed_paths: frozenset[str], *, target_version: str = __version__
) -> dict[str, bytes]:
    expected = {
        rewrite.path.relative_to(root).as_posix(): rewrite.contents.encode("utf-8")
        for rewrite in retired_suppressions.plan(doctor.authored_files(root))
        if rewrite.path.relative_to(root).as_posix() not in managed_paths
        and (rewrite.path.suffix in {".py", ".pyi"} or rewrite.path.name == "suppression-baseline.json")
    }
    if expected and target_version != __version__:
        msg = (
            f"retired suppression planning requires controller {target_version}; running {__version__}. "
            "Run the rollout controller from the exact target bundle."
        )
        raise ValueError(msg)
    return expected


def stale_suppression_rewrites(root: Path, skipped_paths: Collection[str], *, target_version: str) -> dict[str, bytes]:
    if target_version != __version__:
        msg = f"planning requires controller {target_version}; running {__version__}"
        raise ValueError(msg)
    adopted = manifest.load(root)
    sources = _suppressing_sources(root, frozenset(skipped_paths) | _accepted_paths(root, adopted))
    formats = adopted is None or "ruff" in adopted.enabled_capabilities
    rewrites: dict[str, bytes] = {}
    for relative, lines in _stale_lines(root, adopted, sources).items():
        rewritten = _without_suppressions(root, root / relative, sources[relative], lines, formats=formats)
        if rewritten is not None and rewritten != sources[relative]:
            rewrites[relative] = rewritten
    return rewrites


def _accepted_paths(root: Path, adopted: manifest.Manifest | None) -> frozenset[str]:
    if adopted is None or adopted.diagnostic_baseline is None:
        return frozenset()
    return baseline.historical_paths(
        root / adopted.diagnostic_baseline, selectors=frozenset({f"{_PYTHON_SOURCE}:{_UNUSED_SUPPRESSION}"})
    )


def _suppressing_sources(root: Path, skipped_paths: Collection[str]) -> dict[str, bytes]:
    return {
        relative: contents
        for path in doctor.authored_files(root)
        if path.suffix in {".py", ".pyi"}
        and (relative := path.relative_to(root).as_posix()) not in skipped_paths
        and not path.is_symlink()
        and b"sarj-noqa" in (contents := path.read_bytes()).lower()
        and _is_python(contents)
    }


def _stale_lines(root: Path, adopted: manifest.Manifest | None, sources: Collection[str]) -> Mapping[str, Counter[int]]:
    stale: defaultdict[str, Counter[int]] = defaultdict(Counter)
    if not sources:
        return stale
    report = analysis.analyze(
        tuple(str(root / relative) for relative in sources),
        root=root,
        policy=Policy.from_manifest(root, adopted),
        rule_selection=RuleSelection(frozenset({RuleSelector(RuleEngine.PYTHON, RuleId(_UNUSED_SUPPRESSION))})),
        python_jobs=os.process_cpu_count() or 1,
    )
    if report.completion is Completion.FAILED:
        raise ValueError("; ".join(issue.message for issue in report.issues) or "the analysis failed")
    for finding in report.iter_diagnostics():
        region, position = finding.location.region, finding.location.position
        start = region.start if region is not None else position
        if finding.rule_id == _UNUSED_SUPPRESSION and start is not None:
            stale[finding.location.path][start.line + 1] += 1
    return stale


def _without_suppressions(
    root: Path, path: Path, original: bytes, reported: Mapping[int, int], *, formats: bool
) -> bytes | None:
    from sarj_python_lint import python_source_encoding  # ruff: ignore[import-outside-top-level] -- only the upgrade commit needs the Python engine.
    from sarj_python_lint.autofix import fix_source_around  # ruff: ignore[import-outside-top-level] -- only the upgrade commit needs the Python fixer.

    encoding = python_source_encoding(original)
    source = original.decode(encoding)
    before = source.split("\n")
    kept = {
        number
        for number, line in enumerate(before, start=1)
        if number not in reported or _SECOND_DIRECTIVE.search(line) is not None
    }
    fixed = fix_source_around(path, source, rules=(_UNUSED_SUPPRESSION,), held=kept)
    for number, (old, new) in enumerate(zip(before, fixed.split("\n"), strict=True), start=1):
        if len(_SARJ_CODE.findall(old)) - len(_SARJ_CODE.findall(new)) > reported.get(number, 0):
            return None
    if formats and fixed != source:
        formatted = old_file_fixes.ruff_formatted_like(root, path, before=source, after=fixed)
        return None if formatted is None else formatted.encode(encoding)
    return fixed.encode(encoding)


def _is_python(contents: bytes) -> bool:
    try:
        ast.parse(contents)
    except MemoryError, RecursionError, SyntaxError, ValueError:
        return False
    return True


def validate_rewrites(root: Path, expected: Mapping[str, bytes]) -> frozenset[str]:
    for relative, contents in expected.items():
        path = root / relative
        if (
            not path.resolve().is_relative_to(root.resolve())
            or path.is_symlink()
            or not path.is_file()
            or path.read_bytes() != contents
        ):
            msg = f"retired suppression migration differs from the canonical rewrite: {relative}"
            raise ValueError(msg)
    return frozenset(expected)


def validate_native_pins(root: Path, expected: Mapping[str, NativePinRewrite]) -> frozenset[str]:
    try:
        validate_rewrites(root, {relative: rewrite.contents for relative, rewrite in expected.items()})
    except (
        ValueError
    ) as exc:  # sarj-noqa: SARJ585 -- Pin retirement exposes canonical rewrite failure through ValueError.
        msg = "source differs from the canonical native bootstrap pin rewrite"
        raise ValueError(msg) from exc
    for relative, rewrite in expected.items():
        path = root / relative
        if rewrite.mode not in {"100644", "100755"} or bool(
            path.stat().st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        ) != (rewrite.mode == "100755"):
            msg = f"source differs from the canonical native bootstrap pin rewrite: {relative}"
            raise ValueError(msg)
    return frozenset(expected)
