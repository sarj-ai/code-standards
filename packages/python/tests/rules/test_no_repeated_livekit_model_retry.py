from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_repeated_livekit_model_retry import NoRepeatedLivekitModelRetry


_IMPORTS = """\
import openai as sdk
from anthropic import AsyncAnthropic
from groq import AsyncGroq
from livekit.plugins import anthropic, groq, openai
from openai import AsyncAzureOpenAI, AsyncOpenAI
"""
_FIRST = _IMPORTS.count("\n") + 1


def _lines(source: str, path: str = "agent/models.py") -> list[int]:
    found = NoRepeatedLivekitModelRetry().check(Path(path), _IMPORTS + source)
    return [finding.line - _FIRST + 1 for finding in found]


def test_documented_examples() -> None:
    verify_native_rule(NoRepeatedLivekitModelRetry, analyze)


def test_reports_a_client_that_retries_inside_a_livekit_model(subtests: pytest.Subtests) -> None:
    for built in [
        "openai.LLM(model=name, client=AsyncOpenAI())",
        "openai.LLM(model=name, client=sdk.AsyncOpenAI(timeout=5))",
        "openai.LLM(model=name, client=AsyncAzureOpenAI())",
        "openai.LLM.with_ollama(client=sdk.AsyncClient())",
        "openai.responses.LLM(client=AsyncOpenAI())",
        "openai.STT(client=AsyncOpenAI())",
        "openai.STT(client=AsyncOpenAI(), use_realtime=False)",
        "groq.STT(client=AsyncOpenAI())",
        "anthropic.LLM(client=AsyncAnthropic())",
    ]:
        with subtests.test(built):
            assert _lines(f"model = {built}\n") == [1]


def test_ignores_a_client_that_leaves_retries_to_livekit_or_serves_something_else(subtests: pytest.Subtests) -> None:
    for built in [
        "openai.LLM(model=name)",
        "openai.LLM(client=AsyncOpenAI(max_retries=0))",
        "openai.LLM(client=AsyncOpenAI(max_retries=1))",
        "openai.LLM(client=AsyncOpenAI(**options))",
        "openai.LLM(client=AsyncOpenAI().with_options(max_retries=0))",
        "openai.LLM(client=make_client())",
        "openai.TTS(client=AsyncOpenAI())",
        "openai.STT(client=AsyncOpenAI(), use_realtime=True)",
        'openai.STT(client=AsyncOpenAI(), model="gpt-live-transcribe")',
        "openai.realtime.RealtimeModel(client=AsyncOpenAI())",
        "Embedder(client=AsyncOpenAI())",
        "sdk.LLM(client=AsyncOpenAI())",
    ]:
        with subtests.test(built):
            assert _lines(f"model = {built}\n") == []


def test_reports_each_client_of_a_factory_at_its_own_line() -> None:
    source = """\
class OwnedLLM(openai.LLM):
    pass

def build(provider):
    match provider:
        case "groq":
            groq_client = sdk.AsyncOpenAI(base_url="https://groq.example")
            return OwnedLLM(model="a", client=groq_client)
        case "proxy":
            proxy_client = sdk.AsyncOpenAI(base_url="https://proxy.example")
            return OwnedLLM(model="b", client=proxy_client)
"""
    assert _lines(source) == [7, 10]


def test_reports_a_shared_client_once() -> None:
    assert _lines("client = AsyncOpenAI()\nllm = openai.LLM(client=client)\nstt = openai.STT(client=client)\n") == [1]


def test_follows_a_subclass_that_builds_its_own_client() -> None:
    source = """\
class GatewayLLM(openai.LLM):
    def __init__(self, url):
        super().__init__(model="a", client=AsyncOpenAI(base_url=url))

class Report:
    def __init__(self, url):
        super().__init__(client=AsyncOpenAI(base_url=url))
"""
    assert _lines(source) == [3]


def test_ignores_a_subclass_that_may_change_the_client_it_gets() -> None:
    source = """\
class CalmLLM(openai.LLM):
    def __init__(self, client):
        super().__init__(client=client.with_options(max_retries=0))

llm = CalmLLM(client=AsyncOpenAI())
"""
    assert _lines(source) == []


def test_ignores_retries_turned_off_after_the_client_is_built() -> None:
    assert _lines("client = AsyncOpenAI()\nclient.max_retries = 0\nllm = openai.LLM(client=client)\n") == []


def test_ignores_a_client_name_with_more_than_one_value() -> None:
    source = """\
client = AsyncOpenAI()
if offline:
    client = AsyncOpenAI(max_retries=0)
llm = openai.LLM(client=client)
"""
    assert _lines(source) == []


def test_ignores_the_groq_sdk_used_on_its_own() -> None:
    assert _lines("speech = AsyncGroq()\ncache = AudioCache(client=speech)\n") == []


def test_ignores_tests() -> None:
    assert _lines("llm = openai.LLM(client=AsyncOpenAI())\n", "tests/test_models.py") == []
