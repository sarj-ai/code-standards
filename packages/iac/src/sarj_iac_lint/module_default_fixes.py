from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final

from sarj_rule_contracts import TextEdit, apply_edits

from sarj_iac_lint._hcl import comment_locations, physical_lines, tokens
from sarj_iac_lint.declaration_fixes import observes_source
from sarj_iac_lint.rules.no_restated_comment import has_generated_header
from sarj_iac_lint.rules.no_unused_module_default import unused_module_defaults
from sarj_iac_lint.terraform import is_terraform, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_GENERATED_FOLDERS: Final = frozenset({"fixture", "fixtures", "testdata", "generated"})
_DEFAULT_LINE: Final = re.compile(r"[ \t]*default[ \t]*=(?P<value>[^\r\n]*)(?:\r?\n)")
_STATES_THE_DEFAULT: Final = re.compile(r"\b(?:default|omit|optional|unset|fall(?:s|ing)?[ -]?back)", re.IGNORECASE)
_COMMENT_LINE: Final = re.compile(r"\s*(?:#|//|\*|/\*)")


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
        source = sources[path]
        fixed = _without_defaults(source, path, {name for owner, name in names if owner == path})
        if fixed != source:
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
    if any(member.name.endswith((".tfvars", ".tfvars.json")) for member in members):
        return False
    parsed = {root / member: terraform_blocks(member, sources[member]) for member in members if is_terraform(member)}
    configures_provider = any(block.type == "provider" for blocks in parsed.values() for block in blocks)
    return not configures_provider and not observes_source(parsed)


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
            if (edit := _default_edit(block, lines)) is not None
        ],
    )


def _default_edit(block: Block, lines: Sequence[str]) -> TextEdit | None:
    default = block.attribute("default")
    if (
        default is None
        or (match := _DEFAULT_LINE.fullmatch(lines[default.line - 1])) is None
        or tokens(match["value"]) != tokens(default.value)
    ):
        return None
    first, last = default.line - 1, default.line
    if not lines[first - 1].strip() and (last == block.end_line - 1 or not lines[last].strip()):
        first -= 1
    return TextEdit((start := sum(map(len, lines[:first]))), start + sum(map(len, lines[first:last])), "")


def _explains_the_default(block: Block, lines: Sequence[str]) -> bool:
    description = block.attribute("description")
    first = block.line - 1
    while first > 0 and _COMMENT_LINE.match(lines[first - 1]) is not None:
        first -= 1
    text = "".join((*lines[first : block.line - 1], "" if description is None else description.value))
    return _STATES_THE_DEFAULT.search(text) is not None
