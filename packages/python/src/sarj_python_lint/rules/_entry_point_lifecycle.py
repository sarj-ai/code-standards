from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
import re
import tomllib
from typing import TYPE_CHECKING

from sarj_python_lint.json_boundary import is_object_mapping
from sarj_python_lint.rules._ast_names import is_main_guard
from sarj_python_lint.rules._paths import checkout_root, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


LIFECYCLE_MODES = frozenset({"__run_by__", "__permanent__", "__retire_by__"})
_DECLARATION_NAMES = LIFECYCLE_MODES | {"__remove_when__"}
_PYTHON_SHEBANG = re.compile(r"#!.*\b(?:python|uv run\b)")


@dataclass(frozen=True, slots=True)
class Declaration:
    line: int
    value: str | None


@dataclass(frozen=True, slots=True)
class EntryPoint:
    line: int
    root: Path | None
    module: str | None
    declarations: Mapping[str, list[Declaration]]


def entry_point(context: PythonFileContext) -> EntryPoint | None:
    path = context.path
    if path.suffix != ".py" or is_test_path(path) or is_test_support_path(path) or context.tree is None:
        return None
    tree = context.tree
    line = (
        1
        if path.name == "__main__.py"
        else next(
            (node.lineno for node in tree.body if isinstance(node, ast.If) and is_main_guard(node.test)),
            1 if _is_unguarded_script(context.source, tree) else None,
        )
    )
    if line is None or context.generated or _is_test_launcher(context):
        return None
    absolute = path.resolve()
    root = checkout_root(absolute, max_ancestors=40)
    manifest = _nearest_manifest(absolute, root)
    base = manifest.parent if manifest is not None else root
    module = _module_name(absolute, base) if base is not None else None
    if manifest is not None and module is not None and _is_console_target(manifest, module):
        return None
    return EntryPoint(line, root, module, _declarations(tree))


def retirement_date(value: str) -> date | None:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _is_unguarded_script(source: str, tree: ast.Module) -> bool:
    return _PYTHON_SHEBANG.match(source) is not None and any(
        isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) for node in tree.body
    )


def _is_test_launcher(context: PythonFileContext) -> bool:
    return context.path.stem.endswith("_tests") and any(
        context.imports.resolved_qualified_name(call.func) == "pytest.main" for call in context.nodes(ast.Call)
    )


def _declarations(tree: ast.Module) -> dict[str, list[Declaration]]:
    declarations: defaultdict[str, list[Declaration]] = defaultdict(list)
    for node in tree.body:
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=value)
            ) if name in _DECLARATION_NAMES:
                literal = value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None
                declarations[name].append(Declaration(node.lineno, literal))
            case _:
                pass
    return dict(declarations)


def _nearest_manifest(path: Path, root: Path | None) -> Path | None:
    for directory in path.parents:
        manifest = directory / "pyproject.toml"
        if manifest.is_file():
            return manifest
        if directory == root:
            break
    return None


def _module_name(path: Path, base: Path) -> str | None:
    relative = path.with_suffix("").relative_to(base)
    parts = relative.parts[1:] if relative.parts[0] == "src" else relative.parts
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts and all(part.isidentifier() for part in parts) else None


def _is_console_target(manifest: Path, module: str) -> bool:
    try:
        with manifest.open("rb") as stream:
            project: object = tomllib.load(stream).get("project")
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return False
    if not is_object_mapping(project):
        return False
    for key in ("scripts", "gui-scripts"):
        scripts = project.get(key)
        if is_object_mapping(scripts) and any(
            isinstance(target, str) and target.partition(":")[0].strip() == module for target in scripts.values()
        ):
            return True
    return False
