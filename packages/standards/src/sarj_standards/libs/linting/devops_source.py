from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from itertools import starmap
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- only catch bounded runner timeout failures.
import tempfile
from typing import TYPE_CHECKING, Final, Literal

from sarj_standards.libs.diagnostics import (
    Completion,
    Diagnostic,
    ExecutionIssue,
    Location,
    Severity,
    SourceDocument,
    ToolReport,
)
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting.devops_tools import NativeToolError, checked_tool, invoke
from sarj_standards.libs.linting.external import (
    DEFAULT_EXECUTOR,
    ProcessExecutor,
    ProcessOutput,
    analysis_environment,
)
from sarj_standards.libs.linting.process import (
    ToolResolution,
    current_cancellation,
    executor_capabilities,
    initialize_process_cancellation,
)
from sarj_standards.libs.linting.result_cache import (
    KEEP_PER_UNIT,
    CachedResult,
    UnknownInputsError,
    cached_analysis,
    environment_parts,
    executable_identity,
    notice_outcomes,
)
from sarj_standards.libs.linting.terraform_inputs import (
    project_inputs,
    providers_of_removed_resources,
    tflint_plugin_inputs,
)
from sarj_standards.libs.linting.terraform_workspace import initialized_copy
from sarj_standards.libs.linting.text_paths import is_dockerfile_path
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping
from sarj_standards.libs.yaml_boundary import parse_yaml


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from sarj_standards.libs.linting.devops_tools import NativeTool
    from sarj_standards.libs.linting.policy import Policy

_UNUSED_PROVIDER: Final = re.compile(r"provider '([^']+)' is declared in required_providers but not used")
SUPPORTED: Final = frozenset({"actionlint", "hadolint", "terraform", "tflint", "compose"})
_ACTION_FORMAT: Final = "{{json .}}"
_RUNNERS_NOT_YET_KNOWN_TO_ACTIONLINT: Final = ("ubuntu-26.04", "ubuntu-26.04-arm")
_QUEUE_KEY_NOT_YET_KNOWN_TO_ACTIONLINT: Final = '^unexpected key "queue" for "concurrency" section'
_CONFIGS: Final = Path(__file__).resolve().parents[2] / "configs"
_GOOGLE_PLUGIN: Final = re.compile(r"ruleset.google \(0\.41\.0\)")
_ABSENT_LOCKED_PROVIDERS: Final = "Providers from the Terraform lock file are not installed"
_MISSING_TERRAFORM_INPUTS: Final = frozenset(
    {
        "Missing required provider",
        "Module not installed",
        "Required plugins are not installed",
        _ABSENT_LOCKED_PROVIDERS,
    }
)
_ABSENT_PACKAGE: Final = r"[^\s:]+: there is no package for \S+ \S+ cached in [^\n]+"
_ONLY_ABSENT_PACKAGES: Final = re.compile(
    rf"{_ABSENT_PACKAGE}|missing or corrupted provider plugins:(?:\n\s*- {_ABSENT_PACKAGE})+"
)


@dataclass(frozen=True, slots=True)
class SourcePaths:
    workflows: tuple[Path, ...]
    dockerfiles: tuple[Path, ...]
    terraform: tuple[Path, ...]
    terraform_format: tuple[Path, ...]


def analyze_sources(
    *,
    root: Path,
    paths: tuple[str, ...],
    selected: frozenset[str] = SUPPORTED,
    trust_repository_code: bool = False,
    runner: ProcessExecutor = DEFAULT_EXECUTOR,
    compose_version: str | None = None,
    shared_shellcheck: bool = False,
    scope: tuple[str, ...] | None = None,
    policy: Policy | None = None,
) -> tuple[ToolReport, ...]:
    root = root.resolve()
    sources = select_sources(root, paths)
    reports: list[ToolReport] = []
    if "actionlint" in selected and sources.workflows:
        reports.append(_actionlint_report(root, sources.workflows, runner, shared_shellcheck=shared_shellcheck))
    if "hadolint" in selected and sources.dockerfiles:
        reports.append(
            _json_tool(
                "hadolint",
                (
                    "--format",
                    "json",
                    "--config",
                    str(_CONFIGS / "hadolint.strict.yaml"),
                    "--no-color",
                    "--disable-ignore-pragma",
                    *map(str, sources.dockerfiles),
                ),
                root,
                sources.dockerfiles,
                parse_hadolint,
                runner=runner,
            )
        )
    if "terraform" in selected and (sources.terraform or sources.terraform_format):
        reports.extend(
            _terraform_reports(
                root,
                sources.terraform,
                runner,
                formatting_paths=sources.terraform_format,
                trust_repository_code=trust_repository_code,
            )
        )
    if "tflint" in selected and sources.terraform:
        reports.extend(_tflint_reports(root, sources.terraform, runner, trust_repository_code=trust_repository_code))
    if "compose" in selected:
        reports.extend(_compose_reports(root, paths, runner, version=compose_version, scope=scope, policy=policy))
    return tuple(reports)


def required_tools(
    root: Path, paths: tuple[str, ...], selected: frozenset[str], *, trusted: bool, policy: Policy
) -> dict[str, str | None]:
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- resolve the consumer contract after adoption initialization.

    root = root.resolve()
    sources = select_sources(root, paths)
    needed: dict[str, str | None] = {
        name: None
        for name, needs in (
            ("actionlint", bool(sources.workflows)),
            ("hadolint", bool(sources.dockerfiles)),
            ("terraform", bool(sources.terraform or sources.terraform_format)),
            ("tflint", trusted and bool(sources.terraform)),
        )
        if needs and name in selected
    }
    adopted = manifest.load(root)
    if (
        "compose" in selected
        and adopted is not None
        and adopted.compose_version is not None
        and _compose_inputs(root, paths, adopted.compose_projects, scope=paths, policy=policy)
    ):
        needed["docker"] = adopted.compose_version
    return needed


def lacks_terraform_inputs(root: Path, project: Path) -> bool:
    report = _terraform_validation(root, project, (), DEFAULT_EXECUTOR)
    return _reports_missing_inputs(_initialized_when_needed(report, root, project, (), DEFAULT_EXECUTOR))


def _reports_missing_inputs(report: ToolReport) -> bool:
    return any(
        issue.message == message or issue.message.startswith(f"{message}; ")
        for issue in report.issues
        for message in _MISSING_TERRAFORM_INPUTS
    )


def select_sources(root: Path, paths: tuple[str, ...]) -> SourcePaths:
    inputs = tuple(_contained(root, path) for path in paths)
    return SourcePaths(
        workflows=tuple(
            path
            for path in inputs
            if path.suffix in {".yml", ".yaml"} and ".github/workflows/" in path.relative_to(root).as_posix()
        ),
        dockerfiles=tuple(path for path in inputs if is_dockerfile_path(path)),
        terraform=tuple(path for path in inputs if path.suffix == ".tf" or path.name.endswith(".tf.json")),
        terraform_format=tuple(path for path in inputs if path.name.endswith((".tf", ".tfvars", ".tftest.hcl"))),
    )


def _compose_reports(
    root: Path,
    paths: tuple[str, ...],
    runner: ProcessExecutor,
    *,
    version: str | None,
    scope: tuple[str, ...] | None,
    policy: Policy | None,
) -> tuple[ToolReport, ...]:
    if not paths and not scope:
        return ()
    from sarj_standards.libs.adoption import manifest  # ruff: ignore[import-outside-top-level] -- resolve the consumer contract after adoption initialization.

    try:
        adopted = manifest.load(root)
        declared = () if adopted is None else adopted.compose_projects
        if version is None and adopted is not None:
            version = adopted.compose_version
        projects = _compose_inputs(root, paths, declared, scope=scope, policy=policy)
    except (OSError, ValueError) as error:
        return (_failed("compose-static", error, len(paths)),)
    return tuple(_compose_report(root, project, runner, version=version) for project in projects)


def _compose_inputs(
    root: Path,
    paths: tuple[str, ...],
    declared: tuple[tuple[str, ...], ...],
    *,
    scope: tuple[str, ...] | None,
    policy: Policy | None,
) -> tuple[tuple[Path, ...], ...]:
    scopes = tuple((root / name).resolve() for name in (paths if scope is None else scope))
    members: set[Path] = set()
    projects: list[tuple[Path, ...]] = []
    for files in declared:
        project = tuple((root / name).resolve() for name in files)
        members.update(project)
        if _compose_selected(project, scopes, policy=policy):
            projects.append(tuple(_contained(root, name) for name in files))
    projects.extend(
        (path,)
        for path in sorted({(root / name).resolve() for name in paths} - members)
        if path.name in {"compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml"}
    )
    return tuple(projects)


def _compose_selected(project: tuple[Path, ...], scopes: tuple[Path, ...], *, policy: Policy | None) -> bool:
    return any(
        (policy is None or policy.allows_path(path))
        and any(path == selected or (selected.is_dir() and path.is_relative_to(selected)) for selected in scopes)
        for path in project
    )


def _actionlint_report(
    root: Path, paths: tuple[Path, ...], runner: ProcessExecutor, *, shared_shellcheck: bool
) -> ToolReport:
    shellcheck_path = ""
    if not shared_shellcheck:
        try:
            shellcheck = checked_tool("shellcheck", root=root, runner=runner)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return _failed("actionlint", error, len(paths))
        shellcheck_path = (
            str(shellcheck.executable)
            if shellcheck.executable is not None
            else shutil.which(shellcheck.name) or shellcheck.name
        )
    try:
        labels = _actionlint_runner_labels(root)
        with tempfile.TemporaryDirectory(prefix="sarj-actionlint-") as directory:
            config = Path(directory) / "actionlint.yaml"
            config.write_text(
                json.dumps({"self-hosted-runner": {"labels": [*labels, *_RUNNERS_NOT_YET_KNOWN_TO_ACTIONLINT]}}),
                encoding="utf-8",
            )
            return _json_tool(
                "actionlint",
                (
                    "-format",
                    _ACTION_FORMAT,
                    "-ignore",
                    _QUEUE_KEY_NOT_YET_KNOWN_TO_ACTIONLINT,
                    "-config-file",
                    str(config),
                    f"-shellcheck={shellcheck_path}",
                    "-pyflakes=",
                    *map(str, paths),
                ),
                root,
                paths,
                parse_actionlint,
                runner=runner,
            )
    except (OSError, TypeError, ValueError) as error:
        return _failed("actionlint", error, len(paths))


def _actionlint_runner_labels(root: Path) -> list[str]:
    config = next(
        (path for name in ("actionlint.yaml", "actionlint.yml") if (path := root / ".github" / name).is_file()), None
    )
    if config is None:
        return []
    parsed = parse_yaml(config.read_text(encoding="utf-8"))
    if parsed is None:
        return []
    if not is_object_mapping(parsed):
        message = "actionlint configuration must be a mapping"
        raise TypeError(message)
    runners = parsed.get("self-hosted-runner", {})
    if not is_object_mapping(runners):
        message = "actionlint self-hosted-runner must be a mapping"
        raise TypeError(message)
    labels = runners.get("labels", [])
    if not is_object_list(labels):
        message = "actionlint custom runner labels must be non-empty strings"
        raise TypeError(message)
    strings = [label for label in labels if isinstance(label, str) and label]
    if len(strings) != len(labels):
        message = "actionlint custom runner labels must be non-empty strings"
        raise TypeError(message)
    return strings


def _json_tool(
    name: str,
    args: tuple[str, ...],
    root: Path,
    paths: tuple[Path, ...],
    parser: Callable[[str, Path], tuple[Diagnostic, ...]],
    *,
    runner: ProcessExecutor,
    tool: NativeTool | None = None,
) -> ToolReport:
    try:  # ruff: ignore[too-many-statements-in-try-clause] -- one boundary normalizes native execution and structured protocol failures.
        tool = checked_tool(name, root=root, runner=runner) if tool is None else tool
        output = invoke(tool, args, root=root, runner=runner)
        payload = output.stdout
        if not payload.strip() and name == "actionlint" and output.returncode == 0:
            payload = "[]"
        findings = parser(payload, root)
        if output.returncode and not findings:
            message = f"{name} reported findings without structured diagnostics"
            raise NativeToolError(message)
        return ToolReport(name, Completion.COMPLETE, diagnostics=findings, version=tool.version, file_count=len(paths))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return _failed(name, error, len(paths))


def parse_actionlint(payload: str, root: Path) -> tuple[Diagnostic, ...]:
    documents: dict[Path, SourceDocument] = {}
    return tuple(
        _diagnostic(
            "actionlint",
            _text(item, "kind"),
            _text(item, "message"),
            _text(item, "filepath"),
            root,
            documents=documents,
            line=_integer(item, "line"),
            column=_integer(item, "column"),
            byte_column=True,
        )
        for item in _records(parse_json(payload))
    )


def parse_hadolint(payload: str, root: Path) -> tuple[Diagnostic, ...]:
    documents: dict[Path, SourceDocument] = {}
    records = _records(parse_json(payload))
    for item in records:
        if item.get("level") not in {"error", "warning", "info", "style", "ignore"}:
            message = "Hadolint reported an unknown severity"
            raise ValueError(message)
    return tuple(
        _diagnostic(
            "hadolint",
            _text(item, "code"),
            _text(item, "message"),
            _text(item, "file"),
            root,
            documents=documents,
            line=_integer(item, "line"),
            column=_integer(item, "column"),
        )
        for item in records
    )


def parse_tflint(payload: str, root: Path, *, cwd: Path | None = None) -> tuple[Diagnostic, ...]:
    documents: dict[Path, SourceDocument] = {}
    report = _table(parse_json(payload))
    if _records(report.get("errors")):
        message = "TFLint reported configuration or execution errors"
        raise NativeToolError(message)
    diagnostics: list[Diagnostic] = []
    for item in _records(report.get("issues")):
        rule, region = _table(item.get("rule")), _table(item.get("range"))
        point = _table(region.get("start"))
        if rule.get("severity") not in {"error", "warning", "info"}:
            message = "TFLint reported an unknown severity"
            raise ValueError(message)
        if point.get("line") == 0 and point.get("column") == 0:
            name = _text(rule, "name")
            project = Location((cwd or root).relative_to(root).as_posix())
            diagnostics.append(
                Diagnostic(name, _text(item, "message"), Severity.ERROR, "tflint", project, rule_id=name)
            )
            continue
        diagnostics.append(
            _diagnostic(
                "tflint",
                _text(rule, "name"),
                _text(item, "message"),
                str((cwd or root) / _text(region, "filename")),
                root,
                documents=documents,
                line=_integer(point, "line"),
                column=_integer(point, "column"),
                byte_column=True,
            )
        )
    return tuple(diagnostics)


def parse_terraform(payload: str, root: Path, *, cwd: Path | None = None) -> tuple[Diagnostic, ...]:
    documents: dict[Path, SourceDocument] = {}
    report = _table(parse_json(payload))
    if not isinstance(report.get("valid"), bool) or report.get("format_version") != "1.0":
        message = "Terraform validation report must declare validity and a supported format"
        raise ValueError(message)
    records = _records(report.get("diagnostics"))
    diagnostics: list[Diagnostic] = []
    for item in records:
        summary = _text(item, "summary")
        if item.get("range") is None and _ONLY_ABSENT_PACKAGES.fullmatch(summary):
            summary = _ABSENT_LOCKED_PROVIDERS
        if summary in _MISSING_TERRAFORM_INPUTS:
            raise NativeToolError(_missing_terraform_inputs_message(summary, root, cwd))
        if item.get("severity") not in {"error", "warning"}:
            message = "Terraform reported an unknown severity"
            raise ValueError(message)
        region = item.get("range")
        if region is None:
            diagnostics.append(
                Diagnostic(
                    "validate",
                    summary,
                    Severity.ERROR,
                    "terraform",
                    Location((cwd or root).relative_to(root).as_posix()),
                    rule_id="validate",
                )
            )
        else:
            location = _table(region)
            start = _table(location.get("start"))
            diagnostics.append(
                _diagnostic(
                    "terraform",
                    "validate",
                    summary,
                    str((cwd or root) / _text(location, "filename")),
                    root,
                    documents=documents,
                    line=_integer(start, "line"),
                    column=_integer(start, "column"),
                    byte_column=True,
                )
            )
    error_count = _integer(report, "error_count", minimum=0)
    if error_count != sum(item.get("severity") == "error" for item in records) or bool(error_count) == report["valid"]:
        message = "Terraform validity and error count disagree"
        raise ValueError(message)
    return tuple(diagnostics)


def _missing_terraform_inputs_message(summary: str, root: Path, cwd: Path | None) -> str:
    if cwd is None:
        return f"{summary}; run `terraform init -backend=false`"
    resolved_root = root.resolve()
    resolved_cwd = cwd.resolve()
    if resolved_cwd == resolved_root:
        return f"{summary}; run `terraform init -backend=false`"
    relative = (
        resolved_cwd.relative_to(resolved_root).as_posix()
        if resolved_cwd.is_relative_to(resolved_root)
        else str(resolved_cwd)
    )
    return f"{summary}; run `terraform -chdir={shlex.quote(relative)} init -backend=false`"


def _project_inputs(paths: tuple[Path, ...]) -> tuple[tuple[Path, tuple[Path, ...]], ...]:
    grouped: dict[Path, list[Path]] = {}
    for path in paths:
        grouped.setdefault(path.parent, []).append(path)
    return tuple((project, tuple(grouped[project])) for project in sorted(grouped))


def _per_project[T](
    projects: Sequence[tuple[Path, tuple[Path, ...]]], analyze: Callable[[Path, tuple[Path, ...]], T]
) -> tuple[T, ...]:
    if len(projects) <= 1:
        return tuple(starmap(analyze, projects))
    with ThreadPoolExecutor(
        max_workers=min(len(projects), os.process_cpu_count() or 1),
        thread_name_prefix="terraform",
        initializer=initialize_process_cancellation,
        initargs=(current_cancellation(),),
    ) as workers:
        return tuple(workers.map(analyze, *zip(*projects, strict=True)))


def _terraform_reports(
    root: Path,
    paths: tuple[Path, ...],
    runner: ProcessExecutor,
    *,
    formatting_paths: tuple[Path, ...],
    trust_repository_code: bool,
) -> tuple[ToolReport, ...]:
    reports: list[ToolReport] = []
    try:  # ruff: ignore[too-many-statements-in-try-clause] -- one boundary owns read-only formatting protocol.
        tool = checked_tool("terraform", root=root, runner=runner)
        output = (
            invoke(
                replace(tool, finding_exits=frozenset({3})),
                ("fmt", "-check", "-list=true", *map(str, formatting_paths)),
                root=root,
                runner=runner,
            )
            if formatting_paths
            else ProcessOutput(0, "", "")
        )
        changed = tuple(_contained(root, path) for path in output.stdout.splitlines() if path.strip())
        expected_paths = frozenset(formatting_paths)
        if bool(changed) != (output.returncode != 0) or any(path not in expected_paths for path in changed):
            message = "Terraform fmt exit and selected path list disagree"
            raise NativeToolError(message)
        findings = tuple(
            Diagnostic(
                "fmt",
                "Run terraform fmt on this file",
                Severity.ERROR,
                "terraform",
                Location(path.relative_to(root).as_posix()),
                rule_id="fmt",
            )
            for path in changed
        )
        reports.append(
            ToolReport(
                "terraform-fmt",
                Completion.COMPLETE,
                diagnostics=findings,
                version=tool.version,
                file_count=len(formatting_paths),
            )
        )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        reports.append(_failed("terraform-fmt", error, len(formatting_paths)))
    projects = _project_inputs(paths)
    if not trust_repository_code:
        message = "Terraform provider validation requires trusted repository code and preinitialized local providers"
        reports.extend(_failed("terraform-validate", message, len(project_paths)) for _, project_paths in projects)
        return tuple(reports)

    outcomes: list[bool] = []

    def validate(project: Path, project_paths: tuple[Path, ...]) -> ToolReport:
        report = cached_project(
            "terraform-validate",
            root,
            project,
            project_paths,
            runner,
            tools=("terraform",),
            outcomes=outcomes,
            compute=lambda: _terraform_validation(root, project, project_paths, runner),
        )
        return _initialized_when_needed(report, root, project, project_paths, runner)

    reports.extend(_per_project(projects, validate))
    notice_outcomes("terraform-validate", outcomes)
    return tuple(reports)


def _terraform_validation(root: Path, project: Path, paths: tuple[Path, ...], runner: ProcessExecutor) -> ToolReport:
    return _validate_terraform(root, project, paths, runner, directory=project, tool=None)


def _initialized_when_needed(
    report: ToolReport, root: Path, project: Path, paths: tuple[Path, ...], runner: ProcessExecutor
) -> ToolReport:
    if not _reports_missing_inputs(report):
        return report
    try:
        tool = checked_tool("terraform", root=project, runner=runner)
        with initialized_copy(root, project, tool=tool, runner=runner) as copy:
            validated = _validate_terraform(root, project, paths, runner, directory=copy, tool=tool)
    except OSError, ValueError, subprocess.SubprocessError:
        return report
    return validated if validated.completion is Completion.COMPLETE else report


def _validate_terraform(
    root: Path,
    project: Path,
    paths: tuple[Path, ...],
    runner: ProcessExecutor,
    *,
    directory: Path,
    tool: NativeTool | None,
) -> ToolReport:
    return _json_tool(
        "terraform",
        ("validate", "-json", "-no-color"),
        directory,
        paths,
        lambda payload, _directory: parse_terraform(payload, root, cwd=project),
        runner=runner,
        tool=tool,
    )


def cached_project(
    analyzer: str,
    root: Path,
    project: Path,
    paths: tuple[Path, ...],
    runner: ProcessExecutor,
    *,
    tools: tuple[str, ...],
    outcomes: list[bool],
    compute: Callable[[], ToolReport],
) -> ToolReport:
    def inputs() -> Iterator[str]:
        if executor_capabilities(runner).tool_resolution is not ToolResolution.LOCAL:
            msg = "only locally resolved Terraform tools have a provable identity"
            raise UnknownInputsError(msg)
        yield f"runner={type(runner).__qualname__}"
        yield f"project={project.relative_to(root).as_posix()}"
        yield from (f"selected={path.relative_to(root).as_posix()}" for path in paths)
        yield from environment_parts(analysis_environment())
        for name in tools:
            executable = checked_tool(name, root=project, runner=runner).executable
            if executable is None:
                msg = f"{name} has no attested executable"
                raise UnknownInputsError(msg)
            yield f"tool={name}={executable_identity(executable)}"
        if "tflint" in tools:
            yield from tflint_plugin_inputs()
        yield from project_inputs(root, project)

    [report] = cached_analysis(
        analyzer, inputs=inputs, compute=lambda: CachedResult((compute(),)), keep=KEEP_PER_UNIT, outcomes=outcomes
    ).reports
    return report


def _tflint_reports(
    root: Path, paths: tuple[Path, ...], runner: ProcessExecutor, *, trust_repository_code: bool
) -> tuple[ToolReport, ...]:
    if not trust_repository_code:
        return (
            _failed(
                "tflint", "TFLint requires trusted repository configuration and installed pinned plugins", len(paths)
            ),
        )
    outcomes: list[bool] = []
    reports = _per_project(
        _project_inputs(paths),
        lambda project, project_paths: cached_project(
            "tflint",
            root,
            project,
            project_paths,
            runner,
            tools=("tflint",),
            outcomes=outcomes,
            compute=lambda: _tflint_report(root, project, project_paths, runner),
        ),
    )
    notice_outcomes("tflint", outcomes)
    return reports


def _tflint_report(root: Path, project: Path, paths: tuple[Path, ...], runner: ProcessExecutor) -> ToolReport:
    config = str(_CONFIGS / "tflint.strict.hcl")
    try:
        tool = checked_tool("tflint", root=project, runner=runner)
        version = invoke(tool, ("--config", config, "--version"), root=project, runner=runner)
        if version.returncode or _GOOGLE_PLUGIN.search(version.stdout) is None:
            message = "TFLint requires the locally installed Google ruleset at exact version 0.41.0"
            raise NativeToolError(message)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return _failed("tflint", error, len(paths))
    report = _json_tool(
        "tflint",
        ("--config", config, "--format=json", "--call-module-type=local"),
        project,
        paths,
        lambda payload, project_root: parse_tflint(payload, root, cwd=project_root),
        runner=runner,
        tool=tool,
    )
    return replace(
        report,
        diagnostics=tuple(finding for finding in report.diagnostics if not _serves_a_removed_block(root, finding)),
    )


def _serves_a_removed_block(root: Path, finding: Diagnostic) -> bool:
    if finding.rule_id != "terraform_unused_required_providers":
        return False
    unused = _UNUSED_PROVIDER.match(finding.message)
    module = (root / finding.location.path).parent
    return unused is not None and unused[1] in providers_of_removed_resources(module)


def _compose_report(root: Path, paths: tuple[Path, ...], runner: ProcessExecutor, *, version: str | None) -> ToolReport:
    try:  # ruff: ignore[too-many-statements-in-try-clause] -- one boundary owns static Compose output coverage.
        if version is None:
            message = "Compose static validation requires an explicit manifest [devops].compose_version consumer pin"
            raise NativeToolError(message)
        tool = checked_tool("docker", root=root, runner=runner, expected_version=version)
        files = tuple(argument for path in paths for argument in ("-f", str(path)))
        output = invoke(
            replace(tool, finding_exits=frozenset()),
            (
                "compose",
                "--env-file",
                os.devnull,
                *files,
                "config",
                "--no-interpolate",
                "--no-env-resolution",
                "--format",
                "json",
            ),
            root=root,
            runner=runner,
        )
        report = _table(parse_json(output.stdout))
        if not is_object_mapping(report.get("services")):
            message = "Compose static output must contain a services mapping"
            raise NativeToolError(message)
        return ToolReport("compose-static", Completion.COMPLETE, version=tool.version, file_count=len(paths))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return _failed("compose-static", error, len(paths))


type _DevopsSource = Literal["actionlint", "hadolint", "terraform", "tflint"]


def _diagnostic(
    source: _DevopsSource,
    rule: str,
    message: str,
    filename: str,
    root: Path,
    *,
    documents: dict[Path, SourceDocument],
    line: int,
    column: int,
    byte_column: bool = False,
    severity: Severity = Severity.ERROR,
) -> Diagnostic:
    path = _contained(root, filename)
    document = documents.get(path)
    if document is None:
        document = SourceDocument.read(path)
        documents[path] = document
    point = document.byte_point(line=line, column=column) if byte_column else document.point(line=line, column=column)
    if point is None:
        message = "Tool reported a position outside its source document"
        raise ValueError(message)
    return Diagnostic(
        rule, message, severity, source, Location(path.relative_to(root).as_posix(), position=point), rule_id=rule
    )


def _contained(root: Path, filename: str) -> Path:
    path = (root / filename).resolve()
    path.relative_to(root)
    if not path.is_file():
        message = "Selected or reported DevOps input is not a local file"
        raise ValueError(message)
    return path


def _table(value: object) -> dict[object, object]:
    if not is_object_mapping(value):
        message = "Expected a JSON object in native tool output"
        raise ValueError(message)
    return value


def _records(
    value: object,
) -> list[  # sarj-noqa: SARJ528 -- Native tool array records retain unchecked values.
    dict[object, object]
]:
    if not is_object_list(value):
        message = "Expected a JSON array in native tool output"
        raise ValueError(message)
    return [_table(item) for item in value]


def _text(value: Mapping[object, object], key: str) -> str:
    item = value.get(key)
    if not isinstance(item, str) or not item:
        message = f"Native tool output requires nonempty string {key}"
        raise ValueError(message)
    return item


def _integer(value: Mapping[object, object], key: str, *, minimum: int = 1) -> int:
    item = value.get(key)
    if not isinstance(item, int) or isinstance(item, bool) or item < minimum:
        message = f"Native tool output requires integer {key} >= {minimum}"
        raise ValueError(message)
    return item


def _failed(name: str, error: Exception | str, count: int) -> ToolReport:
    return ToolReport(
        name, Completion.FAILED, issues=(ExecutionIssue(name, "coverage-failure", str(error)),), file_count=count
    )
