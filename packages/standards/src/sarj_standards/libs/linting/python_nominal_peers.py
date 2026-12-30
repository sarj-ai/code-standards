import ast
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed read-only Git queries for PR peer routing.
from typing import TYPE_CHECKING, Final

from repo_standards.pull_request import is_test_path

from sarj_standards.libs.filesystem import is_link_like, read_prefix


if TYPE_CHECKING:
    from sarj_standards.libs.linting.policy import Policy


_MAX_SOURCE_BYTES: Final = 2 * 1024 * 1024
_MIN_NEW_TYPE_ARGS: Final = 2
_MIN_SHARED_ROLE_TOKENS: Final = 2
_NOMINAL_CARRIERS: Final = frozenset({"UUID", "int", "str"})
_FORMAT_VALIDATORS: Final = frozenset({"AfterValidator", "BeforeValidator", "PlainValidator", "WrapValidator"})
_EXCLUDED_DIR_NAMES: Final = frozenset({"fakes", "fixtures", "scripts"})
_CAMEL_FIRST: Final = re.compile(r"(.)([A-Z][a-z]+)")
_CAMEL_SECOND: Final = re.compile(r"([a-z0-9])([A-Z])")
_NEW_TYPE_PREFILTER: Final = (b"NewType", b"Annotated")


@dataclass(frozen=True, slots=True)
class _NominalDeclaration:
    name: str
    field_key: str
    carrier: str
    validated: bool


@dataclass(frozen=True, slots=True)
class _RoleUse:
    slot: str
    type_name: str


@dataclass(frozen=True, slots=True)
class _AnnotatedSlot:
    name: str
    annotation: ast.expr


@dataclass(frozen=True, slots=True)
class _ChangedPythonFile:
    current_rel: str | None
    base_rel: str | None


@dataclass(frozen=True, slots=True)
class _FileTriggers:
    declarations: frozenset[_NominalDeclaration]
    shared_role_uses: frozenset[_RoleUse]


_EMPTY_DECLARATIONS: Final[frozenset[_NominalDeclaration]] = frozenset()
_EMPTY_USES: Final[frozenset[_RoleUse]] = frozenset()
_EMPTY_TRIGGERS: Final = _FileTriggers(_EMPTY_DECLARATIONS, _EMPTY_USES)


def nominal_peers(
    policy: Policy,
    changed_names: Sequence[str],
    selected_files: Sequence[str],
    *,
    base: str,
    git_environment: Mapping[str, str],
) -> tuple[str, ...]:
    if not any(name.endswith(".py") for name in changed_names):
        return ()
    if (git := shutil.which("git")) is None:
        msg = "git is required for pull-request change scoping"
        raise OSError(msg)
    root = policy.root.resolve()
    changed_python = _changed_python_entries(git, root, policy, base, git_environment)
    if not changed_python:
        return ()
    merge_base = _resolve_merge_base(git, root, base, git_environment)
    target_fields = _changed_target_fields(git, root, policy, changed_python, merge_base, git_environment)
    if not target_fields:
        return ()
    return _matching_peer_files(git, root, policy, selected_files, target_fields, git_environment)


def _changed_python_entries(
    git: str,
    root: Path,
    policy: Policy,
    base: str,
    git_environment: Mapping[str, str],
) -> tuple[_ChangedPythonFile, ...]:
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git status diff over Python files.
        (git, "diff", "--name-status", "--diff-filter=ACDMRT", "-z", f"{base}...HEAD", "--", "*.py"),
        cwd=root,
        capture_output=True,
        env=dict(git_environment),
        check=True,
    )
    tokens = [part.decode("utf-8", errors="surrogateescape") for part in completed.stdout.split(b"\0") if part]
    return _parse_name_status_entries(root, policy, tokens)


def _parse_name_status_entries(root: Path, policy: Policy, tokens: Sequence[str]) -> tuple[_ChangedPythonFile, ...]:
    stream = iter(tokens)
    return tuple(entry for status in stream if (entry := _parse_status_entry(root, policy, status, stream)) is not None)


def _parse_status_entry(
    root: Path,
    policy: Policy,
    status: str,
    stream: Iterator[str],
) -> _ChangedPythonFile | None:
    if status.startswith(("R", "C")):
        old_raw = next(stream, None)
        new_raw = next(stream, None)
        if old_raw is None or new_raw is None:
            return None
        base_rel = _eligible_python_rel(root, policy, old_raw) if status.startswith("R") else None
        current_rel = _eligible_python_rel(root, policy, new_raw)
    else:
        if (path_raw := next(stream, None)) is None:
            return None
        eligible = _eligible_python_rel(root, policy, path_raw)
        current_rel = None if status == "D" else eligible
        base_rel = None if status == "A" else eligible
    if current_rel is None and base_rel is None:
        return None
    return _ChangedPythonFile(current_rel=current_rel, base_rel=base_rel)


def _eligible_python_rel(root: Path, policy: Policy, raw: str) -> str | None:
    if not raw.endswith(".py"):
        return None
    relative = _safe_relative_path(root, raw)
    if relative is None or _is_excluded_python_path(relative):
        return None
    return relative if policy.allows_path(root / relative) else None


def _resolve_merge_base(git: str, root: Path, base: str, git_environment: Mapping[str, str]) -> str:
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git merge-base query.
        (git, "merge-base", base, "HEAD"),
        cwd=root,
        capture_output=True,
        env=dict(git_environment),
        check=False,
    )
    if completed.returncode == 0 and (resolved := completed.stdout.decode("utf-8", errors="ignore").strip()):
        return resolved
    return base


def _changed_target_fields(  # ruff: ignore[too-many-positional-parameters] -- internal helper grouping PR diff inputs.
    git: str,
    root: Path,
    policy: Policy,
    changed_python: Sequence[_ChangedPythonFile],
    merge_base: str,
    git_environment: Mapping[str, str],
) -> frozenset[str]:
    changed_declarations: set[_NominalDeclaration] = set()
    current_nominal_names: set[str] = set()
    changed_uses: set[_RoleUse] = set()
    for entry in changed_python:
        current_source = _read_current_source(root, entry.current_rel)
        base_source = _read_git_blob(git, root, merge_base, entry.base_rel, git_environment) if entry.base_rel else b""
        current = _extract_triggers(current_source)
        previous = _extract_triggers(base_source)
        changed_declarations.update(current.declarations ^ previous.declarations)
        current_nominal_names.update(decl.name for decl in current.declarations)
        changed_uses.update(current.shared_role_uses ^ previous.shared_role_uses)
    fields = _expand_field_names(decl.field_key for decl in changed_declarations)
    if not changed_uses:
        return frozenset(fields)
    unresolved = frozenset(use.type_name for use in changed_uses if use.type_name not in current_nominal_names)
    confirmed = current_nominal_names | _confirmed_repo_nominals(git, root, policy, unresolved, git_environment)
    fields.update(_expand_field_names(use.slot for use in changed_uses if use.type_name in confirmed))
    return frozenset(fields)


def _read_current_source(root: Path, relative: str | None) -> bytes:
    if relative is None:
        return b""
    current_path = root / relative
    if not current_path.is_file() or is_link_like(current_path):
        return b""
    return read_prefix(current_path, _MAX_SOURCE_BYTES)


def _read_git_blob(git: str, root: Path, revision: str, relative: str, git_environment: Mapping[str, str]) -> bytes:
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git blob read.
        (git, "show", "--no-textconv", f"{revision}:{relative}"),
        cwd=root,
        capture_output=True,
        env=dict(git_environment),
        check=False,
    )
    if completed.returncode != 0:
        return b""
    return completed.stdout[:_MAX_SOURCE_BYTES]


def _extract_triggers(source: bytes) -> _FileTriggers:
    if not source:
        return _EMPTY_TRIGGERS
    try:
        tree = ast.parse(source)
    except SyntaxError, ValueError:
        return _EMPTY_TRIGGERS
    declarations = (
        _declared_nominals(tree) if any(token in source for token in _NEW_TYPE_PREFILTER) else _EMPTY_DECLARATIONS
    )
    return _FileTriggers(declarations=declarations, shared_role_uses=_shared_role_uses(tree))


def _declared_nominals(tree: ast.Module) -> frozenset[_NominalDeclaration]:
    found: set[_NominalDeclaration] = set()
    for statement in tree.body:
        declaration = _new_type_declaration(statement) or _validated_alias_declaration(statement)
        if declaration is not None and not declaration.name.startswith("_"):
            found.add(declaration)
    return frozenset(found)


def _new_type_declaration(statement: ast.stmt) -> _NominalDeclaration | None:
    match statement:
        case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as value):
            pass
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as value):
            pass
        case _:
            return None
    if _tail(value.func) != "NewType" or len(value.args) < _MIN_NEW_TYPE_ARGS:
        return None
    declared = value.args[0]
    carrier = _tail(value.args[1])
    if isinstance(declared, ast.Constant) and declared.value == name and carrier in _NOMINAL_CARRIERS:
        return _NominalDeclaration(name=name, field_key=_field_key(name), carrier=carrier, validated=False)
    return None


def _validated_alias_declaration(statement: ast.stmt) -> _NominalDeclaration | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=value)
            | ast.TypeAlias(name=ast.Name(id=name), value=value, type_params=[])
        ):
            pass
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=ast.expr() as value) if (
            _tail(annotation) == "TypeAlias"
        ):
            pass
        case _:
            return None
    match value:
        case ast.Subscript(value=origin, slice=ast.Tuple(elts=[base, *metadata])) if _tail(origin) == "Annotated":
            carrier = _tail(base)
        case _:
            return None
    if carrier not in _NOMINAL_CARRIERS or not any(_format_metadata(item) for item in metadata):
        return None
    return _NominalDeclaration(name=name, field_key=_field_key(name), carrier=carrier, validated=True)


def _format_metadata(item: ast.expr) -> bool:
    return isinstance(item, ast.Call) and (
        _tail(item.func) in _FORMAT_VALIDATORS or any(keyword.arg == "pattern" for keyword in item.keywords)
    )


def _shared_role_uses(tree: ast.Module) -> frozenset[_RoleUse]:
    found: set[_RoleUse] = set()
    for node in ast.walk(tree):
        slot = _annotated_slot(node)
        if slot is None or slot.name.startswith("_") or "_" not in slot.name:
            continue
        type_name = _single_nominal_annotation(slot.annotation)
        if type_name is None or not type_name[:1].isupper() or type_name.startswith("_"):
            continue
        type_key = _field_key(type_name)
        if type_key != slot.name and _shared_role(slot.name, type_key):
            found.add(_RoleUse(slot=slot.name, type_name=type_name))
    return frozenset(found)


def _annotated_slot(node: ast.AST) -> _AnnotatedSlot | None:
    match node:
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation):
            return _AnnotatedSlot(name=name, annotation=annotation)
        case ast.arg(arg=name, annotation=ast.expr() as annotation):
            return _AnnotatedSlot(name=name, annotation=annotation)
        case _:
            return None


def _single_nominal_annotation(annotation: ast.expr) -> str | None:
    members = [member for member in _bit_or_members(annotation) if not _is_none_expr(member)]
    if len(members) != 1 or not isinstance(members[0], ast.Name | ast.Attribute):
        return None
    return _tail(members[0])


def _bit_or_members(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return [*_bit_or_members(node.left), *_bit_or_members(node.right)]
    return [node]


def _is_none_expr(node: ast.expr) -> bool:
    return (isinstance(node, ast.Constant) and node.value is None) or (isinstance(node, ast.Name) and node.id == "None")


def _confirmed_repo_nominals(
    git: str,
    root: Path,
    policy: Policy,
    type_names: frozenset[str],
    git_environment: Mapping[str, str],
) -> set[str]:
    if not type_names:
        return set()
    confirmed: set[str] = set()
    for raw in _git_grep_python(git, root, sorted(type_names), git_environment):
        if (relative := _eligible_python_rel(root, policy, raw)) is None:
            continue
        full = root / relative
        if not full.is_file():
            continue
        confirmed.update(_file_declared_nominal_names(full) & type_names)
        if confirmed == type_names:
            break
    return confirmed


def _file_declared_nominal_names(path: Path) -> frozenset[str]:
    source = read_prefix(path, _MAX_SOURCE_BYTES)
    if not any(token in source for token in _NEW_TYPE_PREFILTER):
        return frozenset()
    try:
        tree = ast.parse(source)
    except SyntaxError, ValueError:
        return frozenset()
    return frozenset(decl.name for decl in _declared_nominals(tree))


def _matching_peer_files(  # ruff: ignore[too-many-positional-parameters] -- internal helper grouping peer filter inputs.
    git: str,
    root: Path,
    policy: Policy,
    selected_files: Sequence[str],
    target_fields: frozenset[str],
    git_environment: Mapping[str, str],
) -> tuple[str, ...]:
    from sarj_standards.libs.linting import runner  # ruff: ignore[import-outside-top-level] -- only PR checks need source routing.

    candidates = _git_grep_python(git, root, sorted(target_fields), git_environment)
    if not candidates:
        return ()
    changed = frozenset(selected_files)
    slot_pattern = _ascii_slot_pattern(target_fields)
    peers: list[str] = []
    for raw in candidates:
        if (relative := _eligible_python_rel(root, policy, raw)) is None:
            continue
        full = root / relative
        full_str = str(full)
        if full_str in changed or not full.is_file() or not runner.accepts_hook_path(full, root=root):
            continue
        if _has_typed_slot(read_prefix(full, _MAX_SOURCE_BYTES), slot_pattern, target_fields):
            peers.append(full_str)
    return tuple(dict.fromkeys(peers))


def _ascii_slot_pattern(target_fields: frozenset[str]) -> re.Pattern[bytes] | None:
    if not all(name.isascii() for name in target_fields):
        return None
    return re.compile(
        rb"\b(?:" + b"|".join(re.escape(name.encode("ascii")) for name in sorted(target_fields)) + rb")\s*:"
    )


def _has_typed_slot(source: bytes, slot_pattern: re.Pattern[bytes] | None, target_fields: frozenset[str]) -> bool:
    if slot_pattern is not None and not slot_pattern.search(source):
        return False
    try:
        tree = ast.parse(source)
    except SyntaxError, ValueError:
        return True
    for node in ast.walk(tree):
        slot = _annotated_slot(node)
        if slot is not None and slot.name in target_fields:
            return True
    return False


def _git_grep_python(git: str, root: Path, terms: Sequence[str], git_environment: Mapping[str, str]) -> tuple[str, ...]:
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed Git search over committed Python.
        (git, "grep", "-lzF", "-f", "-", "HEAD", "--", "*.py"),
        input=b"\n".join(term.encode("utf-8") for term in terms),
        cwd=root,
        capture_output=True,
        env=dict(git_environment),
        check=False,
    )
    if completed.returncode == 1:
        return ()
    completed.check_returncode()
    return tuple(os.fsdecode(raw.removeprefix(b"HEAD:")) for raw in completed.stdout.split(b"\0") if raw)


def _expand_field_names(names: Iterable[str]) -> set[str]:
    expanded: set[str] = set()
    for name in names:
        expanded.add(name)
        if name.endswith("_id"):
            expanded.add(f"{name}s")
    return expanded


def _field_key(type_name: str) -> str:
    return _CAMEL_SECOND.sub(r"\1_\2", _CAMEL_FIRST.sub(r"\1_\2", type_name)).lower()


def _shared_role(field_name: str, type_key: str) -> bool:
    suffix = field_name.split("_")[-_MIN_SHARED_ROLE_TOKENS:]
    return len(suffix) == _MIN_SHARED_ROLE_TOKENS and type_key.split("_")[-_MIN_SHARED_ROLE_TOKENS:] == suffix


def _tail(node: ast.expr | None) -> str | None:
    match node:
        case ast.Name(id=name):
            return name
        case ast.Attribute(attr=name):
            return name
        case None | _:
            return None


def _is_excluded_python_path(relative: str) -> bool:
    return is_test_path(relative) or not _EXCLUDED_DIR_NAMES.isdisjoint(Path(relative).parts)


def _safe_relative_path(root: Path, raw: str) -> str | None:
    if not raw:
        return None
    supplied = Path(raw)
    lexical = Path(
        os.path.abspath(  # ruff: ignore[os-path-abspath] -- preserve lexical symlink components before resolve.
            supplied if supplied.is_absolute() else root / supplied
        )
    )
    try:
        relative = lexical.relative_to(root)
    except ValueError:
        return None
    cursor = root
    if any(is_link_like(cursor := cursor / part) for part in relative.parts) or not lexical.resolve().is_relative_to(
        root
    ):
        return None
    return relative.as_posix()
