from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_per_call_http_client import NoPerCallHttpClient


def test_documented_examples() -> None:
    verify_native_rule(NoPerCallHttpClient, analyze)


@pytest.mark.parametrize(
    ("source", "count"),
    [
        (
            "import httpx\nasync def token(url):\n    async with httpx.AsyncClient(timeout=1) as metadata:\n        response = await metadata.get(url)\n        response.raise_for_status()\n    return response.text\n",
            1,
        ),
        (
            "import httpx2\nasync def token(url):\n    async with httpx2.AsyncClient() as metadata:\n        response = await metadata.get(url)\n    return response.text\n",
            1,
        ),
        (
            "from httpx import Client\ndef fetch(url):\n    with Client() as http:\n        return http.get(url).text\n",
            1,
        ),
        (
            "import httpx\nclass Identity:\n    async def exchange(self):\n        async with httpx.AsyncClient() as client:\n            return await self._exchange_with(client=client)\n",
            1,
        ),
        (
            "import httpx\nclass Runner:\n    async def run(self):\n        async with (\n            httpx.AsyncClient() as client,\n            connect() as connection,\n        ):\n            return await Service(client=client, connection=connection).run()\n",
            1,
        ),
        (
            "import httpx\nasync def run(spec):\n    async with httpx.AsyncClient() as client:\n        return await provision(client, spec)\n",
            0,
        ),
        (
            "import httpx\nasync def run(factory):\n    async with httpx.AsyncClient() as client:\n        return await factory.build(client)\n",
            0,
        ),
        (
            "import httpx\nasync def lifespan(app):\n    async with httpx.AsyncClient() as client:\n        app.client = client\n        yield\n",
            0,
        ),
        (
            "import httpx\nasync def run(urls):\n    async with httpx.AsyncClient() as client:\n        return [lambda: client.get(url) for url in urls]\n",
            0,
        ),
        (
            "import httpx as http\ndef open_client():\n    return http.AsyncClient()\nasync def run(url):\n    async with open_client() as client:\n        return await client.get(url)\n",
            1,
        ),
        (
            "import httpx\nasync def run(http: httpx.AsyncClient, url):\n    async with http.stream('GET', url) as response:\n        return await response.aread()\n",
            0,
        ),
        (
            "import httpx\nasync def run(url):\n    async with httpx.AsyncClient() as client:  # sarj-noqa: SARJ620 — controlled boundary\n        await client.get(url)\n",
            0,
        ),
        ("import httpx\nasync def run(url):\n    async with httpx.AsyncClient():\n        pass\n", 0),
        (
            "import httpx\nfrom async_lru import alru_cache\n@alru_cache(maxsize=1)\nasync def domains(url):\n    async with httpx.AsyncClient() as client:\n        response = await client.get(url)\n    return response.text\n",
            0,
        ),
        (
            "import functools\nimport httpx\n@functools.cache\ndef domains(url):\n    with httpx.Client() as client:\n        return client.get(url).text\n",
            0,
        ),
        (
            "import httpx\ndef cache(function):\n    return function\n@cache\ndef domains(url):\n    with httpx.Client() as client:\n        return client.get(url).text\n",
            1,
        ),
    ],
)
def test_per_call_clients(source: str, count: int) -> None:
    assert len(NoPerCallHttpClient().check(Path("app/service.py"), source)) == count


def test_skips_tests() -> None:
    source = "import httpx\ndef fetch(url):\n    with httpx.Client() as http:\n        return http.get(url)\n"
    assert NoPerCallHttpClient().check(Path("tests/test_service.py"), source) == []


@pytest.mark.parametrize(
    ("source", "count"),
    [
        (
            "import aiohttp\nasync def fetch(url):\n    async with aiohttp.ClientSession() as session:\n        async with session.get(url) as response:\n            return await response.text()\n",
            1,
        ),
        (
            "from aiohttp import ClientSession\nclass Fetcher:\n    async def get(self, url):\n        async with ClientSession() as session:\n            async with session.get(url) as response:\n                return await response.text()\n",
            1,
        ),
        (
            "import aiohttp\nasync def lifespan(app):\n    async with aiohttp.ClientSession() as session:\n        app.session = session\n        yield\n",
            0,
        ),
        (
            "import aiohttp\nasync def run(spec):\n    async with aiohttp.ClientSession() as session:\n        return await provision(session, spec)\n",
            0,
        ),
        (
            "from mcp import ClientSession\nasync def call(read, write):\n    async with ClientSession(read, write) as session:\n        return await session.initialize()\n",
            0,
        ),
    ],
    ids=[
        "aiohttp-function",
        "aiohttp-method",
        "aiohttp-lifespan-generator",
        "aiohttp-passed-to-callee",
        "mcp-client-session-ignored",
    ],
)
def test_per_call_aiohttp_sessions(source: str, count: int) -> None:
    assert len(NoPerCallHttpClient().check(Path("app/service.py"), source)) == count
