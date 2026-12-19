from __future__ import annotations

import os
from pathlib import Path
import re
from typing import TYPE_CHECKING, Final


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from pydantic import JsonValue


TSCONFIG_JSON: Final = "tsconfig.json"
REFERENCE_RULE: Final = (
    "unless that tsconfig.json is solution-style, with `files: []` and no `include`, the referenced project "
    "needs `composite: true` and must emit"
)
_TSCONFIG_NAME: Final = re.compile(r"tsconfig(?:\.[\w.-]+)?\.json")


def is_tsconfig_name(name: str) -> bool:
    return _TSCONFIG_NAME.fullmatch(name) is not None


def read(paths: Iterable[Path]) -> dict[Path, dict[str, JsonValue]]:
    return {
        path: document for path in paths if is_tsconfig_name(path.name) and isinstance(document := _jsonc(path), dict)
    }


def inheritance(path: Path, document: Mapping[str, JsonValue]) -> Iterator[Path | str]:
    value = document.get("extends")
    for item in value if isinstance(value, list) else [value]:
        if not isinstance(item, str):
            continue
        if item.startswith("."):
            target = normalized(path.parent / item)
            yield target if target.suffix == ".json" else target.parent / f"{target.name}.json"
        else:
            yield item


def parents(path: Path, document: Mapping[str, JsonValue]) -> Iterator[Path]:
    return (target for target in inheritance(path, document) if isinstance(target, Path))


def with_local_parents(documents: Mapping[Path, dict[str, JsonValue]], root: Path) -> dict[Path, dict[str, JsonValue]]:
    all_documents = dict(documents)
    pending = list(documents)
    seen = set(documents)
    while pending:
        path = pending.pop()
        for parent in parents(path, all_documents[path]):
            if parent in seen:
                continue
            seen.add(parent)
            try:
                parent.resolve().relative_to(root)
            except OSError, ValueError:
                continue
            if isinstance(document := _jsonc(parent), dict):
                all_documents[parent] = document
                pending.append(parent)
    return all_documents


def is_project(document: Mapping[str, JsonValue]) -> bool:
    return not {"include", "files"}.isdisjoint(document.keys())


def unreferenced_projects(documents: Mapping[Path, Mapping[str, JsonValue]]) -> Iterator[Path]:
    extended = {target for path, document in documents.items() for target in parents(path, document)}
    reached = _referenced(documents)
    return (
        path
        for path, document in documents.items()
        if path not in extended and path not in reached and _is_separate_project(path, document)
    )


def can_reference(owner: Mapping[str, JsonValue], project: Mapping[str, JsonValue]) -> bool:
    if owner.get("files") == [] and "include" not in owner:
        return True
    options = project.get("compilerOptions")
    return isinstance(options, dict) and options.get("composite") is True and options.get("noEmit") is not True


def normalized(path: Path) -> Path:
    return Path(os.path.normpath(path))


def _referenced(documents: Mapping[Path, Mapping[str, JsonValue]]) -> frozenset[Path]:
    pending = [path for path in documents if path.name == TSCONFIG_JSON]
    reached: set[Path] = set()
    while pending:
        owner = pending.pop()
        references = documents.get(owner, {}).get("references")
        for reference in references if isinstance(references, list) else []:
            target = reference.get("path") if isinstance(reference, dict) else None
            if not isinstance(target, str):
                continue
            resolved = normalized(owner.parent / target)
            resolved = resolved if resolved.suffix == ".json" else resolved / TSCONFIG_JSON
            if resolved not in reached:
                reached.add(resolved)
                pending.append(resolved)
    return frozenset(reached)


def _is_separate_project(path: Path, document: Mapping[str, JsonValue]) -> bool:
    return (
        path.name != TSCONFIG_JSON
        and is_project(document)
        and not any(target.name == TSCONFIG_JSON for target in parents(path, document))
    )


def _jsonc(path: Path) -> JsonValue | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return None
    from sarj_standards.libs.json_boundary import parse_jsonc  # ruff: ignore[import-outside-top-level] -- keep path-name helpers free of pydantic JSON boundary imports.

    try:
        return parse_jsonc(text)
    except ValueError, RecursionError:
        return None
