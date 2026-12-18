from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.linting.devops_tools import MISE_REFS, TOOLS
from sarj_standards.libs.release import native_test_setup


_SERVICE_INSTALLER = Path(__file__).resolve().parents[4] / ".github/scripts/setup-native-config-tests.sh"
_PIN = re.compile(r"^  ([0-9a-f]{64}):(\S+\.deb)$", re.MULTILINE)
_ARCHIVES = tuple(pin[2] for pin in _PIN.finditer(_SERVICE_INSTALLER.read_text()))
_NATIVE_FIXTURE = r"""
import os
from pathlib import Path
import sys

root = Path(os.environ["NATIVE_FIXTURE"])
case = os.environ["NATIVE_CASE"]
name = Path(sys.argv[0]).name
args = sys.argv[1:]
with (root / "events").open("a") as stream:
    stream.write(f"{name} {' '.join(args)}\n")
if name == "dpkg-deb":
    assert args[0] == "--extract"
    Path(args[2]).mkdir(parents=True, exist_ok=True)
    raise SystemExit(0)
archive = args[-1].removeprefix("https://launchpad.net/ubuntu/+archive/primary/+files/")
assert "/" not in archive
if case == "missing":
    raise SystemExit(22)
Path(args[args.index("--output") + 1]).write_bytes(b"wrong" if case == "wrong-bytes" else archive.encode())
"""


@pytest.fixture
def native_service_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if shutil.which("bash") is None or shutil.which("sha256sum") is None:
        pytest.skip("Native service archive checks require Bash and sha256sum")
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for name in ("curl", "dpkg-deb"):
        executable = binaries / name
        executable.write_text(f"#!{sys.executable}\n{_NATIVE_FIXTURE}")
        executable.chmod(0o755)
    installer = tmp_path / "setup-native-config-tests.sh"
    installer.write_text(
        _PIN.sub(
            lambda pin: f"  {hashlib.sha256(pin[2].encode()).hexdigest()}:{pin[2]}", _SERVICE_INSTALLER.read_text()
        )
    )
    monkeypatch.setenv("PATH", str(binaries), prepend=os.pathsep)
    monkeypatch.setenv("NATIVE_FIXTURE", str(tmp_path))
    monkeypatch.setenv("GITHUB_PATH", str(tmp_path / "github-path"))
    return tmp_path


def _seed_cache(root: Path, case: str) -> Path:
    archives = root / "archives"
    archives.mkdir()
    for name in _ARCHIVES:
        if case == "symlink-cache":
            (root / name).write_bytes(name.encode())
            (archives / name).symlink_to(root / name)
        elif case != "download":
            (archives / name).write_bytes(b"corrupt" if case == "corrupt-cache" else name.encode())
    return archives


def _events(root: Path, tool: str) -> int:
    events = root / "events"
    return sum(event.startswith(f"{tool} ") for event in events.read_text().splitlines()) if events.exists() else 0


@pytest.mark.parametrize(
    ("case", "downloads"), [("download", 3), ("cached", 0), ("corrupt-cache", 3), ("symlink-cache", 3)]
)
def test_native_services_preserve_exact_pins_and_verified_bytes(
    native_service_fixture: Path, monkeypatch: pytest.MonkeyPatch, case: str, downloads: int
) -> None:
    root = native_service_fixture
    archives = _seed_cache(root, case)
    monkeypatch.setenv("NATIVE_CASE", case)
    result = subprocess.run(
        ("bash", str(root / "setup-native-config-tests.sh"), str(archives)),
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert _events(root, "dpkg-deb") == 3
    assert _events(root, "curl") == downloads
    assert all(
        not (archives / name).is_symlink() and (archives / name).read_bytes() == name.encode() for name in _ARCHIVES
    )
    assert (root / "github-path").read_text().splitlines() == [
        str(archives / "root/usr/sbin"),
        str(archives / "root/usr/bin"),
    ]
    assert not list(archives.glob(".native-packages.*"))


@pytest.mark.parametrize(
    ("case", "prefix", "status"),
    [("wrong-bytes", "", 1), ("missing", "", 22), ("unsafe", "../", 1)],
)
def test_native_services_fail_closed_before_extracting_or_exporting_paths_probe1(
    native_service_fixture: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    prefix: str,
    status: int,
) -> None:
    root = native_service_fixture
    installer = root / "setup-native-config-tests.sh"
    installer.write_text(installer.read_text().replace(f":{_ARCHIVES[0]}", f":{prefix}{_ARCHIVES[0]}"))
    monkeypatch.setenv("NATIVE_CASE", case)
    result = subprocess.run(
        ("bash", str(installer), str(root / "archives")), check=False, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == status, result.stderr
    assert _events(root, "curl") == (0 if prefix else 1)
    assert _events(root, "dpkg-deb") == 0
    assert not (root / "github-path").exists()
    assert not (root / "archives/root").exists()
    assert not (root / "archives" / _ARCHIVES[0]).exists()
    assert not list((root / "archives").glob(".native-packages.*"))


@pytest.mark.parametrize("failing_tool", ["mise", "uvx"])
def test_integration_installer_failure_preserves_consumer_optouts_and_stops_before_path_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing_tool: str
) -> None:
    workflow = tmp_path / ".github/workflows/ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "name: Test\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo fixture\n"
    )
    adopted = manifest.Manifest(version=manifest.adopted_version(), configs=(), python_dest=".", typescript_dest=".")
    configuration = tmp_path / manifest.MANIFEST_NAME
    configuration.write_text(adopted.render())
    original = configuration.read_bytes()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for tool in ("mise", "uvx"):
        executable = binaries / tool
        executable.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "from pathlib import Path\n"
            f"Path({str(tmp_path / (tool + '.json'))!r}).write_text(json.dumps(sys.argv[1:]))\n"
            f"sys.exit({7 if tool == failing_tool else 0})\n"
        )
        executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(binaries))
    output = tmp_path / "github-path"
    monkeypatch.setenv("GITHUB_PATH", str(output))
    assert native_test_setup.setup(tmp_path) == 7
    command: object = json.loads((tmp_path / "mise.json").read_text())  # pyright: ignore[reportAny] -- JSON command recording boundary.
    required = ("actionlint", "helm", "knip", "kube-linter", "kubeconform", "shellcheck", "shfmt")
    assert command == [
        "--no-config",
        "--no-env",
        "--no-hooks",
        "install",
        *(f"{MISE_REFS[name]}@{TOOLS[name].version}" for name in required),
    ]
    security_install = tmp_path / "uvx.json"
    if failing_tool == "uvx":
        security_command: object = json.loads(security_install.read_text())  # pyright: ignore[reportAny] -- JSON command recording boundary.
        assert security_command == [
            "--no-config",
            "--isolated",
            "--python",
            "3.12",
            "--from",
            "zizmor==1.33.1",
            "zizmor",
            "--version",
        ]
    else:
        assert not security_install.exists()
    assert configuration.read_bytes() == original
    assert not output.exists()
