from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import partial
from typing import TYPE_CHECKING, Final, Self

from pydantic import BaseModel, ConfigDict, RootModel

from sarj_standards.libs.adoption import transaction
from sarj_standards.libs.diagnostics import Completion, baseline
from sarj_standards.libs.rules import RuleEngine, RuleId, RuleSelection, RuleSelector

from . import analysis, runner


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from sarj_standards.libs.diagnostics import Diagnostic

    from .policy import Policy


_SOURCE: Final = "sarj-python-lint"
_BOM: Final = b"\xef\xbb\xbf"
_NEEDS_EVERY_RULE: Final = "no-unused-suppression"
_UNCOMPARED: Final = "its findings could not be compared"
_RUFF_COMPLETED: Final = frozenset({0, 1})


@dataclass(frozen=True, slots=True)
class RefusedFile:
    path: Path
    reason: str


@dataclass(frozen=True, slots=True)
class FixedFile:
    path: Path
    original: bytes
    replacement: bytes


@dataclass(frozen=True, slots=True)
class OldFileFixes:
    fixed: tuple[FixedFile, ...] = ()
    refused: tuple[RefusedFile, ...] = ()


@dataclass(frozen=True, slots=True)
class PythonFixer:
    codes: Mapping[str, str]
    allowed: Callable[[Path], Sequence[str]]
    fix: Callable[[Path, str, Sequence[str]], str]


@dataclass(frozen=True, slots=True)
class _Candidate:
    path: Path
    relative: str
    original: bytes
    source: str
    rules: tuple[str, ...]
    fixed: str

    @classmethod
    def read(cls, path: Path, relative: str, rules: tuple[str, ...]) -> Self:
        original = path.read_bytes()
        return cls(path, relative, original, (source := original.decode("utf-8-sig")), rules, source)

    def with_fixes(self, fixer: PythonFixer) -> Self:
        return replace(self, fixed=fixer.fix(self.path, self.source, self.rules)) if self.rules else self

    def with_fixable_rules(self, fixer: PythonFixer) -> Self:
        if not self.with_fixes(fixer).changed:
            return replace(self, rules=())
        return replace(
            self,
            rules=tuple(rule for rule in self.rules if fixer.fix(self.path, self.source, (rule,)) != self.source),
        )

    @property
    def changed(self) -> bool:
        return self.fixed != self.source

    @property
    def replacement(self) -> bytes:
        return (_BOM if self.original.startswith(_BOM) else b"") + self.fixed.encode()


@dataclass(frozen=True, slots=True)
class _Staged:
    root: Path
    policy: Policy
    findings: Mapping[str, Sequence[Diagnostic]]
    authored: baseline.KnownChangedLines


class _RuffFinding(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    code: str | None
    message: str


class _RuffFindings(RootModel[tuple[_RuffFinding, ...]]):
    model_config = ConfigDict(frozen=True)


def plan(root: Path, paths: Sequence[Path], *, policy: Policy, ledger: Path, fixer: PythonFixer) -> OldFileFixes:
    refused: list[RefusedFile] = []
    candidates = _candidates(root, paths, policy=policy, ledger=ledger, fixer=fixer, refused=refused)
    if not candidates:
        return OldFileFixes(refused=tuple(refused))
    authored = baseline.changed_line_scope(root, staged=True, paths=[item.relative for item in candidates])
    rules = frozenset(rule for item in candidates for rule in item.rules)
    reported = _findings(root, _originals(candidates), policy=policy, rules=rules)
    if reported is None or not isinstance(authored, baseline.KnownChangedLines):
        refused.extend(RefusedFile(item.path, _UNCOMPARED) for item in candidates)
        return OldFileFixes(refused=tuple(refused))
    introduced = [
        replace(item, rules=_introduced_rules(item, reported.get(item.relative, ()), authored, refused=refused))
        for item in candidates
    ]
    pending = _checked_fixes(root, introduced, policy=policy, fixer=fixer, refused=refused)
    if not pending:
        return OldFileFixes(refused=tuple(refused))
    before = _findings(root, _originals(pending), policy=policy)
    if before is None:
        refused.extend(RefusedFile(item.path, _UNCOMPARED) for item in pending)
        return OldFileFixes(refused=tuple(refused))
    fixed = _undisturbing(_Staged(root, policy, before, authored), pending, refused=refused)
    return OldFileFixes(tuple(FixedFile(item.path, item.original, item.replacement) for item in fixed), tuple(refused))


def _originals(candidates: Sequence[_Candidate]) -> Mapping[Path, bytes]:
    return {item.path: item.original for item in candidates}


def _introduced_rules(
    item: _Candidate,
    reported: Sequence[Diagnostic],
    authored: baseline.KnownChangedLines,
    *,
    refused: list[RefusedFile],
) -> tuple[str, ...]:
    if not authored.lines.get(item.relative) and not authored.cuts.get(item.relative):
        return ()
    introduced: list[str] = []
    for rule in item.rules:
        staged = [baseline.touches_changed_lines(finding, authored) for finding in reported if finding.rule_id == rule]
        if staged and all(staged):
            introduced.append(rule)
        elif any(staged):
            refused.append(RefusedFile(item.path, f"{rule} also has findings on lines this commit does not change"))
    return tuple(introduced)


def _checked_fixes(
    root: Path,
    candidates: Sequence[_Candidate],
    *,
    policy: Policy,
    fixer: PythonFixer,
    refused: list[RefusedFile],
) -> list[_Candidate]:
    pending: list[_Candidate] = []
    for item in candidates:
        try:
            fixed = item.with_fixes(fixer)
            cleaned = _with_ruff(root, fixed, policy=policy) if fixed.changed else fixed
        except (OSError, SyntaxError, ValueError) as exc:
            refused.append(RefusedFile(item.path, f"the fix could not be checked: {exc}"))
            continue
        if isinstance(cleaned, RefusedFile):
            refused.append(cleaned)
        elif cleaned.changed:
            pending.append(cleaned)
    return pending


def _undisturbing(
    staged: _Staged, candidates: Sequence[_Candidate], *, refused: list[RefusedFile]
) -> Sequence[_Candidate]:
    pending = candidates
    while pending:
        after = _findings(staged.root, {item.path: item.replacement for item in pending}, policy=staged.policy)
        if after is None:
            refused.extend(RefusedFile(item.path, _UNCOMPARED) for item in pending)
            return ()
        kept: list[_Candidate] = []
        for item in pending:
            reason = _disturbed(item, staged, after.get(item.relative, ()))
            if reason is None:
                kept.append(item)
            else:
                refused.append(RefusedFile(item.path, reason))
        if len(kept) == len(pending):
            return kept
        pending = kept
    return ()


def _candidates(
    root: Path,
    paths: Sequence[Path],
    *,
    policy: Policy,
    ledger: Path,
    fixer: PythonFixer,
    refused: list[RefusedFile],
) -> list[_Candidate]:
    accepted: defaultdict[str, set[str]] = defaultdict(set)
    foreign: set[str] = set()
    selected = frozenset(policy.relative(path) for path in paths)
    for row in baseline.matching_rows(ledger, selectors=frozenset(), paths=selected) if selected else ():
        accepted[row.path].add(row.rule_id)
        if row.source != _SOURCE:
            foreign.add(row.path)
    candidates: list[_Candidate] = []
    for path in paths:
        relative = policy.relative(path)
        if relative in foreign:
            continue
        transaction.validate_targets(root, (path,))
        rules = tuple(rule for rule in fixer.allowed(path) if accepted[relative].isdisjoint({rule, fixer.codes[rule]}))
        try:
            item = _Candidate.read(path, relative, rules).with_fixable_rules(fixer)
        except UnicodeDecodeError:
            continue
        except (SyntaxError, ValueError) as exc:
            refused.append(RefusedFile(path, f"a fixer failed: {exc}"))
            continue
        if item.rules:
            candidates.append(item)
    return candidates


def _findings(
    root: Path, revision: Mapping[Path, bytes], *, policy: Policy, rules: frozenset[str] | None = None
) -> Mapping[str, Sequence[Diagnostic]] | None:
    files = [str(path) for path in revision]
    report = analysis.analyze(
        files,
        root=root,
        policy=policy,
        grouped=runner.group_paths(files, policy=policy),
        rule_selection=None if rules is None or _NEEDS_EVERY_RULE in rules else _python_rules(rules),
        use_guard_contracts=False,
        revision={path.resolve(): raw for path, raw in revision.items()},
    )
    if report.completion is not Completion.COMPLETE:
        return None
    found: defaultdict[str, list[Diagnostic]] = defaultdict(list)
    for finding in report.iter_diagnostics():
        found[finding.location.path].append(finding)
    return found


def _python_rules(rules: frozenset[str]) -> RuleSelection:
    return RuleSelection(frozenset(RuleSelector(RuleEngine.PYTHON, RuleId(rule)) for rule in rules))


def _disturbed(item: _Candidate, staged: _Staged, after: Sequence[Diagnostic]) -> str | None:
    edited = _edited_lines(item)
    remaining = _by_fingerprint(after)
    existing = _by_fingerprint(staged.findings.get(item.relative, ()))
    for fingerprint, findings in remaining.items():
        former = existing.get(fingerprint, [])
        if len(findings) > len(former):
            return f"the fix would leave a new {_rule(findings[0])} finding"
        if _edits_unreported_finding(findings, former, edited=edited, authored=staged.authored):
            return f"the fix would edit the lines of another {_rule(findings[0])} finding"
    for fingerprint, findings in existing.items():
        if _rule(findings[0]) not in item.rules and len(remaining.get(fingerprint, ())) != len(findings):
            return f"the fix would change another {_rule(findings[0])} finding"
    return None


def _edits_unreported_finding(
    findings: Sequence[Diagnostic],
    former: Sequence[Diagnostic],
    *,
    edited: baseline.KnownChangedLines,
    authored: baseline.KnownChangedLines,
) -> bool:
    reported = [baseline.touches_changed_lines(finding, authored) for finding in former]
    if len(findings) != len(former):
        reported = [all(reported)] * len(findings)
    return any(
        baseline.touches_changed_lines(finding, edited) and not known
        for finding, known in zip(findings, reported, strict=True)
    )


def _rule(finding: Diagnostic) -> str:
    return finding.rule_name


def _by_fingerprint(findings: Sequence[Diagnostic]) -> Mapping[str | None, list[Diagnostic]]:
    grouped: defaultdict[str | None, list[Diagnostic]] = defaultdict(list)
    for finding in findings:
        grouped[finding.fingerprint].append(finding)
    return grouped


def _edited_lines(item: _Candidate) -> baseline.KnownChangedLines:
    lines: set[int] = set()
    cuts: set[int] = set()
    matcher = SequenceMatcher(None, item.source.splitlines(), item.fixed.splitlines(), autojunk=False)
    for tag, _, _, start, end in matcher.get_opcodes():
        if tag == "delete":
            cuts.add(start)
        elif tag != "equal":
            lines.update(range(start + 1, end + 1))
    return baseline.KnownChangedLines(
        frozenset({item.relative}),
        {item.relative: frozenset(lines)},
        cuts={item.relative: frozenset(cuts)},
    )


def ruff_formatted_like(root: Path, path: Path, *, before: str, after: str) -> str | None:
    from .external import (  # ruff: ignore[import-outside-top-level] -- the checking adapter is needed only when a fix changed a file.
        ruff_config_arguments,
        ruff_project_groups,
        run_process_input,
    )

    [(project, config, _)] = ruff_project_groups([str(path)], root)
    command = ("ruff", "format", *ruff_config_arguments(config), "--stdin-filename", str(path), "-")

    def formatted(source: str) -> str | None:
        output = run_process_input(command, source=source, cwd=project)
        return output.stdout if output.returncode == 0 else None

    return formatted(after) if formatted(before) == before else after


def _with_ruff(root: Path, item: _Candidate, *, policy: Policy) -> _Candidate | RefusedFile:
    from sarj_standards.libs.adoption import (  # ruff: ignore[import-outside-top-level] -- adoption loads the lifecycle, which plans these fixes.
        manifest,
    )

    from .external import (  # ruff: ignore[import-outside-top-level] -- the checking adapter is needed only when a fix changed an old file.
        ruff_config_arguments,
        ruff_project_groups,
        run_process_input,
    )

    adopted = manifest.load(root)
    if adopted is not None and "ruff" not in adopted.enabled_capabilities:
        return item
    [(project, config, _)] = ruff_project_groups([str(item.path)], root)
    disabled = ",".join(sorted(policy.excluded_rule_ids(item.path, "ruff")))
    location = (*ruff_config_arguments(config), "--stdin-filename", str(item.path), "-")
    run = partial(run_process_input, cwd=project)

    def findings(source: str) -> Counter[_RuffFinding] | None:
        ignored = ("--extend-ignore", disabled) if disabled else ()
        argv = ("ruff", "check", "--no-fix", "--no-fix-only", "--output-format", "json", *ignored, *location)
        output = run(argv, source=source)
        if output.returncode not in _RUFF_COMPLETED:
            return None
        return Counter(_RuffFindings.model_validate_json(output.stdout).root)

    fixed = ruff_formatted_like(root, item.path, before=item.source, after=item.fixed)
    if fixed is None:
        return RefusedFile(item.path, "Ruff could not format the proposed edit")
    before, after = findings(item.source), findings(fixed)
    if before is None or after is None:
        return RefusedFile(item.path, "Ruff could not compare findings before and after the edit")
    if introduced := after - before:
        codes = ", ".join(sorted({finding.code or "uncoded finding" for finding in introduced}))
        return RefusedFile(item.path, f"the fix would introduce Ruff {codes}")
    return replace(item, fixed=fixed)
