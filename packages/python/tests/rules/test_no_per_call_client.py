from itertools import product
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_per_call_client import NoPerCallClient


def test_documented_examples() -> None:
    verify_native_rule(NoPerCallClient, analyze)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "from livekit import api\nclass Service:\n    async def run(self):\n        async with api.LiveKitAPI(url=self._url) as provider:\n            pass\n",
            [
                "4:20: `api.LiveKitAPI` is constructed and closed inside one method call; inject a client owned by the composition root."
            ],
            id="imported-constructor",
        ),
        pytest.param(
            "from pkg.internal_client import Client\nclass Service:\n    async def run(self):\n        client = Client(base_url=self._base_url)\n        async with client.get_async_httpx_client():\n            pass\n",
            [
                "4:18: `Client` is constructed and closed inside one method call; inject a client owned by the composition root."
            ],
            id="assigned-constructor",
        ),
        pytest.param(
            "from vendor import sdk\nclass Service:\n    def save(self, item):\n        with sdk.StorageSession(credentials=self._creds) as session:\n            session.save(item)\n",
            [
                "4:14: `sdk.StorageSession` is constructed and closed inside one method call; inject a client owned by the composition root."
            ],
            id="invariant-credentials",
        ),
        pytest.param(
            "from vendor import Client\nclass Service:\n    async def fetch(self, limit):\n        async with Client(base_url=self._base_url, timeout=limit) as client:\n            pass\n",
            [
                "4:20: `Client` is constructed and closed inside one method call; inject a client owned by the composition root."
            ],
            id="per-call-timeout",
        ),
        pytest.param(
            "from anyio import CancelScope\nclass Service:\n    async def close(self):\n        with CancelScope(shield=True):\n            await self._stream.aclose()\n",
            [],
            id="concurrency-primitive",
        ),
        pytest.param(
            "from vendor import api, Client\nclass Service:\n    async def run(self, settings):\n        connection = settings.connection\n        async with Client(base_url=str(settings.backend_url)) as c, api.VendorAPI(url=connection.server_url) as v:\n            pass\n",
            [],
            id="per-call-config",
        ),
        pytest.param(
            "from livekit import api\nasync def run(url):\n    async with api.LiveKitAPI(url=url) as provider:\n        pass\n",
            [],
            id="module-function",
        ),
        pytest.param(
            "from contextlib import asynccontextmanager\nfrom livekit import api\nclass Service:\n    @asynccontextmanager\n    async def run(self, url):\n        async with api.LiveKitAPI(url=url) as provider:\n            yield provider\n",
            [],
            id="generator-method",
        ),
        pytest.param(
            "import asyncio\nclass Service:\n    async def run(self):\n        async with asyncio.TaskGroup() as group:\n            pass\n",
            [],
            id="stdlib",
        ),
        pytest.param(
            "from pydantic_ai import Agent\nclass Service:\n    async def run(self):\n        async with Agent(self._model) as agent:\n            pass\n",
            [
                "4:20: `Agent` is constructed and closed inside one method call; inject a client owned by the composition root."
            ],
            id="agent-lifetime",
        ),
        pytest.param(
            "from vendor import Agent\nclass Service:\n    async def run(self):\n        agent = Agent(self._model)\n        async with agent.run_stream_events():\n            pass\n",
            [
                "4:17: `Agent` is constructed and closed inside one method call; inject a client owned by the composition root."
            ],
            id="unrelated-agent",
        ),
        pytest.param(
            "import httpx\nclass Service:\n    async def run(self):\n        async with httpx.AsyncClient() as client:\n            pass\n",
            [],
            id="httpx",
        ),
        pytest.param(
            "class Service:\n    async def run(self, pool):\n        async with self._factory() as client, pool.connection() as conn:\n            pass\n",
            [],
            id="existing-dependencies",
        ),
    ],
)
def test_per_call_client(source: str, expected: list[str]) -> None:
    findings = NoPerCallClient().check(Path("app/service.py"), source)

    assert [f"{finding.line}:{finding.col}: {finding.message}" for finding in findings] == expected


@pytest.mark.parametrize(
    ("method", "module"),
    list(product(("iter", "run_stream", "run_stream_events"), ("pydantic_ai", "pydantic_ai.agent"))),
)
def test_pydantic_ai_run_context(module: str, method: str) -> None:
    source = (
        f"from {module} import Agent as RunAgent\n"
        "class Segment:\n"
        "    async def stream(self):\n"
        "        agent = RunAgent(self._model, capabilities=[self._checkpoint])\n"
        f"        async with agent.{method}('prompt') as events:\n"
        "            pass\n"
    )

    assert NoPerCallClient().check(Path("app/service.py"), source) == []
