from pathlib import Path
from textwrap import indent

import pytest

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules import REGISTRY


_PATH = Path("dispatcher.py")
_RULES = ("no-single-arm-class-match", "no-single-class-wildcard-match")
_ONE_ARM = """\
match value:
    case Adapter():
        wire(value)
    case _:
        pass
"""
_FALLBACK = """\
match value:
    case Adapter():
        return value.name
    case _:
        wire(value)
        return None
"""
_SKIPPED = """\
match value:
    case Adapter():
        pass
    case _:
        wire(value)
        total = value
"""


def _function(body: str) -> str:
    return f"def handle(value: object) -> str | None:\n{indent(body, '    ')}"


def _fixed(source: str, path: Path = _PATH) -> str:
    return fix_source(path, source, rule_ids=_RULES)


def _findings(source: str) -> int:
    return sum(len(REGISTRY[rule]().check(_PATH, source)) for rule in _RULES)


def test_applies_the_edit(subtests: pytest.Subtests) -> None:
    for case, before, after in [
        ("one-arm", _ONE_ARM, "if isinstance(value, Adapter):\n    wire(value)\n"),
        ("fallback", _FALLBACK, "if isinstance(value, Adapter):\n    return value.name\nwire(value)\nreturn None\n"),
        ("skipped", _SKIPPED, "if not isinstance(value, Adapter):\n    wire(value)\n    total = value\n"),
        (
            "several-classes",
            _FALLBACK.replace("Adapter()", "int() | float()"),
            "if isinstance(value, int | float):\n    return value.name\nwire(value)\nreturn None\n",
        ),
        (
            "walrus",
            _FALLBACK.replace("match value", "match (found := load(value))").replace("value.name", "found.name"),
            "found = load(value)\nif isinstance(found, Adapter):\n    return found.name\nwire(value)\nreturn None\n",
        ),
        (
            "walrus-as-written",
            _ONE_ARM.replace("match value", 'match (found := load("key", 0xFF, 1_000))').replace(
                "wire(value)", "wire(found)"
            ),
            'found = load("key", 0xFF, 1_000)\nif isinstance(found, Adapter):\n    wire(found)\n',
        ),
        (
            "fallback-walrus-as-written",
            _FALLBACK.replace("match value", 'match (found := load("key", 0xFF))').replace("value.name", "found.name"),
            'found = load("key", 0xFF)\nif isinstance(found, Adapter):\n    return found.name\nwire(value)\nreturn None\n',
        ),
        (
            "fallback-before-unrelated-code",
            _FALLBACK.replace("        return None\n", "        total = 1\n") + "wire(value)\nreturn total\n",
            "if isinstance(value, Adapter):\n    return value.name\nwire(value)\ntotal = 1\nwire(value)\nreturn total\n",
        ),
        (
            "raises-type-error",
            _FALLBACK.replace("return value.name", "raise TypeError(value)").replace("return None", "return value"),
            "if isinstance(value, Adapter):\n    raise TypeError(value)\nwire(value)\nreturn value\n",
        ),
        (
            "after-another-subject",
            f"if isinstance(other, Adapter):\n    wire(other)\n{_ONE_ARM}",
            "if isinstance(other, Adapter):\n    wire(other)\nif isinstance(value, Adapter):\n    wire(value)\n",
        ),
        (
            "loop-that-calls",
            f"for value in values:\n{indent(_ONE_ARM, '    ')}",
            "for value in values:\n    if isinstance(value, Adapter):\n        wire(value)\n",
        ),
        (
            "same-call-before",
            f"if ready:\n    wire(value)\n{_ONE_ARM}",
            "if ready:\n    wire(value)\nif isinstance(value, Adapter):\n    wire(value)\n",
        ),
        (
            "raising-fallback",
            _FALLBACK.replace("return None", "raise AppError(value)"),
            "if isinstance(value, Adapter):\n    return value.name\nwire(value)\nraise AppError(value)\n",
        ),
        (
            "before-a-return",
            f"{_ONE_ARM}return value\n",
            "if isinstance(value, Adapter):\n    wire(value)\nreturn value\n",
        ),
    ]:
        with subtests.test(case):
            fixed = _fixed(_function(before))
            assert fixed == _function(after)
            assert _findings(fixed) == 0
            assert _fixed(fixed) == fixed


def test_leaves_the_edit_to_the_author(subtests: pytest.Subtests) -> None:
    def wrapped(head: str, body: str = _ONE_ARM) -> str:
        return _function(f"{head}\n{indent(body, '    ')}")

    for case, source in [
        ("shadowed", f"def isinstance(value, kind):\n    return True\n\n\n{_function(_ONE_ARM)}"),
        ("star-import", f"from app import *\n\n\n{_function(_ONE_ARM)}"),
        ("guard", _function(_ONE_ARM.replace("Adapter():", "Adapter() if value.ready:"))),
        ("guard-with-fallback", _function(_FALLBACK.replace("Adapter():", "Adapter() if value.ready:"))),
        ("only-in-if", wrapped("if value:")),
        ("only-in-else", wrapped("if value:\n    wire(1)\nelse:")),
        ("skipped-only-in-else", wrapped("if value:\n    wire(1)\nelse:", _SKIPPED)),
        ("append-in-loop", wrapped("for value in values:", _ONE_ARM.replace("wire(", "kept.append("))),
        ("count-in-loop", wrapped("for value in values:", _ONE_ARM.replace("wire(value)", "total += 1"))),
        ("re-raises", _function(_ONE_ARM.replace("wire(value)", "raise value"))),
        ("only-an-if", _function(_ONE_ARM.replace("wire(value)", "if value.ready:\n            wire(value)"))),
        (
            "returns-bools",
            _function("match value:\n    case Adapter():\n        return True\n    case _:\n        return False\n"),
        ),
        ("comment-after-the-match", _function(f"{_ONE_ARM}\n        # nothing\nreturn value\n")),
        (
            "raises-builtin",
            _function(
                _FALLBACK.replace("return value.name", "raise ValueError(value)").replace("return None", "return value")
            ),
        ),
        ("only-ellipsis", _function(_ONE_ARM.replace("wire(value)", "..."))),
        ("ellipsis-in-fallback", _function(_FALLBACK.replace("wire(value)", "..."))),
        ("unread-walrus", _function(_ONE_ARM.replace("match value", "match found := value"))),
        ("self-walrus", _function(_ONE_ARM.replace("match value", "match (value := value)"))),
        ("long-header", _function(_ONE_ARM.replace("Adapter()", f"app.{'a' * 100}()"))),
        ("same-exit-before", _function(f"if value == 3:\n    return value.name\n{_FALLBACK}")),
        (
            "same-exit-in-fallback",
            _function(_FALLBACK.replace("wire(value)", "if ready:\n            return value.name")),
        ),
        ("bare-return-in-fallback", _function(_FALLBACK.replace("return None", "return"))),
        ("return-none-ends-a-procedure", _function(_FALLBACK.replace("return value.name", "raise AppError(value)"))),
        ("last-of-a-function-that-returns", _function(f"if ready:\n    return value\n{_ONE_ARM}")),
        (
            "last-in-try",
            wrapped("try:", _FALLBACK) + "    except OSError:\n        return None\n",
        ),
        (
            "same-subject-before",
            _function(f"if isinstance(value, str):\n    return value\n{_FALLBACK}"),
        ),
        (
            "same-subject-after",
            _function(f"{_ONE_ARM}if isinstance(value, str) and ready:\n    wire(value)\nreturn value\n"),
        ),
        (
            "else-of-an-enum-check",
            _function(f"if kind is Kind.BATCH:\n    wire(1)\nelse:\n    wire(2)\n{indent(_ONE_ARM, '    ')}"),
        ),
        (
            "container-from-a-mutable-input",
            _function(_FALLBACK).replace(
                "value: object) -> str | None", "value: object, seen: list[int]) -> dict[str, object]"
            ),
        ),
        ("imported-isinstance", _function(f"from operator import is_ as isinstance\n{_ONE_ARM}")),
        ("patched-isinstance", f"import builtins\n\nbuiltins.isinstance = check\n\n\n{_function(_ONE_ARM)}"),
        ("type-parameter", _function(_ONE_ARM).replace("handle(", "handle[isinstance](")),
        ("several-own-classes", _function(_FALLBACK.replace("Adapter()", "Adapter() | Other()"))),
        ("shadowed-builtin-class", f"int = load()\n\n\n{_function(_FALLBACK.replace('Adapter()', 'int() | float()'))}"),
        (
            "walrus-over-lines",
            _function(
                _ONE_ARM.replace("match value", "match (found := load(\n    value\n))").replace(
                    "wire(value)", "wire(found)"
                )
            ),
        ),
        (
            "walrus-lambda",
            _function(
                _ONE_ARM.replace("match value", "match (found := lambda: 1)").replace("wire(value)", "wire(found)")
            ),
        ),
        ("walrus-counts", _function(_ONE_ARM.replace("match value", "match (value := value + 1)"))),
        (
            "module-level",
            _FALLBACK.replace("return value.name", "raise AppError").replace("return None", "wire(value)"),
        ),
        ("import-in-fallback", _function(_FALLBACK.replace("wire(value)", "import json"))),
        ("function-in-fallback", _function(_FALLBACK.replace("wire(value)", "wire(value)\n        def inner(): ..."))),
        (
            "fallback-value-returned-next",
            _function(_FALLBACK.replace("        return None\n", "        found = 1\n") + "return found\n"),
        ),
        (
            "fallback-value-returned-after-with",
            wrapped("with value:", _FALLBACK.replace("        return None\n", "        found = 1\n"))
            + "    return found\n",
        ),
        (
            "fallback-calls-then-calls",
            _function(_FALLBACK.replace("        return None\n", "") + "wire(1)\nreturn value\n"),
        ),
        (
            "fallback-ends-in-a-check",
            _function(_FALLBACK.replace("return None", "if ready:\n            return True") + "return False\n"),
        ),
        ("fallback-changes-an-item", _function(_FALLBACK.replace("return None", "value[0] = 1") + "return value\n")),
        (
            "nested-function-returns",
            _function(
                f"def inner() -> int:\n    return 1\n{_FALLBACK.replace('return value.name', 'raise AppError(value)')}"
            ),
        ),
        *(
            (f"loop-{call}", wrapped("for value in values:", _ONE_ARM.replace("wire(", f"kept.{call}(")))
            for call in ("add", "discard", "write")
        ),
        ("loop-item", wrapped("for value in values:", _ONE_ARM.replace("wire(value)", "kept[value] = 1"))),
        ("loop-return", wrapped("for value in values:", _ONE_ARM.replace("wire(value)", "return value"))),
        ("async-loop", "async " + wrapped("async for value in values:", _ONE_ARM.replace("wire(", "kept.append("))),
        ("continue-in-fallback", wrapped("for value in values:", _FALLBACK.replace("return None", "continue"))),
        ("same-exit-in-a-match", _function(f"match ready:\n    case Other():\n        return value.name\n{_FALLBACK}")),
        *(
            (
                f"last-in-{name}",
                _function(f"if ready:\n    return value\n{head}\n{indent(_ONE_ARM, '    ' * depth)}{tail}"),
            )
            for name, head, depth, tail in [
                ("with", "with value:", 1, ""),
                ("if", "if kept:", 1, "    wire(2)\nelse:\n    wire(1)\n".replace("    wire(2)\n", "")),
                ("except", "try:\n    wire(1)\nexcept OSError:", 1, ""),
                ("finally", "try:\n    wire(1)\nfinally:", 1, ""),
                ("case", "match kept:\n    case 1:", 2, ""),
            ]
        ),
        ("newer-builtin-class", _function(_FALLBACK.replace("Adapter()", "dict() | frozendict()"))),
        (
            "imported-over-a-builtin-class",
            _function(f"from app import C as float\n{_FALLBACK.replace('Adapter()', 'int() | float()')}"),
        ),
        ("full-width-isinstance", _function(f"from operator import is_ as \uff49sinstance\n{_ONE_ARM}")),
        (
            "in-an-enum-dispatch",
            _function(
                "match kind:\n    case Kind.A:\n        wire(1)\n    case _:\n        wire(2)\n"
                f"{indent(_ONE_ARM, ' ' * 8)}wire(3)\n"
            ),
        ),
        (
            "else-of-a-reversed-check",
            _function(f"if Kind.A is kind:\n    wire(1)\nelse:\n    wire(2)\n{indent(_ONE_ARM, '    ')}"),
        ),
        (
            "counting-loop",
            _function(
                "for value in values:\n    match value:\n        case Adapter():\n            continue\n"
                "        case _:\n            total += 1\nreturn total\n"
            ),
        ),
        (
            "quoted-mutable-input",
            _function(_FALLBACK).replace(
                "value: object) -> str | None", 'value: object, seen: "list[int]") -> list[int]'
            ),
        ),
        (
            "assignment-feeds-the-walrus",
            _function(
                "raw = load()\n"
                + _FALLBACK.replace("match value", "match (found := use(raw))").replace("value.name", "found")
            ),
        ),
        (
            "fallback-ends-in-another-block",
            _function(_FALLBACK.replace("return None", "with ready:\n            wire(1)") + "return value\n"),
        ),
        *(
            (
                f"{name}-before-an-else",
                wrapped(
                    "for value in values:",
                    f"if kept:\n{indent(_FALLBACK.replace('return None', last), '    ')}{after}:\n    wire(1)\n",
                ),
            )
            for name, last, after in [
                ("return", "return value", "else"),
                ("return-elif", "return value", "elif ready"),
                ("raise", "raise AppError(value)", "else"),
                ("break", "break", "else"),
            ]
        ),
        ("two-matches-on-one-subject", _function(f"{_ONE_ARM}{_ONE_ARM.replace('Adapter', 'Other')}")),
    ]:
        with subtests.test(case):
            assert _findings(source) >= 1
            assert _fixed(source) == source


def test_leaves_files_with_accepted_type_errors(tmp_path: Path) -> None:
    source = _function(_FALLBACK)
    (tmp_path / ".basedpyright").mkdir()
    (tmp_path / ".basedpyright" / "baseline.json").write_text('{"files": {"./service.py": []}}', encoding="utf-8")

    assert _fixed(source, tmp_path / "service.py") == source
    assert _fixed(source, tmp_path / "other.py") != source


@pytest.mark.parametrize("body", [_ONE_ARM, _FALLBACK, _SKIPPED])
def test_does_not_wake_the_dispatch_rule(body: str) -> None:
    source = _function(f"if isinstance(value, str):\n    return value\n{body}")
    dispatch = REGISTRY["prefer-match-type-dispatch"]

    assert len(dispatch().check(_PATH, _fixed(source))) == len(dispatch().check(_PATH, source))
