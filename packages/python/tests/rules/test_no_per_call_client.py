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
            "from livekit import api\nclass Service:\n    async def run(self, url):\n        async with api.LiveKitAPI(url=url) as provider:\n            pass\n",
            [
                "4:20: `api.LiveKitAPI` is constructed and closed inside one method call; inject a client owned by the composition root."
            ],
            id="imported-constructor",
        ),
        pytest.param(
            "from pkg.internal_client import Client\nclass Service:\n    async def run(self, url):\n        client = Client(base_url=url)\n        async with client.get_async_httpx_client():\n            pass\n",
            [
                "4:18: `Client` is constructed and closed inside one method call; inject a client owned by the composition root."
            ],
            id="assigned-constructor",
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
