from collections import Counter, defaultdict
from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TYPE_CHECKING, Final

from sarj_iac_lint._hcl import (
    ParsedDocument,
    analysis_session,
    comment_texts,
    document_result,
    physical_lines,
    suppression_comment_lines,
    template_expressions,
    template_pieces,
    tokens,
)
from sarj_iac_lint.rule_base import is_suppressed
from sarj_iac_lint.rules.canonical_terraform_declarations import CanonicalTerraformDeclarations
from sarj_iac_lint.rules.no_restated_comment import has_generated_header
from sarj_iac_lint.terraform import is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


type _Shape = tuple[str, tuple[str, ...], tuple[tuple[str, str], ...], tuple[_Shape, ...]]
_SOURCE_READS = frozenset(
    {
        "file",
        "filebase64",
        "filemd5",
        "filesha1",
        "filesha256",
        "filesha512",
        "filebase64sha256",
        "filebase64sha512",
        "templatefile",
    }
)
_TARGETS: Final[Mapping[str, str]] = {"variable": "variables.tf", "output": "outputs.tf"}
_SECTION_LINE = re.compile(r"[-=#*~_]{3,}")
_FILE_COMMENT = re.compile(r"\b(?:copyright|spdx|licen[cs]e|tflint-ignore-file)\b", re.IGNORECASE)
_TEMPLATE_READ = re.compile(rf"\b(?:{'|'.join(sorted(_SOURCE_READS))}|provider)\b")


@dataclass(frozen=True, slots=True)
class _FileRead:
    function: str
    argument: str | None


@dataclass(frozen=True, slots=True)
class _Gap:
    after_previous: bool
    alone: bool
    first_line: int
    leading: str


@dataclass(frozen=True, slots=True)
class _Candidate:
    block: Block
    first_line: int
    target: Path


@dataclass(frozen=True, slots=True)
class _Run:
    items: tuple[_Candidate, ...]
    comment: str
    clear: bool
    heads_file: bool


@dataclass(frozen=True, slots=True)
class _Source:
    path: Path
    text: str
    blocks: tuple[Block, ...]


class KeepReason(StrEnum):
    OVERRIDE = "the module has an override file, and Terraform merges those by file name"
    DECLARED_TWICE = "the module declares a variable or an output twice"
    OBSERVED = "the module may read its own .tf files or run a command, so a move could change the plan"
    NO_TARGET = "the module has no {target}; create an empty one, then fix both files together"
    TARGET_NOT_SELECTED = "{target} is not among the files to fix; stage or name it too"
    TARGET_SECTIONS = "{target} is generated or has comments that head a section, so its end may be the wrong place"
    GUARDED = "it has a validation or condition, and this repository lists those by file"
    LINE_ENDINGS = "its line endings differ from those of {target}"
    SHARED_LINE = "it shares a line with something else"
    UNCLEAR_COMMENT = "a comment next to it may be about more than this block; move both by hand"


@dataclass(frozen=True, slots=True)
class KeptDeclaration:
    path: Path
    line: int
    reason: KeepReason
    target: str = ""

    def __str__(self) -> str:
        return self.reason.format(target=self.target)


@dataclass(frozen=True, slots=True)
class _SourcePlan:
    moves: tuple[_Move, ...]
    kept: tuple[KeptDeclaration, ...]


@dataclass(frozen=True, slots=True)
class Consolidation:
    changes: Mapping[Path, str]
    kept: tuple[KeptDeclaration, ...]


@dataclass(frozen=True, slots=True)
class _Move:
    target: Path
    first: int
    last: int


def consolidate_declarations(
    sources: Mapping[Path, str], *, selected: Collection[Path], keep_guards: bool = False
) -> dict[Path, str]:
    return dict(plan_consolidation(sources, selected=selected, keep_guards=keep_guards).changes)


def plan_consolidation(
    sources: Mapping[Path, str], *, selected: Collection[Path], keep_guards: bool = False
) -> Consolidation:
    modules: dict[Path, dict[Path, str]] = defaultdict(dict)
    for path, source in sources.items():
        modules[path.parent][path] = source
    changed: dict[Path, str] = {}
    kept: list[KeptDeclaration] = []
    with analysis_session(sources.values()):
        for module in modules.values():
            plan = _module_plan(module, frozenset(selected), keep_guards=keep_guards)
            changed.update(plan.changes)
            kept.extend(plan.kept)
    return Consolidation(changed, tuple(kept))


def _module_plan(sources: Mapping[Path, str], selected: frozenset[Path], *, keep_guards: bool) -> Consolidation:
    parsed = {path: terraform_blocks(path, source) for path, source in sources.items()}
    misplaced = _misplaced_lines(sources, selected)
    if not misplaced:
        return Consolidation({}, ())
    if (reason := _module_refusal(parsed)) is not None:
        return Consolidation(
            {},
            tuple(KeptDeclaration(path, line, reason) for path, lines in misplaced.items() for line in sorted(lines)),
        )
    targets = {path: _target_refusal(path, sources, selected, parsed) for path in _target_paths(misplaced)}
    plans = {
        path: _source_plan(_Source(path, sources[path], parsed[path]), sources, targets, lines, keep_guards=keep_guards)
        for path, lines in misplaced.items()
    }
    updated = _apply_moves(sources, {path: plan.moves for path, plan in plans.items() if plan.moves})
    after = {**sources, **updated}
    if _block_shapes(sources) != _block_shapes(after) or _comment_counts(sources) != _comment_counts(after):
        message = "Terraform declaration movement changed the module's semantic structure"
        raise ValueError(message)
    return Consolidation(updated, tuple(kept for plan in plans.values() for kept in plan.kept))


def _misplaced_lines(sources: Mapping[Path, str], selected: frozenset[Path]) -> dict[Path, frozenset[int]]:
    native = (path for path in sorted(selected & sources.keys()) if path.suffix == ".tf")
    return {path: lines for path in native if (lines := _misplaced(path, sources[path]))}


def _misplaced(path: Path, source: str) -> frozenset[int]:
    comments, lines = suppression_comment_lines(source), physical_lines(source)
    return frozenset(
        finding.line
        for finding in CanonicalTerraformDeclarations().check(path, source)
        if not is_suppressed(lines, finding.line, finding.code, comments=comments)
    )


def _module_refusal(parsed: Mapping[Path, tuple[Block, ...]]) -> KeepReason | None:
    if any(is_terraform_override(path) for path in parsed):
        return KeepReason.OVERRIDE
    if not _unique_interfaces(parsed):
        return KeepReason.DECLARED_TWICE
    if observes_source(parsed):
        return KeepReason.OBSERVED
    return None


def _target_paths(paths: Iterable[Path]) -> frozenset[Path]:
    return frozenset(path.with_name(name) for path in paths for name in _TARGETS.values())


def _target_refusal(
    path: Path, sources: Mapping[Path, str], selected: frozenset[Path], parsed: Mapping[Path, tuple[Block, ...]]
) -> KeepReason | None:
    if path not in sources:
        return KeepReason.NO_TARGET
    if path not in selected:
        return KeepReason.TARGET_NOT_SELECTED
    if not _takes_more_blocks(sources[path], parsed[path]):
        return KeepReason.TARGET_SECTIONS
    return None


def _block_shapes(sources: Mapping[Path, str]) -> Counter[_Shape]:
    return Counter(_shape(block) for path, source in sources.items() for block in terraform_blocks(path, source))


def _comment_counts(sources: Mapping[Path, str]) -> Counter[str]:
    return Counter(
        comment for path, source in sources.items() if path.suffix == ".tf" for comment in comment_texts(source)
    )


def _unique_interfaces(parsed: Mapping[Path, tuple[Block, ...]]) -> bool:
    declarations = Counter(
        (block.type, block.labels)
        for blocks in parsed.values()
        for block in blocks
        if block.type in {"variable", "output"}
    )
    return all(count == 1 for count in declarations.values())


def _takes_more_blocks(source: str, blocks: tuple[Block, ...]) -> bool:
    gaps = _gaps(source, blocks)
    if gaps is None or has_generated_header(source):
        return False
    if not blocks:
        return not comment_texts(source)
    return not any(gap.after_previous or gap.alone or _heads_section(gap.leading) for gap in gaps[1:])


def _heads_section(comment: str) -> bool:
    return _SECTION_LINE.search(comment) is not None


def _source_plan(
    source: _Source,
    sources: Mapping[Path, str],
    targets: Mapping[Path, KeepReason | None],
    misplaced: Collection[int],
    *,
    keep_guards: bool,
) -> _SourcePlan:
    if (gaps := _gaps(source.text, source.blocks)) is None:
        return _SourcePlan(
            (), tuple(KeptDeclaration(source.path, line, KeepReason.SHARED_LINE) for line in sorted(misplaced))
        )
    moves: list[_Move] = []
    kept: list[KeptDeclaration] = []
    for run in _runs(source, gaps, misplaced):
        reasons = [_block_refusal(source, item, sources, targets, keep_guards=keep_guards) for item in run.items]
        comment_moves = run.clear and _comment_can_move(run, reasons, len(source.blocks))
        for item, refused in zip(run.items, reasons, strict=True):
            reason = refused or (None if comment_moves else KeepReason.UNCLEAR_COMMENT)
            if reason is None:
                moves.append(_Move(item.target, item.first_line, item.block.end_line))
            else:
                kept.append(KeptDeclaration(source.path, item.block.line, reason, item.target.name))
    return _SourcePlan(tuple(moves), tuple(kept))


def _block_refusal(
    source: _Source,
    candidate: _Candidate,
    sources: Mapping[Path, str],
    targets: Mapping[Path, KeepReason | None],
    *,
    keep_guards: bool,
) -> KeepReason | None:
    if (reason := targets[candidate.target]) is not None:
        return reason
    if keep_guards and candidate.block.blocks:
        return KeepReason.GUARDED
    if not _compatible_lines(source=source.text, target=sources[candidate.target]):
        return KeepReason.LINE_ENDINGS
    return None if _stands_alone(source.text, candidate.block, source.blocks) else KeepReason.SHARED_LINE


def _runs(source: _Source, gaps: Sequence[_Gap], misplaced: Collection[int]) -> list[_Run]:
    runs: list[_Run] = []
    items: list[_Candidate] = []
    comment, clear, heads_file = "", True, False
    for index, (block, gap) in enumerate(zip((*source.blocks, None), gaps, strict=True)):
        moves = block is not None and block.line in misplaced
        if items and (not moves or gap.leading or gap.alone):
            runs.append(_Run(tuple(items), comment, clear=clear and not gap.after_previous, heads_file=heads_file))
            items = []
        if block is None or not moves:
            continue
        if not items:
            comment, clear, heads_file = gap.leading, not gap.alone, index == 0
        items.append(_Candidate(block, gap.first_line, source.path.with_name(_TARGETS[block.type])))
    return runs


def _comment_can_move(run: _Run, reasons: Sequence[KeepReason | None], blocks: int) -> bool:
    return not run.comment or (
        not any(reasons)
        and len({item.target for item in run.items}) == 1
        and _FILE_COMMENT.search(run.comment) is None
        and not _heads_section(run.comment)
        and (not run.heads_file or len(run.items) == blocks)
    )


def _gaps(source: str, blocks: tuple[Block, ...]) -> tuple[_Gap, ...] | None:
    lines = physical_lines(source, keepends=True)
    comments = frozenset(line - 1 for line in suppression_comment_lines(source))
    starts = (*(block.line - 1 for block in blocks), len(lines))
    ends = (0, *(block.end_line for block in blocks))
    code = {index for index, line in enumerate(lines) if line.strip() and index not in comments}
    if any(start < end or not code.isdisjoint(range(end, start)) for end, start in zip(ends, starts, strict=True)):
        return None
    return tuple(_gap(lines, comments, end, start) for end, start in zip(ends, starts, strict=True))


def _gap(lines: Sequence[str], comments: Collection[int], end: int, start: int) -> _Gap:
    first = start
    while start < len(lines) and first > end and first - 1 in comments:
        first -= 1
    others = [index for index in range(end, first) if index in comments]
    return _Gap(end > 0 and end in others, bool(others), first, "".join(lines[first:start]))


def _apply_moves(sources: Mapping[Path, str], moves: Mapping[Path, Sequence[_Move]]) -> dict[Path, str]:
    updated: dict[Path, str] = {}
    fragments: dict[Path, list[str]] = defaultdict(list)
    for path, changes in moves.items():
        lines = physical_lines(sources[path], keepends=True)
        for move in changes:
            fragments[move.target].append("".join(lines[move.first : move.last]))
        updated[path] = _without(lines, changes)
    for target, bodies in fragments.items():
        updated[target] = _append_blocks(updated.get(target, sources[target]), bodies)
    return updated


def _without(lines: Sequence[str], moves: Sequence[_Move]) -> str:
    removed = {index for move in moves for index in range(move.first, move.last)}
    kept: list[str] = []
    for index, line in enumerate(lines):
        if index in removed:
            continue
        beside_removed = index - 1 in removed
        if beside_removed and not line.strip() and (not kept or not kept[-1].strip()):
            removed.add(index)
            continue
        kept.append(line)
    if len(lines) - 1 in removed:
        while kept and not kept[-1].strip():
            kept.pop()
    return "".join(kept)


def _append_blocks(content: str, bodies: Sequence[str]) -> str:
    newline = "\r\n" if "\r\n" in content or ("\n" not in content and any("\r\n" in body for body in bodies)) else "\n"
    for body in bodies:
        if content and not content.endswith(newline * 2):
            content += newline if content.endswith(newline) else newline * 2
        content += body + ("" if body.endswith(newline) else newline)
    return content


def observes_source(parsed: Mapping[Path, tuple[Block, ...]]) -> bool:
    return _observes(parsed, _may_read_terraform)


def reads_files(parsed: Mapping[Path, tuple[Block, ...]]) -> bool:
    return _observes(parsed, lambda _read, _module: True)


def _observes(parsed: Mapping[Path, tuple[Block, ...]], matters: Callable[[_FileRead, Path], bool]) -> bool:
    pending = [(path.parent, block) for path, blocks in parsed.items() for block in blocks]
    while pending:
        module, block = pending.pop()
        pending.extend((module, child) for child in block.blocks)
        if _runs_or_archives(block) or any(
            matters(read, module) for attribute in block.attributes for read in _file_reads(attribute.value)
        ):
            return True
    return False


def _runs_or_archives(block: Block) -> bool:
    return (
        block.type == "provisioner"
        or (block.type == "data" and block.labels[:1] == ("external",))
        or (
            block.labels[:1] == ("archive_file",)
            and any(attribute.name in {"source_dir", "source_file"} for attribute in block.attributes)
        )
    )


def _file_reads(value: str) -> Iterator[_FileRead]:
    for expression in (value, *template_expressions(value)):
        parts = tokens(expression)
        for index, part in enumerate(parts):
            if parts[index : index + 3] == ("provider", ":", ":"):
                yield _FileRead(part, None)
            elif part in _SOURCE_READS and parts[index + 1 : index + 2] == ("(",):
                literal = parts[index + 3 : index + 4] in {(")",), (",",)}
                yield _FileRead(part, parts[index + 2] if literal else None)


def _may_read_terraform(read: _FileRead, module: Path) -> bool:
    if read.argument is None or not _names_other_file(read.argument) or _links_to_terraform(module):
        return True
    location = _module_file(read.argument, module)
    return read.function == "templatefile" and (location is None or not _reads_nothing_else(location))


def _names_other_file(argument: str) -> bool:
    if not argument.startswith('"') or "\\" in argument or "%{" in argument:
        return False
    pieces = template_pieces(argument[:-1])
    _, _, name = pieces[-1].removeprefix('"' if len(pieces) == 1 else "").lower().rpartition("/")
    if name in {"", ".", ".."} or name.endswith((".tf", ".tf.json")):
        return False
    whole_name = len(pieces) == 1 or "/" in pieces[-1]
    return whole_name or (name.count(".") > 1 if name.endswith(".json") else "." in name[:-1])


def _links_to_terraform(module: Path) -> bool:
    return module.is_dir() and any(
        entry.is_symlink() and entry.resolve().name.endswith((".tf", ".tf.json")) for entry in module.iterdir()
    )


def _module_file(argument: str, module: Path) -> Path | None:
    root, separator, location = argument[1:-1].partition("${path.module}/")
    return None if root or not separator or "${" in location else module / location


def _reads_nothing_else(template: Path) -> bool:
    try:
        return _TEMPLATE_READ.search(template.read_text(encoding="utf-8")) is None
    except OSError, UnicodeError:
        return False


def _compatible_lines(*, source: str, target: str) -> bool:
    endings = {"crlf" if "\r\n" in value else "lf" for value in (source, target) if "\n" in value}
    return len(endings) <= 1 and all(
        "\r" not in value.replace("\r\n", "") and "\n" not in value.replace("\r\n", "")
        for value in (source, target)
        if "\r" in value
    )


def _stands_alone(source: str, block: Block, siblings: tuple[Block, ...]) -> bool:
    lines = physical_lines(source, keepends=True)
    if (
        block.col != 1
        or not 1 <= block.line <= block.end_line <= len(lines)
        or any(
            other is not block and not (other.end_line < block.line or other.line > block.end_line)
            for other in siblings
        )
        or not lines[block.end_line - 1].rstrip().endswith("}")
    ):
        return False
    parsed = document_result("".join(lines[block.line - 1 : block.end_line]))
    return (
        isinstance(parsed, ParsedDocument)
        and not parsed.root.attributes
        and len(parsed.root.blocks) == 1
        and _shape(parsed.root.blocks[0]) == _shape(block)
    )


def _shape(block: Block) -> _Shape:
    return (
        block.type,
        block.labels,
        tuple((attribute.name, attribute.value) for attribute in block.attributes),
        tuple(_shape(child) for child in block.blocks),
    )
