from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from itertools import pairwise
import re
from typing import TYPE_CHECKING, Final

from sarj_rule_contracts import TextEdit, apply_edits

from sarj_iac_lint._hcl import (
    Attribute,
    Block,
    ParsedDocument,
    Token,
    comment_locations,
    comment_texts,
    document_result,
    literal_string,
    located_tokens,
    physical_lines,
    suppression_comment_lines,
    template_expressions,
    tokens,
)
from sarj_iac_lint.autofix import is_balanced
from sarj_iac_lint.declaration_fixes import observes_source
from sarj_iac_lint.rule_base import is_suppressed
from sarj_iac_lint.rules.no_restated_comment import has_generated_header
from sarj_iac_lint.rules.redundant_depends_on import (
    attribute_last_line,
    drop_depends_on_entries,
    expand_local_references,
    expression_lexemes,
    join_dot_tokens,
    local_values_map,
)
from sarj_iac_lint.rules.require_namespace_reference import (
    ADDRESS_PARTS,
    NAME_EXPRESSION,
    NAMESPACE_TYPES,
    OBJECT_TYPES,
    NamespaceTarget,
    attribute_value_tokens,
    creates_namespace_block,
    declared_namespace_name,
    is_namespace_block,
    namespace_value_tokens,
    resource_cluster,
)
from sarj_iac_lint.terraform import is_terraform_override


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path


_RULE_CODE: Final = "SARJ257"
_SKIP_PARTS: Final = frozenset({"fixture", "fixtures", "testdata", "generated"})
_ADDRESS: Final = re.compile(
    r"(?:action\.|data\.|ephemeral\.|module\.)?(?!var\.|local\.)[a-z][a-z0-9_]*\.[^\W\d][\w-]*"
)
_RESOURCE_REF: Final = re.compile(
    r"^(?:(?:action|data|ephemeral)\.[a-z][a-z0-9_]*\.[^\W\d][\w-]*|module\.[^\W\d][\w-]*|[a-z][a-z0-9_]*\.[^\W\d][\w-]*)"
)
_LOCAL_REF: Final = re.compile(r"local\.([^\W\d][\w-]*)")
_UNKNOWN_FUNCTIONS: Final = frozenset({"timestamp", "uuid", "uuidv5", "plantimestamp"})
_MIN_ENCLOSED_TOKENS: Final = 2
_FOR_SINGLE_VAR_OFFSET: Final = 2
_FOR_PAIR_VAR_OFFSET: Final = 4
_ASSIGN_SPACING: Final = re.compile(r"(\s*)=")


@dataclass(frozen=True, slots=True)
class NamespaceReferenceFixes:
    changes: Mapping[Path, str]
    refused_modules: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class _SafeNamespace:
    address: str
    reference: str
    cluster: str
    requires_existing_dep: bool


@dataclass(frozen=True, slots=True)
class _DependencyGraphs:
    may: Mapping[str, set[str]]
    must: Mapping[str, set[str]]


@dataclass(frozen=True, slots=True)
class _RawSource:
    path: Path
    source: str


@dataclass(frozen=True, slots=True)
class _ModuleSource:
    path: Path
    source: str
    blocks: tuple[Block, ...]


@dataclass(frozen=True, slots=True)
class _ModulePlan:
    changes: Mapping[Path, str]
    refused: bool = False


@dataclass(frozen=True, slots=True)
class _ParsedModule:
    items: tuple[_ModuleSource, ...]
    blocks_by_path: Mapping[Path, tuple[Block, ...]]


@dataclass(frozen=True, slots=True)
class _AttrSpan:
    attribute: Attribute
    start: int
    end: int
    alignable: bool
    ambiguous: bool


def has_namespace_reference_candidate(path: Path, source: str) -> bool:
    if "namespace" not in source or _skip_path(path, source) or not is_balanced(source):
        return False
    result = document_result(source)
    if not isinstance(result, ParsedDocument):
        return False
    file_tokens = located_tokens(source)
    if _has_non_ascii_code(file_tokens, result.root.blocks):
        return False
    for block in result.root.blocks:
        if not _is_fixable_object_block(block):
            continue
        if any(
            NAME_EXPRESSION.fullmatch(target.token.text) is not None
            for target in namespace_value_tokens(block, file_tokens)
        ):
            return True
    return False


def fix_namespace_references(sources: Mapping[Path, str], *, selected: Sequence[Path]) -> dict[Path, str]:
    return dict(plan_namespace_reference_fixes(sources, selected=selected).changes)


def plan_namespace_reference_fixes(sources: Mapping[Path, str], *, selected: Sequence[Path]) -> NamespaceReferenceFixes:
    chosen = set(selected)
    by_directory: dict[Path, list[_RawSource]] = defaultdict(list)
    for path, source in sources.items():
        by_directory[path.parent].append(_RawSource(path, source))
    updates: dict[Path, str] = {}
    refused: list[Path] = []
    for directory, entries in by_directory.items():
        if not any(entry.path in chosen for entry in entries):
            continue
        plan = _fix_module(entries, chosen)
        if plan.refused:
            refused.append(directory)
        else:
            updates.update(plan.changes)
    return NamespaceReferenceFixes(updates, tuple(sorted(refused)))


def _fix_module(entries: Sequence[_RawSource], chosen: Collection[Path]) -> _ModulePlan:
    if (
        any(is_terraform_override(entry.path) or entry.path.suffix.lower() != ".tf" for entry in entries)
        or (first := _parse_module_sources(entries)) is None
    ):
        return _ModulePlan({})
    max_rounds = max(sum(len(item.blocks) for item in first.items), 1)
    current = list(entries)
    parsed: _ParsedModule | None = first
    for _ in range(max_rounds):
        if parsed is None or (next_entries := _fix_module_round(parsed.items, chosen)) is None:
            break
        current = next_entries
        parsed = _parse_module_sources(current)
    original_by_path = {entry.path: entry.source for entry in entries}
    updates = {entry.path: entry.source for entry in current if entry.source != original_by_path[entry.path]}
    if updates and observes_source(first.blocks_by_path):
        return _ModulePlan({}, refused=True)
    return _ModulePlan(updates)


def _fix_module_round(items: Sequence[_ModuleSource], chosen: Collection[Path]) -> list[_RawSource] | None:
    all_blocks = tuple(block for item in items for block in item.blocks)
    local_values = local_values_map(all_blocks)
    namespaces = _safe_namespaces(all_blocks, local_values)
    if not namespaces:
        return None
    graphs = _DependencyGraphs(
        may=_dependency_graph(all_blocks, local_values),
        must=_must_dependency_graph(all_blocks, local_values),
    )
    changed = False
    next_entries: list[_RawSource] = []
    for item in items:
        fixed = (
            _fix_file(item, namespaces, graphs)
            if item.path in chosen and not _skip_path(item.path, item.source)
            else item.source
        )
        changed = changed or fixed != item.source
        next_entries.append(_RawSource(item.path, fixed))
    return next_entries if changed else None


def _parse_module_sources(entries: Sequence[_RawSource]) -> _ParsedModule | None:
    parsed: list[_ModuleSource] = []
    blocks_by_path: dict[Path, tuple[Block, ...]] = {}
    for entry in entries:
        if not is_balanced(entry.source):
            return None
        result = document_result(entry.source)
        if not isinstance(result, ParsedDocument):
            return None
        blocks = result.root.blocks
        if _has_non_ascii_code(located_tokens(entry.source), blocks):
            return None
        parsed.append(_ModuleSource(entry.path, entry.source, blocks))
        blocks_by_path[entry.path] = blocks
    return _ParsedModule(tuple(parsed), blocks_by_path)


def _has_non_ascii_code(file_tokens: Sequence[Token], blocks: Sequence[Block]) -> bool:
    return _tokens_have_non_ascii_code(tok.text for tok in file_tokens) or _blocks_have_non_ascii_identifiers(blocks)


def _tokens_have_non_ascii_code(raw_tokens: Iterable[str]) -> bool:
    for tok in raw_tokens:
        if tok.startswith(('"', "<<")):
            if any(_tokens_have_non_ascii_code(tokens(expr)) for expr in template_expressions(tok)):
                return True
        elif not tok.isascii():
            return True
    return False


def _blocks_have_non_ascii_identifiers(blocks: Sequence[Block]) -> bool:
    return any(_block_has_non_ascii_identifiers(block) for block in blocks)


def _block_has_non_ascii_identifiers(block: Block) -> bool:
    names = (block.type, *block.labels, *(attr.name for attr in block.attributes))
    return (
        any(not name.isascii() for name in names)
        or _has_non_ascii_provider_alias(block)
        or _blocks_have_non_ascii_identifiers(block.blocks)
    )


def _has_non_ascii_provider_alias(block: Block) -> bool:
    return (
        block.type == "provider"
        and (alias := block.attribute("alias")) is not None
        and (decoded := literal_string(alias.value)) is not None
        and not decoded.isascii()
    )


def _skip_path(path: Path, source: str) -> bool:
    return any(part.lower() in _SKIP_PARTS for part in path.parts) or has_generated_header(source)


def _is_fixable_object_block(block: Block) -> bool:
    return (
        block.type == "resource"
        and len(block.labels) == ADDRESS_PARTS
        and block.labels[0].startswith(OBJECT_TYPES)
        and block.labels[0] not in NAMESPACE_TYPES
    )


def _safe_namespaces(module_blocks: Sequence[Block], local_values: Mapping[str, str]) -> dict[str, _SafeNamespace]:
    resources = [block for block in module_blocks if block.type == "resource" and len(block.labels) == ADDRESS_PARTS]
    declared = _collect_owners(block for block in resources if is_namespace_block(block))
    created = _collect_owners(block for block in resources if creates_namespace_block(block))
    safe: dict[str, _SafeNamespace] = {}
    for expression, owners in (created | declared).items():
        if len(owners) == 1 and (ns := _safe_namespace_for_block(owners[0], expression, local_values)) is not None:
            safe[expression] = ns
    return safe


def _safe_namespace_for_block(block: Block, expression: str, local_values: Mapping[str, str]) -> _SafeNamespace | None:
    if (
        block.attribute("count") is not None
        or block.attribute("for_each") is not None
        or _has_generated_name(block)
        or not _known_at_plan_time(expression, local_values)
    ):
        return None
    address = ".".join(block.labels)
    is_ns = is_namespace_block(block)
    field = "metadata[0].name" if is_ns else "namespace"
    return _SafeNamespace(address, f"{address}.{field}", resource_cluster(block), requires_existing_dep=not is_ns)


def _has_generated_name(block: Block) -> bool:
    return (
        is_namespace_block(block)
        and (meta := block.child("metadata")) is not None
        and meta.attribute("generate_name") is not None
    )


def _collect_owners(owners: Iterable[Block]) -> dict[str, list[Block]]:
    found: dict[str, list[Block]] = {}
    for block in owners:
        name = declared_namespace_name(block)
        if name is None or NAME_EXPRESSION.fullmatch(expression := name.value.strip()) is None:
            continue
        found.setdefault(expression, []).append(block)
    return found


def _known_at_plan_time(expression: str, local_values: Mapping[str, str]) -> bool:
    if expression.startswith(('"', "var.")):
        return True
    if not expression.startswith("local."):
        return False
    seen: set[str] = set()
    pending = [expression.removeprefix("local.")]
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        if (value := local_values.get(name)) is None:
            continue
        for ref in set(expression_lexemes(value)):
            if ref in _UNKNOWN_FUNCTIONS:
                return False
            if (match := _LOCAL_REF.match(ref)) is not None:
                pending.append(match.group(1))
            elif _extract_address(ref) is not None:
                return False
    return True


def _dependency_graph(module_blocks: Sequence[Block], local_values: Mapping[str, str]) -> dict[str, set[str]]:
    default_providers = {
        f"provider.{block.labels[0]}"
        for block in module_blocks
        if block.type == "provider" and len(block.labels) == 1 and block.attribute("alias") is None
    }
    graph: dict[str, set[str]] = {}
    for block in module_blocks:
        if (node := _block_address(block)) is None:
            continue
        edges = graph.setdefault(node, set())
        if (provider_node := _resource_provider_address(block)) is not None and provider_node != node:
            edges.add(provider_node)
        if block.type == "module":
            edges.update(_module_provider_addresses(block, default_providers))
        for ref in expand_local_references(set(_block_lexemes(block)), local_values):
            if (target := _extract_address(ref)) is not None and target != node:
                edges.add(target)
    return graph


def _module_provider_addresses(block: Block, default_providers: Collection[str]) -> set[str]:
    addresses = set(default_providers)
    if (providers := block.attribute("providers")) is None:
        return addresses
    parts = join_dot_tokens(tokens(providers.value))
    for idx, part in enumerate(parts):
        if part in {"=", ":"} and idx + 1 < len(parts):
            rhs = parts[idx + 1]
            if rhs not in {"{", "}", ",", "[", "]"}:
                addresses.add(f"provider.{rhs}")
    return addresses


def _must_dependency_graph(module_blocks: Sequence[Block], local_values: Mapping[str, str]) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    for block in module_blocks:
        if (
            block.type not in {"resource", "data", "ephemeral"}
            or len(block.labels) != ADDRESS_PARTS
            or (node := _block_address(block)) is None
        ):
            continue
        edges = graph.setdefault(node, set())
        for ref in _expand_must_locals(set(_must_resource_lexemes(block)), local_values):
            if (
                (target := _extract_address(ref)) is not None
                and target != node
                and not target.startswith(("module.", "action."))
            ):
                edges.add(target)
    return graph


def _must_resource_lexemes(block: Block) -> Iterator[str]:
    for attribute in block.attributes:
        if attribute.name != "provider":
            yield from _must_expression_lexemes(attribute.value, frozenset())
    yield from _must_child_blocks_lexemes(block, frozenset())


def _must_nested_block_lexemes(block: Block, shadowed: frozenset[str]) -> Iterator[str]:
    for attribute in block.attributes:
        yield from _must_expression_lexemes(attribute.value, shadowed)
    yield from _must_child_blocks_lexemes(block, shadowed)


def _must_child_blocks_lexemes(block: Block, shadowed: frozenset[str]) -> Iterator[str]:
    for child in block.blocks:
        if child.type in {"lifecycle", "provisioner", "connection"}:
            continue
        if child.type == "dynamic":
            inner_shadowed = shadowed | _dynamic_iterators(child)
            for attribute in child.attributes:
                if attribute.name == "for_each":
                    yield from _must_expression_lexemes(attribute.value, shadowed)
                elif attribute.name != "iterator":
                    yield from _must_expression_lexemes(attribute.value, inner_shadowed)
            for grandchild in child.blocks:
                yield from _must_nested_block_lexemes(grandchild, inner_shadowed)
        else:
            yield from _must_nested_block_lexemes(child, shadowed)


def _dynamic_iterators(block: Block) -> frozenset[str]:
    names: set[str] = {block.labels[0]} if block.labels else set()
    if (iterator := block.attribute("iterator")) is not None:
        names.update(tokens(iterator.value))
    return frozenset(names)


def _must_expression_lexemes(value: str, shadowed: frozenset[str]) -> Iterator[str]:
    all_shadowed = shadowed | _all_for_loop_vars(value)
    for ref in expression_lexemes(value):
        if ref.split(".", 1)[0] not in all_shadowed:
            yield ref


def _all_for_loop_vars(value: str) -> frozenset[str]:
    names = set(_for_loop_vars(join_dot_tokens(tokens(value))))
    for expression in template_expressions(value):
        names.update(_all_for_loop_vars(expression))
    return frozenset(names)


def _for_loop_vars(parts: Sequence[str]) -> Iterator[str]:
    for idx, part in enumerate(parts):
        if part != "for" or (idx > 0 and parts[idx - 1] == "."):
            continue
        if idx + _FOR_SINGLE_VAR_OFFSET < len(parts) and parts[idx + _FOR_SINGLE_VAR_OFFSET] == "in":
            yield parts[idx + 1]
        elif (
            idx + _FOR_PAIR_VAR_OFFSET < len(parts)
            and parts[idx + _FOR_SINGLE_VAR_OFFSET] == ","
            and parts[idx + _FOR_PAIR_VAR_OFFSET] == "in"
        ):
            yield parts[idx + 1]
            yield parts[idx + 3]


def _expand_must_locals(references: Collection[str], local_values: Mapping[str, str]) -> set[str]:
    pending = list(references)
    expanded = set(references)
    while pending:
        match = _LOCAL_REF.match(pending.pop())
        if match is not None and (value := local_values.get(match.group(1))) is not None:
            added = set(_must_expression_lexemes(value, frozenset())) - expanded
            expanded |= added
            pending.extend(added)
    return expanded


def _block_address(block: Block) -> str | None:
    match block.type:
        case "resource" if len(block.labels) == ADDRESS_PARTS:
            return f"{block.labels[0]}.{block.labels[1]}"
        case "data" if len(block.labels) == ADDRESS_PARTS:
            return f"data.{block.labels[0]}.{block.labels[1]}"
        case "ephemeral" if len(block.labels) == ADDRESS_PARTS:
            return f"ephemeral.{block.labels[0]}.{block.labels[1]}"
        case "action" if len(block.labels) == ADDRESS_PARTS:
            return f"action.{block.labels[0]}.{block.labels[1]}"
        case "module" if len(block.labels) == 1:
            return f"module.{block.labels[0]}"
        case "provider" if len(block.labels) == 1:
            return _provider_block_address(block)
        case "import":
            return _import_target_address(block)
        case _:
            return None


def _import_target_address(block: Block) -> str | None:
    if (to_attr := block.attribute("to")) is None:
        return None
    parts = join_dot_tokens(tokens(to_attr.value))
    return _extract_address(parts[0]) if parts else None


def _provider_block_address(block: Block) -> str:
    if (alias := block.attribute("alias")) is not None and (decoded := literal_string(alias.value)):
        return f"provider.{block.labels[0]}.{decoded}"
    return f"provider.{block.labels[0]}"


def _resource_provider_address(block: Block) -> str | None:
    if block.type == "import":
        if (provider := block.attribute("provider")) is not None and (parts := join_dot_tokens(tokens(provider.value))):
            return f"provider.{parts[0]}"
        return None
    if block.type not in {"resource", "data", "ephemeral", "action"} or len(block.labels) != ADDRESS_PARTS:
        return None
    if (provider := block.attribute("provider")) is not None and (parts := join_dot_tokens(tokens(provider.value))):
        return f"provider.{parts[0]}"
    return f"provider.{block.labels[0].split('_', 1)[0]}"


def _block_lexemes(block: Block) -> Iterator[str]:
    for attribute in block.attributes:
        yield from expression_lexemes(attribute.value)
    for child in block.blocks:
        yield from _block_lexemes(child)


def _extract_address(token: str) -> str | None:
    if (
        token.startswith(("var.", "local.", "path.", "each.", "count.", "self.", "terraform."))
        or (match := _RESOURCE_REF.match(token)) is None
    ):
        return None
    head = match.group(0)
    return head if _ADDRESS.fullmatch(head) else None


def _fix_file(item: _ModuleSource, namespaces: Mapping[str, _SafeNamespace], graphs: _DependencyGraphs) -> str:
    lines = physical_lines(item.source, keepends=True)
    plain_lines = physical_lines(item.source)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    suppressions = suppression_comment_lines(item.source)
    commented_lines = {line for line, _ in comment_locations(item.source)}
    file_tokens = located_tokens(item.source)
    edits: list[TextEdit] = []
    for block in item.blocks:
        if not _is_fixable_object_block(block):
            continue
        edits.extend(
            _resource_edits(
                block,
                source=item.source,
                lines=lines,
                plain_lines=plain_lines,
                offsets=offsets,
                suppressions=suppressions,
                commented_lines=commented_lines,
                file_tokens=file_tokens,
                namespaces=namespaces,
                graphs=graphs,
            )
        )
    if not edits:
        return item.source
    ordered = sorted(set(edits), key=lambda edit: (edit.start, -edit.end))
    if any(a.end > b.start for a, b in pairwise(ordered)):
        return item.source
    fixed = apply_edits(item.source, ordered)
    if not is_balanced(fixed) or comment_texts(fixed) != comment_texts(item.source):
        return item.source
    return fixed


def _resource_edits(
    block: Block,
    *,
    source: str,
    lines: Sequence[str],
    plain_lines: Sequence[str],
    offsets: Sequence[int],
    suppressions: Mapping[int, str],
    commented_lines: set[int],
    file_tokens: Sequence[Token],
    namespaces: Mapping[str, _SafeNamespace],
    graphs: _DependencyGraphs,
) -> list[TextEdit]:
    address = f"{block.labels[0]}.{block.labels[1]}"
    cluster = resource_cluster(block)
    block_edits: list[TextEdit] = []
    referenced_namespaces: list[str] = []
    for target in namespace_value_tokens(block, file_tokens):
        ns = namespaces.get(target.token.text)
        if ns is None or not _can_rewrite_target(
            block,
            address=address,
            cluster=cluster,
            target=target,
            ns=ns,
            plain_lines=plain_lines,
            suppressions=suppressions,
            graphs=graphs,
        ):
            continue
        start = offsets[target.token.line - 1] + target.token.col - 1
        end = start + len(target.token.text)
        if source[start:end] != target.token.text:
            continue
        block_edits.append(TextEdit(start, end, ns.reference))
        referenced_namespaces.append(ns.address)
    if not block_edits:
        return []
    dep_edits = drop_depends_on_entries(
        block,
        targets=set(referenced_namespaces),
        lines=lines,
        plain_lines=plain_lines,
        offsets=offsets,
        commented_lines=commented_lines,
    )
    if dep_edits is None:
        return []
    align_edits = _realign_after_depends_on_removal(
        block,
        dep_edits,
        source=source,
        lines=lines,
        plain_lines=plain_lines,
        offsets=offsets,
        file_tokens=file_tokens,
    )
    if align_edits is None:
        return []
    if (edges := graphs.may.get(address)) is not None:
        edges.update(referenced_namespaces)
    return [*block_edits, *dep_edits, *align_edits]


def _can_rewrite_target(
    block: Block,
    *,
    address: str,
    cluster: str,
    target: NamespaceTarget,
    ns: _SafeNamespace,
    plain_lines: Sequence[str],
    suppressions: Mapping[int, str],
    graphs: _DependencyGraphs,
) -> bool:
    if (
        ns.address == address
        or ns.cluster != cluster
        or any(
            is_suppressed(plain_lines, line_no, _RULE_CODE, comments=suppressions)
            for line_no in (block.line, target.attribute.line, target.token.line)
        )
        or _reaches(graphs.may, ns.address, address)
    ):
        return False
    return not (ns.requires_existing_dep and not _reaches(graphs.must, address, ns.address))


def _realign_after_depends_on_removal(
    block: Block,
    dep_edits: Sequence[TextEdit],
    *,
    source: str,
    lines: Sequence[str],
    plain_lines: Sequence[str],
    offsets: Sequence[int],
    file_tokens: Sequence[Token],
) -> list[TextEdit] | None:
    dep_attr = block.attribute("depends_on")
    if dep_attr is None or len(dep_edits) != 1 or dep_edits[0].replacement:
        return []
    dep_last = attribute_last_line(plain_lines, dep_attr)
    if dep_edits[0].start != offsets[dep_attr.line - 1] or dep_edits[0].end != offsets[dep_last]:
        return []
    group = _adjacent_attribute_group(
        block.attributes,
        dep_attr,
        file_tokens,
        lines=lines,
        plain_lines=plain_lines,
        trailing_comment_ends=_trailing_comment_ends(source),
    )
    if group is None:
        return None
    if not group:
        return []
    max_name = max(len(attr.name) for attr in group)
    edits: list[TextEdit] = []
    for attr in group:
        plain = plain_lines[attr.line - 1]
        after_name = attr.col - 1 + len(attr.name)
        match = _ASSIGN_SPACING.match(plain, after_name)
        if match is None:
            return None
        expected = " " * (max_name - len(attr.name) + 1)
        if match.group(1) != expected:
            line_start = offsets[attr.line - 1]
            edits.append(TextEdit(line_start + match.start(1), line_start + match.end(1), expected))
    return edits


def _trailing_comment_ends(source: str) -> dict[int, int]:
    ends: dict[int, int] = {}
    for (line, _col), text in zip(comment_locations(source), comment_texts(source), strict=True):
        if (newlines := text.count("\n")) > 0:
            ends[line] = max(ends.get(line, line), line + newlines)
    return ends


def _adjacent_attribute_group(
    attributes: Sequence[Attribute],
    removed: Attribute,
    file_tokens: Sequence[Token],
    *,
    lines: Sequence[str],
    plain_lines: Sequence[str],
    trailing_comment_ends: Mapping[int, int],
) -> list[Attribute] | None:
    spans = [_attribute_span(attr, file_tokens, lines, plain_lines, trailing_comment_ends) for attr in attributes]
    removed_index = next((idx for idx, span in enumerate(spans) if span.attribute is removed), None)
    if removed_index is None:
        return []
    before: list[Attribute] = []
    next_start = spans[removed_index].start
    for span in reversed(spans[:removed_index]):
        if span.end + 1 != next_start:
            break
        if span.ambiguous:
            return None
        if not span.alignable:
            break
        before.append(span.attribute)
        next_start = span.start
    after: list[Attribute] = []
    prev_end = spans[removed_index].end
    for span in spans[removed_index + 1 :]:
        if prev_end + 1 != span.start:
            break
        if span.ambiguous:
            return None
        if not span.alignable:
            break
        after.append(span.attribute)
        prev_end = span.end
    return [*reversed(before), *after]


def _attribute_span(
    attribute: Attribute,
    file_tokens: Sequence[Token],
    lines: Sequence[str],
    plain_lines: Sequence[str],
    trailing_comment_ends: Mapping[int, int],
) -> _AttrSpan:
    value_tokens = attribute_value_tokens(attribute, file_tokens)
    code_end = max((tok.line + tok.text.count("\n") for tok in value_tokens), default=attribute.line)
    end_line = code_end
    for _ in range(len(trailing_comment_ends)):
        next_end = trailing_comment_ends.get(end_line, end_line)
        if next_end <= end_line:
            break
        end_line = next_end
    if _has_comment_before_equals(attribute, lines, plain_lines) or not value_tokens:
        return _AttrSpan(attribute, attribute.line, end_line, alignable=False, ambiguous=True)
    has_internal_multiline_comment = any(line in trailing_comment_ends for line in range(attribute.line, code_end))
    is_plain_single_line = code_end == attribute.line and "\n" not in attribute.value and "\r" not in attribute.value
    is_plain_heredoc = (
        len(value_tokens) == 1
        and value_tokens[0].line == attribute.line
        and value_tokens[0].text.startswith("<<")
        and "${" not in value_tokens[0].text
        and "%{" not in value_tokens[0].text
        and not has_internal_multiline_comment
    )
    if is_plain_single_line or is_plain_heredoc:
        return _AttrSpan(attribute, attribute.line, end_line, alignable=True, ambiguous=False)
    is_multiline_collection = (
        code_end > attribute.line
        and value_tokens[0].line == attribute.line
        and not has_internal_multiline_comment
        and all("\n" not in tok.text for tok in value_tokens)
        and _is_single_enclosed_group(value_tokens)
    )
    if is_multiline_collection:
        return _AttrSpan(attribute, attribute.line, end_line, alignable=False, ambiguous=False)
    return _AttrSpan(attribute, attribute.line, end_line, alignable=False, ambiguous=True)


def _is_single_enclosed_group(value_tokens: Sequence[Token]) -> bool:
    if len(value_tokens) < _MIN_ENCLOSED_TOKENS:
        return False
    pairs = {"{": "}", "[": "]", "(": ")"}
    opener = value_tokens[0].text
    if opener not in pairs or value_tokens[-1].text != pairs[opener]:
        return False
    depth = 0
    for idx, tok in enumerate(value_tokens):
        if tok.text in pairs:
            depth += 1
        elif tok.text in pairs.values():
            depth -= 1
        if depth == 0 and idx < len(value_tokens) - 1:
            return False
    return depth == 0


def _has_comment_before_equals(attribute: Attribute, lines: Sequence[str], plain_lines: Sequence[str]) -> bool:
    plain = plain_lines[attribute.line - 1]
    raw = lines[attribute.line - 1]
    before_name = raw[: attribute.col - 1]
    if before_name and not before_name.isspace():
        return True
    after_name = attribute.col - 1 + len(attribute.name)
    match = _ASSIGN_SPACING.match(plain, after_name)
    if match is None:
        return True
    gap = raw[after_name : match.end(1)]
    return bool(gap) and not gap.isspace()


def _reaches(graph: Mapping[str, set[str]], start: str, goal: str) -> bool:
    if start == goal:
        return True
    visited: set[str] = {start}
    stack = list(graph.get(start, ()))
    while stack:
        current = stack.pop()
        if current == goal:
            return True
        if current in visited:
            continue
        visited.add(current)
        stack.extend(graph.get(current, ()))
    return False
