from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_call_time_credential_check import NoCallTimeCredentialCheck


def _lines(root: Path, source: str) -> list[int]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    path = root / "app" / "service.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [item.line for item in analyze([NoCallTimeCredentialCheck.id], [path])]


@pytest.mark.parametrize(
    "check",
    [
        "    api_key = self._settings.groq_api_key\n    if not api_key:\n        raise RuntimeError('missing')\n",
        "    if self._settings.posthog.API_KEY is None:\n        return None\n",
        "    if AGENT_SETTINGS.alapi.api_key == None:\n        raise ValueError('missing')\n",
        "    if None is settings.batch.canary_api_key:\n        raise ValueError('missing')\n",
        "    if None == (key := settings.relay_token):\n        return None\n",
        "    if not (key := ELEVENLABS_SETTINGS.relay_token):\n        return None\n",
        "    if not settings.slack.signing_secret:\n        raise ValueError('missing')\n",
        "    if not settings.api_key or not settings.api_key.strip():\n        raise ValueError('missing')\n",
        "    if not settings.repository or not settings.read_token.get_secret_value():\n        raise ValueError('missing')\n",
        "    if not settings.azure_speech_key:\n        raise ValueError('missing')\n",
    ],
    ids=[
        "local",
        "is-none",
        "eq-none",
        "none-is",
        "none-eq-walrus",
        "walrus",
        "secret",
        "or-strip",
        "or-secret-value",
        "speech-key",
    ],
)
def test_reports_a_call_time_check(tmp_path: Path, check: str) -> None:
    source = f"def send(self, settings):\n{check}    return self._http.post(settings)\n"
    assert _lines(tmp_path, source) == [3 if check.startswith("    api_key") else 2]


@pytest.mark.parametrize(
    "source",
    [
        "def f(self):\n    if not self._settings.groq_api_key:\n        log()\n    return 1\n",
        "def f(self):\n    if self._settings.groq_api_key:\n        raise ValueError\n",
        "def f(settings):\n    if None is not settings.api_key:\n        return True\n",
        "def f(settings):\n    if None is settings.api_key:\n        return None\n    return Client(settings.api_key)\n",
        "def f(self):\n    if not self._settings.groq_base_url:\n        raise ValueError\n",
        "def f(token):\n    if not token.refresh_token:\n        raise ValueError\n",
        "def f(self):\n    if not self.relay_secret:\n        raise ValueError\n",
        "def f(gateway):\n    if not gateway.api_key:\n        raise ValueError\n",
        "if not settings.groq_api_key:\n    raise ValueError\n",
        "def f(self):\n    if not self._settings.api_key:\n        raise ValueError\n    return Client(api_key=self._settings.api_key)\n",
        "def f(settings):\n    if not settings.base_url or not settings.api_key:\n        return None\n    return Client(api_key=settings.api_key)\n",
        "def f(a, settings):\n    if not a and not settings.api_key:\n        raise ValueError\n",
        (
            "def f(settings):\n    if not settings.x.api_key:\n        raise ValueError\n"
            "    key = settings.x.api_key.get_secret_value()\n    client = openai.LLM(api_key=key)\n    return client\n"
        ),
        (
            "def f(settings):\n    if not settings.openrouter_api_key:\n        raise ValueError\n"
            "    client = AsyncOpenAI(api_key=settings.openrouter_api_key)\n    return _OwnedClientLLM(client=client)\n"
        ),
        "def f(settings):\n    if not settings.primary_key:\n        raise ValueError\n",
        (
            "def f(settings):\n    if not settings.posthog.api_key:\n        return\n"
            "    _Holder.instance = Posthog(project_api_key=settings.posthog.api_key.get_secret_value())\n"
        ),
        (
            "class LLM:\n    @classmethod\n    def build(cls, settings):\n        if not settings.api_key:\n            raise ValueError\n"
            "        return cls(api_key=settings.api_key)\n"
        ),
        (
            "from pydantic_settings import BaseSettings\nclass Base(BaseSettings):\n    pass\nclass Settings(Base):\n"
            "    @property\n    def required_key(self):\n        if self.zoho_settings.api_key is None:\n            raise ValueError\n"
            "        return self.zoho_settings.api_key\n"
        ),
        (
            "from pydantic import BaseModel, field_validator as check\ndef f():\n    pass\n@check('x')\ndef validate(cls, settings):\n"
            "    if not settings.groq_api_key:\n        raise ValueError\n    return settings\n"
        ),
        (
            "def build_verifier(settings, clients):\n"
            "    if settings.zoho_test_lead_id is None or settings.zoho_canary_api_key is None:\n"
            "        return None\n"
            "    return ZohoVerifier(http_client=clients['zoho'])\n"
        ),
        (
            "def build(settings, http):\n    if settings.speech_api_key is None:\n        return None\n"
            "    client_cls = load_client_class()\n"
            "    client = client_cls(api_key=settings.speech_api_key.get_secret_value(), http=http)\n    return client\n"
        ),
    ],
    ids=[
        "no-exit",
        "presence",
        "reversed-presence",
        "reversed-optional-client",
        "not-a-secret",
        "no-settings-segment",
        "self-attribute",
        "plain-parameter",
        "module-level",
        "returned-client",
        "or-returned-client",
        "and",
        "returned-local-client",
        "returned-private-client",
        "not-a-secret-key",
        "stored-client",
        "cls-factory",
        "settings-class",
        "validator",
        "optional-feature-builder",
        "loaded-class-builder",
    ],
)
def test_accepts(tmp_path: Path, source: str) -> None:
    assert _lines(tmp_path, source) == []


def test_reports_a_client_that_is_only_used(tmp_path: Path) -> None:
    source = (
        "async def f(self, text):\n    api_key = self._settings.elevenlabs_api_key\n    if not api_key:\n        raise ValueError\n"
        "    client = AsyncElevenLabs(api_key=api_key.get_secret_value())\n    return await client.convert(text)\n"
    )
    assert _lines(tmp_path, source) == [3]


def test_reports_a_loaded_class_client_that_is_only_used(tmp_path: Path) -> None:
    source = (
        "async def f(self, client_cls):\n    if not self._settings.speech_api_key:\n        raise ValueError\n"
        "    client = client_cls(api_key=self._settings.speech_api_key)\n    return await client.convert()\n"
    )
    assert _lines(tmp_path, source) == [2]


def test_reports_raising_builder_that_does_not_pass_secret(tmp_path: Path) -> None:
    source = (
        "def run_feature(settings, clients):\n"
        "    if settings.zoho_canary_api_key is None:\n"
        "        raise RuntimeError('missing')\n"
        "    return ZohoVerifier(http_client=clients['zoho'])\n"
    )
    assert _lines(tmp_path, source) == [2]


@pytest.mark.parametrize(
    "guard",
    [
        "None is settings.client_token or settings.other_api_key is None",
        "settings.client_token is None or None is settings.other_api_key",
    ],
)
def test_factory_input_does_not_hide_another_credential(tmp_path: Path, guard: str) -> None:
    source = (
        f"def build(settings):\n    if {guard}:\n        raise ValueError\n    return Client(settings.client_token)\n"
    )
    assert _lines(tmp_path, source) == [2]


def test_test_modules_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "tests" / "test_service.py"
    path.parent.mkdir()
    path.write_text("def test_f(settings):\n    if not settings.api_key:\n        raise ValueError\n", encoding="utf-8")
    assert analyze([NoCallTimeCredentialCheck.id], [path]) == []
