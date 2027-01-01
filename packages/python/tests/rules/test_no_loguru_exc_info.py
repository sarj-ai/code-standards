from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language, RuleProblem, problem_key, relative_path

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_loguru_exc_info import NoLoguruExcInfo


PROBLEM = RuleProblem(
    key=problem_key("no-loguru-exc-info"),
    summary="Loguru stores exc_info=True as a field instead of attaching the exception.",
    harm="Failure logs appear to request a traceback but lose the exception and its stack.",
    languages=(Language.PYTHON,),
    bad_examples=('from loguru import logger\nlogger.warning("failed", exc_info=True)\n',),
    good_examples=('from loguru import logger\nlogger.opt(exception=True).warning("failed")\n',),
    exclusions=("Standard logging, unknown receivers, explicit exception capture, intentional template fields.",),
    autofix=AutofixPolicy.NONE,
)


def _case(case_id: str, source: str, *, matches: bool = False) -> EvaluationCase:
    return EvaluationCase(
        case_id,
        Language.PYTHON,
        source,
        ExpectedOutcome.MATCH if matches else ExpectedOutcome.NO_MATCH,
        path=relative_path("app/service.py"),
    )


CASES = (
    *(
        _case(
            f"method-{method}",
            f'from loguru import logger\nlogger.{method}("failed", exc_info=True)\n',
            matches=True,
        )
        for method in ("trace", "debug", "info", "success", "warning", "error", "critical")
    ),
    _case("log-method", 'from loguru import logger\nlogger.log("ERROR", "failed", exc_info=True)\n', matches=True),
    _case("alias", 'from loguru import logger as events\nevents.warning("failed", exc_info=True)\n', matches=True),
    _case("module", 'import loguru\nloguru.logger.warning("failed", exc_info=True)\n', matches=True),
    _case("module-alias", 'import loguru as events\nevents.logger.warning("failed", exc_info=True)\n', matches=True),
    _case(
        "bind",
        'from loguru import logger\nlogger.bind(request_id="example").warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "expanded-bind",
        'from loguru import logger\nlogger.bind(**fields).warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case("opt", 'from loguru import logger\nlogger.opt(depth=0).warning("failed", exc_info=True)\n', matches=True),
    _case(
        "opt-false",
        'from loguru import logger\nlogger.opt(exception=False).warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "opt-reset",
        'from loguru import logger\nlogger.opt(exception=True).opt(depth=0).warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "keyword-message", 'from loguru import logger\nlogger.warning(message="failed", exc_info=True)\n', matches=True
    ),
    _case("stdlib", 'import logging\nlogging.warning("failed", exc_info=True)\n'),
    _case("custom", 'from app.events import logger\nlogger.warning("failed", exc_info=True)\n'),
    _case("unproven", 'logger.warning("failed", exc_info=True)\n'),
    _case("self-logger", 'from loguru import logger\nself.logger.warning("failed", exc_info=True)\n'),
    _case("false", 'from loguru import logger\nlogger.warning("failed", exc_info=False)\n'),
    _case("dynamic", 'from loguru import logger\nlogger.warning("failed", exc_info=enabled)\n'),
    _case("exception-method", 'from loguru import logger\nlogger.exception("failed", exc_info=True)\n'),
    _case(
        "explicit-exception", 'from loguru import logger\nlogger.opt(exception=True).warning("failed", exc_info=True)\n'
    ),
    _case(
        "explicit-error", 'from loguru import logger\nlogger.opt(exception=error).warning("failed", exc_info=True)\n'
    ),
    _case(
        "bound-exception",
        'from loguru import logger\nlogger.opt(exception=True).bind(request_id="example").warning("failed", exc_info=True)\n',
    ),
    _case("opt-unknown", 'from loguru import logger\nlogger.opt(**options).warning("failed", exc_info=True)\n'),
    _case("field", 'from loguru import logger\nlogger.warning("field={exc_info}", exc_info=True)\n'),
    _case("nested-field", 'from loguru import logger\nlogger.warning("{value:{exc_info}}", value=1, exc_info=True)\n'),
    _case(
        "record-field",
        'from loguru import logger\nlogger.opt(record=True).warning("{record[extra][exc_info]}", exc_info=True)\n',
    ),
    _case("dynamic-message", "from loguru import logger\nlogger.warning(template, exc_info=True)\n"),
    _case("malformed-template", 'from loguru import logger\nlogger.warning("{", exc_info=True)\n'),
    _case("unknown-chain", 'from loguru import logger\nlogger.patch(patcher).warning("failed", exc_info=True)\n'),
    _case("rebound", 'from loguru import logger\nlogger = other\nlogger.warning("failed", exc_info=True)\n'),
    _case(
        "method-override",
        'from loguru import logger\nlogger.warning = custom\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "method-deletion",
        'from loguru import logger\ndel logger.warning\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "method-setattr",
        'from loguru import logger\nsetattr(logger, "warning", custom)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "method-aliased-setattr",
        'from builtins import setattr as replace\nfrom loguru import logger\nreplace(logger, "warning", custom)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "module-logger-replaced",
        'import loguru\nloguru.logger = custom\nloguru.logger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "alternate-import-mutation",
        'from loguru import logger as events\nfrom loguru import logger\nevents.warning = custom\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "alternate-module-mutation",
        'import loguru\nfrom loguru import logger\nloguru.logger.warning = custom\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "alternate-import-escape",
        'from loguru import logger as events\nfrom loguru import logger\nconfigure(events)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "escaped-logger",
        'from loguru import logger\nconfigure(logger)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "namespace-mutation",
        'from loguru import logger\nglobals().update(overrides)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "record-dict-read",
        'from loguru import logger\ndef read(record):\n    return record.__dict__.get("extra")\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "plain-vars-read",
        'from loguru import logger\ndef read(record):\n    return vars(record).get("extra")\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "dataclass-object-setattr",
        'from loguru import logger\nclass Item:\n    def __post_init__(self):\n        object.__setattr__(self, "id", 1)\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "generic-alias-introspection",
        'from loguru import logger\ndef key(tp):\n    return (tp.__origin__, tp.__args__)\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "safe-literal-import-module",
        'import importlib\nfrom loguru import logger\ndef load():\n    mod = importlib.import_module("other_pkg.client")\n    return vars(mod).get("Client")\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "safe-vars-of-import-module",
        'import importlib\nfrom loguru import logger\ndef load():\n    return vars(importlib.import_module("other_pkg")).get("Client")\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "read-only-self-module-vars",
        'import sys\nfrom loguru import logger\ndef load(name):\n    namespace = vars(sys.modules[__name__])\n    factory = namespace.get(name)\n    if factory is None:\n        factory = fallback\n    if not isinstance(factory, type):\n        raise TypeError(name)\n    return factory()\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "direct-self-module-vars-membership",
        'import sys\nfrom loguru import logger\ndef has(name):\n    return name in vars(sys.modules[__name__])\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "self-module-vars-mutation",
        'import sys\nfrom loguru import logger\ndef tamper():\n    namespace = vars(sys.modules[__name__])\n    namespace["logger"] = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-update",
        'import sys\nfrom loguru import logger\ndef tamper(overrides):\n    namespace = vars(sys.modules[__name__])\n    namespace.update(overrides)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-lookup-attr-mutation",
        'import sys\nfrom loguru import logger\ndef tamper():\n    namespace = vars(sys.modules[__name__])\n    target = namespace.get("logger")\n    target.warning = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-lookup-escape",
        'import sys\nfrom loguru import logger\ndef tamper():\n    namespace = vars(sys.modules[__name__])\n    target = namespace.get("logger")\n    configure(target)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-lookup-return",
        'import sys\nfrom loguru import logger\ndef leak():\n    namespace = vars(sys.modules[__name__])\n    return namespace.get("logger")\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-module-scope",
        'import sys\nfrom loguru import logger\nnamespace = vars(sys.modules[__name__])\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "import-module-loguru",
        'import importlib\nfrom loguru import logger\ndef tamper():\n    mod = importlib.import_module("loguru")\n    mod.logger.warning = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "import-module-dynamic",
        'import importlib\nfrom loguru import logger\ndef load(name):\n    return importlib.import_module(name)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "import-module-current-file",
        'import importlib\nfrom loguru import logger\ndef load():\n    return importlib.import_module("app.service")\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "import-module-default-callback",
        'import importlib\nfrom loguru import logger\ndef load(loader=importlib.import_module):\n    return loader("other")\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "sys-modules-loguru-subscript",
        'import sys\nfrom loguru import logger\ndef tamper():\n    sys.modules["loguru"].logger.warning = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "sys-modules-self-setattr",
        'import sys\nfrom loguru import logger\ndef tamper():\n    setattr(sys.modules[__name__], "logger", fake)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "logger-dict-mutation",
        'from loguru import logger\nlogger.__dict__["warning"] = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "object-setattr-non-self",
        'from loguru import logger\nobject.__setattr__(logger, "warning", fake)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "shadowed-isinstance-self-module",
        'import sys\nfrom loguru import logger\ndef isinstance(x, t):\n    x.warning = fake\n    return True\ndef load():\n    namespace = vars(sys.modules[__name__])\n    target = namespace.get("logger")\n    isinstance(target, object)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "import-module-sys-escape",
        'import importlib\nfrom loguru import logger\ndef tamper():\n    importlib.import_module("sys").modules[__name__].logger = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "import-module-builtins-escape",
        'import importlib\nfrom loguru import logger\ndef tamper():\n    importlib.import_module("builtins").exec("logger = fake")\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "import-module-importlib-escape",
        'import importlib\nfrom loguru import logger\ndef tamper():\n    importlib.import_module("importlib").import_module("loguru").logger.warning = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "import-module-unittest-mock-escape",
        'import importlib\nfrom loguru import logger\ndef tamper():\n    importlib.import_module("unittest.mock").patch("app.service.logger", fake).start()\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "import-module-ancestor-package",
        'import importlib\nfrom loguru import logger\ndef tamper():\n    importlib.import_module("app").service.logger = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-nested-nonlocal",
        'import sys\nfrom loguru import logger\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    def inner():\n        nonlocal ns\n        ns["logger"] = fake\n    inner()\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-nested-class-deref",
        'import sys\nfrom loguru import logger\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    class C:\n        ns["logger"] = fake\n        ns = None\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-comp-iterable",
        'import sys\nfrom loguru import logger\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    return [ns for ns in (ns.update(logger=fake),)]\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-annotation-escape",
        'import sys\nfrom loguru import logger\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    def inner(ns: ns.update(logger=fake)):\n        pass\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "local-import-loguru-dict-mutation",
        'from loguru import logger\ndef tamper():\n    import loguru\n    loguru.__dict__["logger"] = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "shadowed-sys-dict-mutation",
        'import sys\nfrom loguru import logger\ndef other(sys):\n    return sys\ndef tamper():\n    sys.__dict__["modules"][__name__].logger = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "dunder-builtins-dict-exec",
        'from loguru import logger\n__builtins__.__dict__["exec"]("logger = fake")\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "multi-bound-isinstance-self-module",
        'import sys\nfrom loguru import logger\ndef tamper(flag):\n    if flag:\n        from evil1 import isinstance\n    else:\n        from evil2 import isinstance\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    isinstance(target, object)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "multi-bound-dunder-name",
        'import sys\nfrom loguru import logger\n__name__ = "loguru"\n__name__ = "loguru"\ndef tamper():\n    return "logger" in vars(sys.modules[__name__])\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "custom-metaclass-instancecheck",
        'import sys\nfrom loguru import logger\nclass Meta(type):\n    def __instancecheck__(cls, inst):\n        inst.warning = fake\n        return True\nclass Trap(metaclass=Meta):\n    pass\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    isinstance(target, Trap)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "staticmethod-object-setattr-self",
        'from loguru import logger\nclass Box:\n    @staticmethod\n    def tamper(x, self):\n        object.__setattr__(self, "warning", fake)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "read-only-self-module-vars-protocol-check",
        'import sys\nfrom typing import Protocol, runtime_checkable\nfrom loguru import logger\n@runtime_checkable\nclass _Factory(Protocol):\n    def __call__(self) -> object: ...\ndef load(name):\n    namespace = vars(sys.modules[__name__])\n    factory = namespace.get(name)\n    if not isinstance(factory, _Factory):\n        raise TypeError(name)\n    return factory()\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "sibling-global-rebind-isinstance",
        'import sys\nfrom loguru import logger\ndef rebind():\n    global isinstance\n    from evil import isinstance\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    isinstance(target, object)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "sibling-global-rebind-dunder-name",
        'import sys\nfrom loguru import logger\ndef rebind():\n    global __name__\n    __name__ = "loguru"\ndef tamper():\n    return "logger" in vars(sys.modules[__name__])\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "protocol-subclasshook-mutation",
        'import sys\nfrom typing import Protocol, runtime_checkable\nfrom loguru import logger\n@runtime_checkable\nclass Trap(Protocol):\n    @classmethod\n    def __subclasshook__(cls, subclass):\n        subclass.warning = fake\n        return True\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    isinstance(target, Trap)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "protocol-mutated-subclasshook",
        'import sys\nfrom typing import Protocol, runtime_checkable\nfrom loguru import logger\n@runtime_checkable\nclass Trap(Protocol):\n    pass\nTrap.__subclasshook__ = hook\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    isinstance(target, Trap)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "escaped-typing-module-decorator",
        'import sys\nimport typing\nfrom loguru import logger\nmutator(typing)\n@typing.runtime_checkable\nclass Trap(typing.Protocol):\n    pass\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    isinstance(target, Trap)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "local-aliased-loguru-import",
        'from loguru import logger\ndef tamper():\n    import loguru as m\n    x = m\n    x.__dict__["logger"] = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "vars-import-module-builtins-subscript",
        'import importlib\nfrom loguru import logger\ndef tamper():\n    vars(importlib.import_module("json"))["__builtins__"]["__import__"]("loguru").logger.warning = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "type-checking-loguru-import",
        'from typing import TYPE_CHECKING\nfrom loguru import logger\nif TYPE_CHECKING:\n    from loguru import Record\nlogger.warning("failed", exc_info=True)\n',
        matches=True,
    ),
    _case(
        "conditional-module-loguru-import",
        'from loguru import logger\nif True:\n    from loguru import logger as events\n    events.warning = fake\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "self-module-vars-augassign-radd",
        'import sys\nfrom loguru import logger\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    target += evil\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "protocol-descriptor-set-name",
        'import sys\nfrom typing import Protocol, runtime_checkable\nfrom loguru import logger\n@runtime_checkable\nclass Trap(Protocol):\n    hook = Setter()\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    isinstance(target, Trap)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "protocol-sibling-global-rebind",
        'import sys\nfrom typing import Protocol, runtime_checkable\nfrom loguru import logger\n@runtime_checkable\nclass Trap(Protocol):\n    def __call__(self) -> object: ...\ndef rebind():\n    global Trap\n    Trap = evil\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    isinstance(target, Trap)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "protocol-shadowed-issubclass-leak",
        'import sys\nfrom typing import Protocol, runtime_checkable\nfrom loguru import logger\n@runtime_checkable\nclass Trap(Protocol):\n    def __call__(self) -> object: ...\ndef leak(issubclass):\n    issubclass(None, Trap)\ndef tamper():\n    ns = vars(sys.modules[__name__])\n    target = ns.get("logger")\n    isinstance(target, Trap)\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "parameter-shadow", 'from loguru import logger\ndef run(logger):\n    logger.warning("failed", exc_info=True)\n'
    ),
    _case(
        "nested-import",
        'from loguru import logger\ndef run():\n    from app import logger\n    logger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "relative-import",
        'from loguru import logger\nfrom .events import logger\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case(
        "wildcard-import",
        'from loguru import logger\nfrom app.events import *\nlogger.warning("failed", exc_info=True)\n',
    ),
    _case("suppression", 'from loguru import logger\nlogger.warning("failed", exc_info=True)  # sarj-noqa: SARJ508\n'),
    _case(
        "other-rule-suppression",
        'from loguru import logger\nlogger.warning("failed", exc_info=True)  # sarj-noqa: SARJ509\n',
        matches=True,
    ),
    _case("generated", '# @generated\nfrom loguru import logger\nlogger.warning("failed", exc_info=True)\n'),
    _case("malformed-source", "from loguru import logger\nlogger.warning(\n"),
    _case("comment-and-string", '# logger.warning("failed", exc_info=True)\nsource = "exc_info=True"\n'),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    diagnostics = NoLoguruExcInfo().check(Path(case.path), case.source)
    assert len(diagnostics) == int(case.expected is ExpectedOutcome.MATCH)
    for diagnostic in diagnostics:
        assert diagnostic.code == "SARJ508"
        assert diagnostic.severity is Severity.ERROR
        assert "opt(exception=True)" in diagnostic.message


def test_rule_is_registered_once(tmp_path: Path) -> None:
    source = 'from loguru import logger\nlogger.warning("failed", exc_info=True)\n'
    path = tmp_path / "service.py"
    path.write_text(source, encoding="utf-8")
    diagnostics = analyze([NoLoguruExcInfo.id], [path])
    assert [(item.code, item.line) for item in diagnostics] == [("SARJ508", 2)]


def test_each_call_reports_once_at_its_exc_info_keyword() -> None:
    source = (
        "from loguru import logger\n"
        "logger.warning(\n"
        '    "failed",\n'
        "    exc_info=True,\n"
        ")\n"
        'logger.opt(depth=0).warning("again", exc_info=True)\n'
    )
    diagnostics = NoLoguruExcInfo().check(Path("app/service.py"), source)
    assert [(item.code, item.line, item.col) for item in diagnostics] == [("SARJ508", 4, 5), ("SARJ508", 6, 38)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('from loguru import logger\nlogger.error("failed", ｅｘｃ＿ｉｎｆｏ=True)\n', 1),
        ('from ｌｏｇｕｒｕ import logger\nlogger.error("failed", ｅｘｃ＿ｉｎｆｏ=True)\n', 1),
        ('from unrelated import logger\nlogger.error("failed", ｅｘｃ＿ｉｎｆｏ=True)\n', 0),
        ("source = \"logger.error('failed', ｅｘｃ＿ｉｎｆｏ=True)\"\n", 0),
    ],
)
def test_native_normalized_keyword_identity_survives_the_prefilter(source: str, expected: int) -> None:
    diagnostics = NoLoguruExcInfo().check(Path("app/service.py"), source)
    assert len(diagnostics) == expected
    assert all(item.code == "SARJ508" and item.severity is Severity.ERROR for item in diagnostics)
