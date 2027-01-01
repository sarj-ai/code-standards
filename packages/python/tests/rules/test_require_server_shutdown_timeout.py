from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.require_server_shutdown_timeout import RequireServerShutdownTimeout


def _lines(source: str, path: str = "app/main.py") -> list[int]:
    return [finding.line for finding in RequireServerShutdownTimeout().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireServerShutdownTimeout, analyze)


_UNBOUNDED = (
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0")\n',
    "import uvicorn\nuvicorn.run(app, host=settings.host, reload=settings.reload)\n",
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_graceful_shutdown=None)\n',
    'import uvicorn as server\nserver.run(app, host="0.0.0.0", workers=4)\n',
    'from uvicorn import run as serve\nserve(app, host="0.0.0.0")\n',
    'from uvicorn import Config, Server\nServer(Config(app, "0.0.0.0", 8080)).run()\n',
    'from uvicorn.config import Config\nconfig = Config(app, host="0.0.0.0")\n',
    'import uvicorn\nuvicorn.run(app, uds="/run/app.sock")\n',
    "import uvicorn\nuvicorn.run(app, fd=3)\n",
)


def test_reports_a_server_that_waits_without_limit(subtests: pytest.Subtests) -> None:
    for source in _UNBOUNDED:
        with subtests.test(source):
            assert _lines(source) == [2]


@pytest.mark.parametrize(
    "parameters", ["serve=uvicorn.run", "*, serve: Serve = uvicorn.run", "port, serve=uvicorn.run"]
)
def test_reports_a_call_through_a_defaulted_parameter(parameters: str) -> None:
    assert _lines(f'import uvicorn\ndef main({parameters}):\n    serve(app, host="0.0.0.0")\n') == [3]


def test_reports_a_host_constant_that_may_be_public() -> None:
    source = 'import uvicorn\nHOST = "127.0.0.1"\nHOST = "0.0.0.0"\nuvicorn.run(app, host=HOST)\n'
    assert _lines(source) == [4]


_ACCEPTED = (
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_graceful_shutdown=5)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_graceful_shutdown=GRACE if engine else None)\n',
    "import uvicorn\nuvicorn.run(app)\n",
    'def main():\n    import uvicorn\n    uvicorn.run(app, host="0.0.0.0")\n',
    'import uvicorn\nuvicorn.run(app, host="127.0.0.1")\n',
    'import uvicorn\nuvicorn.Config(app, "localhost")\n',
    'import uvicorn\nHOST = "127.0.0.1"\nuvicorn.run(app, host=HOST)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", reload=True)\n',
    "import uvicorn\nuvicorn.run(app, **options)\n",
    "import uvicorn\nuvicorn.Config(*arguments)\n",
    'import uvicorn\nuvicorn.Server(config)\nrunner.run(app, host="0.0.0.0")\n',
    'from uvicorn_like import run\n# uvicorn\nrun(app, host="0.0.0.0")\n',
    'import uvicorn\ndef main(uvicorn):\n    uvicorn.run(app, host="0.0.0.0")\n',
    'import uvicorn\ndef main(serve):\n    serve(app, host="0.0.0.0")\n',
    'import uvicorn\ndef main(serve=uvicorn.run):\n    serve = other\n    serve(app, host="0.0.0.0")\n',
    'import uvicorn\ndef main(serve=uvicorn.run):\n    def inner(serve):\n        serve(app, host="0.0.0.0")\n',
)


def test_accepts_bounded_local_and_unproven_servers(subtests: pytest.Subtests) -> None:
    for source in _ACCEPTED:
        with subtests.test(source):
            assert _lines(source) == []


def test_skips_tests() -> None:
    assert _lines('import uvicorn\nuvicorn.run(app, host="0.0.0.0")\n', "tests/test_server.py") == []


def test_suppression_is_respected() -> None:
    source = 'import uvicorn\nuvicorn.run(app, host="0.0.0.0")  # sarj-noqa: SARJ864 — no lifespan\n'
    assert _lines(source) == []
