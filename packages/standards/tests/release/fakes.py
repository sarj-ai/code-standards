from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import tarfile
from typing import TYPE_CHECKING, final

from sarj_standards.libs.release import ProcessResult


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from sarj_standards.libs.release.process import ProcessRunner


def process_runner(respond: Callable[[tuple[str, ...]], ProcessResult]) -> ProcessRunner:
    def run(
        argv: tuple[str, ...],
        *,
        cwd: Path,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
        capture_output: bool = False,  # ruff: ignore[unused-function-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        return respond(argv)

    return run


@final
class FakeRolloutRunner:
    def __init__(
        self,
        responses: list[tuple[int, str]] | None = None,
        *,
        probe_consumer_release: bool = True,
        closed_pull_responses: list[tuple[int, str]] | None = None,
        stderr: str = "",
    ) -> None:
        self.probe_consumer_release = probe_consumer_release
        self.responses: list[tuple[int, str]] = list(responses or [])
        self.closed_pull_responses: list[tuple[int, str]] = list(closed_pull_responses or [])
        self.stderr = stderr
        self.commands: list[tuple[str, ...]] = []
        self.environments: list[Mapping[str, str] | None] = []
        self.working_directories: list[Path | None] = []

    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        rendered = tuple(command)
        self.commands.append(rendered)
        self.environments.append(env)
        self.working_directories.append(cwd)
        if rendered[:2] == ("gh", "api") and "--paginate" in rendered and "state=closed" in rendered[-1]:
            returncode, stdout = self.closed_pull_responses.pop(0) if self.closed_pull_responses else (0, "[]")
        elif self.probe_consumer_release and cwd is not None and command[-1] == "--version" and "uvx" in command:
            version = command[command.index("--from") + 1].removeprefix("code-standards==")
            returncode, stdout = 0, f"code-standards {version}"
        else:
            default = "[]" if rendered[:3] == ("gh", "pr", "list") else ""
            returncode, stdout = self.responses.pop(0) if self.responses else (0, default)
        result = subprocess.CompletedProcess(rendered, returncode, stdout, self.stderr)
        if check and returncode:
            raise subprocess.CalledProcessError(returncode, rendered, output=stdout, stderr=self.stderr or None)
        return result


class FakeTypescriptReleaseRunner:
    package_root: Path
    npm_12_manifest: bool

    def __init__(self, package_root: Path, *, npm_12_manifest: bool = False) -> None:
        self.package_root = package_root
        self.npm_12_manifest = npm_12_manifest
        self.calls: list[tuple[str, ...]] = []

    def __call__(
        self,
        argv: tuple[str, ...],
        *,
        cwd: Path,
        capture_output: bool = False,  # ruff: ignore[unused-method-parameter] -- ProcessRunner fixes this keyword.
    ) -> ProcessResult:
        assert cwd == self.package_root
        self.calls.append(argv)
        if argv[:2] != ("npm", "pack"):
            return ProcessResult(0)
        destination = Path(argv[-1])
        archive = destination / "example-1.0.0.tgz"
        contents = b"export {};"
        with tarfile.open(archive, "w:gz") as package:
            license_info = tarfile.TarInfo("package/LICENSE")
            license_info.size = 3
            package.addfile(license_info, io.BytesIO(b"MIT"))
            manifest = b'{"name":"example","version":"1.0.0"}'
            manifest_info = tarfile.TarInfo("package/package.json")
            manifest_info.size = len(manifest)
            package.addfile(manifest_info, io.BytesIO(manifest))
            info = tarfile.TarInfo("package/dist/index.js")
            info.size = len(contents)
            package.addfile(info, io.BytesIO(contents))
        artifact = {"filename": archive.name, "files": [{"path": "dist/index.js"}]}
        report = {"example": artifact} if self.npm_12_manifest else [artifact]
        return ProcessResult(0, f"build output\n{json.dumps(report)}\n")
