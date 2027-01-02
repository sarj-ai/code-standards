from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.require_server_keep_alive_timeout import RequireServerKeepAliveTimeout


def _lines(source: str, path: str = "app/main.py") -> list[int]:
    return [finding.line for finding in RequireServerKeepAliveTimeout().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireServerKeepAliveTimeout, analyze)


_SHORT_OR_DEFAULT = (
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0")\n',
    "import uvicorn\nuvicorn.run(app, host=settings.host, reload=settings.reload)\n",
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=5)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=+5)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=0)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=3.5)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=-1)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=None)\n',
    'import uvicorn as server\nserver.run(app, host="0.0.0.0", workers=4)\n',
    'from uvicorn import run as serve\nserve(app, host="0.0.0.0")\n',
    'from uvicorn import Config, Server\nServer(Config(app, "0.0.0.0", 8080)).run()\n',
    'from uvicorn.config import Config\nconfig = Config(app, host="0.0.0.0")\n',
    'import uvicorn\nuvicorn.run(app, uds="/run/app.sock")\n',
    "import uvicorn\nuvicorn.run(app, fd=3)\n",
)


def test_reports_a_server_with_short_or_default_keep_alive(subtests: pytest.Subtests) -> None:
    for source in _SHORT_OR_DEFAULT:
        with subtests.test(source):
            assert _lines(source) == [2]


@pytest.mark.parametrize(
    "parameters", ["serve=uvicorn.run", "*, serve: Serve = uvicorn.run", "port, serve=uvicorn.run"]
)
def test_reports_a_call_through_a_defaulted_parameter(parameters: str) -> None:
    assert _lines(f'import uvicorn\ndef main({parameters}):\n    serve(app, host="0.0.0.0")\n') == [3]


@pytest.mark.parametrize(
    "declaration",
    [
        "KEEP_ALIVE = 5",
        "KEEP_ALIVE: int = 5",
        "KEEP_ALIVE = None",
    ],
)
def test_reports_a_module_constant_at_or_below_default(declaration: str) -> None:
    source = f'import uvicorn\n{declaration}\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n'
    assert _lines(source) == [3]


def test_reports_module_constant_inside_class_method_ignoring_class_attribute() -> None:
    source = (
        "import uvicorn\n"
        "KEEP_ALIVE = 5\n"
        "class Runner:\n"
        "    KEEP_ALIVE = 60\n"
        "    def start(self):\n"
        '        uvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n'
    )
    assert _lines(source) == [6]


def test_reports_a_host_constant_that_may_be_public() -> None:
    source = 'import uvicorn\nHOST = "127.0.0.1"\nHOST = "0.0.0.0"\nuvicorn.run(app, host=HOST)\n'
    assert _lines(source) == [4]


_WIDENED_SHORT = (
    (
        "function-local-import",
        'def main():\n    import uvicorn\n    uvicorn.run(app, host="0.0.0.0")\n',
        [3],
    ),
    (
        "main-guard-import",
        'if __name__ == "__main__":\n    import uvicorn\n    uvicorn.run(app, host="0.0.0.0")\n',
        [3],
    ),
    (
        "dataclass-ensure-object-default-serve",
        (
            "import dataclasses\n"
            "import uvicorn\n"
            "@dataclasses.dataclass(frozen=True)\n"
            "class Runtime:\n"
            "    serve = uvicorn.run\n"
            "def execute(ctx):\n"
            "    runtime = ctx.ensure_object(Runtime)\n"
            '    runtime.serve("app:app", host="0.0.0.0", port=8080)\n'
        ),
        [8],
    ),
    (
        "local-dict-unpack-missing-keep-alive",
        (
            "import uvicorn\n"
            "def start(serve=uvicorn.run):\n"
            '    cfg = {"app": "app:app", "host": "0.0.0.0", "timeout_graceful_shutdown": 30}\n'
            "    serve(**cfg)\n"
        ),
        [4],
    ),
    (
        "local-dict-unpack-short-keep-alive",
        (
            "import uvicorn\n"
            "def start(serve=uvicorn.run):\n"
            '    cfg = {"app": "app:app", "host": "0.0.0.0", "timeout_keep_alive": 5}\n'
            "    serve(**cfg)\n"
        ),
        [4],
    ),
)


def test_reports_scoped_imports_class_defaults_and_literal_dict_unpacks(subtests: pytest.Subtests) -> None:
    for name, source, expected in _WIDENED_SHORT:
        with subtests.test(name):
            assert _lines(source) == expected


_ACCEPTED = (
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=65)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=6)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=True)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=settings.keep_alive)\n',
    'import uvicorn\nKEEP_ALIVE = 60\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\nKEEP_ALIVE = 60\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\nif prod:\n    KEEP_ALIVE = 60\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\nKEEP_ALIVE += 60\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\nKEEP_ALIVE, PORT = 60, 8080\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\nfrom config import KEEP_ALIVE\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\ndef bump():\n    global KEEP_ALIVE\n    KEEP_ALIVE = 60\nuvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\ndef main(KEEP_ALIVE: int = 60):\n    uvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\ndef main():\n    KEEP_ALIVE = 60\n    uvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\ndef main():\n    from config import KEEP_ALIVE\n    uvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\ndef outer():\n    KEEP_ALIVE = 60\n    def inner():\n        uvicorn.run(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\nclass ProdServer:\n    KEEP_ALIVE = 60\n    config = uvicorn.Config(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE)\n',
    'import uvicorn\nKEEP_ALIVE = 5\nconfigs = [uvicorn.Config(app, host="0.0.0.0", timeout_keep_alive=KEEP_ALIVE) for KEEP_ALIVE in (60, 65)]\n',
    "import uvicorn\nuvicorn.run(app)\n",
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
    'import uvicorn\ndef start(serve=uvicorn.run):\n    cfg = {"app": "app:app", "host": "0.0.0.0", "timeout_keep_alive": 60}\n    if prod:\n        cfg.update({"reload": False})\n    serve(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "0.0.0.0", "timeout_keep_alive": 5}\n    if prod:\n        cfg["timeout_keep_alive"] = 60\n    uvicorn.run(**cfg)\n',
)


def test_accepts_configured_local_and_unproven_servers(subtests: pytest.Subtests) -> None:
    for source in _ACCEPTED:
        with subtests.test(source):
            assert _lines(source) == []


def test_skips_tests() -> None:
    assert _lines('import uvicorn\nuvicorn.run(app, host="0.0.0.0")\n', "tests/test_server.py") == []


def test_suppression_is_respected() -> None:
    source = 'import uvicorn\nuvicorn.run(app, host="0.0.0.0")  # sarj-noqa: SARJ897 — direct client\n'
    assert _lines(source) == []
