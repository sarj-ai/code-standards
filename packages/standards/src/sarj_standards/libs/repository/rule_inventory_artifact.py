from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, TypedDict, TypeGuard

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.typed_containers import is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Callable


SCHEMA_VERSION: Final = 1
RULE_INVENTORY_PATH: Final = CONFIGS_DIR / "rule-inventory.v1.json"
_REPOSITORY_INVENTORY_PATH: Final = Path("packages/standards/src/sarj_standards/configs/rule-inventory.v1.json")
_RULE_FIELDS: Final = frozenset({"family", "id", "code", "source", "test"})


@dataclass(frozen=True, slots=True)
class InventorySyncResult:
    status: int
    message: str


class RuleInventoryEntry(TypedDict):
    family: str
    id: str
    code: str
    source: str
    test: str


class RuleInventory(TypedDict):
    schemaVersion: int
    rules: list[RuleInventoryEntry]


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return is_object_mapping(value) and all(isinstance(key, str) for key in value)


def validate(value: object) -> RuleInventory:
    if not _is_object(value) or frozenset(value) != frozenset({"schemaVersion", "rules"}):
        msg = "rule inventory must contain exactly schemaVersion and rules"
        raise ValueError(msg)
    if type(value["schemaVersion"]) is not int or value["schemaVersion"] != SCHEMA_VERSION:
        msg = f"unsupported rule inventory schemaVersion: {value['schemaVersion']!r}; expected {SCHEMA_VERSION}"
        raise ValueError(msg)
    raw_rules = value["rules"]
    if not _is_array(raw_rules):
        msg = "rule inventory rules must be an array"
        raise ValueError(msg)

    rules = [_validated_rule(rule, index=index) for index, rule in enumerate(raw_rules, start=1)]
    keys = [(rule["family"], rule["id"]) for rule in rules]
    if keys != sorted(keys):
        msg = "rule inventory entries must be sorted by family and id"
        raise ValueError(msg)
    if len(keys) != len(set(keys)):
        msg = "rule inventory contains duplicate family/id entries"
        raise ValueError(msg)
    return {"schemaVersion": SCHEMA_VERSION, "rules": rules}


def _is_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _validated_rule(value: object, *, index: int) -> RuleInventoryEntry:
    if not _is_object(value) or frozenset(value) != _RULE_FIELDS:
        msg = f"rule inventory entry {index} must contain exactly: {', '.join(sorted(_RULE_FIELDS))}"
        raise ValueError(msg)

    fields: dict[str, str] = {}
    for field in _RULE_FIELDS:
        item = value[field]
        if not isinstance(item, str) or not item:
            msg = f"rule inventory entry {index} has invalid {field}"
            raise ValueError(msg)
        fields[field] = item

    return {
        "family": fields["family"],
        "id": fields["id"],
        "code": fields["code"],
        "source": _relative_repository_path(fields["source"], field="source", index=index),
        "test": _relative_repository_path(fields["test"], field="test", index=index),
    }


def _relative_repository_path(value: str, *, field: str, index: int) -> str:
    path = PurePosixPath(value)
    if not value or "\\" in value or path.is_absolute() or ".." in path.parts or path.as_posix() != value:
        msg = f"rule inventory entry {index} has invalid {field}: {value!r}"
        raise ValueError(msg)
    return value


def load(path: Path = RULE_INVENTORY_PATH) -> RuleInventory:
    try:
        payload: object = parse_unique_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        msg = f"cannot load shipped rule inventory {path}: {exc}"
        raise ValueError(msg) from exc
    return validate(payload)


def build(root: Path) -> RuleInventory:
    from sarj_standards.libs.repository import (  # ruff: ignore[import-outside-top-level] -- source inventory selects the independent oracle rather than stale runtime membership.
        python_rule_descriptors,
        rule_maintenance,
    )

    python_entries = (
        python_rule_descriptors.authoring_inventory(root) if python_rule_descriptors.enabled(root) else None
    )
    return validate(
        {"schemaVersion": SCHEMA_VERSION, "rules": rule_maintenance.inventory(root, python_entries=python_entries)}
    )


def render(root: Path) -> str:
    inventory = build(root)
    lines = ",\n".join(
        json.dumps(rule, ensure_ascii=False, separators=(",", ":"), sort_keys=True) for rule in inventory["rules"]
    )
    return f'{{"rules":[\n{lines}\n],"schemaVersion":{inventory["schemaVersion"]}}}\n'


def sync(root: Path, *, check: bool, writer: Callable[[Path, str], None] | None = None) -> InventorySyncResult:
    from sarj_standards.libs.adoption import transaction  # ruff: ignore[import-outside-top-level] -- load sarj_standards.libs.adoption only when this selected operation executes.
    from sarj_standards.libs.repository import python_rule_descriptors  # ruff: ignore[import-outside-top-level] -- descriptor qualification precedes runtime registry inventory.

    repository = root.resolve()
    if check or writer is not None:
        return _synchronize(repository, check=check, writer=writer)
    paths = (repository / _REPOSITORY_INVENTORY_PATH,)
    if python_rule_descriptors.enabled(repository):
        paths = (*paths, repository / python_rule_descriptors.DESCRIPTOR_PATH)
    mutation = transaction.FileTransaction.capture(repository, paths, mode=transaction.CaptureMode.EXPLICIT)
    try:
        return _synchronize(repository, check=False, writer=mutation.write_text)
    except BaseException:
        rollback = mutation.rollback()
        if not rollback.ok:
            msg = rollback.render() or "rule inventory rollback was incomplete"
            raise RuntimeError(msg) from None
        raise


def _synchronize(root: Path, *, check: bool, writer: Callable[[Path, str], None] | None) -> InventorySyncResult:
    from sarj_standards.libs.adoption import transaction  # ruff: ignore[import-outside-top-level] -- direct sync callers retain atomic writes.
    from sarj_standards.libs.repository import python_rule_descriptors  # ruff: ignore[import-outside-top-level] -- descriptor source checks must run before public registry inventory.

    descriptors = python_rule_descriptors.sync(root, check=check, writer=writer)
    if descriptors.status != 0:
        return InventorySyncResult(descriptors.status, descriptors.message)
    destination = root / _REPOSITORY_INVENTORY_PATH
    expected = render(root)
    try:
        current = destination.read_text(encoding="utf-8")
    except FileNotFoundError:
        current = ""

    if current == expected:
        return InventorySyncResult(0, "ok: rule-inventory.v1.json matches live registries")
    if check:
        return InventorySyncResult(
            1,
            "drift: rule-inventory.v1.json differs from live registries; run `code-standards maintain rules sync`",
        )
    if writer is None:
        transaction.atomic_write_text(root, destination, expected)
    else:
        writer(destination, expected)
    return InventorySyncResult(0, "updated: rule-inventory.v1.json")
