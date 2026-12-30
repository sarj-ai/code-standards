from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import timedelta
from email.message import Message
import hashlib
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, NamedTuple, Protocol, Unpack, runtime_checkable
from urllib.error import HTTPError

import pytest


if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import JsonValue

    from tests.call_contracts import SubprocessOptions


@dataclass(slots=True)
class _CallbackState:
    attempts: int = 0
    calls: int = 0
    now: float = 0.0


@runtime_checkable
class PublicationVerifier(Protocol):
    def main(self, argv: list[str] | None = None) -> int: ...

    def verify_pypi(
        self,
        dist: Path,
        projects: tuple[str, ...],
        environment: str,
        *,
        clock: Callable[[], float] = ...,
        sleeper: Callable[[float], None] = ...,
    ) -> None: ...

    def verify_npm(
        self,
        tarball: Path,
        *,
        commit: str,
        environment: str,
        clock: Callable[[], float] = ...,
        sleeper: Callable[[float], None] = ...,
    ) -> None: ...

    def retry_npm_stage[T](
        self,
        stage: str,
        operation: Callable[[], T],
        *,
        timeout: timedelta,
        clock: Callable[[], float],
        sleeper: Callable[[float], None],
    ) -> T: ...

    def _npm_artifact(
        self,
        tarball: Path,
        identity: PackageIdentity,
    ) -> object: ...  # sarj-noqa: SARJ528 -- Stage seam permits opaque test sentinels.

    def attested_commit_matches_current_tree(self, package: str, attested: str, current: str) -> bool: ...


class PackageIdentity(NamedTuple):
    name: str
    version: str


@pytest.fixture
def verifier(monkeypatch: pytest.MonkeyPatch) -> PublicationVerifier:
    path = Path(__file__).resolve().parents[4] / ".github/scripts/verify_registry_publication.py"
    spec = importlib.util.spec_from_file_location("registry_publication_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)

    def identity(_tarball: Path) -> PackageIdentity:
        return PackageIdentity("@example/plugin", "1.2.3")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- fixture replaces live npm identity discovery
        module, "_npm_identity", identity
    )
    assert isinstance(module, PublicationVerifier)
    return module


def _argv() -> list[str]:
    return ["npm", "--publish", "--tarball", "package.tgz", "--commit", "commit", "--environment", "publisher"]


def _missing(_identity: PackageIdentity) -> bool:
    return False


@pytest.mark.parametrize(
    ("exists", "expected_events"),
    [(True, ["lookup", "verify"]), (False, ["lookup", "publish", "verify"])],
    ids=("already-published", "new-publication"),
)
def test_publish_command_is_idempotent(
    verifier: PublicationVerifier,
    monkeypatch: pytest.MonkeyPatch,
    *,
    exists: bool,
    expected_events: list[str],
) -> None:
    events: list[str] = []

    def lookup(_identity: PackageIdentity) -> bool:
        events.append("lookup")
        return exists

    def run(argv: tuple[str, ...], *, check: bool, timeout: int) -> None:
        events.append("publish")
        assert argv == ("npm", "publish", "package.tgz", "--access", "public", "--ignore-scripts")
        assert check
        assert timeout == 120

    def verify(tarball: Path, *, commit: str, environment: str) -> None:
        events.append("verify")
        assert (tarball, commit, environment) == (Path("package.tgz"), "commit", "publisher")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test controls the remote npm registry lookup
        verifier, "_npm_version_exists", lookup
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test records npm publication without spawning npm
        subprocess, "run", run
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test records post-publication registry verification
        verifier, "verify_npm", verify
    )

    assert verifier.main(_argv()) == 0
    assert events == expected_events


def test_ambiguous_publish_failure_is_accepted_only_after_exact_verification(
    verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch
) -> None:
    callback_state = _CallbackState(calls=0)
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test forces the remote npm package to be absent
        verifier, "_npm_version_exists", _missing
    )

    def publish(
        _argv: tuple[str, ...],
        *,
        check: bool,  # ruff: ignore[unused-function-parameter] -- subprocess.run fixes this keyword.
        timeout: int,  # ruff: ignore[unused-function-parameter] -- subprocess.run fixes this keyword.
    ) -> None:
        raise subprocess.CalledProcessError(1, "npm publish")

    def verify(
        _tarball: Path,
        *,
        commit: str,  # ruff: ignore[unused-function-parameter] -- The provenance verifier fixes this keyword.
        environment: str,  # ruff: ignore[unused-function-parameter] -- The provenance verifier fixes this keyword.
    ) -> None:
        callback_state.calls += 1

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test injects an ambiguous npm subprocess failure
        subprocess, "run", publish
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test controls registry convergence after npm failure
        verifier, "verify_npm", verify
    )

    assert verifier.main(_argv()) == 0
    assert callback_state.calls == 1


def test_ambiguous_publish_and_verification_failure_reports_failure(
    verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test forces the remote npm package to be absent
        verifier, "_npm_version_exists", _missing
    )

    def publish(
        _argv: tuple[str, ...],
        *,
        check: bool,  # ruff: ignore[unused-function-parameter] -- subprocess.run fixes this keyword.
        timeout: int,  # ruff: ignore[unused-function-parameter] -- subprocess.run fixes this keyword.
    ) -> None:
        raise subprocess.CalledProcessError(1, "npm publish")

    def reject(
        _tarball: Path,
        *,
        commit: str,  # ruff: ignore[unused-function-parameter] -- The provenance verifier fixes this keyword.
        environment: str,  # ruff: ignore[unused-function-parameter] -- The provenance verifier fixes this keyword.
    ) -> None:
        msg = "registry never converged"
        raise OSError(msg)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test injects an ambiguous npm subprocess failure
        subprocess, "run", publish
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test injects registry non-convergence after npm failure
        verifier, "verify_npm", reject
    )

    assert verifier.main(_argv()) == 2
    error = capsys.readouterr().err
    assert "ambiguous failure" in error
    assert "registry never converged" in error


def test_retry_stage_respects_retry_after_then_uses_backoff(verifier: PublicationVerifier) -> None:
    callback_state = _CallbackState(now=0.0)
    waits: list[float] = []
    callback_state.attempts = 0

    def clock() -> float:
        return callback_state.now

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        callback_state.now += seconds

    def operation() -> str:
        callback_state.attempts += 1
        if callback_state.attempts == 1:
            headers = Message()
            headers["Retry-After"] = "7"
            url = "https://registry.example"
            raise HTTPError(url, 429, "busy", headers, None)
        if callback_state.attempts == 2:
            msg = "temporary resolver failure"
            raise OSError(msg)
        return "ready"

    assert (
        verifier.retry_npm_stage("test", operation, timeout=timedelta(minutes=1), clock=clock, sleeper=sleep) == "ready"
    )
    assert waits == [7.0, 10.0]


@pytest.mark.parametrize("status", [401, 403], ids=("unauthorized", "forbidden"))
def test_retry_stage_fails_fast_on_nonretryable_http_status(verifier: PublicationVerifier, status: int) -> None:
    sleeps: list[float] = []

    def operation() -> None:
        url = "https://registry.example"
        raise HTTPError(url, status, "denied", Message(), None)

    with pytest.raises(HTTPError):
        verifier.retry_npm_stage(
            "test",
            operation,
            timeout=timedelta(minutes=1),
            clock=lambda: 0,
            sleeper=sleeps.append,
        )
    assert sleeps == []


def test_retry_stage_has_a_bounded_monotonic_deadline(verifier: PublicationVerifier) -> None:
    callback_state = _CallbackState(now=0.0)
    waits: list[float] = []

    def clock() -> float:
        return callback_state.now

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        callback_state.now += seconds

    def fail() -> None:
        msg = "offline"
        raise OSError(msg)

    with pytest.raises(Exception, match="did not converge within"):
        verifier.retry_npm_stage("test", fail, timeout=timedelta(seconds=12), clock=clock, sleeper=sleep)
    assert waits == [5.0, 7.0]


def test_npm_verification_has_independent_stage_budgets(
    verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch
) -> None:
    stages: list[tuple[str, timedelta]] = []
    identity = PackageIdentity("@example/plugin", "1.2.3")
    artifact = object()

    def retry[T](
        stage: str,
        operation: Callable[[], T],
        *,
        timeout: timedelta,
        clock: Callable[[], float],  # ruff: ignore[unused-function-parameter] -- The retry stage fixes this keyword.
        sleeper: Callable[[float], None],  # ruff: ignore[unused-function-parameter] -- The retry stage fixes this keyword.
    ) -> T:
        stages.append((stage, timeout))
        return operation()

    def read_identity(_tarball: Path) -> PackageIdentity:
        return identity

    def read_artifact(
        _tarball: Path,
        _identity: PackageIdentity,
    ) -> object:  # sarj-noqa: SARJ528 -- Return the uninspected identity sentinel.
        return artifact

    def verify_provenance(
        _artifact: object,  # sarj-noqa: SARJ528 -- Timeout test does not inspect artifacts.
        *,
        commit: str,
        environment: str,
    ) -> None:
        """Treat provenance as already verified while exercising publication timeouts."""

    def verify_installability(_identity: PackageIdentity, _consumer: Path) -> None:
        return None

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test records retry orchestration around remote npm stages
        verifier, "retry_npm_stage", retry
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies deterministic npm registry identity metadata
        verifier, "_npm_identity", read_identity
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies deterministic npm registry artifact metadata
        verifier, "_npm_artifact", read_artifact
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test records remote npm provenance verification
        verifier, "_verify_npm_provenance", verify_provenance
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test records remote npm install verification
        verifier, "_verify_npm_installability", verify_installability
    )

    verifier.verify_npm(Path("package.tgz"), commit="commit", environment="publisher")

    assert stages == [
        ("metadata and exact bytes", timedelta(minutes=15)),
        ("provenance", timedelta(minutes=10)),
        ("package-spec installability and signature audit", timedelta(minutes=10)),
    ]


@pytest.mark.parametrize("metadata_ready_at", [0.0, 360.0, 901.0])
def test_npm_verification_converges_independently_after_each_stage_is_delayed(
    verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch, metadata_ready_at: float
) -> None:
    callback_state = _CallbackState(now=0.0)
    waits: list[float] = []
    attempts = {"metadata": 0, "provenance": 0, "install": 0, "audit": 0}
    artifact = object()

    def clock() -> float:
        return callback_state.now

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        callback_state.now += seconds

    def delayed[T](name: str, result: T) -> T:
        attempts[name] += 1
        if attempts[name] == 1 or (name == "metadata" and callback_state.now < metadata_ready_at):
            message = f"{name} has not propagated"
            raise OSError(message)
        return result

    def delayed_metadata(
        _tarball: Path,
        _identity: PackageIdentity,
    ) -> object:  # sarj-noqa: SARJ528 -- Return the same opaque stage sentinel.
        return delayed("metadata", artifact)

    def delayed_provenance(
        _artifact: object,  # sarj-noqa: SARJ528 -- Only stage timing is exercised.
        *,
        commit: str,  # ruff: ignore[unused-function-parameter] -- The provenance verifier fixes this keyword.
        environment: str,  # ruff: ignore[unused-function-parameter] -- The provenance verifier fixes this keyword.
    ) -> None:
        return delayed("provenance", None)

    def run(argv: tuple[str, ...], *, cwd: Path, check: bool, timeout: int, stdout: int | None = None) -> None:
        assert check
        assert timeout == 120
        assert argv[argv.index("--cache") + 1] == ".npm-cache"
        assert "--prefer-online" in argv
        marker = cwd / "installed"
        if argv[1] == "install":
            assert "--ignore-scripts" in argv
            assert argv[-1] == "@example/plugin@1.2.3"
            assert stdout == subprocess.DEVNULL
            assert not marker.exists()
            marker.touch()
        else:
            assert argv[:3] == ("npm", "audit", "signatures")
            assert marker.is_file()
        delayed(argv[1], None)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test models delayed npm registry metadata convergence
        verifier, "_npm_artifact", delayed_metadata
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test models delayed npm provenance convergence
        verifier, "_verify_npm_provenance", delayed_provenance
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept external npm calls to observe the real retry and cleanup sequence.
        subprocess, "run", run
    )

    if metadata_ready_at > 900:
        with pytest.raises(Exception, match="metadata and exact bytes did not converge"):
            verifier.verify_npm(
                Path("package.tgz"), commit="commit", environment="publisher", clock=clock, sleeper=sleep
            )
        assert callback_state.now == 900
        assert attempts["provenance"] == attempts["install"] == attempts["audit"] == 0
        return

    verifier.verify_npm(
        Path("package.tgz"),
        commit="commit",
        environment="publisher",
        clock=clock,
        sleeper=sleep,
    )

    assert attempts["metadata"] >= 2
    assert attempts["provenance"] == attempts["install"] == attempts["audit"] == 2
    assert waits[-3:] == [5.0, 5.0, 10.0]
    assert metadata_ready_at <= callback_state.now < metadata_ready_at + 40


def test_wrong_registry_bytes_are_permanent_and_never_retried(
    verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tarball = tmp_path / "package.tgz"
    expected = b"expected artifact"
    tarball.write_bytes(expected)
    integrity = base64.b64encode(hashlib.sha512(expected).digest()).decode()
    metadata = {
        "dist": {
            "tarball": "https://registry.example/package.tgz",
            "shasum": hashlib.sha1(expected).hexdigest(),  # ruff: ignore[hashlib-insecure-hash-function] -- npm publishes SHA-1 metadata.
            "integrity": f"sha512-{integrity}",
        }
    }

    def registry_metadata(_url: str) -> dict[str, dict[str, str]]:
        return metadata

    def registry_bytes(_url: str) -> bytes:
        return b"different artifact"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies deterministic registry metadata responses
        verifier, "_json", registry_metadata
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies deterministic registry artifact bytes
        verifier, "_bytes", registry_bytes
    )
    sleeps: list[float] = []

    with pytest.raises(Exception, match="bytes differ"):
        verifier.verify_npm(
            tarball,
            commit="commit",
            environment="publisher",
            clock=lambda: 0,
            sleeper=sleeps.append,
        )

    assert sleeps == []


@pytest.mark.parametrize(
    ("returncodes", "expected"),
    [([0, 0], True), ([1], False), ([0, 1], False)],
    ids=("unchanged-ancestor", "non-ancestor", "artifact-changed"),
)
def test_attested_commit_must_be_an_unchanged_ancestor(
    verifier: PublicationVerifier,
    monkeypatch: pytest.MonkeyPatch,
    returncodes: list[int],
    *,
    expected: bool,
) -> None:
    calls: list[tuple[str, ...]] = []
    codes = iter(returncodes)

    def run(argv: tuple[str, ...], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, next(codes))

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test simulates gh attestation subprocess outcomes
        subprocess, "run", run
    )
    attested = "a" * 40
    current = "b" * 40

    assert verifier.attested_commit_matches_current_tree("@sarj/eslint-plugin", attested, current) is expected
    assert calls[0] == ("git", "merge-base", "--is-ancestor", attested, current)
    if len(returncodes) == 2:
        assert calls[1] == (
            "git",
            "diff",
            "--quiet",
            attested,
            current,
            "--",
            "packages/typescript/LICENSE",
            "packages/typescript/package.json",
            "packages/typescript/src",
        )


@pytest.fixture
def pypi_dist(tmp_path: Path, verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch) -> Path:
    for filename in ("alpha_1.whl", "alpha_2.tar.gz", "zeta_1.whl", "zeta_2.tar.gz"):
        (tmp_path / filename).write_bytes(b"staged artifact")

    def identity(artifact: Path) -> PackageIdentity:
        return PackageIdentity(artifact.name.split("_", 1)[0], "1.2.3")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test separates retry orchestration from archive decoding
        verifier, "_metadata", identity
    )
    return tmp_path


@pytest.mark.parametrize("visible_at", [0.0, 70.0, 181.0])
def test_pypi_retries_only_the_delayed_file_with_a_bounded_budget(
    verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch, pypi_dist: Path, visible_at: float
) -> None:
    callback_state = _CallbackState(now=0.0)
    calls: dict[str, int] = {}
    waits: list[float] = []

    def clock() -> float:
        return callback_state.now

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        callback_state.now += seconds

    def verify(artifact: Path, *, name: str, version: str, environment: str) -> None:
        assert (name, version, environment) == (artifact.name.split("_", 1)[0], "1.2.3", "publisher")
        calls[artifact.name] = calls.get(artifact.name, 0) + 1
        if artifact.name == "zeta_1.whl" and callback_state.now < visible_at:
            url = "https://pypi.example/provenance"
            raise HTTPError(url, 404, "not visible yet", Message(), None)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test models one delayed PyPI file without network calls
        verifier, "_verify_pypi_file", verify
    )
    if visible_at > 180:
        with pytest.raises(Exception, match=r"PyPI zeta_1\.whl did not converge"):
            verifier.verify_pypi(pypi_dist, ("alpha", "zeta"), "publisher", clock=clock, sleeper=sleep)
        assert callback_state.now == 180
        assert "zeta_2.tar.gz" not in calls
    else:
        verifier.verify_pypi(pypi_dist, ("alpha", "zeta"), "publisher", clock=clock, sleeper=sleep)
        assert visible_at <= callback_state.now < visible_at + 30
        assert calls["zeta_2.tar.gz"] == 1
    assert calls["alpha_1.whl"] == calls["alpha_2.tar.gz"] == 1
    assert all(0 < delay <= 30 for delay in waits)


@pytest.mark.parametrize("mismatch", ["digest", "bytes", "publisher"])
def test_pypi_immutable_artifact_mismatch_fails_without_waiting(
    verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch, pypi_dist: Path, mismatch: str
) -> None:
    artifact = pypi_dist / "alpha_1.whl"
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()

    def metadata(url: str) -> dict[str, JsonValue]:
        if url.endswith("/provenance"):
            return {}
        return {
            "urls": [
                {
                    "filename": artifact.name,
                    "url": "https://pypi.example/alpha.whl",
                    "digests": {"sha256": "wrong" if mismatch == "digest" else digest},
                }
            ]
        }

    def download(_url: str) -> bytes:
        return b"wrong" if mismatch == "bytes" else artifact.read_bytes()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies exact PyPI metadata and absent publisher provenance
        verifier, "_json", metadata
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test controls registry bytes without a network request
        verifier, "_bytes", download
    )
    sleeps: list[float] = []
    with pytest.raises(Exception, match=r"PyPI (digest|bytes|provenance)"):
        verifier.verify_pypi(pypi_dist, ("alpha", "zeta"), "publisher", clock=lambda: 0, sleeper=sleeps.append)
    assert sleeps == []


def test_the_prepared_attestation_tool_is_the_one_that_verifies(
    verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pypi_dist: Path
) -> None:
    calls = tmp_path / "calls"
    uvx = tmp_path / "bin/uvx"
    uvx.parent.mkdir()
    uvx.write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\n', encoding="utf-8")
    uvx.chmod(0o755)
    monkeypatch.setenv("PATH", f"{uvx.parent}:/usr/bin:/bin")
    artifact = tmp_path / "dist/alpha_1.whl"
    artifact.parent.mkdir()
    shutil.copy(pypi_dist / artifact.name, artifact)
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()

    def metadata(_url: str) -> dict[str, JsonValue]:
        url = "https://pypi.example/alpha.whl"
        return {"urls": [{"filename": artifact.name, "url": url, "digests": {"sha256": digest}}]}

    def download(_url: str) -> bytes:
        return artifact.read_bytes()

    def matches(*_arguments: object) -> bool:
        return True

    monkeypatch.setattr(verifier, "_json", metadata)  # sarj-noqa: SARJ445 -- test replaces registry metadata
    monkeypatch.setattr(verifier, "_bytes", download)  # sarj-noqa: SARJ445 -- test replaces registry bytes
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- provenance decoding has its own tests
        verifier, "_pypi_provenance_matches", matches
    )

    assert verifier.main(["prepare-pypi"]) == 0
    verifier.verify_pypi(artifact.parent, ("alpha",), "publisher")

    prepared, verified = calls.read_text(encoding="utf-8").splitlines()
    tool = prepared.removesuffix(" --version")
    assert tool != prepared
    assert verified.startswith(f"{tool} verify pypi ")


def test_a_failed_verifier_fetch_is_an_error(
    verifier: PublicationVerifier, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    uvx = tmp_path / "uvx"
    uvx.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    uvx.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    assert verifier.main(["prepare-pypi"]) != 0
