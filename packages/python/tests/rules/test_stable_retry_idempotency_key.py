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


def test_unkeyed_retried_post_without_idempotency_key_reports() -> None:
    source = _IMPORTS + dedent(
        """\
        @retry
        async def submit(client: httpx.AsyncClient):
            return await client.post("/operations", headers={"X-Request-ID": uuid7().hex})
        """
    )

    [diagnostic] = _check(source)

    assert diagnostic.code == "SARJ625"
    assert diagnostic.severity is Severity.WARNING


def test_method_indirection_replay_and_safe_predicate_fix() -> None:
    unsafe = dedent(
        """\
        from http import HTTPMethod
        import httpx
        from tenacity import retry, retry_if_exception_type, stop_after_attempt

        class ApiClient:
            def __init__(self, http_client: httpx.AsyncClient) -> None:
                self._http = http_client

            @retry(
                stop=stop_after_attempt(3),
                retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError)),
            )
            async def _request(self, *, method: HTTPMethod, endpoint: str, json: dict[str, object]) -> httpx.Response:
                return await self._http.request(method, endpoint, json=json)

            async def create_order(self, payload: dict[str, object]) -> httpx.Response:
                return await self._request(method=HTTPMethod.POST, endpoint="/orders", json=payload)
        """
    )
    safe = dedent(
        """\
        from http import HTTPMethod
        import httpx
        from tenacity import RetryCallState, retry, retry_if_exception, stop_after_attempt

        def safe_to_resend(state: RetryCallState) -> bool:
            error = state.outcome.exception() if state.outcome else None
            if state.kwargs.get("method") == HTTPMethod.GET:
                return isinstance(error, (httpx.TimeoutException, httpx.NetworkError))
            return isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))

        class ApiClient:
            def __init__(self, http_client: httpx.AsyncClient) -> None:
                self._http = http_client

            @retry(stop=stop_after_attempt(3), retry=safe_to_resend)
            async def _request(self, *, method: HTTPMethod, endpoint: str, json: dict[str, object]) -> httpx.Response:
                return await self._http.request(method, endpoint, json=json)

            async def create_order(self, payload: dict[str, object]) -> httpx.Response:
                return await self._request(method=HTTPMethod.POST, endpoint="/orders", json=payload)
        """
    )

    [diagnostic] = _check(unsafe)
    assert diagnostic.code == "SARJ625"
    assert diagnostic.severity is Severity.WARNING
    assert _check(safe) == []


def test_local_factory_wraps_and_positional_method_replay() -> None:
    source = dedent(
        """\
        import httpx
        import tenacity

        _RETRYABLE_STATUSES = {500, 502, 504}

        def _is_retryable(exc: BaseException) -> bool:
            if isinstance(exc, httpx.TransportError):
                return True
            return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in _RETRYABLE_STATUSES

        def service_retry(*, attempts: int = 3) -> tenacity.AsyncRetrying:
            return tenacity.AsyncRetrying(
                stop=tenacity.stop_after_attempt(attempts),
                retry=tenacity.retry_if_exception(_is_retryable),
            )

        class ServiceClient:
            def __init__(self, http_client: httpx.AsyncClient) -> None:
                self._http = http_client

            async def allocate(self) -> None:
                await self._request("POST", "/allocations")

            async def _request(self, method: str, path: str) -> httpx.Response:
                retrying = service_retry()
                return await retrying.wraps(self._send)(method, path)

            async def _send(self, method: str, path: str) -> httpx.Response:
                return await self._http.request(method, path)
        """
    )

    [diagnostic] = _check(source)
    assert diagnostic.code == "SARJ625"
    assert diagnostic.severity is Severity.WARNING


def test_imported_write_safe_vs_broad_retry_and_oauth_narrowing(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '1.0.0'\n", encoding="utf-8")
    policy = tmp_path / "retry_policy.py"
    policy.write_text(
        dedent(
            """\
            import http
            import httpx
            from tenacity import AsyncRetrying, retry, retry_if_exception, retry_if_exception_type, stop_after_attempt

            RETRY_CODES = [http.HTTPStatus.TOO_MANY_REQUESTS, http.HTTPStatus.BAD_GATEWAY]
            UNSENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

            def _is_retryable(exc: BaseException) -> bool:
                return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in RETRY_CODES

            def _is_rate_limited(exc: BaseException) -> bool:
                return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == http.HTTPStatus.TOO_MANY_REQUESTS

            broad_retry = retry(
                stop=stop_after_attempt(4),
                retry=retry_if_exception_type(httpx.TransportError) | retry_if_exception(_is_retryable),
            )
            write_safe_retry = AsyncRetrying(
                stop=stop_after_attempt(4),
                retry=retry_if_exception_type(UNSENT_ERRORS) | retry_if_exception(_is_rate_limited),
            ).wraps
            """
        ),
        encoding="utf-8",
    )
    consumer = tmp_path / "oauth_client.py"
    consumer.write_text(
        dedent(
            """\
            import httpx
            from retry_policy import broad_retry, write_safe_retry

            @broad_retry
            async def exchange_code(client: httpx.AsyncClient, code: str) -> httpx.Response:
                return await client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code})

            @broad_retry
            async def refresh_token(client: httpx.AsyncClient, token: str) -> httpx.Response:
                return await client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": token})

            @write_safe_retry
            async def create_note(client: httpx.AsyncClient) -> httpx.Response:
                return await client.post("/notes", json={"text": "hello"})
            """
        ),
        encoding="utf-8",
    )

    findings = analyze([StableRetryIdempotencyKey.id], [consumer, policy])

    assert [(item.path, item.line) for item in findings] == [(consumer, 5)]


def test_retry_loop_and_generated_operation_narrowing(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '1.0.0'\n", encoding="utf-8")
    api_dir = tmp_path / "api"
    api_dir.mkdir()
    (api_dir / "__init__.py").write_text("", encoding="utf-8")
    (api_dir / "create_widget.py").write_text(
        'import httpx\n\ndef _get_kwargs() -> dict[str, object]:\n    return {"method": "post", "url": "/widgets"}\n'
        "async def asyncio(*, client: httpx.AsyncClient) -> object:\n    return await client.request(**_get_kwargs())\n",
        encoding="utf-8",
    )
    (api_dir / "search_widgets.py").write_text(
        'import httpx\n\ndef _get_kwargs() -> dict[str, object]:\n    return {"method": "post", "url": "/widgets/search"}\n'
        "async def asyncio(*, client: httpx.AsyncClient) -> object:\n    return await client.request(**_get_kwargs())\n",
        encoding="utf-8",
    )
    caller = tmp_path / "caller.py"
    caller.write_text(
        dedent(
            """\
            import httpx
            from tenacity import AsyncRetrying, retry, retry_if_exception_type, stop_after_attempt
            from api import create_widget, search_widgets

            @retry(stop=stop_after_attempt(3), retry=retry_if_exception_type(httpx.TransportError))
            async def make_widget(client: object) -> object:
                return await create_widget.asyncio(client=client)

            @retry(stop=stop_after_attempt(3), retry=retry_if_exception_type(httpx.TransportError))
            async def query_widgets(client: object) -> object:
                return await search_widgets.asyncio(client=client)

            async def loop_write(client: httpx.AsyncClient) -> None:
                async for attempt in AsyncRetrying(stop=stop_after_attempt(3), retry=retry_if_exception_type(httpx.ReadTimeout)):
                    with attempt:
                        await client.patch("/widgets/1", json={"active": True})
            """
        ),
        encoding="utf-8",
    )

    findings = analyze(
        [StableRetryIdempotencyKey.id],
        [caller, api_dir / "create_widget.py", api_dir / "search_widgets.py"],
    )

    assert [(item.path, item.line) for item in findings] == [(caller, 6), (caller, 14)]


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
