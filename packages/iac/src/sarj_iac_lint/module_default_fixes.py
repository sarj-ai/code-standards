from collections import Counter
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final

from sarj_rule_contracts import TextEdit, apply_edits

from sarj_iac_lint._hcl import comment_locations, physical_lines, tokens
from sarj_iac_lint.declaration_fixes import observes_source
from sarj_iac_lint.rules import REGISTRY
from sarj_iac_lint.rules.no_restated_comment import has_generated_header
from sarj_iac_lint.rules.no_unused_module_default import unused_module_defaults
from sarj_iac_lint.session_rules import SESSION_RULES
from sarj_iac_lint.terraform import TerraformSession, is_terraform, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_GENERATED_FOLDERS: Final = frozenset({"fixture", "fixtures", "testdata", "generated"})
_DEFAULT_LINE: Final = re.compile(r"[ \t]*default[ \t]*=(?P<value>[^\r\n]*)(?:\r?\n)")
_STATES_THE_DEFAULT: Final = re.compile(r"\b(?:default|omit|optional|unset|fall(?:s|ing)?[ -]?back)", re.IGNORECASE)
_COMMENT_LINE: Final = re.compile(r"\s*(?:#|//)")
_ASSIGNMENT: Final = re.compile(r"(?P<name>[ \t]*[\w-]+)(?P<space>[ \t]*)=(?P<value>[^\r\n]*)(?:\r?\n)")
_HEREDOC: Final = re.compile(r"[ \t]*<<-?([\w-]+)[ \t]*")
_VALUE_FILES: Final = (".tfvars", ".tfvars.json")


def remove_unused_defaults(
    root: Path,
    sources: Mapping[PurePosixPath, str],
    *,
    selected: Collection[PurePosixPath],
    worktree: Mapping[PurePosixPath, str] | None = None,
) -> dict[PurePosixPath, str]:
    names = {(PurePosixPath(item.path), item.name) for item in unused_module_defaults(sources)}
    if names and worktree is not None and worktree != sources:
        names &= {(PurePosixPath(item.path), item.name) for item in unused_module_defaults(worktree)}
    changes: dict[PurePosixPath, str] = {}
    for path in sorted({path for path, _ in names} & set(selected)):
        if not _editable_module(root, path, sources):
            continue
        fixed = _quiet_fix(root, path, {**sources, **changes}, sorted(name for owner, name in names if owner == path))
        if fixed != sources[path]:
            changes[path] = fixed
    return changes


def lines_without_default(path: PurePosixPath, *, before: str, after: str) -> frozenset[int]:
    required = {
        block.labels[0]
        for block in terraform_blocks(path, after)
        if block.type == "variable" and block.attribute("default") is None
    }
    return frozenset(
        block.line
        for block in terraform_blocks(path, before)
        if block.type == "variable" and block.attribute("default") is not None and block.labels[0] in required
    )


def _editable_module(root: Path, path: PurePosixPath, sources: Mapping[PurePosixPath, str]) -> bool:
    if (
        path.suffix != ".tf"
        or not _GENERATED_FOLDERS.isdisjoint(part.lower() for part in path.parts)
        or has_generated_header(sources[path])
    ):
        return False
    members = [member for member in sources if member.parent == path.parent]
    if any(member.name.endswith(_VALUE_FILES) for member in members) or _has_unlisted_files(root, path, sources):
        return False
    parsed = {root / member: terraform_blocks(member, sources[member]) for member in members if is_terraform(member)}
    configures_provider = any(block.type == "provider" for blocks in parsed.values() for block in blocks)
    return not configures_provider and not observes_source(parsed)


def _has_unlisted_files(root: Path, path: PurePosixPath, sources: Mapping[PurePosixPath, str]) -> bool:
    folder = root / path.parent
    return folder.is_dir() and any(
        entry.name.endswith(_VALUE_FILES) or (is_terraform(entry) and path.parent / entry.name not in sources)
        for entry in folder.iterdir()
    )


def _quiet_fix(root: Path, path: PurePosixPath, sources: Mapping[PurePosixPath, str], names: Sequence[str]) -> str:
    source = sources[path]
    module = {
        root / member: text for member, text in sources.items() if member.parent == path.parent and is_terraform(member)
    }
    fixed = _without_defaults(source, path, names)
    if fixed == source or not (_findings({**module, root / path: fixed}) - (before := _findings(module))):
        return fixed
    kept: list[str] = []
    for name in names:
        if not _findings({**module, root / path: _without_defaults(source, path, [*kept, name])}) - before:
            kept.append(name)
    return _without_defaults(source, path, kept)


def _findings(module: Mapping[Path, str]) -> Counter[tuple[str, Path, str]]:
    session = TerraformSession(module)
    rules = [
        session_rule(session=session) if (session_rule := SESSION_RULES.get(name)) is not None else rule()
        for name, rule in REGISTRY.items()
    ]
    return Counter(
        (finding.code, path, finding.message)
        for path, text in module.items()
        for rule in rules
        for finding in rule.check(path, text)
    )


def _without_defaults(source: str, path: PurePosixPath, names: Collection[str]) -> str:
    lines = physical_lines(source, keepends=True)
    commented = {line for line, _column in comment_locations(source)}
    return apply_edits(
        source,
        [
            edit
            for block in terraform_blocks(path, source)
            if block.type == "variable" and block.labels[0] in names
            if len(block.attributes) > 1 and commented.isdisjoint(range(block.line, block.end_line + 1))
            if not _explains_the_default(block, lines)
            for edit in _default_edits(block, lines)
        ],
    )


def _default_edits(block: Block, lines: Sequence[str]) -> list[TextEdit]:
    default = block.attribute("default")
    if (
        default is None
        or (match := _DEFAULT_LINE.fullmatch(lines[default.line - 1])) is None
        or tokens(match["value"]) != tokens(default.value)
    ):
        return []
    first, last = default.line - 1, default.line
    before, after = not lines[first - 1].strip(), not lines[last].strip()
    if before and (after or last == block.end_line - 1):
        first -= 1
    elif after and first == block.line:
        last += 1
    start = sum(map(len, lines[:first]))
    return [
        TextEdit(start, start + sum(map(len, lines[first:last])), ""),
        *_alignment_edits(block, lines, default.line),
    ]


def _alignment_edits(block: Block, lines: Sequence[str], removed: int) -> list[TextEdit]:
    group = _aligned_group(block, lines, removed)
    if len({match.end("space") for match in group.values()}) != 1:
        return []
    kept = {line: match for line, match in group.items() if line != removed}
    width = max((match.end("name") for match in kept.values()), default=0) + 1
    return [
        TextEdit((start := sum(map(len, lines[: line - 1])) + match.end("name")), start + len(match["space"]), spaces)
        for line, match in kept.items()
        if (spaces := " " * (width - match.end("name"))) != match["space"]
    ]


def _aligned_group(block: Block, lines: Sequence[str], removed: int) -> dict[int, re.Match[str]]:
    group: dict[int, re.Match[str]] = {}
    following = 0
    for attribute in sorted(block.attributes, key=lambda item: item.line):
        match = _ASSIGNMENT.fullmatch(lines[attribute.line - 1])
        if match is None or (end := _aligned_end(attribute, match["value"], lines)) is None:
            continue
        if attribute.line != following:
            if removed in group:
                break
            group = {}
        group[attribute.line] = match
        following = end + 1
    return group


def _aligned_end(attribute: Attribute, value: str, lines: Sequence[str]) -> int | None:
    if (heredoc := _HEREDOC.fullmatch(value)) is None:
        return attribute.line if tokens(value) == tokens(attribute.value) else None
    return next(
        (
            number
            for number, line in enumerate(lines[attribute.line :], attribute.line + 1)
            if line.strip() == heredoc[1]
        ),
        None,
    )


def _explains_the_default(block: Block, lines: Sequence[str]) -> bool:
    description = block.attribute("description")
    first = block.line - 1
    if first > 1 and not lines[first - 1].strip():
        first -= 1
    if first > 0 and lines[first - 1].rstrip().endswith("*/"):
        return True
    while first > 0 and _COMMENT_LINE.match(lines[first - 1]) is not None:
        first -= 1
    text = "".join((*lines[first : block.line - 1], "" if description is None else description.value))
    return _STATES_THE_DEFAULT.search(text) is not None
