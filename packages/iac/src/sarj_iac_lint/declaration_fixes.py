from collections import Counter, defaultdict
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from itertools import takewhile
import re
from types import MappingProxyType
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
_NOTHING_HELD: Final[Mapping[Path, Collection[int]]] = MappingProxyType({})
_MODULE_FOLDERS = frozenset({"${path.module}", "${path.root}"})
_CLIMB = re.compile(r"(?<![\w.])\.\.(?![\w.])")
_FOLDER_CLIMB = re.compile(r"\$\{path\.(?:module|root)\}(?:/\.\.)+(?=/)")
_SECTION_LINE = re.compile(r"([^\w\s])\1{2,}|[\u2500-\u257f]{2,}|^\W*[-=~*_]{2,}\W*$", re.MULTILINE)
_TEMPLATE_READ = re.compile(rf"\b(?:{'|'.join(sorted(_SOURCE_READS))}|provider)\b")


@dataclass(frozen=True, slots=True)
class _FileRead:
    function: str
    argument: str | None


@dataclass(frozen=True, slots=True)
class _Gap:
    after_previous: bool
    alone: bool
    empty: bool
    leading: str

    @property
    def has_comment(self) -> bool:
        return self.alone or bool(self.leading)


@dataclass(frozen=True, slots=True)
class _Source:
    path: Path
    text: str
    blocks: tuple[Block, ...]
    held: Collection[int]


class KeepReason(StrEnum):
    OVERRIDE = "the module has an override file, and Terraform merges those by file name"
    DECLARED_TWICE = "the module declares a variable or an output twice"
    OBSERVED = "the module may read its own .tf files or run a command, so a move could change the plan"
    NO_TARGET = "the module has no {target}; create an empty one, then fix both files together"
    TARGET_NOT_SELECTED = "{target} is not among the files to fix; pass both files to the same command"
    TARGET_SECTIONS = "{target} is generated or has comments that head a section, so its end may be the wrong place"
    SOURCE_SECTIONS = "{target} has comments that may cover several blocks; move it by hand"
    OTHER_FINDING = "it or its file has another accepted finding, and the baseline accepts that one in this file only"
    LINE_ENDINGS = "the line endings differ between the files to change"
    SHARED_LINE = "it shares a line with something else"
    COMMENTED = "a comment above or below may be about it; move both by hand"


@dataclass(frozen=True, slots=True)
class KeptDeclaration:
    path: Path
    name: str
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


def consolidate_declarations(sources: Mapping[Path, str], *, selected: Collection[Path]) -> dict[Path, str]:
    return dict(plan_consolidation(sources, selected=selected).changes)


def plan_consolidation(
    sources: Mapping[Path, str],
    *,
    selected: Collection[Path],
    held: Mapping[Path, Collection[int]] = _NOTHING_HELD,
) -> Consolidation:
    modules: dict[Path, dict[Path, str]] = defaultdict(dict)
    for path, source in sources.items():
        modules[path.parent][path] = source
    changed: dict[Path, str] = {}
    kept: list[KeptDeclaration] = []
    with analysis_session(sources.values()):
        for module in modules.values():
            plan = _module_plan(module, frozenset(selected), held=held)
            changed.update(plan.changes)
            kept.extend(plan.kept)
    return Consolidation(changed, tuple(kept))


def _module_plan(
    sources: Mapping[Path, str],
    selected: frozenset[Path],
    *,
    held: Mapping[Path, Collection[int]],
) -> Consolidation:
    misplaced = _misplaced_lines(sources, selected)
    if not misplaced:
        return Consolidation({}, ())
    parsed = {path: terraform_blocks(path, sources[path]) for path in misplaced}
    if any(is_terraform_override(path) for path in sources):
        return Consolidation({}, _kept_module(parsed, misplaced, KeepReason.OVERRIDE))
    parsed = {path: terraform_blocks(path, source) for path, source in sources.items()}
    if (reason := _module_refusal(parsed)) is not None:
        return Consolidation({}, _kept_module(parsed, misplaced, reason))
    newlines = _newlines(sources, parsed, misplaced)
    targets = {path: _target_refusal(path, sources, selected, parsed, misplaced) for path in target_paths(misplaced)}
    plans = {
        path: _source_plan(
            _Source(path, sources[path], parsed[path], held.get(path, ())),
            targets,
            newlines,
            lines,
        )
        for path, lines in misplaced.items()
    }
    updated = _apply_moves(sources, {path: plan.moves for path, plan in plans.items() if plan.moves}, newlines=newlines)
    after = {**sources, **updated}
    if _block_shapes(sources) != _block_shapes(after) or _comment_counts(sources) != _comment_counts(after):
        message = "Terraform declaration movement changed the module's semantic structure"
        raise ValueError(message)
    return Consolidation(updated, tuple(kept for plan in plans.values() for kept in plan.kept))


def _kept_module(
    parsed: Mapping[Path, tuple[Block, ...]], misplaced: Mapping[Path, Collection[int]], reason: KeepReason
) -> tuple[KeptDeclaration, ...]:
    return tuple(
        KeptDeclaration(path, _name(block), reason)
        for path, lines in misplaced.items()
        for block in parsed[path]
        if block.line in lines and block.type in _TARGETS
    )


def _name(block: Block) -> str:
    return f"{block.type} {block.labels[0]}"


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
    if not _unique_interfaces(parsed):
        return KeepReason.DECLARED_TWICE
    if observes_source(parsed):
        return KeepReason.OBSERVED
    return None


def target_paths(paths: Iterable[Path]) -> frozenset[Path]:
    return frozenset(path.with_name(name) for path in paths for name in _TARGETS.values())


def _target_refusal(
    path: Path,
    sources: Mapping[Path, str],
    selected: frozenset[Path],
    parsed: Mapping[Path, tuple[Block, ...]],
    misplaced: Mapping[Path, Collection[int]],
) -> KeepReason | None:
    if path not in sources:
        return KeepReason.NO_TARGET
    if path not in selected:
        return KeepReason.TARGET_NOT_SELECTED
    if not _takes_more_blocks(sources[path], parsed[path], loses_blocks=path in misplaced):
        return KeepReason.TARGET_SECTIONS
    return None


def _block_shapes(sources: Mapping[Path, str]) -> Counter[_Shape]:
    return Counter(_shape(block) for path, source in sources.items() for block in terraform_blocks(path, source))


def _comment_counts(sources: Mapping[Path, str]) -> Counter[str]:
    return Counter(
        comment.rstrip("\r")
        for path, source in sources.items()
        if path.suffix == ".tf"
        for comment in comment_texts(source)
    )


def _unique_interfaces(parsed: Mapping[Path, tuple[Block, ...]]) -> bool:
    declarations = Counter(
        (block.type, block.labels)
        for blocks in parsed.values()
        for block in blocks
        if block.type in {"variable", "output"}
    )
    return all(count == 1 for count in declarations.values())


def _takes_more_blocks(source: str, blocks: tuple[Block, ...], *, loses_blocks: bool) -> bool:
    gaps = _gaps(source, blocks)
    if gaps is None or has_generated_header(source):
        return False
    if loses_blocks or not blocks:
        return not any(gap.has_comment for gap in gaps)
    return not _last_group_has_comment(gaps) and not any(gap.alone or _heads_section(gap.leading) for gap in gaps[1:])


def _last_group_has_comment(gaps: Sequence[_Gap]) -> bool:
    return next((bool(gap.leading) for gap in reversed(gaps[:-1]) if gap.leading or not gap.empty), False)


def _heads_section(comment: str) -> bool:
    return _SECTION_LINE.search(comment) is not None


def _source_plan(
    source: _Source,
    targets: Mapping[Path, KeepReason | None],
    newlines: Mapping[Path, str],
    misplaced: Collection[int],
) -> _SourcePlan:
    gaps = _gaps(source.text, source.blocks)
    commented = _commented(source.blocks, gaps or (), misplaced)
    moves: list[_Move] = []
    kept: list[KeptDeclaration] = []
    for block in source.blocks:
        if block.line not in misplaced or block.type not in _TARGETS:
            continue
        target = source.path.with_name(_TARGETS[block.type])
        named = target
        if gaps is None or not _stands_alone(source.text, block, source.blocks):
            reason = KeepReason.SHARED_LINE
        elif (reason := _tied_to_file(source, block)) is not None:
            named = source.path
        elif block.line in commented:
            reason = KeepReason.COMMENTED
        elif (reason := targets.get(source.path)) is not None:
            named = source.path
            reason = KeepReason.SOURCE_SECTIONS if reason is KeepReason.TARGET_SECTIONS else reason
        elif (reason := targets[target]) is None and not _fits(source, target, newlines):
            reason = KeepReason.LINE_ENDINGS
        if reason is None:
            moves.append(_Move(target, block.line - 1, block.end_line))
        else:
            kept.append(KeptDeclaration(source.path, _name(block), reason, named.name))
    return _SourcePlan(tuple(moves), tuple(kept))


def _tied_to_file(source: _Source, block: Block) -> KeepReason | None:
    held = any(line in source.held for line in range(block.line, block.end_line + 1))
    return KeepReason.OTHER_FINDING if held else None


def _commented(blocks: Sequence[Block], gaps: Sequence[_Gap], misplaced: Collection[int]) -> frozenset[int]:
    lines: set[int] = set()
    covered = False
    for block, above, below in zip(blocks, gaps, gaps[1:], strict=False):
        covered = block.line in misplaced and (covered or above.has_comment)
        if covered or below.after_previous:
            lines.add(block.line)
    return frozenset(lines)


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
    return _Gap(end > 0 and end in others, bool(others), start == end, "".join(lines[first:start]))


def _apply_moves(
    sources: Mapping[Path, str], moves: Mapping[Path, Sequence[_Move]], *, newlines: Mapping[Path, str]
) -> dict[Path, str]:
    updated: dict[Path, str] = {}
    fragments: dict[Path, list[str]] = defaultdict(list)
    for path, changes in moves.items():
        lines = physical_lines(sources[path], keepends=True)
        for move in changes:
            fragments[move.target].append("".join(lines[move.first : move.last]))
        updated[path] = _without(lines, changes)
    for target, bodies in fragments.items():
        updated[target] = _append_blocks(updated.get(target, sources[target]), bodies, newlines[target])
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


def _append_blocks(content: str, bodies: Sequence[str], newline: str) -> str:
    for body in bodies:
        if content and not content.endswith(newline * 2):
            content += newline if content.endswith(newline) else newline * 2
        content += body + ("" if body.endswith(newline) else newline)
    return content


def observes_source(parsed: Mapping[Path, tuple[Block, ...]]) -> bool:
    return _observes(parsed, partial(_may_read_terraform, climbs=_climbs(parsed)))


def reads_files(parsed: Mapping[Path, tuple[Block, ...]]) -> bool:
    return _observes(parsed, lambda _read, _module: True)


def _observes(parsed: Mapping[Path, tuple[Block, ...]], matters: Callable[[_FileRead, Path], bool]) -> bool:
    texts = _local_texts(parsed)
    pending = [(path.parent, block) for path, blocks in parsed.items() for block in blocks]
    while pending:
        module, block = pending.pop()
        pending.extend((module, child) for child in block.blocks)
        if _runs_or_archives(block) or any(
            matters(_with_local_texts(read, texts), module)
            for attribute in block.attributes
            for read in _file_reads(attribute.value)
        ):
            return True
    return False


def _climbs(parsed: Mapping[Path, tuple[Block, ...]]) -> bool:
    pending = [block for blocks in parsed.values() for block in blocks]
    while pending:
        block = pending.pop()
        pending.extend(block.blocks)
        if any(
            _CLIMB.search(_FOLDER_CLIMB.sub("", attribute.value))
            for attribute in block.attributes
            if (block.type, attribute.name) != ("module", "source")
        ):
            return True
    return False


def _local_texts(parsed: Mapping[Path, tuple[Block, ...]]) -> dict[str, str]:
    return {
        f"${{local.{attribute.name}}}": attribute.value[1:-1]
        for blocks in parsed.values()
        for block in blocks
        if block.type == "locals"
        for attribute in block.attributes
        if attribute.value.startswith('"') and len(tokens(attribute.value)) == 1
    }


def _with_local_texts(read: _FileRead, texts: Mapping[str, str]) -> _FileRead:
    if read.argument is None or not read.argument.startswith('"'):
        return read
    pieces = template_pieces(read.argument)
    return _FileRead(read.function, "".join(texts.get(piece, piece) for piece in pieces))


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


def _may_read_terraform(read: _FileRead, module: Path, *, climbs: bool) -> bool:
    if (
        read.argument is None
        or _links_to_terraform(module)
        or (not _names_other_file(read.argument) and (climbs or not _names_other_folder(read.argument, module)))
    ):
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


def _names_other_folder(argument: str, module: Path) -> bool:
    if not argument.startswith('"') or "\\" in argument or "%{" in argument:
        return False
    pieces = ("." if piece in _MODULE_FOLDERS else piece for piece in template_pieces(argument))
    fixed = "".join(takewhile(lambda piece: not piece.startswith("${"), pieces))
    folders = fixed.removeprefix('"').split("/")[:-1]
    if not folders or folders[-1] in {"", ".", ".."}:
        return False
    below = argument[:-1].rpartition(f"/{folders[-1]}/")[2].split("/")
    return folders[-1] not in module.resolve().parts and not {".", ".."}.intersection(below)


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


def _newlines(
    sources: Mapping[Path, str],
    parsed: Mapping[Path, tuple[Block, ...]],
    misplaced: Mapping[Path, Collection[int]],
) -> dict[Path, str]:
    newlines: dict[Path, str] = {}
    for target in target_paths(misplaced):
        givers = [
            sources[path]
            for path, lines in misplaced.items()
            if any(block.line in lines and _TARGETS.get(block.type) == target.name for block in parsed[path])
        ]
        own = sources.get(target, "")
        newlines[target] = _line_ending(own if "\n" in own else "".join(givers))
    return newlines


def _fits(source: _Source, target: Path, newlines: Mapping[Path, str]) -> bool:
    ending = _line_ending(source.text)
    if source.path in newlines and len({ending, *newlines.values()}) > 1:
        return False
    return newlines[target] in {"\n", "\r\n"} and ("\n" not in source.text or ending == newlines[target])


def _line_ending(text: str) -> str:
    bare = text.replace("\r\n", "")
    if "\r" in bare or ("\r\n" in text and "\n" in bare):
        return "mixed"
    return "\r\n" if "\r\n" in text else "\n"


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
