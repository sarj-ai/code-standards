from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import lru_cache
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
from typing import TYPE_CHECKING

from sarj_iac_lint._hcl import (
    Attribute,
    Block,
    ParsedDocument,
    RejectedDocument,
    analysis_session,
    document_result,
    literal_string,
    literal_token,
    template_expressions,
    tokens,
)


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping


type _GuardShape = tuple[str, tuple[str, ...], tuple[tuple[str, tuple[str, ...]], ...], tuple[_GuardShape, ...]]
type ModuleSources = Callable[[str], Mapping[str, str]]

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_RESOURCE_OWNER_LENGTH = 3
_RESOURCE_LABEL_COUNT = 2
_RESOURCE_SEGMENTS = 2
_LITERALS = frozenset({"true", "false", "null"})
_PARSE_CACHE_SIZE = 512


@dataclass(frozen=True, slots=True)
class GuardContract:
    path: str
    owner: tuple[str, ...]
    kind: str
    shape: str


@dataclass(frozen=True, slots=True)
class GuardContracts:
    root: Path
    entries: frozenset[GuardContract]
    relocations: Callable[[GuardContract], bool] | None = field(default=None, compare=False, repr=False)

    def accepts(self, path: Path, owner: Block, guard: Block) -> bool:
        relative = path.resolve().relative_to(self.root.resolve()).as_posix()
        contract = _contract(relative, owner, guard)
        if contract in self.entries:
            return True
        return self.relocations is not None and self.relocations(contract)


def owned_guards(owner: Block) -> Iterator[Block]:
    if owner.type == "check" and len(owner.labels) == 1:
        yield owner
        return
    if owner.type in {"variable", "output"} and len(owner.labels) == 1:
        kind = "validation" if owner.type == "variable" else "precondition"
        yield from _unlabelled_children(owner, kind)
        return
    if owner.type in {"resource", "data", "ephemeral"} and len(owner.labels) == _RESOURCE_LABEL_COUNT:
        for lifecycle in _unlabelled_children(owner, "lifecycle"):
            yield from _unlabelled_children(lifecycle, "precondition", "postcondition")


def _unlabelled_children(owner: Block, *kinds: str) -> Iterator[Block]:
    return (child for child in owner.blocks if child.type in kinds and not child.labels)


def relative_tf_path(value: str) -> str:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or path.as_posix() != value or path.suffix != ".tf":
        message = "guard contract paths must be exact repository-relative .tf paths"
        raise ValueError(message)
    if any(part in {".", ".."} for part in path.parts) or any(char in value for char in ("\\", "\x00", ":")):
        message = "guard contract paths cannot contain traversal or special separators"
        raise ValueError(message)
    return value


@lru_cache(maxsize=_PARSE_CACHE_SIZE)
def _parsed_document_result(source: str) -> ParsedDocument | RejectedDocument:
    return document_result(source)


@lru_cache(maxsize=_PARSE_CACHE_SIZE)
def contracts_for_source(path: str, source: str) -> tuple[GuardContract, ...]:
    relative_tf_path(path)
    with analysis_session((source,)):
        _complete_structure(path=path, source=source)
        parsed = document_result(source)
    if not isinstance(parsed, ParsedDocument):
        message = f"cannot contract malformed HCL: {path}"
        raise TypeError(message)
    owners = [(owner.type, *owner.labels) for owner in parsed.root.blocks if tuple(owned_guards(owner))]
    if len(set(owners)) != len(owners):
        message = f"ambiguous duplicate owner: {path}"
        raise ValueError(message)
    result = tuple(_contract(path, owner, guard) for owner in parsed.root.blocks for guard in owned_guards(owner))
    if len(set(result)) != len(result):
        message = f"duplicate guard contract: {path}"
        raise ValueError(message)
    return result


def verify_sources(entries: frozenset[GuardContract], sources: Mapping[str, str]) -> None:
    expected_paths = {entry.path for entry in entries}
    if set(sources) != expected_paths:
        message = "missing or unowned guard contract source"
        raise ValueError(message)
    actual = frozenset(entry for path, source in sources.items() for entry in contracts_for_source(path, source))
    if actual != entries:
        message = "missing, new, changed or stale Terraform guard contract"
        raise ValueError(message)


def contract_in_other_file(contract: GuardContract, module: Mapping[str, str]) -> GuardContract | None:
    paths = _declaring_paths(contract, module)
    if len(paths) != 1 or paths == (contract.path,):
        return None
    target = replace(contract, path=paths[0])
    return target if target in contracts_for_source(target.path, module[target.path]) else None


def holds_only_declaration(contract: GuardContract, module: Mapping[str, str]) -> bool:
    return _declaring_paths(contract, module) == (contract.path,) and contract in contracts_for_source(
        contract.path, module[contract.path]
    )


def _declaring_paths(contract: GuardContract, module: Mapping[str, str]) -> tuple[str, ...]:
    owner_type, *labels = contract.owner
    candidates = {path: source for path, source in module.items() if all(label in source for label in labels)}
    return tuple(found.path for found in _blocks(candidates, owner_type) if found.block.labels == tuple(labels))


def relocated_contract(
    contract: GuardContract, before: ModuleSources, after: ModuleSources, evidence_directories: Iterable[str]
) -> GuardContract | None:
    if (moved_to := contract_in_other_file(contract, after(posixpath.dirname(contract.path)))) is not None:
        return moved_to
    if contract.owner[0] != "resource" or len(contract.owner) != _RESOURCE_OWNER_LENGTH:
        return None
    origin = (posixpath.dirname(contract.path), *contract.owner[1:])
    found: set[GuardContract] = set()
    for directory in sorted(set(evidence_directories)):
        for moved in _blocks(after(directory), "moved"):
            source = _resolve(before, directory, moved.block.attribute("from"))
            target = _resolve(after, directory, moved.block.attribute("to"))
            if (
                source is None
                or target is None
                or (source.directory, source.resource_type, source.name) != origin
                or target.resource_type != source.resource_type
            ):
                continue
            carried = _carried_guard(contract, target)
            if carried is not None and _same_inputs(carried.guard, source, target):
                found.add(carried.contract)
    return found.pop() if len(found) == 1 else None


@dataclass(frozen=True, slots=True)
class _Located:
    path: str
    block: Block


@dataclass(frozen=True, slots=True)
class _Call:
    directory: str
    block: Block


@dataclass(frozen=True, slots=True)
class _Target:
    sources: ModuleSources
    directory: str
    resource_type: str
    name: str
    calls: tuple[_Call, ...]


@dataclass(frozen=True, slots=True)
class _Carried:
    contract: GuardContract
    guard: Block


def _blocks(sources: Mapping[str, str], block_type: str) -> tuple[_Located, ...]:
    found: list[_Located] = []
    for path, source in sorted(sources.items()):
        parsed = _parsed_document_result(source)
        if not isinstance(parsed, ParsedDocument):
            message = f"cannot establish a guard relocation from malformed HCL: {path}"
            raise TypeError(message)
        found.extend(_Located(path, block) for block in parsed.root.blocks if block.type == block_type)
    return tuple(found)


def _resolve(sources: ModuleSources, directory: str, attribute: Attribute | None) -> _Target | None:
    segments = None if attribute is None else _address_segments(attribute.value)
    if segments is None or len(segments) % _RESOURCE_SEGMENTS or len(segments) < _RESOURCE_SEGMENTS:
        return None
    calls: list[_Call] = []
    modules = segments[:-_RESOURCE_SEGMENTS]
    for kind, name in zip(modules[::2], modules[1::2], strict=True):
        if kind != "module":
            return None
        matches = [found.block for found in _blocks(sources(directory), "module") if found.block.labels == (name,)]
        target = _local_module(directory, matches[0]) if len(matches) == 1 else None
        if target is None:
            return None
        calls.append(_Call(directory, matches[0]))
        directory = target
    resource_type, name = segments[-_RESOURCE_SEGMENTS:]
    if resource_type in {"module", "data"}:
        return None
    return _Target(sources, directory, resource_type, name, tuple(calls))


def _address_segments(value: str) -> tuple[str, ...] | None:
    parts = tokens(value)
    segments: list[str] = []
    index = 0
    while index < len(parts):
        part = parts[index]
        if part == "[" and index + 2 < len(parts) and parts[index + 2] == "]" and segments:
            index += 3
            continue
        if part == "." and segments and index + 1 < len(parts):
            index += 1
            continue
        names = part.split(".")
        if not all(_IDENTIFIER.fullmatch(name) for name in names):
            return None
        segments.extend(names)
        index += 1
    return tuple(segments)


def _local_module(directory: str, call: Block) -> str | None:
    source = call.attribute("source")
    literal = literal_string(source.value) if source is not None else None
    if literal is None or not literal.startswith(("./", "../")):
        return None
    target = posixpath.normpath(posixpath.join(directory, literal))
    if target == ".." or target.startswith("../") or posixpath.isabs(target):
        return None
    return "" if target == "." else target


def _carried_guard(contract: GuardContract, target: _Target) -> _Carried | None:
    carried = [
        _Carried(relocated, guard)
        for found in _blocks(target.sources(target.directory), "resource")
        if found.block.labels == (target.resource_type, target.name)
        for guard in owned_guards(found.block)
        if (relocated := _contract(found.path, found.block, guard)).kind == contract.kind
        and relocated.shape == contract.shape
    ]
    return carried[0] if len(carried) == 1 else None


def _same_inputs(guard: Block, source: _Target, target: _Target) -> bool:
    names = _only_variable_reads(guard)
    if names is None:
        return False
    for name in names:
        before = _unchanged_root_variable(name, source)
        if before is None or before != _unchanged_root_variable(name, target):
            return False
    return True


def _only_variable_reads(guard: Block) -> frozenset[str] | None:
    names: set[str] = set()
    for attribute in guard.attributes:
        for expression in (attribute.value, *template_expressions(attribute.value)):
            read = _expression_variables(expression)
            if read is None:
                return None
            names |= read
    for child in guard.blocks:
        nested = _only_variable_reads(child)
        if nested is None:
            return None
        names |= nested
    return frozenset(names)


def _expression_variables(expression: str) -> frozenset[str] | None:
    parts = tokens(expression)
    names: set[str] = set()
    for index, part in enumerate(parts):
        root, _, rest = part.partition(".")
        is_call = not rest and index + 1 < len(parts) and parts[index + 1] == "("
        if not _IDENTIFIER.match(part) or part in _LITERALS or is_call:
            continue
        name = rest.split(".", 1)[0]
        if root != "var" or not _IDENTIFIER.fullmatch(name):
            return None
        names.add(name)
    return frozenset(names)


def _unchanged_root_variable(name: str, target: _Target) -> str | None:
    inner: list[Mapping[str, tuple[str, ...]] | None] = []
    directory = target.directory
    for call in reversed(target.calls):
        inner.append(_declaration(target.sources(directory), name))
        argument = call.block.attribute(name)
        forwarded = None if argument is None else literal_token(argument.value)
        if forwarded is None or not forwarded.startswith("var."):
            return None
        name = forwarded.removeprefix("var.")
        directory = call.directory
    root = _declaration(target.sources(directory), name)
    if root is None or not _IDENTIFIER.fullmatch(name):
        return None
    return name if all(_passes_value_unchanged(declaration, root) for declaration in inner) else None


def _declaration(sources: Mapping[str, str], name: str) -> Mapping[str, tuple[str, ...]] | None:
    matches = [found.block for found in _blocks(sources, "variable") if found.block.labels == (name,)]
    if len(matches) != 1:
        return None
    return {attribute.name: tokens(attribute.value) for attribute in matches[0].attributes}


def _passes_value_unchanged(
    declaration: Mapping[str, tuple[str, ...]] | None, root: Mapping[str, tuple[str, ...]]
) -> bool:
    if declaration is None or declaration.get("nullable", ("true",)) != ("true",):
        return False
    return "type" not in declaration or declaration["type"] == root.get("type")


def _contract(path: str, owner: Block, guard: Block) -> GuardContract:
    return GuardContract(
        path,
        (owner.type, *owner.labels),
        guard.type,
        json.dumps(_shape(guard), separators=(",", ":"), ensure_ascii=True),
    )


def _shape(block: Block) -> _GuardShape:
    names = [attribute.name for attribute in block.attributes]
    if len(set(names)) != len(names):
        message = "duplicate attributes cannot establish a guard contract"
        raise ValueError(message)
    if block.type in {"validation", "precondition", "postcondition", "assert"} and (
        set(names) != {"condition", "error_message"} or block.blocks
    ):
        message = "guard must own exactly condition and error_message"
        raise ValueError(message)
    attributes = tuple(sorted((attribute.name, tokens(attribute.value)) for attribute in block.attributes))
    if any(not value for _, value in attributes):
        message = "empty guard expression"
        raise ValueError(message)
    return block.type, block.labels, attributes, tuple(_shape(child) for child in block.blocks)


def _complete_structure(*, path: str, source: str) -> None:
    closers: list[str] = []
    for token in tokens(source):
        if token in {"{", "[", "("}:
            closers.append({"{": "}", "[": "]", "(": ")"}[token])
        elif token in {"}", "]", ")"} and (not closers or closers.pop() != token):
            message = f"malformed HCL structure: {path}"
            raise ValueError(message)
    if closers:
        message = f"incomplete HCL structure: {path}"
        raise ValueError(message)
