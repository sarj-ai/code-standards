from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_openai_sdk_client import PreferOpenaiSdkClient


_OPENAI = '[project]\nname = "speech"\ndependencies = ["httpx", "openai>=2,<3"]\n'
_BEARER = "{'Authorization': f'Bearer {key}'}"


def test_documented_examples() -> None:
    verify_native_rule(PreferOpenaiSdkClient, analyze)


def _lines(root: Path, body: str, *, pyproject: str = _OPENAI, header: str = "import httpx\n") -> list[int]:
    (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    path = root / "speech" / "client.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{header}async def speak(client, base, key):\n{body}", encoding="utf-8")
    return [item.line for item in analyze([PreferOpenaiSdkClient.id], [path])]


@pytest.mark.parametrize(
    "body",
    [
        f"    return await client.post(f'{{base}}/audio/speech', headers={_BEARER})\n",
        f"    return await client.post('https://api.groq.com/openai/v1/audio/speech', headers={_BEARER})\n",
        f"    return await client.put(url=base + '/embeddings?x=1', headers={_BEARER})\n",
        f"    return await client.request('POST', 'audio/transcriptions', headers={_BEARER})\n",
        f"    return client.stream('POST', f'{{base}}/chat/completions', headers={_BEARER})\n",
        f"    url = f'{{base}}/chat/completions'\n    headers = {_BEARER}\n    return await client.post(url, headers=headers)\n",
        "    return await client.post(f'{base}/embeddings', headers={'authorization': 'Bearer ' + key})\n",
    ],
    ids=["f-string", "literal", "put-url-keyword-query", "request-relative", "stream", "locals", "concatenated-bearer"],
)
def test_reports_a_hand_written_request(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == [body.count("\n") + 2]


def test_reports_under_aiohttp(tmp_path: Path) -> None:
    body = f"    return await client.post(f'{{base}}/audio/speech', headers={_BEARER})\n"
    assert _lines(tmp_path, body, header="from aiohttp import ClientSession\n") == [3]


@pytest.mark.parametrize(
    "body",
    [
        f"    return await client.post(f'{{base}}/audio/speeches', headers={_BEARER})\n",
        f"    return await client.post(f'{{base}}/{{path}}', headers={_BEARER})\n",
        f"    return await client.get(f'{{base}}/embeddings', headers={_BEARER})\n",
        f"    return await client.request(f'{{base}}/embeddings', headers={_BEARER})\n",
        "    return await client.post(f'{base}/audio/speech', headers={'Authorization': f'Token {key}'})\n",
        "    return await client.post(f'{base}/audio/speech', headers={'X-Api-Key': key})\n",
        "    return await client.post(f'{base}/audio/speech', headers=headers)\n",
        f"    url = f'{{base}}/audio/speech'\n    url = base\n    return await client.post(url, headers={_BEARER})\n",
    ],
    ids=[
        "other-path",
        "dynamic-path",
        "get",
        "request-method-position",
        "token-scheme",
        "no-authorization",
        "headers-parameter",
        "rebound-url",
    ],
)
def test_accepts(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


@pytest.mark.parametrize(
    "pyproject",
    [
        '[project]\nname = "speech"\ndependencies = ["httpx", "openai-agents"]\n',
        '[project]\nname = "speech"\ndependencies = ["httpx"]\n[project.optional-dependencies]\nai = ["openai"]\n',
        '[project]\nname = "speech"\n',
        "not toml",
    ],
    ids=["other-package", "optional", "no-dependencies", "malformed"],
)
def test_requires_a_direct_openai_dependency(tmp_path: Path, pyproject: str) -> None:
    body = f"    return await client.post(f'{{base}}/audio/speech', headers={_BEARER})\n"
    assert _lines(tmp_path, body, pyproject=pyproject) == []


def test_requires_an_http_client_import(tmp_path: Path) -> None:
    body = f"    return await client.post(f'{{base}}/audio/speech', headers={_BEARER})\n"
    assert _lines(tmp_path, body, header="import requests\n") == []
