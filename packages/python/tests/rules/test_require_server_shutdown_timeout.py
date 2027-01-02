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


_WIDENED_UNBOUNDED = (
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
        "function-local-from-import",
        'def main():\n    from uvicorn import run as serve\n    serve(app, host="0.0.0.0")\n',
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
        "dataclass-constructor-default-serve",
        (
            "import dataclasses\n"
            "import uvicorn\n"
            "@dataclasses.dataclass(frozen=True)\n"
            "class Runtime:\n"
            "    run: object = object\n"
            "    serve: object = uvicorn.run\n"
            "def execute():\n"
            "    runtime = Runtime(custom_run)\n"
            '    runtime.serve("app:app", host="0.0.0.0")\n'
        ),
        [9],
    ),
    (
        "typed-parameter-class-default-serve",
        (
            "import uvicorn\n"
            "class Runtime:\n"
            "    serve = uvicorn.run\n"
            "def execute(runtime: Runtime):\n"
            '    runtime.serve("app:app", host="0.0.0.0")\n'
        ),
        [5],
    ),
    (
        "method-self-class-default-serve",
        (
            "import uvicorn\n"
            "class Runtime:\n"
            "    serve = uvicorn.run\n"
            "    def start(self):\n"
            '        self.serve("app:app", host="0.0.0.0")\n'
        ),
        [5],
    ),
    (
        "local-dict-unpack-missing-shutdown",
        (
            "import uvicorn\n"
            "def start(serve=uvicorn.run):\n"
            '    cfg = {"app": "app:app", "host": "0.0.0.0", "timeout_keep_alive": 60}\n'
            "    if prod:\n"
            '        cfg.update({"reload": False, "workers": 1})\n'
            "    serve(**cfg)\n"
        ),
        [6],
    ),
    (
        "inline-dict-unpack-missing-shutdown",
        'import uvicorn\nuvicorn.run(app, **{"host": "0.0.0.0"})\n',
        [2],
    ),
    (
        "dict-unpack-reload-overwritten-false",
        (
            "import uvicorn\n"
            "def start():\n"
            '    cfg = {"app": "app:app", "host": "0.0.0.0", "reload": True}\n'
            "    if prod:\n"
            '        cfg.update({"reload": False})\n'
            "    uvicorn.run(**cfg)\n"
        ),
        [6],
    ),
    (
        "dict-unpack-source-order-overwrite-to-none",
        (
            "import uvicorn\n"
            "def start():\n"
            '    cfg = {"app": "app:app", "host": "0.0.0.0"}\n'
            '    cfg.update({"timeout_graceful_shutdown": 10})\n'
            '    cfg["timeout_graceful_shutdown"] = None\n'
            "    uvicorn.run(**cfg)\n"
        ),
        [6],
    ),
    (
        "dict-unpack-else-branch-not-polluted-by-if",
        (
            "import uvicorn\n"
            "def start():\n"
            '    cfg = {"app": "app:app", "host": "0.0.0.0"}\n'
            "    if dev:\n"
            '        cfg["timeout_graceful_shutdown"] = 10\n'
            "    else:\n"
            "        uvicorn.run(**cfg)\n"
        ),
        [7],
    ),
)


def test_reports_scoped_imports_class_defaults_and_literal_dict_unpacks(subtests: pytest.Subtests) -> None:
    for name, source, expected in _WIDENED_UNBOUNDED:
        with subtests.test(name):
            assert _lines(source) == expected


_ACCEPTED = (
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_graceful_shutdown=5)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", timeout_graceful_shutdown=GRACE if engine else None)\n',
    "import uvicorn\nuvicorn.run(app)\n",
    'import uvicorn\nuvicorn.run(app, host="127.0.0.1")\n',
    'import uvicorn\nuvicorn.Config(app, "localhost")\n',
    'import uvicorn\nHOST = "127.0.0.1"\nuvicorn.run(app, host=HOST)\n',
    'import uvicorn\ndef main():\n    host = "127.0.0.1"\n    uvicorn.run(app, host=host)\n',
    'import uvicorn\nuvicorn.run(app, host="0.0.0.0", reload=True)\n',
    "import uvicorn\nuvicorn.run(app, **options)\n",
    "import uvicorn\nuvicorn.Config(*arguments)\n",
    'import uvicorn\nuvicorn.Server(config)\nrunner.run(app, host="0.0.0.0")\n',
    'from uvicorn_like import run\n# uvicorn\nrun(app, host="0.0.0.0")\n',
    'import uvicorn\ndef main(uvicorn):\n    uvicorn.run(app, host="0.0.0.0")\n',
    'import uvicorn\ndef main(serve):\n    serve(app, host="0.0.0.0")\n',
    'import uvicorn\ndef main(serve=uvicorn.run):\n    serve = other\n    serve(app, host="0.0.0.0")\n',
    'import uvicorn\ndef main(serve=uvicorn.run):\n    def inner(serve):\n        serve(app, host="0.0.0.0")\n',
    'def other():\n    import uvicorn\ndef main():\n    uvicorn.run(app, host="0.0.0.0")\n',
    'def main():\n    import uvicorn\n    uvicorn = fake\n    uvicorn.run(app, host="0.0.0.0")\n',
    'from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import uvicorn\n    uvicorn.run(app, host="0.0.0.0")\n',
    'import uvicorn\nif False:\n    uvicorn.run(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Runtime:\n    serve = uvicorn.run\ndef execute():\n    runtime = Runtime(serve=fake)\n    runtime.serve(app, host="0.0.0.0")\n',
    'import dataclasses\nimport uvicorn\n@dataclasses.dataclass\nclass Runtime:\n    serve: object = uvicorn.run\ndef execute():\n    runtime = Runtime(fake)\n    runtime.serve(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Runtime:\n    serve = uvicorn.run\ndef execute():\n    runtime = Runtime()\n    runtime.serve = fake\n    runtime.serve(app, host="0.0.0.0")\n',
    'import uvicorn\ndef start(serve=uvicorn.run):\n    cfg = {"app": "app:app", "host": "0.0.0.0", "timeout_graceful_shutdown": 30}\n    if prod:\n        cfg.update({"reload": False})\n    serve(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "0.0.0.0"}\n    if prod:\n        cfg["timeout_graceful_shutdown"] = 8\n    uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "127.0.0.1"}\n    uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "0.0.0.0"}\n    configure(cfg)\n    uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "0.0.0.0"}\n    cfg.update(extra)\n    uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {**base, "host": "0.0.0.0"}\n    uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "0.0.0.0"}\n    cfg.update({"timeout_graceful_shutdown": None})\n    cfg["timeout_graceful_shutdown"] = 10\n    uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "0.0.0.0"}\n    cfg.update({"reload": False})\n    cfg["reload"] = True\n    uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "127.0.0.1"}\n    if prod:\n        cfg["host"] = "0.0.0.0"\n    cfg["host"] = "127.0.0.1"\n    uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "127.0.0.1"}\n    if prod:\n        cfg["host"] = "0.0.0.0"\n    else:\n        uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    for _ in range(2):\n        cfg = {"app": "app:app", "host": "127.0.0.1"}\n        uvicorn.run(**cfg)\n        cfg["host"] = "0.0.0.0"\n',
    'import uvicorn\nfrom custom_doubles import *\nuvicorn.run(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Runtime:\n    serve = uvicorn.run\n    @staticmethod\n    def start(fake_runner):\n        fake_runner.serve(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Runtime:\n    serve = uvicorn.run\n    if USE_FAKE:\n        serve = fake_serve\ndef execute():\n    runtime = Runtime()\n    runtime.serve(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Runtime:\n    serve = uvicorn.run\n    other, serve = 1, fake_serve\ndef execute():\n    runtime = Runtime()\n    runtime.serve(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Runtime:\n    serve = uvicorn.run\n    del serve\ndef execute():\n    runtime = Runtime()\n    runtime.serve(app, host="0.0.0.0")\n',
    'import dataclasses\nimport uvicorn\n@dataclasses.dataclass\nclass Runtime:\n    cached: int = dataclasses.field(init=False, default=0)\n    serve: object = uvicorn.run\ndef execute():\n    runtime = Runtime(fake_serve)\n    runtime.serve(app, host="0.0.0.0")\n',
    'import dataclasses\nimport uvicorn\n@dataclasses.dataclass\nclass Runtime:\n    x: int = dataclasses.field(default=1, kw_only=True)\n    serve: object = uvicorn.run\ndef execute():\n    runtime = Runtime(fake_serve)\n    runtime.serve(app, host="0.0.0.0")\n',
    'import dataclasses\nimport uvicorn\n@dataclasses.dataclass\nclass Runtime:\n    a: int = 1\n    a: int = 2\n    serve: object = uvicorn.run\ndef execute():\n    runtime = Runtime(1, fake_serve)\n    runtime.serve(app, host="0.0.0.0")\n',
    'import dataclasses\nfrom typing import ClassVar as CV\nimport uvicorn\n@dataclasses.dataclass\nclass Runtime:\n    VERSION: CV[int] = 1\n    serve: object = uvicorn.run\ndef execute():\n    runtime = Runtime(fake_serve)\n    runtime.serve(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Runtime:\n    serve = fake_serve\ndef execute(runtime: Runtime):\n    class Runtime:\n        serve = uvicorn.run\n    runtime.serve(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Runtime:\n    serve = uvicorn.run\ndef execute():\n    runtime = Runtime()\n    def override():\n        runtime.serve = fake\n    override()\n    runtime.serve(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Base:\n    def __init__(self):\n        self.serve = fake\nclass Runtime(Base):\n    serve = uvicorn.run\ndef execute():\n    runtime = Runtime()\n    runtime.serve(app, host="0.0.0.0")\n',
    'import uvicorn\nclass Runtime:\n    serve = uvicorn.run\ndef execute():\n    runtime: Runtime = FakeRuntime()\n    runtime.serve(app, host="0.0.0.0")\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "0.0.0.0"}\n    try:\n        cfg["timeout_graceful_shutdown"] = 8\n    except RuntimeError:\n        return\n    else:\n        uvicorn.run(**cfg)\n',
    'import uvicorn\ndef start():\n    cfg = {"app": "app:app", "host": "0.0.0.0"}\n    try:\n        cfg["timeout_graceful_shutdown"] = 8\n    finally:\n        uvicorn.run(**cfg)\n',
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
