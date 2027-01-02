from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_uvicorn_default_log_config import NoUvicornDefaultLogConfig


def _lines(source: str, path: str = "app/main.py") -> list[int]:
    return [finding.line for finding in NoUvicornDefaultLogConfig().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoUvicornDefaultLogConfig, analyze)


_REPORTED_CASES = (
    (
        "stdlib-basic-config",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO, force=True)\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "stdlib-dict-config",
        'from logging.config import dictConfig\nimport uvicorn\ndictConfig({"version": 1})\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "stdlib-file-config",
        'import logging.config\nimport uvicorn\nlogging.config.fileConfig("logging.ini")\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "stdlib-add-handler",
        'import logging\nimport uvicorn\nroot = logging.getLogger()\nroot.addHandler(logging.StreamHandler())\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [5],
    ),
    (
        "stdlib-handlers-slice-assign",
        'import logging\nimport uvicorn\nroot = logging.getLogger()\nroot.handlers[:] = [logging.StreamHandler()]\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [5],
    ),
    (
        "stdlib-direct-get-logger-handlers",
        'import logging\nimport uvicorn\nlogging.getLogger().handlers = [logging.StreamHandler()]\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "stdlib-handlers-append",
        'import logging\nimport uvicorn\nroot = logging.getLogger()\nroot.handlers.append(logging.StreamHandler())\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [5],
    ),
    (
        "loguru-add",
        'import sys\nfrom loguru import logger\nimport uvicorn\nlogger.add(sys.stdout, diagnose=False)\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [5],
    ),
    (
        "loguru-remove",
        'from loguru import logger\nimport uvicorn\nlogger.remove()\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "loguru-configure",
        'from loguru import logger\nimport uvicorn\nlogger.configure(patcher=patch)\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "helper-configure-logging",
        'import uvicorn\nfrom app.telemetry import configure_logging\ndef setup_app():\n    configure_logging()\n    return app\ndef main():\n    uvicorn.run("app.main:setup_app", host="0.0.0.0", factory=True)\n',
        [7],
    ),
    (
        "helper-configure-logger",
        'import uvicorn\nfrom app.logs import configure_logger\nconfigure_logger(use_json=True)\nuvicorn.run(app, host="0.0.0.0")\n',
        [4],
    ),
    (
        "helper-import-module-configure-logging",
        'import log_format\nimport uvicorn\nlog_format.configure_json_logging("INFO")\nuvicorn.run(app, host="0.0.0.0")\n',
        [4],
    ),
    (
        "helper-import-aliased-module-configure-logging",
        'import app.log_format as lf\nimport uvicorn\nlf.configure_json_logging("INFO")\nuvicorn.run(app, host="0.0.0.0")\n',
        [4],
    ),
    (
        "helper-configure-json-logging-attr",
        'import uvicorn\nfrom app import log_format\nlog_format.configure_json_logging("INFO")\nuvicorn.run(app, host="0.0.0.0")\n',
        [4],
    ),
    (
        "helper-setup-logging",
        'import uvicorn\nfrom app.logs import setup_logging\nsetup_logging()\nuvicorn.Config(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "helper-init-logging",
        'import uvicorn\nfrom app.logs import init_logging\ninit_logging()\nuvicorn.run(app, uds="/run/app.sock")\n',
        [4],
    ),
    (
        "defaulted-serve-parameter",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\ndef main(serve=uvicorn.run):\n    serve(app, host="0.0.0.0", port=8080)\n',
        [5],
    ),
    (
        "explicit-uvicorn-logging-config-attr",
        'import logging\nimport uvicorn\nimport uvicorn.config\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="0.0.0.0", log_config=uvicorn.config.LOGGING_CONFIG)\n',
        [5],
    ),
    (
        "explicit-imported-logging-config",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="0.0.0.0", log_config=LOGGING_CONFIG)\n',
        [5],
    ),
    (
        "module-alias-to-default-logging-config",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\nDEFAULT_CFG = LOGGING_CONFIG\nuvicorn.run(app, host="0.0.0.0", log_config=DEFAULT_CFG)\n',
        [6],
    ),
    (
        "local-alias-to-default-logging-config",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\ndef main():\n    cfg = LOGGING_CONFIG\n    uvicorn.run(app, host="0.0.0.0", log_config=cfg)\n',
        [7],
    ),
    (
        "stdlib-from-logging-import-config",
        'from logging import config\nimport uvicorn\nconfig.dictConfig({"version": 1})\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "stdlib-logging-root-add-handler",
        'import logging\nimport uvicorn\nlogging.root.addHandler(logging.StreamHandler())\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "stdlib-uvicorn-logger-handlers-del",
        'import logging\nimport uvicorn\ndel logging.getLogger("uvicorn").handlers[:]\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [4],
    ),
    (
        "stdlib-from-uvicorn-import-config-default",
        'import logging\nimport uvicorn\nfrom uvicorn import config\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="0.0.0.0", log_config=config.LOGGING_CONFIG)\n',
        [5],
    ),
    (
        "importlib-module-configure-json-logging",
        'import importlib\nimport uvicorn\nlog_format = importlib.import_module("app.log_format")\nlog_format.configure_json_logging("INFO")\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
        [5],
    ),
    (
        "unrelated-local-dict-mutation-does-not-suppress",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\ndef main():\n    cfg = LOGGING_CONFIG\n    uvicorn.run(app, host="0.0.0.0", log_config=cfg)\ndef other():\n    cfg = {}\n    cfg["a"] = 1\n',
        [7],
    ),
    (
        "uvicorn-config-positional-default-logging-config",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\nuvicorn.Config(app, "0.0.0.0", 8080, None, None, "auto", "auto", "auto", 1, 1, 1, 1, True, "auto", "auto", None, LOGGING_CONFIG)\n',
        [5],
    ),
)


def test_reports_default_uvicorn_log_config_with_logging_setup(subtests: pytest.Subtests) -> None:
    for name, source, expected in _REPORTED_CASES:
        with subtests.test(name):
            assert _lines(source) == expected


_ACCEPTED_CASES = (
    (
        "log-config-none",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO, force=True)\nuvicorn.run(app, host="0.0.0.0", port=8080, log_config=None)\n',
    ),
    (
        "log-config-custom-dict",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="0.0.0.0", log_config={"version": 1})\n',
    ),
    (
        "log-config-helper-call",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="0.0.0.0", log_config=build_log_config())\n',
    ),
    (
        "log-config-deepcopy-custom",
        'import copy\nimport logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\ncfg = copy.deepcopy(LOGGING_CONFIG)\ncfg["formatters"]["default"]["()"] = CustomFormatter\nuvicorn.run(app, host="0.0.0.0", log_config=cfg)\n',
    ),
    (
        "log-config-mutated-in-place",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\ncfg = LOGGING_CONFIG\ncfg["loggers"]["uvicorn"]["propagate"] = True\nuvicorn.run(app, host="0.0.0.0", log_config=cfg)\n',
    ),
    (
        "log-config-direct-mutated-in-place",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\nLOGGING_CONFIG["loggers"]["uvicorn"]["propagate"] = True\nuvicorn.run(app, host="0.0.0.0", log_config=LOGGING_CONFIG)\n',
    ),
    (
        "log-config-dotted-mutated-in-place",
        'import logging\nimport uvicorn\nimport uvicorn.config\nlogging.basicConfig(level=logging.INFO)\nuvicorn.config.LOGGING_CONFIG["loggers"]["uvicorn"]["propagate"] = True\nuvicorn.run(app, host="0.0.0.0", log_config=uvicorn.config.LOGGING_CONFIG)\n',
    ),
    (
        "log-config-mutated-before-alias",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\nLOGGING_CONFIG["loggers"]["uvicorn"]["propagate"] = True\ncfg = LOGGING_CONFIG\nuvicorn.run(app, host="0.0.0.0", log_config=cfg)\n',
    ),
    (
        "log-config-mutated-via-nested-list-append",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\nLOGGING_CONFIG["loggers"]["uvicorn"]["handlers"].append("custom")\nuvicorn.run(app, host="0.0.0.0", log_config=LOGGING_CONFIG)\n',
    ),
    (
        "log-config-nonlocal-rebind",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\ndef outer():\n    cfg = LOGGING_CONFIG\n    def clear():\n        nonlocal cfg\n        cfg = None\n    clear()\n    uvicorn.run(app, host="0.0.0.0", log_config=cfg)\n',
    ),
    (
        "shadowed-module-logger-in-param",
        'import logging\nimport uvicorn\nlogger = logging.getLogger()\ndef register(logger):\n    logger.addHandler(custom_sink)\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
    (
        "named-non-uvicorn-stdlib-logger-add-handler",
        'import logging\nimport uvicorn\naudit = logging.getLogger("audit")\naudit.addHandler(logging.NullHandler())\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
    (
        "uvicorn-config-unbound-configure-logging",
        'import uvicorn\ncfg = uvicorn.Config(app, host="0.0.0.0", port=8080)\nuvicorn.Config.configure_logging(cfg)\n',
    ),
    (
        "get-logger-kwargs-unpacking",
        'import logging\nimport uvicorn\nlogging.getLogger(**opts).addHandler(logging.NullHandler())\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
    (
        "server-config-configure-logging-method",
        'import uvicorn\nconfig = uvicorn.Config(app, host="0.0.0.0", port=8080)\nserver = uvicorn.Server(config)\nserver.config.configure_logging()\n',
    ),
    (
        "self-config-configure-logging-method",
        'import uvicorn\nclass Runner:\n    def __init__(self, app):\n        self.config = uvicorn.Config(app, host="0.0.0.0", port=8080)\n    def run(self):\n        self.config.configure_logging()\n',
    ),
    (
        "inactive-if-false-uvicorn-call",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\nif False:\n    uvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
    (
        "inactive-if-true-else-configure-logging",
        'import logging\nimport uvicorn\nif True:\n    pass\nelse:\n    logging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
    (
        "log-config-file-path",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="0.0.0.0", log_config="logging.yaml")\n',
    ),
    (
        "uvicorn-config-positional-none",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\nuvicorn.Config(app, "0.0.0.0", 8080, None, None, "auto", "auto", "auto", 1, 1, 1, 1, True, "auto", "auto", None, None)\n',
    ),
    (
        "no-logging-setup-in-module",
        'import uvicorn\nuvicorn.run(app, host="0.0.0.0", port=8080, access_log=False)\n',
    ),
    (
        "loguru-info-only-no-sink-setup",
        'from loguru import logger\nimport uvicorn\nlogger.info("starting")\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
    (
        "unused-configure-logging-import-only",
        'import uvicorn\nfrom app.telemetry import configure_logging\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
    (
        "unused-configure-logging-def-only",
        'import uvicorn\ndef configure_logging():\n    pass\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
    (
        "uvicorn-config-own-configure-logging-method",
        'import uvicorn\ncfg = uvicorn.Config(app, host="0.0.0.0", port=8080)\ncfg.configure_logging()\n',
    ),
    (
        "loopback-host-dev-tool",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="127.0.0.1", port=8080)\n',
    ),
    (
        "reload-true-dev-tool",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="0.0.0.0", reload=True)\n',
    ),
    (
        "kwargs-unpacking",
        "import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(**options)\n",
    ),
    (
        "type-checking-guard-does-not-count",
        'from typing import TYPE_CHECKING\nimport uvicorn\nif TYPE_CHECKING:\n    configure_logging()\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
    (
        "local-shadow-of-module-alias",
        'import logging\nimport uvicorn\nfrom uvicorn.config import LOGGING_CONFIG\nlogging.basicConfig(level=logging.INFO)\nDEFAULT_CFG = LOGGING_CONFIG\ndef main(DEFAULT_CFG=None):\n    uvicorn.run(app, host="0.0.0.0", log_config=DEFAULT_CFG)\n',
    ),
    (
        "suppressed-with-sarj895",
        'import logging\nimport uvicorn\nlogging.basicConfig(level=logging.INFO)\nuvicorn.run(app, host="0.0.0.0", port=8080)  # sarj-noqa: SARJ895 — direct stream\n',
    ),
    (
        "non-logging-configure-name",
        'import uvicorn\nconfigure_catalog()\nsetup_dialog()\nuvicorn.run(app, host="0.0.0.0", port=8080)\n',
    ),
)


def test_accepts_overridden_or_non_applicable_uvicorn_calls(subtests: pytest.Subtests) -> None:
    for name, source in _ACCEPTED_CASES:
        with subtests.test(name):
            assert _lines(source) == []


def test_skips_test_files() -> None:
    source = (
        "import logging\n"
        "import uvicorn\n"
        "logging.basicConfig(level=logging.INFO)\n"
        'uvicorn.run(app, host="0.0.0.0", port=8080)\n'
    )
    assert _lines(source, path="tests/test_server.py") == []
