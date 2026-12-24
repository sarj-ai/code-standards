from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
import sys
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.interpreter_argv import (
    UnprovableCommandError,
    classify_interpreter,
    is_python_executable,
    unwrap_command,
)

from sarj_standards.libs.linting.devops_programs import (
    WORKFLOW_EXPRESSION_RE,
    ExecutionBlock,
    ProgramProjectionError,
    _nodes,  # pyright: ignore[reportPrivateUsage] -- Share the shfmt projection boundary.
    _word,  # pyright: ignore[reportPrivateUsage] -- Share the interpreter argv projection.
    execution_blocks,
)
from sarj_standards.libs.linting.read_tracking import record_read
from sarj_standards.libs.linting.shell_ast import ShellSyntaxError, parse_shell
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from pydantic import JsonValue
    from sarj_python_lint.interpreter_argv import PythonScript


_MAX_SOURCE = 1024 * 1024
_SHELLS = frozenset({"bash", "sh", "dash", "shell"})
_SUPPRESSION = re.compile(r"^\s*sarj-noqa\s*:\s*(?P<codes>SARJ\d+(?:\s*,\s*SARJ\d+)*)\s+[-–—]{1,2}\s+\S", re.IGNORECASE)
_DYNAMIC_PREFIX = "${dynamic}/"
_EXECUTABLE_PATH = re.compile(r"(?:/(?:usr/)?bin/|/usr/local/bin/)?python(?:3(?:\.\d+)?)?\Z")
_SCRIPT = """from pathlib import Path
import typer


def main(stack: str, ref: str, github_output: Path | None = None) -> None:
    write_environment(stack, ref, github_output)


if __name__ == "__main__":
    typer.run(main)
"""
_WORKFLOW = """jobs:
  resolve:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - run: python3 scripts/resolve_environment.py --stack dev --ref main
"""
_EXAMPLE_PATH = ".github/workflows/release.yml"
_EXAMPLE_FILES: Final[Mapping[str, str]] = {
    ".sarj-standards.toml": "# Repository root for the checked launch.\n",
    "scripts/resolve_environment.py": _SCRIPT,
}


@dataclass(frozen=True, slots=True)
class _ShellCall:
    line: int
    words: tuple[str, ...]
    stdin: bool


@dataclass(frozen=True, slots=True)
class _BlockPaths:
    root: Path
    caller: Path
    directory: str | None


@final
class NoBarePythonScriptLaunch(Rule):
    id = "no-bare-python-script-launch"
    documentation = RuleMeta(
        code="SARJ324",
        default_level=DefaultLevel.WARNING,
        summary="Run first-party Python scripts through their declared environment.",
        rationale=(
            "A bare interpreter can bypass the script's pinned dependencies and force command parsers and "
            "data models back into the standard library. The launch should select the declared environment."
        ),
        remediation=(
            "Use uv run from the project, or put dependencies in an inline # /// script block and use "
            "uv run --script. Declare CLI arguments with Typer after the launch supplies the dependency."
        ),
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.SHELL, Language.CONFIG}),
        file_patterns=(
            "**/*.sh",
            "**/*.bash",
            "**/Makefile",
            "**/GNUmakefile",
            "**/makefile",
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
            "**/action.yml",
            "**/action.yaml",
            "**/mise.toml",
            "**/.mise.toml",
        ),
        limitations=(
            (
                "Requires a resolvable first-party Python file, an argument or input stream, or an import "
                "outside the standard library and the script's directory. Command forwarding after --, "
                "interpreter source and module modes, and unproven paths abstain."
            ),
            (
                "Stdlib-only launchers on provisioning hosts may run outside any project toolchain. "
                "Abstains on standalone shell scripts that operate system services or provisioning state "
                "and on isolated launchers that forward the caller's whole argument vector."
            ),
            (
                "Checks simple POSIX commands in shell, Make, mise and Actions. Computed workflow directories, "
                "dynamic command names, sourced code and commands after a directory change are outside the analysis."
            ),
            (
                "A parent shell can already supply the intended environment. Cache-key probes may need to "
                "inspect that exact interpreter, and CI selection bootstraps may precede toolchain installation."
            ),
        ),
        examples={
            "bare-resolver": RuleExample(
                title="The release workflow launches the resolver without its environment",
                outcome=ExpectedOutcome.MATCH,
                files={**_EXAMPLE_FILES, _EXAMPLE_PATH: _WORKFLOW},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "script-environment": RuleExample(
                title="The release workflow selects the resolver's script dependencies",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    **_EXAMPLE_FILES,
                    _EXAMPLE_PATH: _WORKFLOW.replace("python3", "uv run --script"),
                    "scripts/resolve_environment.py": '# /// script\n# dependencies = ["typer"]\n# ///\n' + _SCRIPT,
                },
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if "python" not in source or ".py" not in source:
            return []
        path = path.absolute()
        if (root := _repository_root(path)) is None:
            return []
        try:
            blocks = _blocks(path, root, source)
        except ProgramProjectionError:
            return []
        findings = [
            finding for block in blocks for finding in _block_findings(path, root, block, self.documentation.code)
        ]
        return list(dict.fromkeys(findings))


def _repository_root(path: Path) -> Path | None:
    for directory in path.parents:
        for marker in (directory / ".sarj-standards.toml", directory / ".git"):
            record_read(marker)
            if marker.is_file() or marker.is_dir():
                return directory.resolve()
    return None


def _blocks(path: Path, root: Path, source: str) -> list[ExecutionBlock]:
    if path.suffix.casefold() in {".sh", ".bash"}:
        if source.startswith(("#!/bin/fish", "#!/usr/bin/env fish")):
            return []
        return [ExecutionBlock(1, source, context="script", interpreter="bash")]
    return execution_blocks(path.resolve().relative_to(root).as_posix(), source)


def _block_findings(path: Path, root: Path, block: ExecutionBlock, code: str) -> Iterator[Finding]:
    if (tree := _shell_block(block)) is None:
        return
    try:
        calls = list(_shell_calls(tree))
    except ProgramProjectionError:
        return
    directory_change = min(
        (call.line for call in calls if call.words and call.words[0] in {"cd", "pushd", "popd"}),
        default=sys.maxsize,
    )
    paths = _BlockPaths(root, path, block.working_directory)
    provisioning = _provisioning_block(block, calls)
    suppressed = _suppressed_lines(tree, code)
    functions = _python_functions(tree)
    for call in calls:
        if (
            call.line >= directory_change
            or call.line in suppressed
            or (script := _bare_script(call.words, functions)) is None
        ):
            continue
        if (target := _resolve_script(script.path, paths)) is None:
            continue
        reason = _launch_reason(call, script, target, provisioning=provisioning)
        if reason is not None:
            offset = block.source_line or block.line
            relative = target.relative_to(root).as_posix()
            yield Finding(
                path,
                offset + call.line - 1,
                code,
                f"Launch `{relative}` through its declared environment because it {reason}. "
                "Use `uv run` in the project or declare inline dependencies and use `uv run --script`.",
            )


def _shell_block(block: ExecutionBlock) -> Mapping[str, JsonValue] | None:
    if block.argv or "python" not in block.source or ".py" not in block.source:
        return None
    shell = (block.runtime_shell or block.interpreter).split(maxsplit=1)
    if not shell or (executable := PurePosixPath(shell[0]).name) not in _SHELLS:
        return None
    dialect = "posix" if executable in {"sh", "dash"} else "bash"
    try:
        return parse_shell(WORKFLOW_EXPRESSION_RE.sub("workflow_expression", block.source), dialect=dialect)
    except ShellSyntaxError:
        return None


def _shell_calls(node: JsonValue | Mapping[str, JsonValue], *, stdin: bool = False) -> Iterator[_ShellCall]:
    match node:
        case {"Type": "BinaryCmd", "Op": "|" | "|&", "X": left, "Y": right}:
            yield from _shell_calls(left)
            yield from _shell_calls(right, stdin=True)
        case {
            "Cmd": {"Type": "CallExpr", "Pos": {"Line": int(line)}, "Args": list() as words},
            **fields,
        }:
            redirs = _nodes(fields.get("Redirs"))
            yield _ShellCall(line, tuple(_word(word) for word in _nodes(words)), stdin or _redirected_input(redirs))
        case dict():
            for part in node.values():
                yield from _shell_calls(part, stdin=stdin)
        case list():
            for part in node:
                yield from _shell_calls(part, stdin=stdin)
        case _:
            pass


def _redirected_input(
    redirections: Sequence[Mapping[str, object]],
) -> bool:  # sarj-noqa: SARJ528 -- Interpret shfmt's native nodes.
    for redirection in redirections:
        match redirection:
            case {"Op": "<" | "<<" | "<<-" | "<<<"}:
                match redirection.get("N"):
                    case None | {"Value": "0"}:
                        return True
                    case _:
                        pass
            case _:
                pass
    return False


def _shell_nodes(node: JsonValue | Mapping[str, JsonValue]) -> Iterator[dict[str, JsonValue]]:
    match node:
        case dict():
            yield node
            for part in node.values():
                yield from _shell_nodes(part)
        case list():
            for part in node:
                yield from _shell_nodes(part)
        case _:
            pass


def _python_functions(tree: Mapping[str, JsonValue]) -> frozenset[str]:
    return frozenset(
        name
        for node in _shell_nodes(dict(tree))
        if node.get("Type") == "FuncDecl"
        and isinstance(identifier := node.get("Name"), dict)
        and isinstance(name := identifier.get("Value"), str)
        and is_python_executable(name)
    )


def _suppressed_lines(tree: Mapping[str, JsonValue], code: str) -> set[int]:
    lines: set[int] = set()
    for node in _shell_nodes(dict(tree)):
        match node:
            case {"Hash": {"Line": int(line)}, "Text": str(comment)}:
                if (match := _SUPPRESSION.match(comment)) is not None and code in {
                    item.strip().upper() for item in match["codes"].split(",")
                }:
                    lines.add(line)
            case _:
                pass
    return lines


def _bare_script(argv: tuple[str, ...], functions: frozenset[str]) -> PythonScript | None:
    try:
        inner = unwrap_command(argv)
    except UnprovableCommandError:
        return None
    if not inner or inner[0] in functions or _EXECUTABLE_PATH.fullmatch(inner[0]) is None:
        return None
    script = classify_interpreter(inner).python_script
    if script is None or not script.path.endswith(".py") or script.arguments[:1] == ("--",):
        return None
    return script


def _resolve_script(operand: str, paths: _BlockPaths) -> Path | None:
    explicitly_rooted = operand.startswith(_DYNAMIC_PREFIX)
    target = operand.removeprefix(_DYNAMIC_PREFIX)
    if PurePosixPath(target).is_absolute() or re.search(r"[\$*?{}\[\]~]", target):
        return None
    if paths.directory is not None:
        directory = paths.directory
        if "$" in directory or PurePosixPath(directory).is_absolute():
            return None
        bases = (paths.root / directory,)
    elif explicitly_rooted:
        bases = (paths.root,)
    else:
        bases = (paths.root, paths.caller.parent)
    candidates = {resolved for base in bases if (resolved := _owned_file(base / target, paths.root)) is not None}
    return next(iter(candidates)) if len(candidates) == 1 else None


def _owned_file(path: Path, root: Path) -> Path | None:
    if not path.is_relative_to(root):
        return None
    record_read(path)
    try:
        resolved = path.resolve()
        if resolved.is_relative_to(root) and resolved.is_file() and resolved.stat().st_size <= _MAX_SOURCE:
            record_read(resolved)
            return resolved
    except OSError:
        return None
    return None


def _provisioning_block(block: ExecutionBlock, calls: Sequence[_ShellCall]) -> bool:
    if block.context != "script":
        return False
    commands = {call.words[0] for call in calls if call.words}
    administrative = ("systemctl" in commands and ("/etc/" in block.source or "/var/lib/" in block.source)) or (
        "/run/lock/" in block.source and "/var/lib/" in block.source and "flock" in commands
    )
    return administrative and commands.isdisjoint({"uv", "uvx", "mise"})


def _launch_reason(call: _ShellCall, script: PythonScript, target: Path, *, provisioning: bool) -> str | None:
    if (external := _imports_external(target)) is None:
        return None
    if external:
        return "imports dependencies outside its local environment"
    if provisioning or (script.isolated and script.arguments == ("${forwarded-arguments}",)):
        return None
    if script.arguments:
        return "receives command-line arguments"
    return "receives input on stdin" if call.stdin else None


def _imports_external(target: Path) -> bool | None:
    try:
        tree = ast.parse(target.read_bytes(), filename=str(target))
    except OSError, SyntaxError, UnicodeError:
        return None
    return any(_external_import(module, target.parent) for module in _runtime_imports(tree))


def _runtime_imports(tree: ast.Module) -> Iterator[str]:
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        match node:
            case ast.Import(names=names):
                yield from (alias.name.partition(".")[0] for alias in names)
            case ast.ImportFrom(level=0, module=str(module)):
                yield module.partition(".")[0]
            case ast.If(
                test=ast.Name(id="TYPE_CHECKING") | ast.Attribute(value=ast.Name(id="typing"), attr="TYPE_CHECKING")
            ):
                pending.extend(node.orelse)
            case _:
                pending.extend(ast.iter_child_nodes(node))


def _external_import(module: str, directory: Path) -> bool:
    if module in sys.stdlib_module_names:
        return False
    candidates = (directory / f"{module}.py", directory / module)
    for candidate in candidates:
        record_read(candidate)
    return not any(candidate.exists() for candidate in candidates)
