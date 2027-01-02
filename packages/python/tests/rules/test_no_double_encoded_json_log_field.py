from pathlib import Path
from typing import TYPE_CHECKING

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_double_encoded_json_log_field import NoDoubleEncodedJsonLogField


if TYPE_CHECKING:
    import pytest


def _lines(source: str, *, filename: str = "app/service.py") -> list[int]:
    return [diag.line for diag in NoDoubleEncodedJsonLogField().check(Path(filename), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoDoubleEncodedJsonLogField, analyze)


_REPORTED_CASES = (
    (
        "loguru-model-dump-json-kwarg",
        'from loguru import logger\nlogger.info("Provider config created", config=cfg.model_dump_json())\n',
        [2],
    ),
    (
        "loguru-json-dumps-multiple-kwargs",
        'import json\nfrom loguru import logger\nlogger.warning("API failed", inputs=json.dumps(payload), output=json.dumps(resp))\n',
        [3, 3],
    ),
    (
        "loguru-aliased-json-dumps",
        'from json import dumps as to_json\nfrom loguru import logger\nlogger.error("Failed", data=to_json(payload))\n',
        [3],
    ),
    (
        "loguru-ujson-dumps",
        'import ujson\nfrom loguru import logger\nlogger.info("Event", payload=ujson.dumps(obj))\n',
        [3],
    ),
    (
        "loguru-simplejson-dumps",
        'import simplejson\nfrom loguru import logger\nlogger.info("Event", payload=simplejson.dumps(obj))\n',
        [3],
    ),
    (
        "loguru-orjson-dumps-decode",
        'import orjson\nfrom loguru import logger\nlogger.info("Event", payload=orjson.dumps(obj).decode("utf-8"))\n',
        [3],
    ),
    (
        "loguru-orjson-dumps-local-decode",
        'import orjson\nfrom loguru import logger\ndef run(obj):\n    raw = orjson.dumps(obj)\n    logger.info("Event", payload=raw.decode())\n',
        [5],
    ),
    (
        "loguru-bind-model-dump-json",
        'from loguru import logger\nlogger.bind(config=cfg.model_dump_json()).info("ready")\n',
        [2],
    ),
    (
        "loguru-contextualize-model-dump-json",
        'from loguru import logger\nwith logger.contextualize(config=cfg.model_dump_json()):\n    logger.info("ready")\n',
        [2],
    ),
    (
        "loguru-opt-chain-model-dump-json",
        'from loguru import logger\nlogger.opt(exception=True).error("Failed", config=cfg.model_dump_json())\n',
        [2],
    ),
    (
        "loguru-bound-alias-log-method",
        'from loguru import logger\nbound = logger.bind(component="voice")\nbound.log("INFO", "Created", config=cfg.model_dump_json())\n',
        [3],
    ),
    (
        "loguru-plain-alias",
        'from loguru import logger\nlog = logger\nlog.info("Created", config=cfg.model_dump_json())\n',
        [3],
    ),
    (
        "loguru-passed-to-helper-in-same-file",
        'from loguru import logger\ndef configure(log):\n    return log\nconfigure(logger)\nlogger.info("Created", config=cfg.model_dump_json())\n',
        [5],
    ),
    (
        "loguru-sibling-function-local-import",
        'from loguru import logger\ndef init():\n    from loguru import logger as local_logger\n    local_logger.info("init")\ndef run(cfg):\n    logger.info("Created", config=cfg.model_dump_json())\n',
        [6],
    ),
    (
        "loguru-class-field-does-not-shadow-module-logger",
        'from typing import NamedTuple\nfrom loguru import logger\nclass EventLogging(NamedTuple):\n    logger: object\ndef run(cfg):\n    logger.info("Created", config=cfg.model_dump_json())\n',
        [6],
    ),
    (
        "loguru-single-assigned-local-var",
        'from loguru import logger\ndef run(cfg):\n    encoded = cfg.model_dump_json()\n    logger.info("Created", config=encoded)\n',
        [4],
    ),
    (
        "loguru-conditional-ifexp",
        'from loguru import logger\ndef run(cfg):\n    logger.info("Created", config=cfg.model_dump_json() if cfg else None)\n',
        [3],
    ),
    (
        "loguru-walrus-expression",
        'from loguru import logger\ndef run(cfg):\n    logger.info("Created", config=(s := cfg.model_dump_json()))\n',
        [3],
    ),
    (
        "loguru-unpacked-dict-kwargs",
        'from loguru import logger\ndef run(cfg):\n    logger.info("Created", **{"config": cfg.model_dump_json()})\n',
        [3],
    ),
    (
        "stdlib-getlogger-extra-dict-literal",
        'import json\nimport logging\nlog = logging.getLogger(__name__)\nlog.info("Created", extra={"config": json.dumps(data)})\n',
        [4],
    ),
    (
        "stdlib-getchild-logger-extra",
        'import json\nimport logging\nlog = logging.getLogger(__name__).getChild("sub")\nlog.info("Created", extra={"config": json.dumps(data)})\n',
        [4],
    ),
    (
        "stdlib-logger-adapter-extra",
        'import json\nimport logging\nlog = logging.LoggerAdapter(logging.getLogger(__name__), {})\nlog.info("Created", extra={"config": json.dumps(data)})\n',
        [4],
    ),
    (
        "stdlib-direct-from-import",
        'import json\nfrom logging import info\ninfo("Created", extra={"config": json.dumps(data)})\n',
        [3],
    ),
    (
        "stdlib-module-extra-dict-call",
        'import logging\nlogging.warning("Created", extra=dict(config=cfg.model_dump_json()))\n',
        [2],
    ),
    (
        "stdlib-extra-bitor-merge",
        'import json\nimport logging\nlogging.info("Created", extra=base | {"config": json.dumps(data)})\n',
        [3],
    ),
    (
        "stdlib-annotated-logger-extra-local-dict",
        'import json\nimport logging\ndef run(log: logging.Logger, data: object) -> None:\n    extra = {"payload": json.dumps(data)}\n    log.error("Failed", extra=extra)\n',
        [4],
    ),
    (
        "stdlib-optional-annotated-logger",
        'from __future__ import annotations\nfrom typing import TYPE_CHECKING\nimport json\nif TYPE_CHECKING:\n    import logging\ndef run(log: logging.Logger | None, data: object) -> None:\n    assert log is not None\n    log.info("Done", extra={"payload": json.dumps(data)})\n',
        [8],
    ),
    (
        "direct-cloud-log-dict-model-dump-json",
        'import json\nimport sys\ndef emit(cfg) -> None:\n    entry = {"severity": "INFO", "message": "loaded", "config": cfg.model_dump_json()}\n    sys.stdout.write(json.dumps(entry, allow_nan=False) + "\\n")\n',
        [4],
    ),
    (
        "direct-cloud-log-inline-dict-json-dumps",
        'import json\nimport sys\ndef emit(data) -> None:\n    sys.stdout.write(json.dumps({"severity": "ERROR", "event": "boom", "payload": json.dumps(data)}, allow_nan=False) + "\\n")\n',
        [4],
    ),
    (
        "direct-cloud-log-json-dump-to-stream",
        'import json\nimport sys\ndef emit(cfg) -> None:\n    json.dump({"severity": "INFO", "message": "loaded", "config": cfg.model_dump_json()}, sys.stdout)\n',
        [4],
    ),
    (
        "direct-cloud-log-record-param-sink",
        'import json\nimport logging\ndef format_record(record: logging.LogRecord, cfg) -> str:\n    entry = {"severity": record.levelname, "message": record.getMessage(), "config": cfg.model_dump_json()}\n    return json.dumps(entry, allow_nan=False)\n',
        [4],
    ),
    (
        "stdlib-multi-import-logging-and-submodule",
        'import json\nimport logging\nimport logging.config\nlog = logging.getLogger(__name__)\nlog.info("Created", extra={"config": json.dumps(data)})\n',
        [5],
    ),
    (
        "stdlib-extra-dict-from-mapping-arg",
        'import json\nimport logging\ndef run(data):\n    base = {"config": json.dumps(data)}\n    logging.info("Created", extra=dict(base))\n',
        [4],
    ),
    (
        "cross-function-subscript-mutation-does-not-suppress-sibling",
        'import json\nimport logging\ndef mutate_other(data):\n    extra = {"payload": json.dumps(data)}\n    extra["payload"] = data\ndef emit(data):\n    extra = {"payload": json.dumps(data)}\n    logging.info("Failed", extra=extra)\n',
        [7],
    ),
    (
        "cross-function-attribute-mutation-does-not-suppress-sibling",
        'import json\nimport logging\ndef mutate_other(data):\n    extra = {"payload": json.dumps(data)}\n    extra.clear()\ndef emit(data):\n    extra = {"payload": json.dumps(data)}\n    logging.info("Failed", extra=extra)\n',
        [7],
    ),
    (
        "direct-cloud-log-orjson-sink",
        'import orjson\nimport sys\ndef emit(cfg) -> None:\n    entry = {"severity": "INFO", "message": "loaded", "config": cfg.model_dump_json()}\n    sys.stdout.buffer.write(orjson.dumps(entry) + b"\\n")\n',
        [4],
    ),
)

_ACCEPTED_CASES = (
    (
        "model-dump-mode-json",
        'from loguru import logger\nlogger.info("Provider config created", config=cfg.model_dump(mode="json"))\n',
    ),
    (
        "len-of-json-dumps",
        'import json\nfrom loguru import logger\nlogger.info("Snapshot", snapshot_bytes=len(json.dumps(snapshot)))\n',
    ),
    (
        "json-loads-round-trip",
        'import json\nfrom loguru import logger\nlogger.info("Parsed", payload=json.loads(json.dumps(raw)))\n',
    ),
    (
        "http-response-dot-json",
        'from loguru import logger\nlogger.info("Response", body=resp.json())\n',
    ),
    (
        "loguru-message-template-placeholder-kwarg",
        'from loguru import logger\nlogger.error("MINEFIELD {case}: {minefield}", case=name, minefield=check.model_dump_json())\n',
    ),
    (
        "loguru-constant-template-var-placeholder",
        'from loguru import logger\nMSG = "Config: {config}"\nlogger.info(MSG, config=cfg.model_dump_json())\n',
    ),
    (
        "loguru-positional-placeholder-arg",
        'import json\nfrom loguru import logger\nlogger.info("payload={}", json.dumps(data))\n',
    ),
    (
        "shadowed-json-import",
        'import json\nfrom loguru import logger\ndef run(data):\n    json = custom_serializer\n    logger.info("ok", payload=json.dumps(data))\n',
    ),
    (
        "reassigned-local-variable",
        'from loguru import logger\ndef run(cfg):\n    encoded = cfg.model_dump_json()\n    encoded = cfg.model_dump(mode="json")\n    logger.info("ok", config=encoded)\n',
    ),
    (
        "subscript-mutated-extra-dict",
        'import json\nimport logging\ndef run(data):\n    extra = {"payload": json.dumps(data)}\n    extra["payload"] = data\n    logging.info("ok", extra=extra)\n',
    ),
    (
        "direct-cloud-log-message-key-accepted",
        'import json\nimport sys\ndef emit(data) -> None:\n    entry = {"severity": "INFO", "message": json.dumps(data)}\n    sys.stdout.write(json.dumps(entry, allow_nan=False) + "\\n")\n',
    ),
    (
        "direct-dict-without-log-sink-accepted",
        'import json\ndef send_alert(finding) -> str:\n    return json.dumps({"severity": "HIGH", "message": "disk full", "details": finding.model_dump_json()})\n',
    ),
    (
        "direct-dict-roundtrip-json-loads-accepted",
        'import json\nimport sys\ndef clone(cfg):\n    entry = {"severity": "INFO", "message": "ok", "config": cfg.model_dump_json()}\n    sys.stdout.write("clone\\n")\n    return json.loads(json.dumps(entry))\n',
    ),
    (
        "direct-dict-roundtrip-json-loads-kwarg-accepted",
        'import json\nimport sys\ndef clone(cfg):\n    entry = {"severity": "INFO", "message": "ok", "config": cfg.model_dump_json()}\n    sys.stdout.write("clone\\n")\n    return json.loads(s=json.dumps(entry))\n',
    ),
    (
        "direct-dict-len-measure-accepted",
        'import json\nimport sys\ndef measure(cfg) -> int:\n    entry = {"severity": "INFO", "message": "ok", "config": cfg.model_dump_json()}\n    sys.stdout.write("measure\\n")\n    return len(json.dumps(entry))\n',
    ),
    (
        "direct-dict-len-encoded-measure-accepted",
        'import json\nimport sys\ndef measure(cfg) -> int:\n    entry = {"severity": "INFO", "message": "ok", "config": cfg.model_dump_json()}\n    sys.stdout.write("measure\\n")\n    return len(json.dumps(entry).encode("utf-8"))\n',
    ),
    (
        "attribute-mutated-extra-dict",
        'import json\nimport logging\ndef run(data):\n    extra = {"payload": json.dumps(data)}\n    extra.clear()\n    logging.info("ok", extra=extra)\n',
    ),
    (
        "deeply-nested-format-spec-no-recursion-error",
        'from loguru import logger\nlogger.info("{x:" + "{y:" * 150 + "}" * 150 + "}", x="ok")\n',
    ),
    (
        "deeply-nested-union-annotation-no-recursion-error",
        (
            "from __future__ import annotations\nimport json\nimport logging\n"
            f"def run(log: {'int | ' * 200}str, data: object) -> None:\n"
            '    log.info("ok", extra={"payload": json.dumps(data)})\n'
        ),
    ),
    (
        "monkeypatched-logging-module-attr-accepted",
        'import json\nimport logging\nlogging.info = custom_info\nlogging.info("ok", extra={"payload": json.dumps(data)})\n',
    ),
    (
        "monkeypatched-local-logger-attr-accepted",
        'import json\nimport logging\nlog = logging.getLogger(__name__)\nlog.info = custom_info\nlog.info("ok", extra={"payload": json.dumps(data)})\n',
    ),
    (
        "overridden-unpacked-dict-extra-accepted",
        'import json\nimport logging\ndef run(d):\n    body = {"payload": json.dumps(d), "k": 1}\n    logging.info("ok", extra={**body, "payload": d})\n',
    ),
    (
        "overridden-bitor-dict-extra-accepted",
        'import json\nimport logging\ndef run(d):\n    body = {"payload": json.dumps(d), "k": 1}\n    logging.info("ok", extra=body | {"payload": d})\n',
    ),
    (
        "overridden-dict-call-extra-accepted",
        'import json\nimport logging\ndef run(d):\n    body = {"payload": json.dumps(d), "k": 1}\n    logging.info("ok", extra=dict(body, payload=d))\n',
    ),
    (
        "overridden-direct-sink-dict-accepted",
        'import json\nimport sys\ndef emit(d) -> None:\n    body = {"payload": json.dumps(d)}\n    entry = {"severity": "INFO", "message": "ok", **body, "payload": d}\n    sys.stdout.write(json.dumps(entry) + "\\n")\n',
    ),
    (
        "overridden-loguru-unpacked-kwarg-accepted",
        'import json\nfrom loguru import logger\ndef run(d):\n    body = {"payload": json.dumps(d)}\n    logger.info("ok", **{**body, "payload": d})\n',
    ),
    (
        "deep-attribute-chain-no-recursion-error",
        f"import json\nimport logging\na{'.b' * 1500}()\n",
    ),
    (
        "non-log-json-dict-accepted",
        'import json\ndef write_api(cfg) -> str:\n    return json.dumps({"status": "ok", "config": cfg.model_dump_json()})\n',
    ),
    (
        "suppressed-same-line",
        'from loguru import logger\nlogger.info("Provider config created", config=cfg.model_dump_json())  # sarj-noqa: SARJ852 -- legacy reader\n',
    ),
    (
        "suppressed-call-line",
        'from loguru import logger\nlogger.info(  # sarj-noqa: SARJ852 -- legacy reader\n    "Provider config created",\n    config=cfg.model_dump_json(),\n)\n',
    ),
    (
        "suppressed-direct-sink-call-line",
        'import json\nimport sys\ndef emit(cfg) -> None:\n    entry = {"severity": "INFO", "message": "loaded", "config": cfg.model_dump_json()}\n    sys.stdout.write(json.dumps(entry, allow_nan=False) + "\\n")  # sarj-noqa: SARJ852 -- legacy reader\n',
    ),
)


def test_reports_double_encoded_json_log_fields(subtests: pytest.Subtests) -> None:
    for case_id, source, expected in _REPORTED_CASES:
        with subtests.test(case_id):
            assert _lines(source) == expected


def test_accepts_non_double_encoded_log_fields(subtests: pytest.Subtests) -> None:
    for case_id, source in _ACCEPTED_CASES:
        with subtests.test(case_id):
            assert _lines(source) == []


def test_skips_test_files() -> None:
    source = 'from loguru import logger\nlogger.info("Created", config=cfg.model_dump_json())\n'
    assert _lines(source, filename="tests/test_service.py") == []
