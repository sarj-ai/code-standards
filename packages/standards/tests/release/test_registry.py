from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from email.message import Message
import json
import re
from ssl import SSLCertVerificationError
from typing import TYPE_CHECKING, Self
from urllib.error import HTTPError, URLError

import pytest
from rich.text import Text

from sarj_standards.libs.release import registry as registry_module
from sarj_standards.libs.release.registry import (
    RegistryRequirement,
    lint_config_requirements,
    require_lint_config_dependencies,
    target_requirement,
    target_requirements,
    wait_for_lint_config_dependencies,
)


if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType
    from urllib.request import Request


@dataclass(slots=True)
class _CallbackState:
    calls: int = 0


def _bundle(root: Path, *, python_pin: str = "sarj-python-lint==1.2.3", contracts_pin: str | None = None) -> None:
    manifest = root / "packages/standards/pyproject.toml"
    manifest.parent.mkdir(parents=True)
    dependencies = [python_pin, "ruff==1.0.0", *([contracts_pin] if contracts_pin is not None else [])]
    manifest.write_text(
        f'[project]\nname = "code-standards"\nversion = "4.0.0"\ndependencies = {json.dumps(dependencies)}\n',
        encoding="utf-8",
    )
    peers = root / "packages/standards/src/sarj_standards/configs/typescript.peers.json"
    peers.parent.mkdir(parents=True)
    peers.write_text(json.dumps({"peers": {"@sarj/eslint-plugin": "9.8.7"}}), encoding="utf-8")


def test_registry_cli_preserves_typed_retry_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Path, int, timedelta]] = []

    def wait(root: Path, *, attempts: int, delay: timedelta) -> tuple[RegistryRequirement, ...]:
        calls.append((root, attempts, delay))
        return ()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test verifies registry CLI dispatch without network polling
        registry_module, "wait_for_lint_config_dependencies", wait
    )

    assert registry_module.main(["--root", str(tmp_path), "--attempts", "3", "--delay-seconds", "0.5"]) == 0
    assert calls == [(tmp_path, 3, timedelta(seconds=0.5))]


def test_registry_cli_preserves_failure_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def wait(
        _root: Path,
        *,
        attempts: int,  # ruff: ignore[unused-function-parameter] -- Registry polling fixes this keyword.
        delay: timedelta,  # ruff: ignore[unused-function-parameter] -- Registry polling fixes this keyword.
    ) -> tuple[RegistryRequirement, ...]:
        msg = "publication unavailable"
        raise ValueError(msg)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test injects registry polling failure into the CLI boundary
        registry_module, "wait_for_lint_config_dependencies", wait
    )

    assert registry_module.main(["--root", str(tmp_path)]) == 2


@pytest.mark.parametrize("delay", ["nan", "inf", "-inf", "1e308"])
def test_registry_cli_rejects_unrepresentable_delays(delay: str, tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        registry_module.main(["--root", str(tmp_path), "--delay-seconds", delay])
    assert stopped.value.code == 2


@pytest.mark.parametrize("force_color", [False, True])
def test_registry_cli_preserves_short_help(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, *, force_color: bool
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    if force_color:
        monkeypatch.setenv("FORCE_COLOR", "1")
    else:
        monkeypatch.delenv("FORCE_COLOR", raising=False)
    assert registry_module.main(["-h"]) == 0
    assert "--delay-seconds" in Text.from_ansi(capsys.readouterr().out).plain


def test_lint_config_requirements_read_exact_pypi_and_npm_pins(tmp_path: Path) -> None:
    _bundle(tmp_path)

    assert lint_config_requirements(tmp_path) == (
        RegistryRequirement("npm", "@sarj/eslint-plugin", "9.8.7"),
        RegistryRequirement("pypi", "sarj-python-lint", "1.2.3"),
    )


def test_lint_config_requirements_reject_nonexact_sibling_pin(tmp_path: Path) -> None:
    _bundle(tmp_path, python_pin="sarj-python-lint>=1.2.3")

    with pytest.raises(ValueError, match="must use an exact pin"):
        lint_config_requirements(tmp_path)


def test_contracts_dependency_must_be_registry_visible_before_standards_publication(tmp_path: Path) -> None:
    _bundle(tmp_path, contracts_pin="sarj-rule-contracts==1.0.0")
    expected = RegistryRequirement("pypi", "sarj-rule-contracts", "1.0.0")
    assert expected in lint_config_requirements(tmp_path)
    with pytest.raises(ValueError, match=r"sarj-rule-contracts@1\.0\.0"):
        require_lint_config_dependencies(tmp_path, checker=lambda requirement: requirement != expected)


def test_contracts_dependency_rejects_an_inexact_pin(tmp_path: Path) -> None:
    _bundle(tmp_path, contracts_pin="sarj-rule-contracts>=1.0.0")
    with pytest.raises(ValueError, match="must use an exact pin"):
        lint_config_requirements(tmp_path)


def test_lint_config_preflight_reports_the_first_missing_publication(tmp_path: Path) -> None:
    _bundle(tmp_path)

    with pytest.raises(ValueError, match=r"npm publication is unavailable: @sarj/eslint-plugin@9\.8\.7"):
        require_lint_config_dependencies(tmp_path, checker=lambda requirement: requirement.registry == "pypi")


def test_target_requirement_uses_authoritative_manifest_version(tmp_path: Path) -> None:
    manifest = tmp_path / "packages/python/pyproject.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('[project]\nname = "sarj-python-lint"\nversion = "2.3.4"\n', encoding="utf-8")

    assert target_requirement(tmp_path, "python") == RegistryRequirement("pypi", "sarj-python-lint", "2.3.4")


def test_bootstrap_requirement_uses_its_authoritative_manifest(tmp_path: Path) -> None:
    manifest = tmp_path / "packages/bootstrap/pyproject.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('[project]\nname = "sarj-standards-bootstrap"\nversion = "1.0.0"\n', encoding="utf-8")

    assert target_requirement(tmp_path, "bootstrap") == RegistryRequirement("pypi", "sarj-standards-bootstrap", "1.0.0")


def test_standards_target_requires_canonical_and_compatibility_publications(tmp_path: Path) -> None:
    canonical = tmp_path / "packages/standards/pyproject.toml"
    compatibility = tmp_path / "packages/standards-compat/pyproject.toml"
    canonical.parent.mkdir(parents=True)
    compatibility.parent.mkdir(parents=True)
    canonical.write_text('[project]\nversion = "7.1.0"\n', encoding="utf-8")
    compatibility.write_text('[project]\nversion = "7.1.0"\n', encoding="utf-8")

    assert target_requirements(tmp_path, "standards") == (
        RegistryRequirement("pypi", "code-standards", "7.1.0"),
        RegistryRequirement("pypi", "sarj-standards", "7.1.0"),
    )


def test_standards_target_rejects_compatibility_version_drift(tmp_path: Path) -> None:
    canonical = tmp_path / "packages/standards/pyproject.toml"
    compatibility = tmp_path / "packages/standards-compat/pyproject.toml"
    canonical.parent.mkdir(parents=True)
    compatibility.parent.mkdir(parents=True)
    canonical.write_text('[project]\nversion = "7.1.0"\n', encoding="utf-8")
    compatibility.write_text('[project]\nversion = "7.0.3"\n', encoding="utf-8")

    with pytest.raises(ValueError, match="atomic release target versions disagree"):
        target_requirements(tmp_path, "standards")


def test_lint_config_preflight_waits_for_registry_propagation(tmp_path: Path) -> None:
    _bundle(tmp_path)
    python_attempts = iter((False, False, True))
    delays: list[float] = []

    def checker(requirement: RegistryRequirement) -> bool:
        return True if requirement.registry == "npm" else next(python_attempts)

    requirements = wait_for_lint_config_dependencies(
        tmp_path,
        attempts=3,
        delay=timedelta(milliseconds=250),
        checker=checker,
        sleeper=delays.append,
    )

    assert requirements == lint_config_requirements(tmp_path)
    assert delays == [0.25, 0.25]


def test_lint_config_preflight_fails_after_its_bounded_attempts(tmp_path: Path) -> None:
    _bundle(tmp_path)
    delays: list[float] = []

    with pytest.raises(ValueError, match=r"after 2 attempt\(s\).*sarj-python-lint@1\.2\.3"):
        wait_for_lint_config_dependencies(
            tmp_path,
            attempts=2,
            delay=timedelta(milliseconds=500),
            checker=lambda requirement: requirement.registry == "npm",
            sleeper=delays.append,
        )

    assert delays == [0.5]


def test_lint_config_preflight_retries_transient_errors_and_keeps_successes(tmp_path: Path) -> None:
    _bundle(tmp_path)
    calls: dict[str, int] = {}

    def checker(requirement: RegistryRequirement) -> bool:
        calls[requirement.name] = calls.get(requirement.name, 0) + 1
        if requirement.registry == "npm":
            return True
        if calls[requirement.name] == 1:
            message = "temporary registry outage"
            raise OSError(message)
        return True

    requirements = wait_for_lint_config_dependencies(
        tmp_path,
        attempts=2,
        delay=timedelta(),
        checker=checker,
        sleeper=lambda _seconds: None,
    )

    assert requirements == lint_config_requirements(tmp_path)
    assert calls["@sarj/eslint-plugin"] == 1
    assert calls["sarj-python-lint"] == 2


def test_lint_config_preflight_rejects_negative_retry_delay(tmp_path: Path) -> None:
    _bundle(tmp_path)

    with pytest.raises(ValueError, match="finite and non-negative"):
        wait_for_lint_config_dependencies(
            tmp_path,
            delay=timedelta(seconds=-1),
            checker=lambda _requirement: True,
        )


def test_pypi_publication_requires_exact_version_in_simple_api(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps(
        {
            "files": [
                {"filename": "sarj_python_lint-1.2.30-py3-none-any.whl"},
                {"filename": "sarj_python_lint-1.2.3-py3-none-any.whl"},
            ]
        }
    ).encode()

    class Response:
        status: int = 200

        def __enter__(self) -> Self:
            return self

        def __exit__(
            self,
            _exc_type: type[BaseException] | None,
            _exc_value: BaseException | None,
            _traceback: TracebackType | None,
        ) -> None:
            return None

        def read(self) -> bytes:
            return payload

    seen: list[Request] = []

    def open_url(
        request: Request,
        *,
        timeout: int,  # ruff: ignore[unused-function-parameter] -- urlopen fixes this keyword.
    ) -> Response:
        seen.append(request)
        return Response()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies a deterministic registry HTTP response
        registry_module, "urlopen", open_url
    )

    assert registry_module.publication_exists(RegistryRequirement("pypi", "sarj-python-lint", "1.2.3"))
    assert seen
    request = seen[0]
    assert request.full_url == "https://pypi.org/simple/sarj-python-lint/"
    assert "application/vnd.pypi.simple.v1+json" in request.headers["Accept"]


def test_pypi_simple_metadata_without_exact_version_is_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.dumps({"files": [{"filename": "sarj_python_lint-1.2.30-py3-none-any.whl"}]}).encode()

    class Response:
        status: int = 200

        def __enter__(self) -> Self:
            return self

        def __exit__(
            self,
            _exc_type: type[BaseException] | None,
            _exc_value: BaseException | None,
            _traceback: TracebackType | None,
        ) -> None:
            return None

        def read(self) -> bytes:
            return payload

    def open_url(
        _request: Request,
        *,
        timeout: int,  # ruff: ignore[unused-function-parameter] -- urlopen fixes this keyword.
    ) -> Response:
        return Response()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- test supplies a deterministic registry HTTP failure response
        registry_module, "urlopen", open_url
    )

    assert not registry_module.publication_exists(RegistryRequirement("pypi", "sarj-python-lint", "1.2.3"))


@pytest.mark.parametrize("wrapped", [False, True], ids=("socket-timeout", "urllib-tls-timeout"))
@pytest.mark.parametrize("available", [False, True], ids=("exact-version-absent", "exact-version-visible"))
def test_publication_timeout_repeats_one_read_without_inventing_availability(
    monkeypatch: pytest.MonkeyPatch, *, wrapped: bool, available: bool
) -> None:
    calls: list[tuple[str, str, int]] = []
    payload = json.dumps(
        {"files": [{"filename": f"example-{'1.2.3' if available else '1.2.30'}-py3-none-any.whl"}]}
    ).encode()

    class Response:
        status: int = 200

        def __enter__(self) -> Self:
            return self

        def __exit__(
            self,
            _exc_type: type[BaseException] | None,
            _exc_value: BaseException | None,
            _traceback: TracebackType | None,
        ) -> None:
            return None

        def read(self) -> bytes:
            return payload

    def open_url(request: Request, *, timeout: int) -> Response:
        calls.append((request.full_url, request.get_method(), timeout))
        if len(calls) == 1:
            error = TimeoutError("TLS handshake timed out")
            if wrapped:
                raise URLError(error)
            raise error
        return Response()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolates registry transport while retaining exact metadata parsing
        registry_module, "urlopen", open_url
    )
    assert registry_module.publication_exists(RegistryRequirement("pypi", "example", "1.2.3")) is available
    assert calls == [("https://pypi.org/simple/example/", "GET", 15)] * 2


@pytest.mark.parametrize("wrapped", [False, True], ids=("socket-timeout", "urllib-tls-timeout"))
def test_publication_timeout_exhaustion_preserves_last_error(monkeypatch: pytest.MonkeyPatch, *, wrapped: bool) -> None:
    failures = [TimeoutError("first timeout"), TimeoutError("last timeout")]
    errors = [URLError(error) for error in failures] if wrapped else failures
    callback_state = _CallbackState(calls=0)

    def open_url(_request: Request, *, timeout: int) -> None:
        assert timeout == 15
        error = errors[callback_state.calls]
        callback_state.calls += 1
        raise error

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- verifies bounded transport retries and final error identity
        registry_module, "urlopen", open_url
    )
    with pytest.raises(OSError, match="last timeout") as stopped:
        registry_module.publication_exists(RegistryRequirement("npm", "@example/plugin", "1.2.3"))
    assert stopped.value is errors[-1]
    assert callback_state.calls == 2


@pytest.mark.parametrize("failure", ["certificate", "dns", "forbidden", "server", "absent"])
def test_publication_read_does_not_retry_unproven_failures(monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    errors: dict[str, OSError] = {
        "certificate": URLError(SSLCertVerificationError("certificate rejected")),
        "dns": URLError("name lookup failed"),
        "forbidden": HTTPError("https://registry.npmjs.org/example/1.2.3", 403, "Forbidden", Message(), None),
        "server": HTTPError("https://registry.npmjs.org/example/1.2.3", 503, "Unavailable", Message(), None),
        "absent": HTTPError("https://registry.npmjs.org/example/1.2.3", 404, "Not Found", Message(), None),
    }
    callback_state = _CallbackState(calls=0)

    def open_url(_request: Request, *, timeout: int) -> None:
        assert timeout == 15
        callback_state.calls += 1
        raise errors[failure]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- distinguishes transport timeouts from terminal registry failures
        registry_module, "urlopen", open_url
    )
    requirement = RegistryRequirement("npm", "example", "1.2.3")
    if failure == "absent":
        assert not registry_module.publication_exists(requirement)
    else:
        with pytest.raises(OSError, match=re.escape(str(errors[failure]))) as stopped:
            registry_module.publication_exists(requirement)
        assert stopped.value is errors[failure]
    assert callback_state.calls == 1
