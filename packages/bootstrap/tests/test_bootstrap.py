from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import os
import shutil
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest

from sarj_standards_bootstrap import cli as bootstrap


if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


def _manifest(root: Path, *, schema: int = 4, bundle: str = "5.16.5") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / bootstrap.MANIFEST_NAME).write_text(
        f"schema = {schema!r}\nbundle = {bundle!r}\n".replace("'", '"'),
        encoding="utf-8",
    )


def test_finds_nearest_manifest_from_nested_directory(tmp_path: Path) -> None:
    _manifest(tmp_path, bundle="1.2.3")
    nested = tmp_path / "one" / "two"
    nested.mkdir(parents=True)

    assert bootstrap.find_root(nested) == tmp_path


def test_explicit_root_is_removed_from_forwarded_arguments(tmp_path: Path) -> None:
    parsed = bootstrap.explicit_root(("check", "--root", "repo", "file.py"), cwd=tmp_path)

    assert parsed.root == tmp_path / "repo"
    assert parsed.forwarded == ("check", "file.py")


@pytest.mark.parametrize(
    "arguments",
    [("--root", "one", "--root=two"), ("--root",)],
    ids=["duplicate", "missing-value"],
)
def test_rejects_invalid_explicit_root(arguments: tuple[str, ...], tmp_path: Path) -> None:
    with pytest.raises(bootstrap.BootstrapError):
        bootstrap.explicit_root(arguments, cwd=tmp_path)


def test_missing_manifest_is_concise(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert bootstrap.main(("check",)) == 2

    assert bootstrap.MANIFEST_NAME in capsys.readouterr().err


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("not toml = [", "not valid TOML"),
        ('schema = 2\nbundle = "1.2.3"\n', "schema must be one of 3, 4"),
        ('schema = 3\nbundle = "latest"\n', "exact canonical X.Y.Z"),
        ('schema = 3\nbundle = "01.2.3"\n', "exact canonical X.Y.Z"),
        ("schema = 3\nbundle = 123\n", "exact canonical X.Y.Z"),
    ],
)
def test_rejects_invalid_manifest(tmp_path: Path, contents: str, message: str) -> None:
    (tmp_path / bootstrap.MANIFEST_NAME).write_text(contents, encoding="utf-8")

    with pytest.raises(bootstrap.BootstrapError, match=message):
        bootstrap.bundle(tmp_path)


@pytest.mark.parametrize("schema", [3, 4])
def test_accepts_supported_manifest_schemas(tmp_path: Path, schema: int) -> None:
    _manifest(tmp_path, schema=schema, bundle="1.2.3")

    assert bootstrap.bundle(tmp_path) == "1.2.3"


@pytest.mark.parametrize(
    ("bundle", "python"),
    [("5.16.5", "3.14"), ("8.39.0", "3.14"), ("8.40.0", "3.15.3"), ("8.100.0", "3.15.3")],
)
def test_execs_exact_bundle_and_preserves_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bundle: str, python: str
) -> None:
    _manifest(tmp_path, bundle=bundle)
    nested = tmp_path / "nested"
    nested.mkdir()
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_INDEX_URL", "https://packages.example/simple")
    monkeypatch.setenv("SSL_CERT_FILE", "/certificates/enterprise.pem")
    monkeypatch.setenv("SARJ_LOCAL_CHECK_STATE_DIR", str(tmp_path / "state"))

    def fake_which(_name: str) -> str:
        return "/tools/uvx"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the test controls the process-global executable lookup.
        shutil, "which", fake_which
    )
    captured: dict[str, object] = {}

    def fake_execute(arguments: tuple[str, ...], environment: dict[str, str], **_options: str | None) -> None:
        captured.update(arguments=arguments, environment=environment)
        message = "exec sentinel"
        raise RuntimeError(message)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the real boundary starts the pinned release.
        bootstrap, "supervise", fake_execute
    )

    with pytest.raises(RuntimeError, match="exec sentinel"):
        bootstrap.run(("check", "src"), cwd=nested)

    assert captured["arguments"] == (
        "/tools/uvx",
        "--no-config",
        "--isolated",
        "--python",
        python,
        "--from",
        f"code-standards=={bundle}",
        "code-standards",
        "--root",
        str(tmp_path),
        "check",
        "src",
    )
    captured_environment = captured["environment"]
    assert isinstance(captured_environment, dict)
    if python == "3.15.3":
        assert (
            captured_environment["UV_PYTHON_DOWNLOADS_JSON_URL"]
            == "https://raw.githubusercontent.com/astral-sh/uv/5fa93ac02c84eea0a6dd6eb672562b94d79a75a6/crates/uv-python-managed/download-metadata.json"
        )
    assert captured_environment["UV_OFFLINE"] == "1"
    assert captured_environment["UV_INDEX_URL"] == "https://packages.example/simple"
    assert captured_environment["SSL_CERT_FILE"] == "/certificates/enterprise.pem"


def test_windows_waits_for_standards_and_forwards_its_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_run(
        arguments: tuple[str, ...],
        *,
        env: dict[str, str],
        check: bool,
        shell: bool,
    ) -> subprocess.CompletedProcess[str]:
        captured.update(arguments=arguments, environment=env, check=check, shell=shell)
        return subprocess.CompletedProcess(arguments, 17)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- subprocess dispatch is the global boundary under test.
        subprocess, "run", fake_run
    )

    with pytest.raises(SystemExit) as raised:
        bootstrap.execute(("C:/tools/uvx.exe", "check"), {"UV_OFFLINE": "1"}, platform="nt")

    assert raised.value.code == 17
    assert captured == {
        "arguments": ("C:/tools/uvx.exe", "check"),
        "environment": {"UV_OFFLINE": "1"},
        "check": False,
        "shell": False,
    }


@pytest.fixture
def fake_uvx(tmp_path: Path) -> Path:
    if os.name == "nt":
        executable = tmp_path / "uvx.cmd"
        executable.write_text("@echo off\r\necho cwd=%CD%\r\necho args=%*\r\nexit /b 7\r\n", encoding="utf-8")
    else:
        executable = tmp_path / "uvx"
        executable.write_text(
            "#!/bin/sh\nprintf 'cwd=%s\\n' \"$PWD\"\nprintf 'args=%s\\n' \"$*\"\nexit 7\n",
            encoding="utf-8",
        )
        executable.chmod(0o755)
    return executable


def test_fake_uvx_receives_arguments_and_owns_exit_status(tmp_path: Path, fake_uvx: Path) -> None:
    repo = tmp_path / "repo"
    _manifest(repo, bundle="9.8.7")
    nested = repo / "nested"
    nested.mkdir()
    environment = os.environ.copy()  # ruff: ignore[banned-api] — preserve the test runner's Python path.
    environment["PATH"] = f"{fake_uvx.parent}{os.pathsep}{environment['PATH']}"
    environment["SARJ_LOCAL_CHECK_STATE_DIR"] = str(tmp_path / "state")
    completed = subprocess.run(
        [sys.executable, "-c", "import sarj_standards_bootstrap as b; b.main(['check'])"],
        cwd=nested,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 7
    assert f"cwd={nested}" in completed.stdout
    assert "--from code-standards==9.8.7 code-standards" in completed.stdout
    assert f"--root {repo} check" in completed.stdout


_FAKE_UV_SCRIPT = """\
import os, pathlib, sys
log = pathlib.Path(os.environ["FAKE_UV_LOG"])
with log.open("a", encoding="utf-8") as handle:
    handle.write(" ".join(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_UV_FAIL") == "1":
    raise SystemExit(1)
if sys.argv[1] == "venv":
    env_dir = pathlib.Path(sys.argv[-1])
    (env_dir / "bin").mkdir(parents=True, exist_ok=True)
    py = env_dir / "bin" / "python"
    py.write_text("#!/bin/sh\\nexit 0\\n", encoding="utf-8")
    py.chmod(0o755)
elif sys.argv[1] == "pip" and sys.argv[2] == "install":
    py_path = pathlib.Path(sys.argv[sys.argv.index("--python") + 1])
    env_dir = py_path.parent.parent
    version = sys.argv[-1].split("==", 1)[1]
    dist = env_dir / "lib" / "python3.15" / "site-packages" / f"code_standards-{version}.dist-info"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "METADATA").write_text(f"Name: code-standards\\nVersion: {version}\\n", encoding="utf-8")
    exe = env_dir / "bin" / "code-standards"
    exe.write_text(
        f"#!/bin/sh\\nprintf 'cached=%s path0=%s args=%s\\\\n' {version!r} \\"${{PATH%%:*}}\\" \\"$*\\"\\nexit 11\\n",
        encoding="utf-8",
    )
    exe.chmod(0o755)
"""


def _install_fake_uv_toolchain(tools_dir: Path) -> None:
    tools_dir.mkdir(parents=True, exist_ok=True)
    uv = tools_dir / "uv"
    uv.write_text(f"#!{sys.executable}\n{_FAKE_UV_SCRIPT}", encoding="utf-8")
    uv.chmod(0o755)
    uvx = tools_dir / "uvx"
    uvx.write_text("#!/bin/sh\nprintf 'uvx_fallback=%s\\n' \"$*\"\nexit 13\n", encoding="utf-8")
    uvx.chmod(0o755)


def _run_bootstrap(
    cwd: Path,
    *,
    tools_dir: Path,
    cache_home: Path,
    state_dir: Path,
    uv_log: Path,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()  # ruff: ignore[banned-api] -- preserve test runner Python path.
    environment["PATH"] = f"{tools_dir}{os.pathsep}{environment['PATH']}"
    environment["XDG_CACHE_HOME"] = str(cache_home)
    environment["SARJ_LOCAL_CHECK_STATE_DIR"] = str(state_dir)
    environment["FAKE_UV_LOG"] = str(uv_log)
    if extra_env:
        environment.update(extra_env)
    return subprocess.run(
        [sys.executable, "-c", "import sarj_standards_bootstrap as b; raise SystemExit(b.main(['check', '--staged']))"],
        cwd=cwd,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_cold_cache_provisions_once_and_warm_cache_skips_uv_and_uvx(tmp_path: Path) -> None:
    repo, tools = tmp_path / "repo", tmp_path / "tools"
    _manifest(repo, bundle="9.8.7")
    _install_fake_uv_toolchain(tools)
    cache_home, state_dir, uv_log = tmp_path / "cache", tmp_path / "state", tmp_path / "uv.log"

    cold = _run_bootstrap(repo, tools_dir=tools, cache_home=cache_home, state_dir=state_dir, uv_log=uv_log)
    cold_uv_calls = uv_log.read_text(encoding="utf-8").splitlines()
    warm = _run_bootstrap(
        repo, tools_dir=tools, cache_home=cache_home, state_dir=state_dir, uv_log=uv_log, extra_env={"UV_OFFLINE": "1"}
    )

    assert (cold.returncode, warm.returncode) == (11, 11)
    assert "cached=9.8.7 " in cold.stdout
    assert f"cached=9.8.7 path0={cache_home / 'sarj' / 'standards-envs'}" in warm.stdout
    assert f"--root {repo} check --staged" in warm.stdout
    assert len(cold_uv_calls) == len(uv_log.read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_cache_isolates_bundle_version_and_index_policy(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _manifest(repo, bundle="9.8.7")
    tools = tmp_path / "tools"
    _install_fake_uv_toolchain(tools)
    cache_home, state_dir, uv_log = tmp_path / "cache", tmp_path / "state", tmp_path / "uv.log"

    first = _run_bootstrap(repo, tools_dir=tools, cache_home=cache_home, state_dir=state_dir, uv_log=uv_log)
    mirror = _run_bootstrap(
        repo,
        tools_dir=tools,
        cache_home=cache_home,
        state_dir=state_dir,
        uv_log=uv_log,
        extra_env={"UV_INDEX_URL": "https://mirror.example/simple"},
    )
    _manifest(repo, bundle="9.8.8")
    bumped = _run_bootstrap(repo, tools_dir=tools, cache_home=cache_home, state_dir=state_dir, uv_log=uv_log)

    assert first.returncode == 11
    assert mirror.returncode == 11
    assert bumped.returncode == 11
    assert "cached=9.8.8 " in bumped.stdout
    assert len(uv_log.read_text(encoding="utf-8").splitlines()) == 6


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_cache_reprovisions_when_dist_info_is_missing(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _manifest(repo, bundle="9.8.7")
    tools = tmp_path / "tools"
    _install_fake_uv_toolchain(tools)
    cache_home, state_dir, uv_log = tmp_path / "cache", tmp_path / "state", tmp_path / "uv.log"

    _run_bootstrap(repo, tools_dir=tools, cache_home=cache_home, state_dir=state_dir, uv_log=uv_log)
    metadata = next((cache_home / "sarj" / "standards-envs").rglob("METADATA"))
    metadata.unlink()
    rebuilt = _run_bootstrap(repo, tools_dir=tools, cache_home=cache_home, state_dir=state_dir, uv_log=uv_log)

    assert rebuilt.returncode == 11
    assert len(uv_log.read_text(encoding="utf-8").splitlines()) == 4


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_uv_no_cache_bypasses_persistent_env_and_uses_uvx(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _manifest(repo, bundle="9.8.7")
    tools = tmp_path / "tools"
    _install_fake_uv_toolchain(tools)
    cache_home, state_dir, uv_log = tmp_path / "cache", tmp_path / "state", tmp_path / "uv.log"

    completed = _run_bootstrap(
        repo,
        tools_dir=tools,
        cache_home=cache_home,
        state_dir=state_dir,
        uv_log=uv_log,
        extra_env={"UV_NO_CACHE": "1"},
    )

    assert completed.returncode == 13
    assert "uvx_fallback=" in completed.stdout
    assert not uv_log.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_provision_failure_cleans_partial_env_and_falls_back_to_uvx(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _manifest(repo, bundle="9.8.7")
    tools = tmp_path / "tools"
    _install_fake_uv_toolchain(tools)
    cache_home, state_dir, uv_log = tmp_path / "cache", tmp_path / "state", tmp_path / "uv.log"

    completed = _run_bootstrap(
        repo,
        tools_dir=tools,
        cache_home=cache_home,
        state_dir=state_dir,
        uv_log=uv_log,
        extra_env={"FAKE_UV_FAIL": "1"},
    )

    assert completed.returncode == 13
    assert "uvx_fallback=" in completed.stdout
    assert not [entry for entry in (cache_home / "sarj" / "standards-envs").glob("v1-*") if entry.is_dir()]


def _seed_stale_envs(cache_root: Path, count: int) -> None:
    stale_time = 1000.0
    for idx in range(count):
        entry = cache_root / f"v1-9.0.{idx}-py3.15.3-linux-x86_64-000000000000"
        entry.mkdir()
        stamp = entry / ".sarj-ready.json"
        stamp.write_text("{}", encoding="utf-8")
        os.utime(stamp, (stale_time + idx, stale_time + idx))


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_prune_old_envs_removes_only_stale_entries_beyond_budget(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _manifest(repo, bundle="9.8.7")
    tools = tmp_path / "tools"
    _install_fake_uv_toolchain(tools)
    cache_home, state_dir, uv_log = tmp_path / "cache", tmp_path / "state", tmp_path / "uv.log"
    envs_root = cache_home / "sarj" / "standards-envs"
    envs_root.mkdir(parents=True)
    _seed_stale_envs(envs_root, 5)

    completed = _run_bootstrap(repo, tools_dir=tools, cache_home=cache_home, state_dir=state_dir, uv_log=uv_log)

    remaining = sorted(entry.name for entry in envs_root.iterdir() if entry.is_dir())
    assert completed.returncode == 11
    assert "v1-9.0.0-py3.15.3-linux-x86_64-000000000000" not in remaining
    assert len(remaining) == 4


@dataclass(frozen=True, slots=True)
class _Launcher:
    root: Path

    def environment(self) -> dict[str, str]:
        return {
            **os.environ,  # ruff: ignore[banned-api] -- preserve test runner Python path.
            "PATH": f"{self.root / 'tools'}{os.pathsep}{os.environ['PATH']}",  # ruff: ignore[banned-api] -- preserve test runner tools.
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "SARJ_LOCAL_CHECK_STATE_DIR": str(self.root / "state"),
            "SARJ_LOCAL_CHECK_JOBS": "1",
            "FAKE_UV_LOG": str(self.root / "uv.log"),
            "CI": "false",
        }

    @contextmanager
    def started(self, command: str, *, sign_of_life: str) -> Generator[subprocess.Popen[str]]:
        launch = f"import sarj_standards_bootstrap as b; raise SystemExit(b.main([{command!r}, 'src']))"
        output = self.root / "output.txt"
        with (
            output.open("w", encoding="utf-8") as sink,
            subprocess.Popen(
                [sys.executable, "-c", launch],
                cwd=self.root / "old",
                env=self.environment(),
                stdout=sink,
                stderr=subprocess.STDOUT,
                text=True,
            ) as process,
        ):
            try:
                deadline = time.monotonic() + 20
                while sign_of_life not in output.read_text(encoding="utf-8"):
                    assert process.poll() is None, output.read_text(encoding="utf-8")
                    assert time.monotonic() < deadline, output.read_text(encoding="utf-8")
                    time.sleep(0.02)
                yield process
            finally:
                process.kill()

    def run(self, repo: str, *, before: str = "", redirect: str = "") -> subprocess.CompletedProcess[str]:
        launch = f"{before}\nimport sarj_standards_bootstrap as b; raise SystemExit(b.main(['analyze']))"
        return subprocess.run(
            ["/bin/sh", "-c", f'exec "$0" -c "$1" {redirect}', sys.executable, launch],
            cwd=self.root / repo,
            env=self.environment(),
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )

    def install_newer_release(self, bundle: str) -> None:
        for stamp in self.root.glob("cache/sarj/standards-envs/*/.sarj-ready.json"):
            os.utime(stamp, (2000, 2000))
        os.utime(self.old_env() / ".sarj-ready.json", (1000, 1000))
        _manifest(self.root / "new", bundle=bundle)
        self.run("new")

    def in_use_lock(self) -> Path:
        env = self.old_env()
        return env.with_name(f"{env.name}.in-use.lock")

    def old_env(self) -> Path:
        [stamp] = self.root.glob("cache/sarj/standards-envs/v1-9.8.7-*/.sarj-ready.json")
        return stamp.parent


@pytest.fixture
def launcher(tmp_path: Path) -> _Launcher:
    _manifest(tmp_path / "old", bundle="9.8.7")
    _install_fake_uv_toolchain(tmp_path / "tools")
    created = _Launcher(tmp_path)
    created.run("old")
    envs = tmp_path / "cache" / "sarj" / "standards-envs"
    for number in range(4):
        env = envs / f"v1-9.9.{number}-py3.15.3-linux-x86_64-000000000000"
        env.mkdir()
        (env / ".sarj-ready.json").write_text("{}", encoding="utf-8")
    return created


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
@pytest.mark.parametrize("command", ["check", "fix"])
def test_an_environment_stays_until_its_command_ends(launcher: _Launcher, command: str) -> None:
    env, finish = launcher.old_env(), launcher.root / "finish"
    script = env / "bin" / "code-standards"
    script.write_text(
        f"#!/bin/sh\necho judging\nwhile [ ! -e '{finish}' ]; do sleep 0.05; done\ncat \"$0\" >/dev/null && exit 11\n",
        encoding="utf-8",
    )

    with launcher.started(command, sign_of_life="judging") as process:
        launcher.install_newer_release("9.9.8")
        finish.touch()
        status = process.wait(timeout=20)

    assert status == 11
    launcher.install_newer_release("9.9.9")
    assert not env.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_an_environment_stays_while_its_check_waits_for_a_slot(launcher: _Launcher) -> None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX lock only.

    (launcher.root / "state").mkdir(exist_ok=True)
    with (launcher.root / "state" / "slot-0.lock").open("a+", encoding="utf-8") as slot:
        fcntl.flock(slot, fcntl.LOCK_EX)
        with launcher.started("check", sign_of_life="waiting for") as process:
            launcher.install_newer_release("9.9.8")
            fcntl.flock(slot, fcntl.LOCK_UN)
            status = process.wait(timeout=20)

    assert status == 11


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_a_failed_installation_leaves_the_environment_that_another_one_builds(launcher: _Launcher) -> None:
    env = launcher.old_env()
    (env / ".sarj-ready.json").unlink()
    lock = env.with_name(f"{env.name}.lock")
    lock.unlink()
    lock.mkdir()

    launcher.run("old")

    assert env.is_dir()


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_two_commands_share_an_environment(launcher: _Launcher) -> None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX lock only.

    with launcher.in_use_lock().open("a+", encoding="utf-8") as other_command:
        fcntl.flock(other_command, fcntl.LOCK_SH)

        assert launcher.run("old").returncode == 11


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_an_environment_deleted_just_before_its_use_is_built_again(launcher: _Launcher) -> None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX lock only.

    env = launcher.old_env()
    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        launcher.in_use_lock().open("a+", encoding="utf-8") as deletion,
    ):
        fcntl.flock(deletion, fcntl.LOCK_EX)
        started = pool.submit(launcher.run, "old")
        time.sleep(1)
        shutil.rmtree(env)
        fcntl.flock(deletion, fcntl.LOCK_UN)

        assert started.result().returncode == 11


_REPORT_REMOVALS = """
import fcntl, shutil
remove = shutil.rmtree
def rmtree(path, **options):
    with open(f"{path}.lock", "a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("removed under the lock", flush=True)
        else:
            print("removed without the lock", flush=True)
    remove(path, **options)
shutil.rmtree = rmtree
"""


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_a_failed_build_is_removed_before_another_one_can_start(
    launcher: _Launcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    (launcher.old_env() / ".sarj-ready.json").unlink()
    monkeypatch.setenv("FAKE_UV_FAIL", "1")

    output = launcher.run("old", before=_REPORT_REMOVALS).stdout

    assert output.count("removed under the lock") == 2
    assert "removed without the lock" not in output


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_a_lock_that_cannot_be_opened_stops_nobody(launcher: _Launcher) -> None:
    lock = launcher.in_use_lock()
    lock.unlink(missing_ok=True)
    lock.symlink_to(lock)

    assert launcher.run("old").returncode == 11


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_closed_streams_stay_closed_for_the_command(launcher: _Launcher) -> None:
    script, taken = launcher.old_env() / "bin" / "code-standards", launcher.root / "taken"
    script.write_text(
        f"#!/bin/sh\n(exec 9>&1) && touch '{taken}'\n(exec 9>&2) && touch '{taken}'\nexit 11\n", encoding="utf-8"
    )

    assert launcher.run("old", redirect=">&- 2>&-").returncode == 11
    assert not taken.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_a_machine_that_cannot_cache_gets_no_files(launcher: _Launcher) -> None:
    shutil.rmtree(launcher.root / "cache")
    (launcher.root / "tools" / "uv").unlink()

    assert launcher.run("old").returncode == 13
    assert not (launcher.root / "cache").exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_a_ready_environment_needs_no_uv(launcher: _Launcher) -> None:
    (launcher.root / "tools" / "uv").unlink()

    assert launcher.run("old").returncode == 11


@pytest.mark.skipif(os.name != "posix", reason="POSIX persistent venv cache")
def test_a_lock_that_is_read_only_here_keeps_no_idle_environment(launcher: _Launcher) -> None:
    env = launcher.old_env()
    launcher.in_use_lock().chmod(0o444)

    launcher.install_newer_release("9.9.8")

    assert not env.exists()
