from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
import re
import shlex
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- catches bounded native analyzer failures.
import threading
from typing import TYPE_CHECKING, Final, Literal

from sarj_python_lint.interpreter_argv import UnprovableCommandError, classify_interpreter, unwrap_command

from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.diagnostics import (
    Completion,
    Diagnostic,
    ExecutionIssue,
    Location,
    Position,
    Region,
    SourceDocument,
    ToolReport,
)

from . import shell_format
from .devops_programs import (
    WORKFLOW_EXPRESSION_RE,
    ExecutionBlock,
    LiteralSource,
    ProgramProjectionError,
    execution_blocks,
)
from .devops_tools import TOOLS, NativeToolError, checked_tool
from .external import analysis_environment, parse_shellcheck, redact_message, run_process_input
from .policy import Policy
from .process import current_cancellation, initialize_process_cancellation
from .result_cache import (
    KEEP_PER_UNIT,
    CachedResult,
    cached_analysis,
    environment_parts,
    executable_identity,
    file_identity,
    notice_outcomes,
)
from .shell_policy import ACTION_EXCLUSIONS, SHELLCHECK_ARGS, quotes_foreign_program
from .text_paths import is_dockerfile_name


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence


type ShellDialect = Literal["bash", "posix", "mksh", "zsh"]

_SHELLS: Final[Mapping[str, ShellDialect]] = {
    "bash": "bash",
    "sh": "posix",
    "dash": "posix",
    "ksh": "mksh",
    "zsh": "zsh",
}
_LEADING_HEREDOC: Final = re.compile(r"(<<-?)[ \t]*((['\"]?)\w+\3)[ \t]*")
_OTHER_INTERPRETERS: Final = frozenset({"python", "python3", "node", "ruby", "perl", "pwsh", "powershell", "cmd"})


@dataclass(frozen=True, slots=True)
class ShellBlock:
    block: ExecutionBlock
    source: str
    dialect: ShellDialect
    execution_options: frozenset[str] = frozenset[str]()


def shell_block(block: ExecutionBlock) -> ShellBlock | None:
    if block.argv:
        words = unwrap_command(block.argv)
        invocation = classify_interpreter(words)
        if words and Path(words[0]).name in _SHELLS and invocation.kind == "unknown":
            message = "configuration execution shell argv cannot be proven to execute an authored script"
            raise ProgramProjectionError(message)
        if invocation.kind != "shell" or invocation.payload is None:
            return None
        shell = Path(words[0]).name
        return ShellBlock(block, invocation.payload, _SHELLS[shell], invocation.execution_options)
    words = unwrap_command(tuple(shlex.split(block.runtime_shell or block.interpreter)))
    if not words:
        message = "configuration execution interpreter is empty"
        raise ProgramProjectionError(message)
    shell = Path(words[0]).name
    if shell == "shell":
        shell = "bash" if block.context == "actions" else "sh"
    if shell in _OTHER_INTERPRETERS or re.fullmatch(r"python\d+(?:\.\d+)?", shell):
        return None
    if shell not in _SHELLS:
        message = f"unsupported configuration execution shell: {block.interpreter}"
        raise ProgramProjectionError(message)
    if len(words) > 1:
        return _configured_shell_block(block, words, _SHELLS[shell])
    return ShellBlock(block, block.source, _SHELLS[shell])


def _configured_shell_block(block: ExecutionBlock, words: tuple[str, ...], dialect: ShellDialect) -> ShellBlock:
    arguments = tuple(word.replace("{0}", "lint-input") for word in words)
    if "{0}" not in words and block.context != "actions":
        arguments = (*arguments, block.source)
    invocation = classify_interpreter(arguments)
    if invocation.kind == "shell" and invocation.payload is not None:
        if "{0}" in words:
            message = "configured shell command template cannot be proven to execute the authored script"
            raise ProgramProjectionError(message)
        owner = block if invocation.payload == block.source else replace(block, literal=None)
        return ShellBlock(owner, invocation.payload, dialect, invocation.execution_options)
    if invocation.kind != "external" or (block.context != "cloudbuild" and "{0}" not in words):
        message = "configured shell argv cannot be proven to execute the authored script"
        raise ProgramProjectionError(message)
    return ShellBlock(block, block.source, dialect, invocation.execution_options)


def source_blocks(path: Path, root: Path, *, source: str | None = None) -> tuple[ShellBlock, ...]:
    relative = path.relative_to(root).as_posix()
    if source is None:
        source = path.read_bytes().decode("utf-8")
    return tuple(
        candidate
        for block in execution_blocks(relative, source)
        if (candidate := shell_block(block)) is not None and candidate.source.strip()
    )


def _mask_expression(match: re.Match[str]) -> str:
    return "".join("_" if character.isascii() and character not in "\r\n" else character for character in match[0])


def _checked_source(candidate: ShellBlock) -> str:
    return (
        WORKFLOW_EXPRESSION_RE.sub(_mask_expression, candidate.source)
        if candidate.block.context == "actions"
        else candidate.source
    )


@dataclass(frozen=True, slots=True)
class _ShellFile:
    path: Path
    active: frozenset[str]
    candidates: tuple[ShellBlock, ...]
    document: SourceDocument


def analyze_sources(
    *,
    root: Path,
    paths: Sequence[str],
    selected: frozenset[str],
    executables: AttestedExecutables | None = None,
) -> tuple[ToolReport, ...]:
    root = root.resolve()
    policy = Policy.from_manifest(root, manifest.load(root))
    executable = executables or AttestedExecutables(partial(_executable, root=root))
    work: list[_ShellFile | tuple[ToolReport, ...]] = []
    for raw in sorted(set(paths)):
        path = Path(raw)
        path = (path if path.is_absolute() else root / path).resolve()
        path.relative_to(root)
        active = _selected_analyzers(root, path, selected, policy)
        if not active:
            continue
        try:
            document = SourceDocument.read(path)
            candidates = source_blocks(path, root, source=document.text)
            if not candidates:
                continue
        except (OSError, UnicodeError, ValueError, UnprovableCommandError) as error:
            work.append(tuple(_failed(name, error, root, path) for name in sorted(active)))
            continue
        work.append(_ShellFile(path, active, candidates, document))

    def analyze_file(item: _ShellFile) -> tuple[ToolReport, ...]:
        reports: list[ToolReport] = []
        if "shellcheck" in item.active and not is_dockerfile_name(item.path.name):
            reports.append(_shellcheck_report(root, item.path, item.candidates, item.document, executable=executable))
        if "shfmt" in item.active:
            reports.append(
                _format_report(root, item.path, item.candidates, item.document, policy=policy, executable=executable)
            )
        return tuple(reports)

    shared = (
        f"manifest={file_identity(root / manifest.MANIFEST_NAME)}",
        *environment_parts(analysis_environment()),
    )
    outcomes: list[bool] = []

    def inputs(item: _ShellFile) -> tuple[str, ...]:
        tools = sorted(name for name in item.active if name != "shellcheck" or not is_dockerfile_name(item.path.name))
        return (
            *shared,
            f"path={item.path.relative_to(root).as_posix()}",
            f"source={file_identity(item.path)}",
            f"active={','.join(sorted(item.active))}",
            *(f"tool={name}={executable_identity(executable(name))}" for name in tools),
        )

    def analyze(item: _ShellFile | tuple[ToolReport, ...]) -> tuple[ToolReport, ...]:
        if not isinstance(item, _ShellFile):
            return item
        return cached_analysis(
            "embedded-shell",
            inputs=lambda: inputs(item),
            compute=lambda: CachedResult(analyze_file(item)),
            keep=KEEP_PER_UNIT,
            outcomes=outcomes,
        ).reports

    with ThreadPoolExecutor(
        thread_name_prefix="embedded-shell",
        initializer=initialize_process_cancellation,
        initargs=(current_cancellation(),),
    ) as workers:
        reports = tuple(report for reports in workers.map(analyze, work) for report in reports)
    notice_outcomes("embedded-shell", outcomes)
    return reports


class AttestedExecutables:
    def __init__(self, resolve: Callable[[str], Path]) -> None:
        self._resolve = resolve
        self._resolved: dict[str, Path] = {}
        self._lock = threading.Lock()

    def __call__(self, name: str) -> Path:
        with self._lock:
            if name not in self._resolved:
                self._resolved[name] = self._resolve(name)
            return self._resolved[name]


def _selected_analyzers(root: Path, path: Path, selected: frozenset[str], policy: Policy) -> frozenset[str]:
    if not policy.allows_path(path):
        return frozenset()
    finding = shell_format.format_diagnostic(path=path.relative_to(root).as_posix(), source="", formatted="")
    return selected if policy.allows_rule(finding) else selected - {"shfmt"}


def runs_on_any(name: str, *, root: Path, paths: Sequence[str]) -> bool:
    root = root.resolve()
    policy = Policy.from_manifest(root, manifest.load(root))
    for raw in paths:
        path = Path(raw)
        path = (path if path.is_absolute() else root / path).resolve()
        if name not in _selected_analyzers(root, path, frozenset({name}), policy) or (
            name == "shellcheck" and is_dockerfile_name(path.name)
        ):
            continue
        try:
            if source_blocks(path, root):
                return True
        except OSError, UnicodeError, ValueError, UnprovableCommandError:
            continue
    return False


def _failed(name: str, error: BaseException, root: Path, path: Path) -> ToolReport:
    return ToolReport(
        name,
        Completion.FAILED,
        issues=(ExecutionIssue(name, "embedded-shell-failure", redact_message(f"{path}: {error}", root)),),
        file_count=1,
    )


def _shellcheck_report(
    root: Path,
    path: Path,
    candidates: tuple[ShellBlock, ...],
    document: SourceDocument,
    *,
    executable: Callable[[str], Path],
) -> ToolReport:
    diagnostics: list[Diagnostic] = []
    try:
        shellcheck = executable("shellcheck")
        for candidate in candidates:
            diagnostics.extend(_check_block(root, path, candidate, document, shellcheck))
    except (OSError, UnicodeError, ValueError, subprocess.SubprocessError) as error:
        return _failed("shellcheck", error, root, path)
    return ToolReport(
        "shellcheck",
        Completion.COMPLETE,
        diagnostics=tuple(diagnostics),
        version=TOOLS["shellcheck"].version,
        file_count=1,
    )


def _check_block(
    root: Path, path: Path, candidate: ShellBlock, document: SourceDocument, executable: Path
) -> tuple[Diagnostic, ...]:
    if candidate.dialect == "zsh":
        message = "ShellCheck does not support zsh"
        raise ProgramProjectionError(message)
    prefix = _runtime_prefix(candidate)
    source = prefix + _checked_source(candidate)
    dialect = "sh" if candidate.dialect == "posix" else "ksh" if candidate.dialect == "mksh" else candidate.dialect
    exclusions = (f"--exclude={ACTION_EXCLUSIONS}",) if candidate.block.context == "actions" else ()
    output = run_process_input(
        (str(executable), *SHELLCHECK_ARGS, f"--shell={dialect}", *exclusions, "--", "-"), cwd=root, source=source
    )
    checked = SourceDocument(path, source)
    findings = parse_shellcheck(output.stdout, root=root, source=checked, path=path)
    if output.returncode not in {0, 1} or output.stderr.strip() or (output.returncode == 1 and not findings):
        raise NativeToolError(output.stderr.strip() or "incomplete embedded ShellCheck protocol")
    source_map = _ShellSourceMap(candidate.block, document, prefix.count("\n"))
    return tuple(
        source_map.map_finding(item)
        for item in findings
        if item.rule_id != "SC2016" or not quotes_foreign_program(item.location, checked)
    )


def _runtime_prefix(candidate: ShellBlock) -> str:
    interpreter = (
        candidate.block.interpreter
        if candidate.block.context == "actions"
        else candidate.block.runtime_shell or candidate.block.interpreter
    )
    if candidate.block.context == "actions" and interpreter == "bash":
        return "set -e\nset -o pipefail\n"
    if candidate.block.context == "actions" and interpreter in {"shell", "sh"}:
        return "set -e\n"
    options = candidate.execution_options
    return ("set -e\n" if "errexit" in options else "") + ("set -o pipefail\n" if "pipefail" in options else "")


@dataclass(slots=True)
class _ShellSourceMap:
    block: ExecutionBlock
    document: SourceDocument
    prefix: int = 0
    _literal_bounds: tuple[int, int] | None = field(default=None, init=False, repr=False, compare=False)

    def map_finding(self, finding: Diagnostic) -> Diagnostic:
        if finding.location.region is not None:
            region = finding.location.region
            location = Location(
                finding.location.path,
                region=Region(self._map_position(region.start), self._map_position(region.end)),
            )
        elif finding.location.position is not None:
            location = Location(finding.location.path, position=self._map_position(finding.location.position))
        else:
            location = finding.location
        notes = finding.notes
        original = finding.location.region.start if finding.location.region is not None else finding.location.position
        if self.block.literal is None and original is not None:
            notes = (
                *notes,
                f"Embedded shell line {max(1, original.line - self.prefix + 1)}, column {original.character + 1}; this executable field has no literal source mapping.",
            )
        return replace(finding, location=location, notes=notes)

    def _map_position(self, position: Position) -> Position:
        origin = self.block.literal
        if origin is not None:
            mapped = self.document.utf16_point(
                line=origin.line - 1 + position.line - self.prefix, character=origin.indent + position.character
            )
            if mapped is not None and mapped.byte_offset is not None:
                if self._literal_bounds is None:
                    self._literal_bounds = (
                        len(self.document.text[: origin.start].encode("utf-8", errors="surrogateescape")),
                        len(self.document.text[: origin.end].encode("utf-8", errors="surrogateescape")),
                    )
                start, end = self._literal_bounds
                if mapped.byte_offset > end:
                    return self.document.region(start_byte=end, end_byte=end).start
                if mapped.byte_offset >= start:
                    return mapped
        fallback = self.document.point(line=self.block.line, column=1)
        if fallback is None:
            message = "execution block source position is outside the authored document"
            raise ProgramProjectionError(message)
        return fallback


def _format_report(
    root: Path,
    path: Path,
    candidates: tuple[ShellBlock, ...],
    document: SourceDocument,
    *,
    policy: Policy,
    executable: Callable[[str], Path],
) -> ToolReport:
    diagnostics: list[Diagnostic] = []
    try:
        shfmt = executable("shfmt")
        for candidate in candidates:
            finding = _format_block(root, path, candidate, document, shfmt)
            if finding is not None and policy.allows_rule(finding):
                diagnostics.append(finding)
    except (OSError, UnicodeError, ValueError, subprocess.SubprocessError) as error:
        return _failed("shfmt", error, root, path)
    return ToolReport(
        "shfmt", Completion.COMPLETE, diagnostics=tuple(diagnostics), version=TOOLS["shfmt"].version, file_count=1
    )


def _executable(name: str, *, root: Path) -> Path:
    tool = checked_tool(name, root=root)
    if tool.executable is None:
        message = f"{name} has no attested executable"
        raise NativeToolError(message)
    return tool.executable


def _format_block(
    root: Path, path: Path, candidate: ShellBlock, document: SourceDocument, executable: Path
) -> Diagnostic | None:
    source = _checked_source(candidate)
    relative = path.relative_to(root).as_posix()
    formatted = shell_format.format_source(
        source, dialect=candidate.dialect, filename=relative, executable=executable, root=root
    )
    if formatted.rstrip("\n") == source.rstrip("\n"):
        return None
    if _only_projected_make_suffix(path, candidate, document, source, formatted):
        return None
    if _only_docker_layout(path, candidate, source, formatted):
        return None
    finding = _ShellSourceMap(candidate.block, document).map_finding(
        shell_format.format_diagnostic(path=relative, source=source, formatted=formatted)
    )
    finding = replace(finding, location=_block_location(finding.location, candidate.block, document))
    if not fixable(candidate):
        finding = replace(finding, help="Format this embedded shell block manually or extract it to a shell file.")
    return finding


def _block_location(location: Location, block: ExecutionBlock, document: SourceDocument) -> Location:
    start = location.position
    if start is None:
        return location
    end = (
        None
        if block.end_line is None
        else document.point(line=block.end_line, column=block.end_column or 1)
        or document.point(line=block.end_line, column=1)
    )
    return Location(location.path, region=Region(start, end if end is not None and end.line > start.line else start))


def _only_docker_layout(path: Path, candidate: ShellBlock, source: str, formatted: str) -> bool:
    block = candidate.block
    if not is_dockerfile_name(path.name) or block.literal is not None or (block.end_line or block.line) == block.line:
        return False
    if (heredoc := _LEADING_HEREDOC.match(source)) is not None:
        source = source[heredoc.end() :]
        formatted = formatted.replace(f" {heredoc[1]}{heredoc[2]}", "", 1)

    def spaced(text: str) -> str:
        return re.sub(r"(?<=\S)[ \t]+(?=\S)", " ", text.rstrip("\n"))

    return spaced(source) == spaced(formatted)


def _only_projected_make_suffix(
    path: Path, candidate: ShellBlock, document: SourceDocument, source: str, formatted: str
) -> bool:
    if path.name.casefold() not in {"makefile", "gnumakefile"} or candidate.block.literal is not None:
        return False
    if candidate.block.argv or "\n" in source or "\r" in source:
        return False
    canonical = formatted.rstrip("\n")
    if not source.startswith(canonical):
        return False
    suffix = source[len(canonical) :]
    if not suffix or suffix.strip(" \t"):
        return False
    lines = re.split(r"\r\n|\r|\n", document.text)
    line = candidate.block.line
    if not 1 <= line <= len(lines):
        return False
    return not lines[line - 1].endswith((" ", "\t", "\\"))


def fixable(candidate: ShellBlock) -> bool:
    return (
        candidate.block.literal is not None
        and candidate.block.literal.fixable
        and "${{" not in candidate.source
        and not candidate.block.argv
    )


def plan_fixes(root: Path, paths: Sequence[str], executable: Path) -> list[tuple[Path, str, bytes]]:
    adopted = manifest.load(root)
    if adopted is not None and "shfmt" not in adopted.enabled_capabilities:
        return []
    policy = Policy.from_manifest(root, adopted)
    pending: list[tuple[Path, str, bytes]] = []
    for raw in sorted(set(paths)):
        path = Path(raw)
        path = path if path.is_absolute() else root / path
        relative = path.resolve().relative_to(root).as_posix()
        if not policy.allows_path(path) or not policy.allows_rule(
            shell_format.format_diagnostic(path=relative, source="", formatted="")
        ):
            continue
        before = path.read_bytes()
        rewritten = _rewrite_source(root, path, before.decode("utf-8"), executable)
        if rewritten != before.decode("utf-8"):
            pending.append((path, rewritten, before))
    return pending


def _rewrite_source(root: Path, path: Path, source: str, executable: Path) -> str:
    candidates = source_blocks(path, root, source=source)
    relative = path.relative_to(root).as_posix()
    edits: list[tuple[int, int, str]] = []
    expected: dict[int, str] = {}
    for index, candidate in enumerate(candidates):
        formatted = shell_format.format_source(
            _checked_source(candidate), dialect=candidate.dialect, filename=relative, executable=executable, root=root
        )
        if fixable(candidate) and formatted.rstrip("\n") != candidate.source.rstrip("\n"):
            shell_format.validate_format_fix(candidate.source, formatted, filename=relative)
            origin = candidate.block.literal
            if origin is None:
                message = "fixable shell block has no verified literal location"
                raise ProgramProjectionError(message)
            trailing = len(candidate.source) - len(candidate.source.rstrip("\n"))
            expected[index] = formatted.rstrip("\n") + "\n" * trailing
            edits.append((origin.start, origin.end, _render_literal(source, origin, formatted)))
    rewritten = source
    for start, end, replacement in sorted(edits, reverse=True):
        rewritten = rewritten[:start] + replacement + rewritten[end:]
    _verify_projection(relative, rewritten, candidates, expected)
    return rewritten


def _render_literal(source: str, origin: LiteralSource, formatted: str) -> str:
    body = source[origin.start : origin.end].replace("\r\n", "\n")
    trailing = len(body) - len(body.rstrip("\n"))
    return "".join(
        " " * origin.indent + line if line.strip() else line
        for line in (formatted.rstrip("\n") + "\n" * trailing).splitlines(keepends=True)
    ).replace("\n", origin.newline)


def _verify_projection(relative: str, source: str, before: tuple[ShellBlock, ...], expected: Mapping[int, str]) -> None:
    after = tuple(
        candidate
        for block in execution_blocks(relative, source)
        if (candidate := shell_block(block)) is not None and candidate.source.strip()
    )
    if len(after) != len(before) or any(
        item.source != expected.get(index, before[index].source) or item.dialect != before[index].dialect
        for index, item in enumerate(after)
    ):
        message = "embedded formatting did not preserve the authored YAML execution projection"
        raise ProgramProjectionError(message)
