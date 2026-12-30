from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.duplicate_branch_tail import DuplicateBranchTail


_ROUTE = """\
def route(high_value, overdue, log):
    if high_value:
        queue = "fraud"
        priority = 1
        log.append(f"{queue}:{priority}")
        decision = Decision(queue, priority)
    elif overdue:
        queue = "recovery"
        priority = 2
        log.append(f"{queue}:{priority}")
        decision = Decision(queue, priority)
    else:
        queue = "support"
        priority = 3
        log.append(f"{queue}:{priority}")
        decision = Decision(queue, priority)
    return decision
"""
_FEES = """\
def total_fees(records):
    total = 0
    for record in records:
        if record.discounted:
            fee = record.price // 2
            fee += record.handling
            total += fee
        else:
            fee = record.price
            fee += record.handling
            total += fee
    return total
"""
_FOOTER = """\
def lines(export, compact):
    if compact:
        yield from export.summary
        yield f"Source: {export.source}"
        yield "---"
    else:
        yield from export.transcript
        yield f"Source: {export.source}"
        yield '---'
"""
_BASE = """\
def save(active, item):
    if active:
        target = load()
        target.update(item)
        target.save()
    else:
        target = create()
        target.update(item)
        target.save()
"""
_CASES = (
    EvaluationCase("full-ladder", Language.PYTHON, _ROUTE, ExpectedOutcome.MATCH),
    EvaluationCase("loop-accumulator", Language.PYTHON, _FEES, ExpectedOutcome.MATCH),
    EvaluationCase("generator-footer", Language.PYTHON, _FOOTER, ExpectedOutcome.MATCH),
    EvaluationCase(
        "preserve-test",
        Language.PYTHON,
        _BASE.replace("if active:", "if next_task():"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "nested-else",
        Language.PYTHON,
        "if done:\n    finish()\nelse:\n" + _BASE.split("\n", 1)[1],
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "await",
        Language.PYTHON,
        _BASE.replace("def save", "async def save").replace("target.save()", "await target.save()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("all-identical", Language.PYTHON, _BASE.replace("load()", "create()")),
    EvaluationCase("no-else", Language.PYTHON, _ROUTE.partition("    else:")[0]),
    EvaluationCase("empty-prefix", Language.PYTHON, _BASE.replace("        target = create()\n", "")),
    EvaluationCase(
        "log-after-each-write",
        Language.PYTHON,
        "if archive:\n    result = save()\n    log(result)\n    result = backup()\n    log(result)\n"
        "else:\n    result = update()\n    log(result)\n",
    ),
    EvaluationCase("pass-prefix", Language.PYTHON, _BASE.replace("target = create()", "pass")),
    EvaluationCase("unreachable", Language.PYTHON, _BASE.replace("target = create()", "return")),
    EvaluationCase(
        "receiver", Language.PYTHON, _BASE.replace("        target.update(item)\n", ""), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "keyword",
        Language.PYTHON,
        _BASE.replace("target.update(item)\n        target.save()", "send(to=target)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "await-receiver",
        Language.PYTHON,
        "async def play(player, next_track):\n"
        "    if next_track:\n        player.advance()\n        await player.play()\n"
        "    else:\n        player.restart()\n        await player.play()\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "awaited-assignment",
        Language.PYTHON,
        _BASE.replace("def save", "async def save").replace(
            "target.update(item)\n        target.save()", "receipt = await publish(target, item)"
        ),
    ),
    EvaluationCase(
        "closing-delimiter",
        Language.PYTHON,
        _BASE.replace("target.update(item)\n        target.save()", "write('}')"),
    ),
    EvaluationCase(
        "constant-keyword",
        Language.PYTHON,
        _BASE.replace("target.update(item)\n        target.save()", "writer.end(line=True)"),
    ),
    EvaluationCase("one-assignment", Language.PYTHON, _FEES.replace("            total += fee\n", "")),
    EvaluationCase(
        "zero-args", Language.PYTHON, _BASE.replace("target.update(item)\n        target.save()", "persist()")
    ),
    EvaluationCase(
        "positional",
        Language.PYTHON,
        _BASE.replace("target.update(item)\n        target.save()", "send(item)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("partial-ladder", Language.PYTHON, _ROUTE.replace("decision = Decision", "decision = Other", 1)),
    EvaluationCase(
        "different-order",
        Language.PYTHON,
        _BASE.replace("target.update(item)\n        target.save()", "target.save()\n        target.update(item)", 1),
    ),
    EvaluationCase("different-receiver", Language.PYTHON, _BASE.replace("target.save()", "other.save()", 1)),
    EvaluationCase(
        "generated-after-license",
        Language.PYTHON,
        "# Copyright Example\n" + "# license\n" * 10 + "# Code generated by generator DO NOT EDIT.\n" + _BASE,
    ),
    EvaluationCase(
        "ordinary-body-text",
        Language.PYTHON,
        'notice = "DO NOT EDIT"\n' + _BASE,
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BASE),
    EvaluationCase(
        "suppressed", Language.PYTHON, _BASE.replace("if active:", "if active:  # sarj-noqa: SARJ824 -- separate flows")
    ),
    EvaluationCase("malformed", Language.PYTHON, _BASE + "if ("),
)


@pytest.mark.parametrize("case", _CASES, ids=tuple(case.case_id for case in _CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = DuplicateBranchTail().check(Path("app/service.py"), case.source)
    expected: dict[ExpectedOutcome, list[Severity]] = {
        ExpectedOutcome.MATCH: [Severity.WARNING],
        ExpectedOutcome.NO_MATCH: [],
    }
    assert [finding.severity for finding in findings] == expected[case.expected]
    assert all(finding.fixes == () for finding in findings)


def test_reports_once_at_the_start_of_each_conditional() -> None:
    findings = DuplicateBranchTail().check(Path("app/service.py"), _ROUTE + _FEES)
    assert [(finding.line, finding.col) for finding in findings] == [(2, 5), (len(_ROUTE.splitlines()) + 4, 9)]


@pytest.mark.parametrize(
    "tail",
    [
        "if shared:\n            publish(label)\n        else:\n            store(label)",
        "if len(label) > limit:\n            message = describe(label)\n            raise ValueError(message)",
        "for word in label.split():\n            clean = word.strip()\n            save(clean)",
    ],
    ids=["inner-choice", "length-check", "loop"],
)
def test_repeated_compound_statement(tail: str) -> None:
    source = f"def title(shared):\n    if short:\n        label = name\n        {tail}\n    else:\n        label = full_name\n        {tail}\n"
    findings = DuplicateBranchTail().check(Path("app/service.py"), source)
    assert [(finding.line, finding.col) for finding in findings] == [(2, 5)]


@pytest.mark.parametrize(
    "test",
    [
        "isinstance(item, int)",
        "not is_record(item)",
        "item is not None",
        "active and item.kind == 'contact'",
        "item.origin == item.destination",
        "item",
    ],
)
def test_skips_potentially_narrowed_values(test: str) -> None:
    source = _BASE.replace("if active:", f"if {test}:")
    assert DuplicateBranchTail().check(Path("app/service.py"), source) == []


@pytest.mark.parametrize(
    ("left", "right"),
    [("1", "True"), ("0.0", "-0.0"), ("1", "1.0"), ("f'{item=}'", "f'{item =}'")],
)
def test_distinct_values_end_the_common_suffix(left: str, right: str) -> None:
    source = _BASE.replace("save()", f"save({left})", 1).replace("save()", f"save({right})")
    assert DuplicateBranchTail().check(Path("app/service.py"), source) == []
