from dataclasses import dataclass
from pathlib import Path
import shlex
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- only its exception types are used.
from typing import TYPE_CHECKING, Final

from sarj_standards.libs.adoption import manifest, packagemanager
from sarj_standards.libs.adoption.lifecycle import TYPESCRIPT_CAPABILITY
from sarj_standards.libs.diagnostics import baseline

from . import (
    devops_source,
    embedded_shell,
    external,
    oxfmt,
    oxlint,
    python_environments,
    runner,
    security_tools,
    shell_format,
    terraform_inputs,
)
from .devops_tools import NATIVE_TOOLS_SETUP, NativeToolMissingError, NativeToolVersionError, checked_tool
from .guard_history import undownloaded_history
from .policy import Policy


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from .runner import GroupedPaths


_LISTED_MODULES: Final = 5


@dataclass(frozen=True, slots=True)
class MissingTool:
    name: str
    place: str
    setup: str


def missing_tools(
    root: Path,
    files: Sequence[str] | None,
    *,
    trusted: bool,
    typescript: bool,
    python_types: bool = True,
    removes_unused: bool = False,
) -> tuple[MissingTool, ...]:
    root = root.resolve()
    adopted = manifest.load(root)
    policy = Policy.from_manifest(root, adopted)
    capabilities = frozenset(manifest.ALL_CAPABILITIES) if adopted is None else frozenset(adopted.enabled_capabilities)
    if files is None:
        files = [str(root / path) for path in (adopted.verify_paths if adopted is not None else (".",))]
    project_mode = any(Path(path).is_dir() for path in files)
    grouped = runner.group_paths(files, policy=policy)
    missing: list[MissingTool] = []
    if trusted and typescript and TYPESCRIPT_CAPABILITY in capabilities:
        missing.extend(_node_tools(root, grouped, files, policy=policy))
    missing.extend(_native_tools(root, grouped, capabilities, policy=policy, trusted=trusted))
    missing.extend(_security_tools(root, grouped, capabilities))
    if trusted and "terraform" in capabilities:
        missing.extend(_uninitialized_terraform(root, grouped))
    if trusted and python_types and "pyright" in capabilities:
        missing.extend(
            _python_environments(
                root,
                grouped.python,
                policy=policy,
                adopted=adopted,
                project_mode=project_mode,
                removes_unused=removes_unused,
            )
        )
    if (history := undownloaded_history(root, adopted, staged=False)) is not None:
        missing.append(MissingTool("older Terraform file versions", "in this partial Git clone", history.download))
    return tuple(dict.fromkeys(missing))


def missing_tools_text(missing: Sequence[MissingTool]) -> str:
    places: dict[str, list[str]] = {}
    for tool in missing:
        places.setdefault(tool.place, []).append(tool.name)
    listed = "".join(f"  missing {place}: {', '.join(names)}\n" for place, names in places.items())
    setup = "".join(f"  {command}\n" for command in dict.fromkeys(tool.setup for tool in missing))
    return (
        "Not checked: this change needs tools or files that are missing here, so your code was not judged.\n"
        f"{listed}Get them, then run the same command again:\n{setup}"
    )


def _node_tools(root: Path, grouped: GroupedPaths, files: Sequence[str], *, policy: Policy) -> Iterator[MissingTool]:
    commands = oxlint.select_oxlint_commands(root, grouped.typescript).commands
    needed = [(name, command.cwd) for command in commands for name in ("oxlint", "tsgolint")]
    projects = tuple(oxlint.config_directory(command) for command in commands)
    inputs = policy.filter_paths([str(root / path) for path in files])
    needed.extend(("oxfmt", owner) for owner, _paths in oxfmt.selected_owners(inputs, projects, root=root))
    if grouped.css:
        adopted = manifest.load(root)
        needed.append(("stylelint", root if adopted is None else root / adopted.typescript_dest))
    for name, project in needed:
        if external.local_node_binary_argv(name, (name,), project, root) is None:
            yield MissingTool(name, f"in {_relative(project, root)}", _install_command(project, root))


def _install_command(project: Path, root: Path) -> str:
    workspace = packagemanager.workspace_root(project, root)
    client = packagemanager.detect(workspace)
    argv = packagemanager.frozen_install_argv(client, yarn=packagemanager.yarn_variant(workspace))
    return f"(cd {shlex.quote(str(workspace))} && {shlex.join(argv)})"


def _native_tools(
    root: Path, grouped: GroupedPaths, capabilities: frozenset[str], *, policy: Policy, trusted: bool
) -> Iterator[MissingTool]:
    sources = tuple(dict.fromkeys((*grouped.text, *grouped.iac)))
    needed = devops_source.required_tools(root, sources, capabilities, trusted=trusted, policy=policy)
    for name, version in needed.items():
        if _is_absent(name, root, version=version):
            yield _native_tool(name)
    shells = (*grouped.shellcheck, *grouped.unsupported_shell)
    shell_files = frozenset(shells)
    embedded = tuple(path for path in grouped.text if path not in shell_files)
    for name, direct in (
        ("shellcheck", bool(grouped.shellcheck) and external.shellcheck_is_absent(root)),
        ("shfmt", bool(shell_format.selected_sources(root, shells))),
    ):
        if (
            name in capabilities
            and _is_absent(name, root, version=None)
            and (direct or embedded_shell.runs_on_any(name, root=root, paths=embedded))
        ):
            yield _native_tool(name)


def _security_tools(root: Path, grouped: GroupedPaths, capabilities: frozenset[str]) -> Iterator[MissingTool]:
    if capabilities.isdisjoint(security_tools.TOOLS):
        return
    try:
        selected = security_tools.select_inputs(grouped.iac, root=root, capabilities=capabilities)
    except OSError, TypeError, ValueError:
        return
    inputs = {"zizmor": selected.workflows, "checkov": (*selected.terraform, *selected.kubernetes)}
    for name in security_tools.TOOLS:
        if (
            name in capabilities
            and inputs[name]
            and external.security_tool_is_absent(name, root, external.DEFAULT_EXECUTOR)
        ):
            yield MissingTool(name, "on this machine", security_tools.install_command(name))


def _native_tool(name: str) -> MissingTool:
    return MissingTool(name, "on this machine", NATIVE_TOOLS_SETUP)


def _is_absent(name: str, root: Path, *, version: str | None) -> bool:
    try:
        checked_tool(name, root=root, expected_version=version)
    except NativeToolMissingError, NativeToolVersionError:
        return True
    except OSError, ValueError, subprocess.SubprocessError:
        return False
    return False


def _uninitialized_terraform(root: Path, grouped: GroupedPaths) -> Iterator[MissingTool]:
    sources = devops_source.select_sources(root, tuple(dict.fromkeys((*grouped.text, *grouped.iac))))
    for project in sorted({path.parent for path in sources.terraform}):
        if terraform_inputs.may_lack_installed_inputs(project) and devops_source.lacks_terraform_inputs(root, project):
            place = _relative(project, root)
            setup = f"terraform -chdir={shlex.quote(str(project))} init -backend=false"
            yield MissingTool("Terraform providers and modules", f"in {place}", setup)


def _python_environments(
    root: Path,
    files: Sequence[str],
    *,
    policy: Policy,
    adopted: manifest.Manifest | None,
    project_mode: bool,
    removes_unused: bool,
) -> Iterator[MissingTool]:
    try:
        accepted = _accepted_import_paths(root, adopted)
    except OSError, TypeError, ValueError:
        return
    judged = [path for path in files if policy.relative(path) not in accepted]
    for unresolved in python_environments.confirmed_unresolved_imports(
        root, judged, project_mode=project_mode, removes_unused=removes_unused
    ):
        modules = dict.fromkeys(
            module
            for item in policy.filter_diagnostics(unresolved.diagnostics)
            if (module := python_environments.unresolved_module(item)) is not None
        )
        if modules and (setup := python_environments.sync_command(unresolved.environment)) is not None:
            yield MissingTool(
                f"Python packages ({', '.join(tuple(modules)[:_LISTED_MODULES])})",
                f"in {_relative(unresolved.environment.folder, root)}",
                setup,
            )


def _accepted_import_paths(root: Path, adopted: manifest.Manifest | None) -> frozenset[str]:
    if adopted is None or adopted.diagnostic_baseline is None:
        return frozenset()
    selector = f"basedpyright:{python_environments.UNRESOLVED_IMPORT}"
    return baseline.historical_paths(root / adopted.diagnostic_baseline, selectors=frozenset({selector}))


def _relative(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root).as_posix() or "."
