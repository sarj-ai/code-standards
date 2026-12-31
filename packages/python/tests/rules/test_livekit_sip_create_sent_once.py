from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.livekit_sip_create_sent_once import LivekitSipCreateSentOnce


_CASE_PATH = Path("rooms/ringing.py")
_HEAD = """\
import asyncio
import contextlib
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass
from functools import partial
from typing import Annotated, ClassVar, Final, Optional, Protocol

from aiohttp import ClientSession, ClientTimeout
from livekit import agents, api
from livekit.agents import JobContext, get_job_context
from livekit.api import LiveKitAPI
from livekit.api.sip_service import SipService


"""
_BAD = ExpectedOutcome.MATCH
_GOOD = ExpectedOutcome.NO_MATCH


def _module(name: str, body: str, expected: ExpectedOutcome) -> EvaluationCase:
    return EvaluationCase(name, Language.PYTHON, _HEAD + body, expected)


def _ring(name: str, client: str, expected: ExpectedOutcome) -> EvaluationCase:
    body = f"async def ring(url, request, chosen):\n    client = {client}\n    await client.sip.create_sip_participant(request)\n"
    return _module(name, body, expected)


def _job(name: str, body: str, expected: ExpectedOutcome) -> EvaluationCase:
    return _module(name, f"async def ring(ctx: JobContext, request):\n    {body}\n", expected)


CASES = (
    _ring("made-without-a-choice", "LiveKitAPI(url)", _BAD),
    _ring("made-with-failover-on", "LiveKitAPI(url, failover=True)", _BAD),
    _ring("made-to-send-once", "LiveKitAPI(url, failover=False)", _GOOD),
    _ring("choice-from-a-variable", "LiveKitAPI(url, failover=chosen)", _GOOD),
    _ring("options-in-a-dict", "LiveKitAPI(url, **chosen)", _GOOD),
    _ring("made-through-the-package", "api.LiveKitAPI(url)", _BAD),
    _ring("made-with-a-token", "LiveKitAPI.with_token('t', url)", _BAD),
    _ring("made-with-a-token-to-send-once", "LiveKitAPI.with_token('t', url, failover=False)", _GOOD),
    _ring("cloud-url", "LiveKitAPI('wss://acme.livekit.cloud')", _BAD),
    _ring("own-server", "LiveKitAPI('http://localhost:7880')", _GOOD),
    _ring("own-server-with-a-token", "LiveKitAPI.with_token('t', 'http://localhost:7880')", _GOOD),
    _ring("malformed-url", "LiveKitAPI('http://[')", _GOOD),
    _ring("too-short-to-repeat", "LiveKitAPI(url, timeout=ClientTimeout(total=3))", _GOOD),
    _ring("long-timeout", "LiveKitAPI(url, timeout=ClientTimeout(total=30))", _BAD),
    _ring("made-when-none-is-chosen", "chosen or LiveKitAPI(url)", _BAD),
    _ring("chosen-by-a-condition", "chosen if url else LiveKitAPI(url)", _GOOD),
    _ring("both-repeat", "LiveKitAPI(url) if chosen else LiveKitAPI()", _BAD),
    _ring("another-library", "chosen.LiveKitAPI(url)", _GOOD),
    _ring("current-job", "get_job_context().api", _BAD),
    _ring("current-job-through-the-package", "agents.get_job_context().api", _BAD),
    _module(
        "given-from-another-file",
        "async def ring(client: LiveKitAPI, request):\n    await client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "not-annotated",
        "async def ring(client, request):\n    await client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "quoted-job-context",
        "async def ring(ctx: 'JobContext', request):\n    await ctx.api.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "optional-job-context",
        "async def ring(ctx: Optional[JobContext], request):\n    await ctx.api.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "annotated-job-context",
        "async def ring(ctx: Annotated[JobContext, 'x'], request):\n"
        "    await ctx.api.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "malformed-quote",
        "async def ring(ctx: 'JobContext [', request):\n    await ctx.api.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "several-job-contexts",
        "async def ring(jobs: dict[str, JobContext], request):\n    await jobs.api.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "short-timeout-does-not-stop-a-transfer",
        "async def move(url, request):\n    client = LiveKitAPI(url, timeout=ClientTimeout(total=3))\n"
        "    await client.sip.transfer_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "short-timeout-beside-a-session",
        "async def ring(url, session, request):\n"
        "    client = LiveKitAPI(url, timeout=ClientTimeout(total=3), session=session)\n"
        "    await client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _job("job-context", "await ctx.api.sip.create_sip_participant(request)", _BAD),
    _job("job-context-transfer", "await ctx.api.sip.transfer_sip_participant(request)", _BAD),
    _job("job-context-trunk", "await ctx.api.sip.create_outbound_trunk(request)", _BAD),
    _job("job-context-old-trunk-name", "await ctx.api.sip.create_sip_inbound_trunk(request)", _BAD),
    _job("job-context-rule", "await ctx.api.sip.create_dispatch_rule(request)", _BAD),
    _job("job-context-in-a-task", "asyncio.create_task(ctx.api.sip.create_sip_participant(request))", _BAD),
    _job("job-context-partial", "return partial(ctx.api.sip.create_sip_participant, request)", _BAD),
    _job("job-context-service-in-a-variable", "sip = ctx.api.sip\n    await sip.create_sip_participant(request)", _BAD),
    _job("job-context-read", "await ctx.api.sip.list_outbound_trunk(request)", _GOOD),
    _job("job-context-update", "await ctx.api.sip.update_outbound_trunk('t', request)", _GOOD),
    _job("job-context-room", "await ctx.api.room.create_room(request)", _GOOD),
    _module(
        "job-context-in-a-union",
        "async def ring(ctx: JobContext | FakeContext, request):\n    await ctx.api.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "job-context-in-a-field",
        "@dataclass\nclass Call:\n    job: JobContext\n\n\n"
        "async def ring(call: Call, request):\n    await call.job.api.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "subclass-of-job-context",
        "class Job(JobContext):\n    pass\n\n\n"
        "async def ring(job: Job, request):\n    await job.api.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "subclass-with-its-own-client",
        "class Job(JobContext):\n    @property\n    def api(self):\n        return LiveKitAPI(failover=False)\n\n\n"
        "async def ring(job: Job, request):\n    await job.api.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "async-with",
        "async def ring(url, request):\n    async with LiveKitAPI(url) as client:\n"
        "        await client.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "aclosing",
        "async def ring(url, request):\n    async with contextlib.aclosing(LiveKitAPI(url)) as client:\n"
        "        await client.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "helper-that-makes-one",
        "def connect(url) -> LiveKitAPI:\n    return LiveKitAPI(url)\n\n\n"
        "async def ring(url, request):\n    await connect(url).sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "context-manager-that-makes-one",
        "@asynccontextmanager\nasync def connect(url):\n    async with LiveKitAPI(url) as client:\n        yield client\n\n\n"
        "async def ring(url, request):\n    async with connect(url) as client:\n"
        "        await client.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "helper-that-calls-itself",
        "def connect(url):\n    return connect(url)\n\n\n"
        "async def ring(url, request):\n    await connect(url).sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "field-from-a-parameter",
        "class Lines:\n    def __init__(self, ctx: JobContext) -> None:\n        self.ctx = ctx\n\n"
        "    async def add(self, request):\n        await self.ctx.api.sip.create_outbound_trunk(request)\n",
        _BAD,
    ),
    _module(
        "field-in-a-base-class",
        "class Base:\n    client = LiveKitAPI()\n\n\nclass Lines(Base):\n"
        "    async def add(self, request):\n        await self.client.sip.create_outbound_trunk(request)\n",
        _BAD,
    ),
    _module(
        "base-classes-in-a-circle",
        "class A(B):\n    pass\n\n\nclass B(A):\n"
        "    async def add(self, request):\n        await self.client.sip.create_outbound_trunk(request)\n",
        _GOOD,
    ),
    _module(
        "service-sent-once-or-the-client",
        "class Lines:\n    def __init__(self, client: LiveKitAPI, *, once: SipService | None = None) -> None:\n"
        "        self.sip = once or client.sip\n\n"
        "    async def add(self, request):\n        await self.sip.create_outbound_trunk(request)\n",
        _GOOD,
    ),
    _module(
        "given-the-service",
        "async def ring(sip: SipService, request):\n    await sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "makes-the-service",
        "async def ring(session, url, request):\n"
        "    await SipService(session, url, 'k', 's').create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "makes-the-service-to-send-once",
        "async def ring(session, url, request):\n"
        "    await SipService(session, url, 'k', 's', False).create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "file-that-chooses",
        "def connect(url) -> LiveKitAPI:\n    return LiveKitAPI(url, failover=False)\n\n\n"
        "async def ring(client: LiveKitAPI, request):\n    await client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "parameter-named-like-the-package",
        "async def ring(agents: agents.JobContext, request):\n    await agents.api.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "same-client-on-both-branches",
        "async def ring(ctx: JobContext, request):\n"
        "    if request:\n        client = ctx.api\n    else:\n        client = LiveKitAPI()\n"
        "    await client.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "one-branch-sends-once",
        "async def ring(ctx: JobContext, request):\n"
        "    if request:\n        client = ctx.api\n    else:\n        client = LiveKitAPI(failover=False)\n"
        "    await client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "made-when-none-is-given",
        "async def ring(url, request, client: LiveKitAPI | None = None):\n"
        "    if client is None:\n        client = LiveKitAPI(url)\n"
        "    await client.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "class-attribute",
        "class Lines:\n    client = LiveKitAPI()\n\n"
        "    async def add(self, request):\n        await self.client.sip.create_outbound_trunk(request)\n",
        _BAD,
    ),
    _module(
        "replaced-by-one-that-sends-once",
        "async def ring(url, request, client: LiveKitAPI | None = None):\n"
        "    if client is None:\n        client = LiveKitAPI(url, failover=False)\n"
        "    await client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "set-after-none",
        "async def ring(url, request):\n    client = None\n    try:\n        client = LiveKitAPI(url)\n"
        "        await client.sip.create_sip_participant(request)\n    finally:\n        if client:\n            await client.aclose()\n",
        _BAD,
    ),
    _module(
        "field-set-after-none",
        "class Lines:\n    def __init__(self) -> None:\n        self.client: LiveKitAPI | None = None\n\n"
        "    def open(self, url) -> None:\n        self.client = LiveKitAPI(url)\n\n"
        "    async def add(self, request):\n        await self.client.sip.create_outbound_trunk(request)\n",
        _BAD,
    ),
    _module(
        "global-set-later",
        "client = None\n\n\ndef open(url):\n    global client\n    client = LiveKitAPI(url)\n\n\n"
        "async def ring(request):\n    await client.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "global-replaced-by-one-that-sends-once",
        "client = LiveKitAPI()\n\n\ndef open(url):\n    global client\n    client = LiveKitAPI(url, failover=False)\n\n\n"
        "async def ring(request):\n    await client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "own-server-in-a-constant",
        "URL = 'http://localhost:7880'\n\n\n"
        "async def ring(request):\n    await LiveKitAPI(URL).sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "own-server-with-a-port-filled-in",
        "async def ring(port, request):\n    await LiveKitAPI(f'http://localhost:{port}').sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "cloud-project-filled-in",
        "async def ring(name, request):\n"
        "    await LiveKitAPI(f'wss://{name}.livekit.cloud').sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "short-timeout-in-a-constant",
        "SECONDS = 3\n\n\nasync def add(url, request):\n"
        "    await LiveKitAPI(url, timeout=ClientTimeout(total=SECONDS)).sip.create_outbound_trunk(request)\n",
        _GOOD,
    ),
    _job(
        "dial-through-the-job", 'ctx.add_sip_participant(call_to=request, trunk_id="t", participant_identity="p")', _BAD
    ),
    _job("transfer-through-the-job", 'await ctx.transfer_sip_participant("p", request)', _BAD),
    _job("transfer-through-the-current-job", 'await get_job_context().transfer_sip_participant("p", request)', _BAD),
    _job("short-timeout-of-the-dial", "await ctx.api.sip.create_sip_participant(request, timeout=3)", _GOOD),
    _job("long-timeout-of-the-dial", "await ctx.api.sip.create_sip_participant(request, timeout=30)", _BAD),
    _job(
        "short-timeout-of-a-dial-that-waits",
        "await ctx.api.sip.create_sip_participant(api.CreateSIPParticipantRequest(wait_until_answered=True), timeout=3)",
        _BAD,
    ),
    _job("short-timeout-of-a-transfer", "await ctx.api.sip.transfer_sip_participant(request, timeout=3)", _BAD),
    _module(
        "long-timeout-of-the-dial-on-a-short-client",
        "async def ring(url, request):\n    client = LiveKitAPI(url, timeout=ClientTimeout(total=3))\n    await client.sip.create_sip_participant(request, timeout=30)\n",
        _BAD,
    ),
    _module(
        "subclass-of-job-context-transfer",
        'class Job(JobContext):\n    pass\n\n\nasync def move(job: Job):\n    await job.transfer_sip_participant("p", "tel:+1")\n',
        _BAD,
    ),
    _module(
        "subclass-with-its-own-transfer",
        'class Job(JobContext):\n    def transfer_sip_participant(self, *args):\n        return None\n\n\nasync def move(job: Job):\n    await job.transfer_sip_participant("p", "tel:+1")\n',
        _GOOD,
    ),
    _module(
        "transfer-of-another-class",
        'class Desk:\n    pass\n\n\nasync def move(desk: Desk):\n    await desk.transfer_sip_participant("p", "tel:+1")\n',
        _GOOD,
    ),
    _ring("short-timeout-by-position", "LiveKitAPI(url, timeout=ClientTimeout(3))", _GOOD),
    _ring("short-timeout-with-a-connect-limit", "LiveKitAPI(url, timeout=ClientTimeout(total=3, connect=1))", _GOOD),
    _ring("short-timeout-without-a-session", "LiveKitAPI(url, timeout=ClientTimeout(total=3), session=None)", _GOOD),
    _ring(
        "session-with-a-short-timeout", "LiveKitAPI(url, session=ClientSession(timeout=ClientTimeout(total=3)))", _GOOD
    ),
    _ring(
        "short-timeout-beside-a-new-session",
        "LiveKitAPI(url, timeout=ClientTimeout(total=3), session=ClientSession())",
        _GOOD,
    ),
    _module(
        "short-timeout-in-a-variable",
        "LIMIT = ClientTimeout(total=3)\n\n\nasync def ring(url, request):\n    await LiveKitAPI(url, timeout=LIMIT).sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "failover-on-in-a-constant",
        "AGAIN = True\n\n\nasync def ring(url, request):\n    await LiveKitAPI(url, failover=AGAIN).sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "own-server-in-a-class-attribute",
        'class Lines:\n    URL = "http://localhost:7880"\n\n    async def ring(self, request):\n        await LiveKitAPI(self.URL).sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _module(
        "own-server-in-a-field",
        'class Lines:\n    def __init__(self):\n        self.url = "http://localhost:7880"\n\n    async def ring(self, request):\n        await LiveKitAPI(self.url).sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _module(
        "own-server-with-a-port-added",
        'async def ring(port, request):\n    await LiveKitAPI("http://localhost:" + port).sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _module(
        "own-server-from-a-constant-host",
        'HOST = "localhost"\n\n\nasync def ring(request):\n    await LiveKitAPI(f"http://{HOST}:7880").sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _module(
        "own-server-through-two-names",
        'A = "http://localhost:7880"\nB = A\n\n\nasync def ring(request):\n    await LiveKitAPI(B).sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _module(
        "unknown-host",
        'async def ring(host, request):\n    await LiveKitAPI(f"https://{host}").sip.create_sip_participant(request)\n',
        _BAD,
    ),
    _module(
        "url-that-grows",
        'URL = URL + "x"\n\n\nasync def ring(request):\n    await LiveKitAPI(URL).sip.create_sip_participant(request)\n',
        _BAD,
    ),
    _module(
        "replaced-by-a-decorator",
        "@other\ndef connect(url):\n    return LiveKitAPI(url)\n\n\nasync def ring(url, request):\n    await connect(url).sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "unknown-class-comes-first",
        "class Job(Base, JobContext):\n    pass\n\n\nasync def ring(job: Job, request):\n    await job.api.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "annotated-variable",
        "async def ring(find, request):\n    ctx: JobContext = find()\n    await ctx.api.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "sip-service-made-to-repeat",
        'async def ring(session, url, request):\n    await SipService(session, url, "k", "s", True).create_sip_participant(request)\n',
        _BAD,
    ),
    _module(
        "sip-service-taken-when-missing",
        "async def ring(ctx: JobContext, request, sip: SipService | None = None):\n    if sip is None:\n        sip = ctx.api.sip\n    await sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _ring("usual-timeout-beside-a-session", "LiveKitAPI(url, timeout=ClientTimeout(total=30), session=chosen)", _BAD),
    _module(
        "url-with-a-default-in-settings",
        'class Settings(BaseSettings):\n    url: str = "ws://localhost:7880"\n\n\nsettings = Settings()\n\n\nasync def ring(request):\n    await LiveKitAPI(settings.url).sip.create_sip_participant(request)\n',
        _BAD,
    ),
    _module(
        "choice-with-a-default-in-a-dataclass",
        "@dataclass\nclass Line:\n    url: str\n    failover: bool = True\n\n\nasync def ring(line: Line, request):\n    await LiveKitAPI(line.url, failover=line.failover).sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "client-with-a-default-in-a-dataclass",
        "@dataclass\nclass Line:\n    client: LiveKitAPI = LiveKitAPI()\n\n\nasync def ring(line: Line, request):\n    await line.client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "own-server-on-both-branches",
        'async def ring(docker, request):\n    if docker:\n        url = "http://livekit:7880"\n    else:\n        url = "http://localhost:7880"\n    await LiveKitAPI(url).sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _module(
        "cloud-on-one-branch",
        'async def ring(docker, request):\n    if docker:\n        url = "http://livekit:7880"\n    else:\n        url = "wss://acme.livekit.cloud"\n    await LiveKitAPI(url).sip.create_sip_participant(request)\n',
        _BAD,
    ),
    _module(
        "own-server-by-a-condition",
        'async def ring(docker, request):\n    await LiveKitAPI("http://livekit:7880" if docker else "http://localhost:7880").sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _module(
        "session-with-a-short-timeout-in-a-with",
        "async def ring(url, request):\n    async with ClientSession(timeout=ClientTimeout(total=3)) as session:\n        await LiveKitAPI(url, session=session).sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "helper-of-a-class-by-name",
        "class Lines:\n    @staticmethod\n    def connect():\n        return LiveKitAPI()\n\n\nasync def ring(request):\n    await Lines.connect().sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "own-context-manager",
        "class Lines:\n    def __init__(self, url):\n        self.client = LiveKitAPI(url)\n\n    async def __aenter__(self):\n        return self\n\n\nasync def ring(url, request):\n    async with Lines(url) as lines:\n        await lines.client.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "own-context-manager-that-returns-another",
        "class Lines:\n    def __init__(self, url):\n        self.client = LiveKitAPI(url)\n\n    async def __aenter__(self):\n        return other()\n\n\nasync def ring(url, request):\n    async with Lines(url) as lines:\n        await lines.client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "huge-number-for-a-url",
        "async def ring(request):\n    await LiveKitAPI(0xffffffffffffffffffff).sip.create_sip_participant(request)\n",
        _BAD,
    ),
    EvaluationCase(
        "two-imports-of-one-package",
        Language.PYTHON,
        "import livekit.agents\nimport livekit.api\n\n\n"
        "async def ring(ctx: livekit.agents.JobContext, request):\n    await ctx.api.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    EvaluationCase(
        "optional-import",
        Language.PYTHON,
        "try:\n    from livekit import api\nexcept ImportError:\n    api = None\n\n\n"
        "async def ring(request):\n    await api.LiveKitAPI().sip.create_sip_participant(request)\n",
        _BAD,
    ),
    EvaluationCase(
        "one-of-two-packages",
        Language.PYTHON,
        "try:\n    from livekit import api\nexcept ImportError:\n    from ours import api\n\n\n"
        "async def ring(request):\n    await api.LiveKitAPI().sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "own-server-in-a-final",
        'class Lines:\n    URL: Final = "http://localhost:7880"\n\n    async def ring(self, request):\n        await LiveKitAPI(self.URL).sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _module(
        "own-server-in-a-class-variable",
        'class Lines:\n    URL: ClassVar[str] = "http://localhost:7880"\n\n    async def ring(self, request):\n        await LiveKitAPI(self.URL).sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _module(
        "final-that-a-dataclass-can-replace",
        '@dataclass\nclass Line:\n    url: Final[str] = "http://localhost:7880"\n\n    async def ring(self, request):\n        await LiveKitAPI(self.url).sip.create_sip_participant(request)\n',
        _BAD,
    ),
    _module(
        "client-in-a-class-variable",
        "class Lines:\n    client: ClassVar[LiveKitAPI] = LiveKitAPI()\n\n    async def ring(self, request):\n        await self.client.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "inherited-context-manager",
        "class Base:\n    async def __aenter__(self):\n        return self\n\n\nclass Lines(Base):\n    def __init__(self, url):\n        self.client = LiveKitAPI(url)\n\n\nasync def ring(url, request):\n    async with Lines(url) as lines:\n        await lines.client.sip.create_sip_participant(request)\n",
        _BAD,
    ),
    _module(
        "own-server-by-a-condition-in-a-variable",
        'async def ring(docker, request):\n    url = "http://livekit:7880" if docker else "http://localhost:7880"\n    await LiveKitAPI(url).sip.create_sip_participant(request)\n',
        _GOOD,
    ),
    _ring(
        "usual-timeout-beside-a-short-session",
        "LiveKitAPI(url, timeout=ClientTimeout(total=30), session=ClientSession(timeout=ClientTimeout(total=3)))",
        _BAD,
    ),
    _module(
        "deep-annotation",
        f"async def ring(ctx: '{'not ' * 6000}x', request):\n    await ctx.api.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "deep-class-tree",
        "class C0:\n    pass\n\n\n"
        + "".join(f"class C{step}(C{step - 1}):\n    pass\n\n\n" for step in range(1, 2000))
        + "async def ring(job: C1999, request):\n    await job.api.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    _module(
        "client-passed-on-too-often",
        "c0 = LiveKitAPI()\n"
        + "".join(f"c{step} = c{step - 1}\n" for step in range(1, 2000))
        + "\n\nasync def ring(request):\n    await c1999.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    EvaluationCase(
        "own-client-class",
        Language.PYTHON,
        "from livekit_tools import LiveKitAPI\n\n\n"
        "async def ring(client: LiveKitAPI, request):\n    await client.sip.create_sip_participant(request)\n",
        _GOOD,
    ),
    EvaluationCase("syntax-error", Language.PYTHON, "from livekit import api\ndef (create_sip_participant", _GOOD),
)


@pytest.mark.parametrize("case", [pytest.param(case, id=case.case_id) for case in CASES])
def test_cases(case: EvaluationCase) -> None:
    findings = LivekitSipCreateSentOnce().check(_CASE_PATH, case.source)

    assert [(finding.code, finding.severity) for finding in findings] == (
        [("SARJ855", Severity.WARNING)] if case.expected is _BAD else []
    )


def test_a_long_search_does_not_hide_a_short_one() -> None:
    names = "".join(f"c{step} = c{step - 1}\n" for step in range(1, 100))
    source = (
        f"{_HEAD}c0 = LiveKitAPI()\n{names}\n\nasync def ring(request):\n"
        "    await c99.sip.create_sip_participant(request)\n    await c30.sip.create_sip_participant(request)\n"
    )

    findings = LivekitSipCreateSentOnce().check(_CASE_PATH, source)

    assert [source.splitlines()[finding.line - 1].strip() for finding in findings] == [
        "await c30.sip.create_sip_participant(request)"
    ]


def test_a_file_that_only_dials_through_the_job_is_not_skipped(tmp_path: Path) -> None:
    source = tmp_path / "ringing.py"
    source.write_text(
        "from livekit.agents import JobContext\n\n\n"
        "async def ring(ctx: JobContext) -> None:\n"
        '    await ctx.add_sip_participant(call_to="+1", trunk_id="t", participant_identity="p")\n'
    )

    assert [finding.code for finding in analyze([LivekitSipCreateSentOnce.id], [source])] == ["SARJ855"]


def test_documented_examples() -> None:
    verify_native_rule(LivekitSipCreateSentOnce, analyze)
