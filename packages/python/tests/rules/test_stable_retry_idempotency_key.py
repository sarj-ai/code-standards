from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.stable_retry_idempotency_key import StableRetryIdempotencyKey


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


_IMPORTS = (
    "from uuid import uuid7\nimport httpx\nfrom tenacity import retry, retry_if_exception_type, stop_after_attempt\n\n"
)


def _check(source: str, path: str = "app/operations.py") -> list[Diagnostic]:
    return StableRetryIdempotencyKey().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(StableRetryIdempotencyKey, analyze)


def test_local_uuid_reports_at_request_with_warning_and_no_fix() -> None:
    source = dedent(
        """\
        from __future__ import annotations

        from typing import TYPE_CHECKING
        from uuid import uuid7 as new_id

        from tenacity import retry

        if TYPE_CHECKING:
            from httpx import AsyncClient as Client

        @retry
        async def submit(client: Client) -> None:
            key = str(new_id())
            await client.post("/operations", headers={"idempotency-key": key})
        """
    )

    [diagnostic] = _check(source)

    assert (diagnostic.code, diagnostic.line, diagnostic.col) == ("SARJ625", 14, 11)
    assert diagnostic.severity is Severity.WARNING
    assert diagnostic.fixes == ()


def test_imported_factory_policy_is_resolved_from_source(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '1.0.0'\n", encoding="utf-8")
    policy = tmp_path / "policy.py"
    writer = tmp_path / "operations.py"
    policy.write_text(
        dedent(
            """\
            from httpx import ConnectError, TransportError
            from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt

            def broad_policy():
                return AsyncRetrying(
                    retry=retry_if_exception_type((TransportError,)),
                    stop=stop_after_attempt(4),
                )

            broad = broad_policy().wraps
            unsent_only = AsyncRetrying(retry=retry_if_exception_type(ConnectError)).wraps
            """
        ),
        encoding="utf-8",
    )
    writer.write_text(
        dedent(
            """\
            from uuid import uuid7
            import httpx
            from policy import broad as retry_io, unsent_only

            @retry_io
            async def submit(client: httpx.AsyncClient):
                return await client.post("/operations", headers={"Idempotency-Key": uuid7().hex})

            @unsent_only
            async def submit_if_unsent(client: httpx.AsyncClient):
                return await client.post("/operations", headers={"Idempotency-Key": uuid7().hex})
            """
        ),
        encoding="utf-8",
    )

    findings = analyze([StableRetryIdempotencyKey.id], [writer, policy])

    assert [(item.path, item.line) for item in findings] == [(writer, 7)]


def test_inline_uuid_on_imported_httpx_function() -> None:
    source = _IMPORTS + dedent(
        """\
        from httpx import patch as update

        repeat = retry(retry=retry_if_exception_type(httpx.ReadTimeout) | retry_if_exception_type(httpx.ConnectError))

        @repeat
        def submit():
            return update("https://service.test/operations", headers={"IDEMPOTENCY-KEY": uuid7().hex})
        """
    )

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("policy", "receiver_type", "method", "headers"),
    [
        ("retry", "httpx.AsyncClient", "get", '{"Idempotency-Key": uuid7().hex}'),
        ("retry", "httpx.AsyncClient", "post", '{"X-Request-ID": uuid7().hex}'),
        ("retry", "httpx.AsyncClient", "post", '{"Idempotency-Key": key}'),
        ("retry", "ApplicationClient", "post", '{"Idempotency-Key": uuid7().hex}'),
        ("retry(stop=stop_after_attempt(1))", "httpx.AsyncClient", "post", '{"Idempotency-Key": uuid7().hex}'),
        (
            "retry(retry=retry_if_exception_type(httpx.ConnectError))",
            "httpx.AsyncClient",
            "post",
            '{"Idempotency-Key": uuid7().hex}',
        ),
        (
            "retry",
            "httpx.AsyncClient",
            "post",
            '{"Idempotency-Key": uuid7().hex, "idempotency-key": key}',
        ),
        ("retry", "httpx.AsyncClient", "post", '{"Idempotency-Key": uuid7().hex, **default_headers}'),
        ("opaque_retry", "httpx.AsyncClient", "post", '{"Idempotency-Key": uuid7().hex}'),
    ],
)
def test_nearby_calls_are_accepted(policy: str, receiver_type: str, method: str, headers: str) -> None:
    source = _IMPORTS + dedent(
        f"""\
        @{policy}
        async def submit(client: {receiver_type}, key: str):
            return await client.{method}("/operations", headers={headers})
        """
    )

    assert _check(source) == []


@pytest.mark.parametrize(
    "body",
    [
        'client = alternate_client\n    return await client.post("/operations", headers={"Idempotency-Key": uuid7().hex})',
        'return await client.post("/operations", headers={"Idempotency-Key": uuid7().hex})  # sarj-noqa: SARJ625 -- handled by endpoint',
        'await client.post("/operations", headers={"Idempotency-Key": uuid7().hex})\n    yield',
        (
            'try:\n        return await client.post("/operations", headers={"Idempotency-Key": uuid7().hex})\n'
            "    except httpx.ReadTimeout:\n        return None"
        ),
    ],
)
def test_suppressed_or_unproven_call_boundaries_are_accepted(body: str) -> None:
    source = _IMPORTS + f"@retry\nasync def submit(client: httpx.AsyncClient):\n    {body}\n"

    assert _check(source) == []


def test_skips_generated_test_and_invalid_sources() -> None:
    source = _IMPORTS + dedent(
        """\
        @retry
        async def submit(client: httpx.AsyncClient):
            return await client.post("/operations", headers={"Idempotency-Key": uuid7().hex})
        """
    )

    assert _check(source, "tests/test_operations.py") == []
    assert _check("# Generated by tool. DO NOT EDIT.\n" + source) == []
    assert _check(source + "\ndef") == []
