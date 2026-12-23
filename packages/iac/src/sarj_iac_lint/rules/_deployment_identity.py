from collections import defaultdict, deque
from dataclasses import dataclass
from enum import StrEnum
import os.path
from pathlib import Path
import re
from typing import TYPE_CHECKING, Final

from sarj_iac_lint._hcl import call_arguments, literal_string, strip_outer_parentheses, tokens
from sarj_iac_lint.rules._literal_policy import local_collections


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_iac_lint._hcl import Attribute, Block


type Reference = tuple[str, ...]

NORMALIZERS = frozenset({"lower", "trimspace", "upper"})
_ROOT_PREFIXES = frozenset({"var", "local", "data", "terraform"})
_IDENTIFIER = re.compile(r"[a-zA-Z_][\w-]*")
_SIMPLE_FORWARDED_RE = re.compile(r"(?:var|local|data|terraform)(?:\.[a-zA-Z_][\w-]*)+")
_COMPLEX_FORWARDED_RE = re.compile(
    r"(?:[(]|(?:lower|trimspace|upper)\s*\(|(?:var|local|data|terraform)(?:\.[a-zA-Z_][\w-]*)+\s*[\[.]|(?:var|local|data|terraform)\s*\[)"
)
_CLOUD_ACCOUNT_ID = re.compile(r"(?:[0-9]{12}|[0-9a-f]{32})")
_GOOGLE_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_REGION = re.compile(r"[a-z]{2,}(?:-[a-z0-9]+)+(?:[0-9]|-[0-9]+)")
_PROVIDER_FIELDS: Final[Mapping[str, set[str]]] = {
    "google": {"project", "project_id", "region", "location"},
    "aws": {"region"},
    "cloudflare": {"account_id"},
}


class Identity(StrEnum):
    PROJECT = "project"
    REGION = "region"
    ACCOUNT = "account"
    ENVIRONMENT = "environment"

    def matches(self, literal: str) -> bool:
        match self:
            case Identity.PROJECT:
                return _GOOGLE_PROJECT_ID.fullmatch(literal.lower()) is not None
            case Identity.REGION:
                return _REGION.fullmatch(literal.lower()) is not None
            case Identity.ACCOUNT:
                return _CLOUD_ACCOUNT_ID.fullmatch(literal.lower()) is not None
            case Identity.ENVIRONMENT:
                return bool(literal)


_DATA_IDENTITY: Final[Mapping[tuple[str, str], Identity]] = {
    ("google_client_config", "project"): Identity.PROJECT,
    ("google_project", "project_id"): Identity.PROJECT,
    ("google_client_config", "region"): Identity.REGION,
    ("aws_caller_identity", "account_id"): Identity.ACCOUNT,
    ("aws_region", "name"): Identity.REGION,
    ("aws_region", "region"): Identity.REGION,
}


@dataclass(frozen=True, slots=True)
class DeploymentFacts:
    locals: Mapping[str, str]
    identities: Mapping[Reference, Identity]
    policy_locals: frozenset[str]
    regional_collections: frozenset[Reference]

    def identity(self, reference: Reference) -> Identity | None:
        return _direct_identity(reference) or self.identities.get(reference)


@dataclass(frozen=True, slots=True)
class _Node:
    directory: Path
    reference: Reference


@dataclass(frozen=True, slots=True)
class _Call:
    directory: Path
    block: Block


def reference_parts(operand: Sequence[str]) -> Reference | None:
    parts = strip_outer_parentheses(tuple(operand))
    while parts and parts[0] in NORMALIZERS and (args := call_arguments(parts)) is not None:
        match args:
            case (argument,):
                parts = strip_outer_parentheses(argument)
            case _:
                return None
    if not parts:
        return None
    reference = parts[0].split(".")
    if not all(_IDENTIFIER.fullmatch(part) for part in reference):
        return None
    index = 1
    while index < len(parts):
        match parts[index : index + 3]:
            case ("[", key, "]") if (literal := literal_string(key)) is not None:
                reference.append(literal)
                index += 3
            case (".", tail, *_):
                segments = tail.split(".")
                if not all(_IDENTIFIER.fullmatch(part) for part in segments):
                    return None
                reference.extend(segments)
                index += 2
            case _:
                return None
    return tuple(reference)


def policy_attribute(block: Block, attr: Attribute) -> bool:
    return (attr.name in {"count", "for_each"} and block.type in {"resource", "module", "dynamic", "ephemeral"}) or (
        attr.name == "max_request_duration"
        and block.type == "resource"
        and block.labels[:1] == ("google_privileged_access_manager_entitlement",)
    )


def deployment_facts(modules: Mapping[Path, tuple[Block, ...]]) -> dict[Path, DeploymentFacts]:
    locals_by_dir = {directory: local_collections(blocks) for directory, blocks in modules.items()}
    bindings = _resolve_identities(modules, locals_by_dir)
    return {
        directory: DeploymentFacts(
            local_values,
            bindings.get(directory, {}),
            _policy_locals(modules[directory], local_values),
            frozenset(
                collection for block in modules[directory] if (collection := _regional_collection(block)) is not None
            ),
        )
        for directory, local_values in locals_by_dir.items()
    }


def deployment_identities(modules: Mapping[Path, tuple[Block, ...]]) -> dict[Path, dict[Reference, Identity]]:
    locals_by_dir = {directory: local_collections(blocks) for directory, blocks in modules.items()}
    return _resolve_identities(modules, locals_by_dir)


def _resolve_identities(
    modules: Mapping[Path, tuple[Block, ...]],
    locals_by_dir: Mapping[Path, dict[str, str]],
) -> dict[Path, dict[Reference, Identity]]:
    graph = _IdentityGraph()
    calls: defaultdict[Path, list[_Call]] = defaultdict(list)

    for directory, blocks in modules.items():
        graph.add_aliases(directory, locals_by_dir[directory])
        for block in blocks:
            graph.add_provider_fields(directory, block)
            if (target := _local_target(directory, block)) is not None and target in modules:
                calls[target].append(_Call(directory, block))

    for target, callers in calls.items():
        graph.add_arguments(target, callers, modules[target])
    return graph.resolve()


class _IdentityGraph:
    def __init__(self) -> None:
        self.links: defaultdict[_Node, set[_Node]] = defaultdict(set)
        self.known: defaultdict[_Node, set[Identity]] = defaultdict(set)

    def add_aliases(self, directory: Path, locals_: Mapping[str, str]) -> None:
        for name, value in locals_.items():
            if (source := _forwarded_reference(value)) is not None:
                local = _Node(directory, ("local", name))
                origin = _Node(directory, source)
                self.links[local].add(origin)
                self.links[origin].add(local)
                if identity := _direct_identity(source):
                    self.known[origin].add(identity)

    def add_provider_fields(self, directory: Path, block: Block) -> None:
        for attr in block.attributes:
            if (identity := _field_identity(block, attr.name)) is not None and (
                reference := _forwarded_reference(attr.value)
            ) is not None:
                self.known[_Node(directory, reference)].add(identity)

    def add_arguments(self, target: Path, callers: Sequence[_Call], blocks: tuple[Block, ...]) -> None:
        variables = {block.labels[0] for block in blocks if block.type == "variable" and len(block.labels) == 1}
        single_caller = len(callers) == 1
        for call in callers:
            for attr in call.block.attributes:
                if attr.name in variables and (reference := _forwarded_reference(attr.value)) is not None:
                    self._link_argument(
                        _Node(call.directory, reference), _Node(target, ("var", attr.name)), single_caller=single_caller
                    )

    def _link_argument(self, parent: _Node, child: _Node, *, single_caller: bool) -> None:
        self.links[child].add(parent)
        if identity := _direct_identity(parent.reference):
            self.known[parent].add(identity)
        if single_caller:
            self.links[parent].add(child)

    def resolve(self) -> dict[Path, dict[Reference, Identity]]:
        pending = deque(self.known)
        while pending:
            node = pending.popleft()
            for linked in self.links[node]:
                if missing := self.known[node] - self.known[linked]:
                    self.known[linked].update(missing)
                    pending.append(linked)
        bindings: defaultdict[Path, dict[Reference, Identity]] = defaultdict(dict)
        for node, identities in self.known.items():
            if len(identities) == 1:
                bindings[node.directory][node.reference] = next(iter(identities))
        return dict(bindings)


def _direct_identity(reference: Reference) -> Identity | None:
    match reference:
        case ("terraform", "workspace"):
            return Identity.ENVIRONMENT
        case ("data", kind, _, field):
            return _DATA_IDENTITY.get((kind, field))
        case _:
            return None


def _forwarded_reference(value: str) -> Reference | None:
    stripped = value.strip()
    if _SIMPLE_FORWARDED_RE.fullmatch(stripped) is not None:
        return tuple(stripped.split("."))
    if not stripped or _COMPLEX_FORWARDED_RE.match(stripped) is None:
        return None
    try:
        parsed_tokens = tokens(value)
    except ValueError:
        return None
    reference = reference_parts(parsed_tokens)
    if reference is not None and len(reference) > 1 and reference[0] in _ROOT_PREFIXES:
        return reference
    return None


def _field_identity(block: Block, attr: str) -> Identity | None:
    if (
        not block.labels
        or block.type not in {"provider", "resource", "data"}
        or attr not in _PROVIDER_FIELDS.get(block.labels[0].split("_", 1)[0].removesuffix("-beta"), ())
    ):
        return None
    if attr in {"project", "project_id"}:
        return Identity.PROJECT
    return Identity.ACCOUNT if attr == "account_id" else Identity.REGION


def _regional_collection(block: Block) -> Reference | None:
    collection = block.attribute("for_each")
    region = block.attribute("region")
    if (
        collection is not None
        and region is not None
        and _field_identity(block, "region") is Identity.REGION
        and reference_parts(tokens(region.value)) == ("each", "key")
    ):
        return reference_parts(tokens(collection.value))
    return None


def _local_target(directory: Path, block: Block) -> Path | None:
    if (
        block.type == "module"
        and (source := block.attribute("source")) is not None
        and (value := literal_string(source.value)) is not None
        and value.startswith(("./", "../"))
    ):
        return Path(os.path.normpath(directory / value))
    return None


def _policy_locals(blocks: tuple[Block, ...], locals_: Mapping[str, str]) -> frozenset[str]:
    todo = [
        name
        for block in _block_tree(blocks)
        for attr in block.attributes
        if policy_attribute(block, attr)
        for name in _local_reads(attr.value)
    ]
    reached: set[str] = set()
    while todo:
        name = todo.pop()
        if name in locals_ and name not in reached:
            reached.add(name)
            todo.extend(_local_reads(locals_[name]))
    return frozenset(reached)


def _block_tree(blocks: tuple[Block, ...]) -> Iterator[Block]:
    for block in blocks:
        yield block
        yield from _block_tree(block.blocks)


def _local_reads(source: str) -> Iterator[str]:
    for token in tokens(source):
        if token.startswith("local."):
            yield token.split(".")[1]
