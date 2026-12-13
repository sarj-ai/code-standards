import ast
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language, RuleProblem, problem_key

from sarj_python_lint.__main__ import check_source, main
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_match_none_check import PreferMatchNoneCheck
from sarj_python_lint.rules.prefer_match_type_dispatch import PreferMatchTypeDispatch


if TYPE_CHECKING:
    from collections.abc import Callable

    from _pytest.capture import CaptureFixture

    from sarj_python_lint.rule_base import Diagnostic, RuleExample


_SINGLE_CHECK = "instead of this isinstance check"


def _check_all(source: str, path: str = "python/app/parser.py") -> list[Diagnostic]:
    return PreferMatchTypeDispatch().check(Path(path), source)


def _check(source: str, path: str = "python/app/parser.py") -> list[Diagnostic]:
    return [
        finding
        for finding in _check_all(source, path)
        if _SINGLE_CHECK not in finding.message
        and not finding.message.startswith("Use match/case class patterns for this isinstance dispatch on ")
    ]


_MIXED_PROBLEM = RuleProblem(
    key=problem_key("mixed-type-dispatch"),
    summary="A terminating type-check prefix and a two-arm if/elif tail repeat the same dispatch subject.",
    harm="The structural alternatives are split between two adjacent dispatch idioms, making the branch order harder to read.",
    languages=(Language.PYTHON,),
    bad_examples=(
        "if isinstance(value, str): return 'text'\nif isinstance(value, int): return 'number'\nelif isinstance(value, list): return 'list'\n",
    ),
    good_examples=(
        "match value:\n    case str(): return 'text'\n    case int(): return 'number'\n    case list(): return 'list'\n",
    ),
    exclusions=(
        "Non-terminating prefixes, unknown or repeated types, effectful guarded type tests, and nonadjacent statements.",
    ),
)


_MIXED_CASES = (
    EvaluationCase(
        "continue-prefix",
        Language.PYTHON,
        "def check(values):\n    for value in values:\n        if isinstance(value, str):\n            continue\n        if isinstance(value, int):\n            consume(value)\n        elif isinstance(value, list):\n            consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "break-prefix",
        Language.PYTHON,
        "def check(values):\n    for value in values:\n        if isinstance(value, str):\n            break\n        if isinstance(value, int):\n            consume(value)\n        elif isinstance(value, list):\n            consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "exact-shape",
        Language.PYTHON,
        "import ast\ndef check(parent, root):\n    if isinstance(parent, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):\n        return True\n    if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):\n        if root in bindings(parent):\n            return True\n    elif isinstance(parent, ast.ClassDef):\n        visit(parent)\n        if root in names(parent):\n            return True\n    return False\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "builtin-tail-fallthrough",
        Language.PYTHON,
        "def check(value, enabled):\n    if isinstance(value, str):\n        return 'text'\n    if isinstance(value, bool):\n        if enabled:\n            return 'bool'\n    elif isinstance(value, int):\n        return 'int'\n    return 'fallback'\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "multiple-terminal-prefixes",
        Language.PYTHON,
        "def check(value):\n    if isinstance(value, str):\n        return 'text'\n    if isinstance(value, bytes):\n        return 'bytes'\n    if isinstance(value, list):\n        consume(value)\n    elif isinstance(value, int):\n        consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "tail-else",
        Language.PYTHON,
        "def check(value):\n    if isinstance(value, str):\n        return 'text'\n    if isinstance(value, list):\n        consume(value)\n    elif isinstance(value, int):\n        consume(value)\n    else:\n        reject(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "module-alias",
        Language.PYTHON,
        "import ast as syntax\ndef check(value):\n    if isinstance(value, syntax.Name):\n        return True\n    if isinstance(value, syntax.FunctionDef):\n        visit(value)\n    elif isinstance(value, syntax.ClassDef):\n        visit(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "symbol-alias",
        Language.PYTHON,
        "from ast import Name as N, FunctionDef as F, ClassDef as C\ndef check(value):\n    if isinstance(value, N):\n        return True\n    if isinstance(value, F):\n        visit(value)\n    elif isinstance(value, C):\n        visit(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "non-terminating-prefix",
        Language.PYTHON,
        "def check(value):\n    if isinstance(value, str):\n        consume(value)\n    if isinstance(value, int):\n        consume(value)\n    elif isinstance(value, list):\n        consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "conditionally-terminating-prefix",
        Language.PYTHON,
        "def check(value, enabled):\n    if isinstance(value, str):\n        if enabled:\n            return 'text'\n    if isinstance(value, int):\n        consume(value)\n    elif isinstance(value, list):\n        consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "suppressing-context-manager",
        Language.PYTHON,
        "from contextlib import suppress\ndef check(value):\n    if isinstance(value, str):\n        with suppress(ValueError):\n            raise ValueError\n    if isinstance(value, int):\n        consume(value)\n    elif isinstance(value, list):\n        consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "prefix-else",
        Language.PYTHON,
        "def check(value):\n    if isinstance(value, str):\n        return 'text'\n    else:\n        log(value)\n    if isinstance(value, int):\n        consume(value)\n    elif isinstance(value, list):\n        consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "different-subject",
        Language.PYTHON,
        "def check(first, second):\n    if isinstance(first, str):\n        return 'text'\n    if isinstance(second, int):\n        consume(second)\n    elif isinstance(second, list):\n        consume(second)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "intervening-effect",
        Language.PYTHON,
        "def check(value):\n    if isinstance(value, str):\n        return 'text'\n    log(value)\n    if isinstance(value, int):\n        consume(value)\n    elif isinstance(value, list):\n        consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "repeated-type",
        Language.PYTHON,
        "def check(value):\n    if isinstance(value, str):\n        return 'text'\n    if isinstance(value, str):\n        consume(value)\n    elif isinstance(value, list):\n        consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unknown-import",
        Language.PYTHON,
        "from vendor import First, Second, Third\ndef check(value):\n    if isinstance(value, First):\n        return 'first'\n    if isinstance(value, Second):\n        consume(value)\n    elif isinstance(value, Third):\n        consume(value)\n",
    ),
    EvaluationCase(
        "guarded-tail",
        Language.PYTHON,
        "def check(value, ready):\n    if isinstance(value, str):\n        return 'text'\n    if isinstance(value, int) and ready:\n        consume(value)\n    elif isinstance(value, list):\n        consume(value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "runtime-type-group",
        Language.PYTHON,
        "def check(value, types):\n    if isinstance(value, str):\n        return 'text'\n    if isinstance(value, types):\n        consume(value)\n    elif isinstance(value, list):\n        consume(value)\n",
    ),
    EvaluationCase(
        "shadowed-isinstance",
        Language.PYTHON,
        "def check(value, isinstance):\n    if isinstance(value, str):\n        return 'text'\n    if isinstance(value, int):\n        consume(value)\n    elif isinstance(value, list):\n        consume(value)\n",
    ),
    EvaluationCase("malformed", Language.PYTHON, "if isinstance(value, str):\nif\n"),
)


@pytest.mark.parametrize("case", _MIXED_CASES, ids=tuple(case.case_id for case in _MIXED_CASES))
def test_mixed_dispatch_cases(case: EvaluationCase) -> None:
    diagnostics = _check(case.source)

    assert bool(diagnostics) is (case.expected is ExpectedOutcome.MATCH)
    assert len(diagnostics) <= 1


_AST_CLASS_MUTATION_CASES = tuple(
    EvaluationCase(
        case_id,
        Language.PYTHON,
        "import ast as nodes\n"
        + mutation
        + "def parse(value):\n    if isinstance(value, nodes.Name):\n        return True\n"
        "    if isinstance(value, nodes.Attribute):\n        consume(value)\n"
        "    elif isinstance(value, nodes.Constant):\n        consume(value)\n",
        expected,
    )
    for case_id, mutation, expected in (
        ("assigned-ast-class", "nodes.Name = (str, int)\n", ExpectedOutcome.MATCH),
        ("deleted-ast-class", "del nodes.Name\n", ExpectedOutcome.MATCH),
        ("unrelated-ast-attribute", "nodes.custom = True\n", ExpectedOutcome.MATCH),
        ("unchanged-ast-classes", "", ExpectedOutcome.MATCH),
    )
)


@pytest.mark.parametrize(
    "case", _AST_CLASS_MUTATION_CASES, ids=tuple(case.case_id for case in _AST_CLASS_MUTATION_CASES)
)
def test_mixed_dispatch_requires_stable_ast_class_attributes(case: EvaluationCase) -> None:
    assert bool(_check(case.source)) is (case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    "value", ["text", True, False, 1, [], None], ids=("text", "true", "false", "int", "list", "none")
)
@pytest.mark.parametrize("enabled", [False, True])
def test_match_preserves_nested_guard_fallthrough(value: object, enabled: bool) -> None:
    original = next(case.source for case in _MIXED_CASES if case.case_id == "builtin-tail-fallthrough")
    replacement = "def check(value, enabled):\n    match value:\n        case str():\n            return 'text'\n        case bool():\n            if enabled:\n                return 'bool'\n        case int():\n            return 'int'\n    return 'fallback'\n"
    source = (
        original
        + replacement.replace("def check(", "def replacement(")
        + (
            "assert check(value, enabled) == replacement(value, enabled)\n"
            "if isinstance(value, bool) and not enabled:\n"
            "    assert check(value, enabled) == 'fallback'\n"
        )
    )
    exec(  # ruff: ignore[exec] -- execute reviewed equivalence fixtures without external inputs.
        compile(  # sarj-noqa: SARJ557 -- Compile reviewed fixtures to validate compiler behavior and transformation equivalence.
            source, "<reviewed-example>", "exec"
        ),
        {"value": value, "enabled": enabled},
    )


def test_invalid_tail_preserves_existing_prefix_diagnostic() -> None:
    source = "from vendor import First, Second\ndef check(value):\n    if isinstance(value, str):\n        return 'text'\n    if isinstance(value, bytes):\n        return 'bytes'\n    if isinstance(value, int):\n        return 'int'\n    if isinstance(value, First):\n        consume(value)\n    elif isinstance(value, Second):\n        consume(value)\n"

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert diagnostics[0].line == 3
    assert "3-branch terminating isinstance sequence" in diagnostics[0].message


def test_mixed_dispatch_respects_exact_suppression() -> None:
    source = next(case.source for case in _MIXED_CASES if case.case_id == "builtin-tail-fallthrough").replace(
        "if isinstance(value, str):",
        "if isinstance(value, str):  # sarj-noqa: SARJ080 — legacy visitor signature fixture",
    )

    assert check_source([PreferMatchTypeDispatch()], Path("app/parser.py"), source) == []


def test_mixed_dispatch_excludes_generated_source() -> None:
    assert _check(_MIXED_CASES[1].source, "generated/parser.py") == []


def test_ordinary_two_arm_tail_requires_match() -> None:
    source = "def check(value):\n    if isinstance(value, str):\n        consume(value)\n    elif isinstance(value, int):\n        consume(value)\n"

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "with suppress(ValueError):\n    raise ValueError",
        "with suppress(ValueError):\n    return parse_value()",
        "with suppress(ValueError):\n    with managed():\n        return 1",
        "if ready:\n    with suppress(ValueError):\n        raise ValueError\nelse:\n    return 1",
    ],
)
def test_context_manager_branch_can_fall_through(body: str) -> None:
    branch = "\n".join(f"        {line}" for line in body.splitlines())
    source = (
        "from contextlib import suppress\n"
        "def classify(value):\n    if isinstance(value, bool):\n"
        f"{branch}\n"
        "    if isinstance(value, int):\n        return 'int'\n"
        "    if isinstance(value, str):\n        return 'str'\n"
        "    return 'fallback'\n"
    )
    (finding,) = _check(source, "app/classify.py")
    assert finding.line == source.splitlines().index("    if isinstance(value, int):") + 1
    assert "2-branch" in finding.message


@pytest.mark.parametrize("terminal", ["raise ValueError", "return await parse_value()"])
def test_async_context_manager_branch_can_fall_through(terminal: str) -> None:
    source = (
        "async def classify(value):\n    if isinstance(value, bool):\n"
        f"        async with managed():\n            {terminal}\n"
        "    if isinstance(value, int):\n        return 'int'\n"
        "    if isinstance(value, str):\n        return 'str'\n"
        "    return 'fallback'\n"
    )
    (finding,) = _check(source, "app/classify.py")
    assert finding.line == source.splitlines().index("    if isinstance(value, int):") + 1
    assert "2-branch" in finding.message


@pytest.mark.parametrize("with_statement", ["with managed():", "async with managed():"])
def test_outer_return_after_context_manager_still_terminates(with_statement: str) -> None:
    source = (
        "async def classify(value):\n    if isinstance(value, bool):\n"
        f"        {with_statement}\n            process(value)\n        return 'bool'\n"
        "    if isinstance(value, int):\n        return 'int'\n"
        "    if isinstance(value, str):\n        return 'str'\n"
    )
    findings = PreferMatchTypeDispatch().check(Path("app/classify.py"), source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ080"


_PUBLIC_EXAMPLES = PreferMatchTypeDispatch.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check_all(example.focus_source, str(example.focus_path))) == example.expected_count


def test_flags_three_branch_isinstance_ladder_as_error() -> None:
    source = """
def parse(value: object):
    if isinstance(value, str):
        return text(value)
    elif isinstance(value, bytes):
        return binary(value)
    elif isinstance(value, dict):
        return mapping(value)
    return None
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ080"
    assert diagnostics[0].severity.value == "error"
    assert "3-branch isinstance ladder" in diagnostics[0].message


def test_two_branch_ladder_requires_match() -> None:
    source = """
def parse(value: object):
    if isinstance(value, str):
        return text(value)
    elif isinstance(value, bytes):
        return binary(value)
    return None
"""

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("first_type", "first_field", "second_type", "second_field"),
    [
        ("Name", "id", "Attribute", "attr"),
        ("Attribute", "attr", "Name", "id"),
    ],
)
def test_flags_two_arm_ast_name_or_attribute_projection(
    first_type: str,
    first_field: str,
    second_type: str,
    second_field: str,
) -> None:
    source = f"""
import ast

def dotted_tail(node: ast.expr) -> str | None:
    if isinstance(node, ast.{first_type}):
        return node.{first_field}
    if isinstance(node, ast.{second_type}):
        return node.{second_field}
    return None
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert diagnostics[0].severity.value == "error"
    assert "two-arm ast.Name/ast.Attribute projection" in diagnostics[0].message


def test_flags_two_arm_ast_projection_with_direct_imports() -> None:
    source = """
from ast import Attribute, Name, expr

def dotted_tail(node: expr) -> str | None:
    if isinstance(node, Name):
        return node.id
    if isinstance(node, Attribute):
        return node.attr
    return None
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("imports", "name_type", "attribute_type"),
    [
        ("import ast as syntax", "syntax.Name", "syntax.Attribute"),
        (
            "from ast import Attribute as AstAttribute, Name as AstName",
            "AstName",
            "AstAttribute",
        ),
    ],
    ids=("module-alias", "symbol-aliases"),
)
def test_flags_two_arm_ast_projection_with_import_aliases(
    imports: str,
    name_type: str,
    attribute_type: str,
) -> None:
    source = f"""
{imports}

def dotted_tail(node) -> str | None:
    if isinstance(node, {name_type}):
        return node.id
    if isinstance(node, {attribute_type}):
        return node.attr
    return None
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert "two-arm ast.Name/ast.Attribute projection" in diagnostics[0].message


def test_flags_two_arm_ast_projection_with_bare_return_fallback() -> None:
    source = """
import ast

def dotted_tail(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return
"""

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "if ready:\n        if isinstance(node, ast.Name):\n            return node.id\n        if isinstance(node, ast.Attribute):\n            return node.attr\n        return None",
        "try:\n        parse(node)\n    except ValueError:\n        if isinstance(node, ast.Name):\n            return node.id\n        if isinstance(node, ast.Attribute):\n            return node.attr\n        return None",
        "match ready:\n        case True:\n            if isinstance(node, ast.Name):\n                return node.id\n            if isinstance(node, ast.Attribute):\n                return node.attr\n            return None",
    ],
    ids=("if-body", "except-handler", "match-case"),
)
def test_flags_two_arm_ast_projection_in_nested_statement_blocks(body: str) -> None:
    source = f"import ast\n\ndef dotted_tail(node, ready):\n    {body}\n"

    assert len(_check(source)) == 1


def test_reports_general_dispatch_in_except_handler_once() -> None:
    source = """
def parse(value):
    try:
        load(value)
    except ValueError:
        if isinstance(value, str):
            return text(value)
        if isinstance(value, bytes):
            return binary(value)
        if isinstance(value, dict):
            return mapping(value)
        return None
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert "3-branch terminating isinstance sequence" in diagnostics[0].message


@pytest.mark.parametrize(
    ("source", "path"),
    [
        (
            """# Generated by a parser generator. Do not edit.
import ast

def dotted_tail(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None
""",
            "python/app/generated_parser.py",
        ),
        (
            """import ast as syntax

def dotted_tail(syntax, node):
    if isinstance(node, syntax.Name):
        return node.id
    if isinstance(node, syntax.Attribute):
        return node.attr
    return None
""",
            "python/app/parser.py",
        ),
        (
            """from ast import Attribute as AstAttribute, Name as AstName
AstName = custom_name_type

def dotted_tail(node):
    if isinstance(node, AstName):
        return node.id
    if isinstance(node, AstAttribute):
        return node.attr
    return None
""",
            "python/app/parser.py",
        ),
    ],
    ids=("generated", "shadowed-module-alias", "rebound-symbol-alias"),
)
def test_allows_unproven_two_arm_ast_alias_projections(source: str, path: str) -> None:
    assert _check(source, path) == []


def test_reports_only_general_finding_for_longer_sequence_ending_in_ast_projection() -> None:
    source = """
import ast

def dotted_tail(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert "3-branch terminating isinstance sequence" in diagnostics[0].message


@pytest.mark.parametrize(
    "body",
    [
        "if isinstance(node, ast.Name):\n        return node.attr\n    if isinstance(node, ast.Attribute):\n        return node.id\n    return None",
        "if isinstance(node, ast.Name):\n        observe(node)\n        return node.id\n    if isinstance(node, ast.Attribute):\n        return node.attr\n    return None",
        "if isinstance(node, ast.Name):\n        return node.id\n    if isinstance(other, ast.Attribute):\n        return other.attr\n    return None",
        "if isinstance(node, ast.Name):\n        return node.id\n    if isinstance(node, ast.Attribute):\n        return node.attr\n    return 'unknown'",
        "if isinstance(node, ast.Name):\n        return node.id\n    elif isinstance(node, ast.Attribute):\n        return node.attr\n    return None",
        "if isinstance(node, ast.Name) and ready:\n        return node.id\n    if isinstance(node, ast.Attribute):\n        return node.attr\n    return None",
    ],
)
def test_two_arm_dispatch_requires_only_a_shared_subject(body: str) -> None:
    source = f"import ast\n\ndef dotted_tail(node, other, ready):\n    {body}\n"
    expected = 0 if "isinstance(other," in body else 1
    assert len(_check(source)) == expected


def test_allows_nested_imported_class_guard() -> None:
    source = """
from app.models import ActiveBatchSettings, CustomScenario

def retry(settings):
    if not isinstance(settings, ActiveBatchSettings) or not isinstance(settings.scenario, CustomScenario):
        raise TypeError("custom scenario required")
    return settings.scenario.id
"""

    assert _check(source) == []


def test_allows_nested_guard_that_returns() -> None:
    source = """
class CustomScenario: ...
class ActiveBatchSettings: ...

def retry(settings):
    if not isinstance(settings, ActiveBatchSettings) or not isinstance(settings.scenario, CustomScenario):
        return None
    return settings.scenario.id
"""
    assert _check(source) == []


def test_allows_nested_module_local_class_guard_that_raises_type_error() -> None:
    source = """
class CustomScenario: ...
class ActiveBatchSettings: ...

def retry(settings):
    if not isinstance(settings, ActiveBatchSettings) or not isinstance(settings.scenario, CustomScenario):
        message = "custom scenario required"
        raise TypeError(message)
    return settings.scenario.id
"""
    assert _check(source) == []


def test_allows_nested_guard_with_imported_runtime_type_group() -> None:
    source = """
from app.models import ActiveBatchSettings, ScenarioKinds

def retry(settings):
    if not isinstance(settings, ActiveBatchSettings) or not isinstance(settings.scenario, ScenarioKinds):
        raise TypeError("custom scenario required")
    return settings.scenario.id
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    "condition",
    [
        "not isinstance(settings, ActiveBatchSettings)",
        "not isinstance(settings, ActiveBatchSettings) or not isinstance(scenario, CustomScenario)",
        "not isinstance(settings, dict) or not isinstance(settings['scenario'], dict)",
        "not isinstance(settings, ActiveBatchSettings) and not isinstance(settings.scenario, CustomScenario)",
        "not isinstance(settings.scenario, CustomScenario) or not isinstance(settings, ActiveBatchSettings)",
        "not isinstance(settings, ActiveBatchSettings) or not isinstance(settings.scenario, CustomScenario) or not ready",
    ],
)
def test_allows_non_structural_or_unsafe_nested_guards(condition: str) -> None:
    source = f"""
from app.models import ActiveBatchSettings, CustomScenario

def retry(settings, scenario, ready):
    if {condition}:
        raise TypeError
    return settings
"""
    assert _check(source) == []


def test_allows_nested_guard_that_does_not_terminate() -> None:
    source = """
from app.models import ActiveBatchSettings, CustomScenario

def retry(settings):
    if not isinstance(settings, ActiveBatchSettings) or not isinstance(settings.scenario, CustomScenario):
        log.warning("custom scenario required")
    return settings
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "preamble",
    [
        "TypeError = RuntimeError",
        "isinstance = custom_isinstance",
    ],
)
def test_allows_nested_guard_when_required_builtin_is_shadowed(preamble: str) -> None:
    source = f"""
from app.models import ActiveBatchSettings, CustomScenario
{preamble}

def retry(settings):
    if not isinstance(settings, ActiveBatchSettings) or not isinstance(settings.scenario, CustomScenario):
        raise TypeError("custom scenario required")
    return settings.scenario.id
"""
    assert _check(source) == []


def test_flags_three_terminating_sibling_checks() -> None:
    source = """
def parse(value: object):
    if isinstance(value, str):
        return text(value)
    if isinstance(value, bytes):
        return binary(value)
    if isinstance(value, dict):
        return mapping(value)
    raise TypeError(type(value))
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert "terminating isinstance sequence" in diagnostics[0].message


@pytest.mark.parametrize("unrelated_position", ["before", "after"])
def test_finds_sibling_dispatch_next_to_unrelated_terminating_if(unrelated_position: str) -> None:
    unrelated = "    if ready:\n        return cached()\n"
    dispatch = """    if isinstance(value, str):
        return text(value)
    if isinstance(value, bytes):
        return binary(value)
    if isinstance(value, dict):
        return mapping(value)
"""
    body = unrelated + dispatch if unrelated_position == "before" else dispatch + unrelated
    source = f"def parse(value: object):\n{body}    return None\n"

    assert len(_check(source)) == 1


def test_allows_nonterminating_sibling_checks() -> None:
    source = """
def observe(value: object) -> None:
    if isinstance(value, str):
        strings.add(value)
    if isinstance(value, bytes):
        binaries.add(value)
    if isinstance(value, dict):
        mappings.add(value)
"""

    assert _check(source) == []


def test_allows_mixed_subjects() -> None:
    source = """
def parse(first: object, second: object):
    if isinstance(first, str):
        return text(first)
    elif isinstance(second, bytes):
        return binary(second)
    elif isinstance(first, dict):
        return mapping(first)
    return None
"""

    assert _check(source) == []


def test_guarded_dispatch_is_manual_warning() -> None:
    source = """
def parse(value: object):
    if isinstance(value, str) and value:
        return text(value)
    elif isinstance(value, bytes) and value:
        return binary(value)
    elif isinstance(value, dict) and value:
        return mapping(value)
    return None
"""

    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].severity is Severity.WARNING


def test_allows_repeated_or_overlapping_types() -> None:
    source = """
def parse(value: object):
    if isinstance(value, (str, bytes)):
        return scalar(value)
    elif isinstance(value, bytes):
        return binary(value)
    elif isinstance(value, dict):
        return mapping(value)
    return None
"""

    assert _check(source) == []


def test_flags_disjoint_tuple_and_union_type_arms() -> None:
    source = """
def parse(value: object):
    if isinstance(value, (str, bytes)):
        return scalar(value)
    elif isinstance(value, dict | list):
        return collection(value)
    elif isinstance(value, int):
        return number(value)
    return None
"""

    assert len(_check(source)) == 1


def test_flags_unshadowed_module_local_classes() -> None:
    source = """
class Text: ...
class Binary: ...
class Mapping: ...

def parse(value: object):
    if isinstance(value, Text):
        return text(value)
    elif isinstance(value, Binary):
        return binary(value)
    elif isinstance(value, Mapping):
        return mapping(value)
    return None
"""

    assert len(_check(source)) == 1


_INHERITED_TYPE_GROUP = """
class TypeGroup(type):
    def __new__(mcls, name, bases, namespace):
        if name == "Text":
            return (str, bytes)
        return super().__new__(mcls, name, bases, namespace)
class Base(metaclass=TypeGroup): ...
"""


@pytest.mark.parametrize(
    "declaration",
    [
        "def type_group(cls):\n    return (cls, bytes)\n\n@type_group\nclass Text: ...",
        "class TypeGroup(type):\n    def __new__(mcls, name, bases, namespace):\n        return (str, bytes)\n\nclass Text(metaclass=TypeGroup): ...",
        'class TypeGroup(type):\n    def __new__(mcls, name, bases, namespace):\n        return (str, bytes)\n\nclass Text(**{"metaclass": TypeGroup}): ...',
        _INHERITED_TYPE_GROUP + "class Text(Base): ...",
        _INHERITED_TYPE_GROUP + "class Intermediate(Base): ...\nclass Text(Intermediate): ...",
        _INHERITED_TYPE_GROUP.replace("metaclass=TypeGroup", '**{"metaclass": TypeGroup}') + "class Text(Base): ...",
        _INHERITED_TYPE_GROUP.replace("class Base(", "class Base[T](") + "class Text(Base[int]): ...",
        _INHERITED_TYPE_GROUP.replace("class Base(metaclass=TypeGroup)", "type = TypeGroup\nclass Base(metaclass=type)")
        + "class Text(Base): ...",
        _INHERITED_TYPE_GROUP.replace(
            "class Base(metaclass=TypeGroup): ...",
            "class Replacement(metaclass=TypeGroup): ...\ndef expose(cls): return Replacement\n@expose\nclass Base: ...",
        )
        + "class Text(Base): ...",
        "from app.parents import Base\nclass Text(Base): ...",
        _INHERITED_TYPE_GROUP + "Alias = Base\nclass Text(Alias): ...",
    ],
    ids=(
        "decorated-type-group",
        "metaclass-type-group",
        "unpacked-metaclass-type-group",
        "inherited-metaclass-type-group",
        "indirect-inherited-metaclass-type-group",
        "inherited-unpacked-metaclass-type-group",
        "parameterized-inherited-metaclass-type-group",
        "shadowed-builtin-inherited-metaclass-type-group",
        "decorated-base-changes-metaclass",
        "external-base-metaclass-unknown",
        "runtime-base-alias-metaclass-unknown",
    ),
)
def test_allows_class_definitions_with_unproven_runtime_type(declaration: str) -> None:
    source = f"""
{declaration}
class Binary: ...
class Mapping: ...

def parse(value: object):
    if isinstance(value, Text):
        return "text"
    elif isinstance(value, Binary):
        return "binary"
    elif isinstance(value, Mapping):
        return "mapping"
    return None
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    "declaration",
    [
        "class Base: ...\nclass Text(Base): ...",
        "class Base: ...\nclass Intermediate(Base): ...\nclass Text(Intermediate): ...",
        "class Base(metaclass=type): ...\nclass Text(Base): ...",
        "from builtins import type as nominal\nclass Base(metaclass=nominal): ...\nclass Text(Base): ...",
        "class Base[T]: ...\nclass Text(Base): ...",
        "from builtins import object as Base\nclass Text(Base): ...",
        "import builtins as runtime\nclass Text(runtime.object): ...",
        "import ast\nclass Text(ast.Name): ...",
        "from ast import Name as Base\nclass Text(Base): ...",
    ],
    ids=(
        "nominal-base",
        "indirect-nominal-base",
        "builtin-metaclass",
        "aliased-builtin-metaclass",
        "generic-class",
        "aliased-builtin-base",
        "qualified-builtin-base",
        "qualified-stdlib-ast-base",
        "aliased-stdlib-ast-base",
    ),
)
def test_flags_stable_local_nominal_ancestry(declaration: str) -> None:
    source = (
        declaration
        + """
class Binary: ...
class Mapping: ...
def parse(value: object):
    if isinstance(value, Text): return "text"
    elif isinstance(value, Binary): return "binary"
    elif isinstance(value, Mapping): return "mapping"
    return None
"""
    )

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("rebinding", "expected"),
    [
        ("", 1),
        ("if configured:\n from builtins import type as nominal\n", 1),
        ("if configured:\n from app.metas import Group as nominal\n", 0),
        ("if configured:\n from .metas import Group as nominal\n", 0),
        ("from .metas import Group as nominal\n", 0),
    ],
    ids=("stable-alias", "identical-conditional-import", "conflicting-import", "conditional-relative", "relative"),
)
def test_builtin_metaclass_alias_requires_stable_import_binding(rebinding: str, expected: int) -> None:
    source = (
        "from builtins import type as nominal\n"
        + rebinding
        + """
class Base(metaclass=nominal): ...
class Text(Base): ...
class Binary: ...
class Mapping: ...
def parse(value: object):
    if isinstance(value, Text): return "text"
    elif isinstance(value, Binary): return "binary"
    elif isinstance(value, Mapping): return "mapping"
    return None
"""
    )

    assert len(_check(source)) == expected


@pytest.mark.parametrize(
    "declaration",
    [
        "class Base[T]: ...\nclass Text(Base[int]): ...",
        "class Base:\n @classmethod\n def __class_getitem__(cls, key): return external_base\nclass Text(Base[int]): ...",
    ],
    ids=("generic-base-expression", "custom-base-expression"),
)
def test_parameterized_bases_with_unproven_class_getitem_effects_are_excluded(declaration: str) -> None:
    source = (
        declaration
        + """
class Binary: ...
class Mapping: ...
def parse(value: object):
    if isinstance(value, Text): return "text"
    elif isinstance(value, Binary): return "binary"
    elif isinstance(value, Mapping): return "mapping"
    return None
"""
    )

    assert _check(source) == []


def test_inherited_metaclass_type_group_breaks_class_pattern_equivalence() -> None:
    source = (
        _INHERITED_TYPE_GROUP
        + """
class Text(Base): ...
class Binary: ...
class Mapping: ...
def parse(value: object):
    if isinstance(value, Text): return "text"
    elif isinstance(value, Binary): return "binary"
    elif isinstance(value, Mapping): return "mapping"
    return None
def replacement(value: object):
    match value:
        case Text(): return "text"
        case Binary(): return "binary"
        case Mapping(): return "mapping"
    return None
assert parse("value") == "text"
try:
    replacement("value")
except TypeError as error:
    assert str(error) in {"called match pattern must be a class", "class pattern must refer to a class"}
else:
    raise AssertionError("A runtime type tuple cannot be a class pattern")
"""
    )

    exec(  # ruff: ignore[exec] -- execute the authored runtime-contract proof without external inputs.
        compile(  # sarj-noqa: SARJ557 -- Compile reviewed fixtures to validate compiler behavior and transformation equivalence.
            source, "<reviewed-metaclass-example>", "exec"
        ),
        {},
    )
    assert _check(source) == []


def test_allows_imported_class_like_runtime_bindings() -> None:
    source = """
from contracts import Text, Binary, Mapping

def parse(value: object):
    if isinstance(value, Text):
        return text(value)
    elif isinstance(value, Binary):
        return binary(value)
    elif isinstance(value, Mapping):
        return mapping(value)
    return None
"""

    assert _check(source) == []


def test_allows_function_shadow_of_module_class() -> None:
    source = """
class Text: ...
class Binary: ...
class Mapping: ...

def parse(value: object, Text):
    if isinstance(value, Text):
        return text(value)
    elif isinstance(value, Binary):
        return binary(value)
    elif isinstance(value, Mapping):
        return mapping(value)
    return None
"""

    assert _check(source) == []


def test_allows_import_rebinding_of_module_classes() -> None:
    source = """
class Text: ...
class Binary: ...
class Mapping: ...
from groups import Text, Binary, Mapping

def parse(value: object):
    if isinstance(value, Text):
        return text(value)
    elif isinstance(value, Binary):
        return binary(value)
    elif isinstance(value, Mapping):
        return mapping(value)
    return None
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    "shadow",
    [
        "def Text(): ...",
        "def outer():\n    class Text: ...",
    ],
)
def test_allows_declaration_rebinding_of_module_class(shadow: str) -> None:
    source = f"""
class Text: ...
class Binary: ...
class Mapping: ...
{shadow}

def parse(value: object):
    if isinstance(value, Text):
        return text(value)
    elif isinstance(value, Binary):
        return binary(value)
    elif isinstance(value, Mapping):
        return mapping(value)
    return None
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    "declaration",
    [
        "Supported = (str, bytes)",
        "Supported = str | bytes",
        "Supported = load_types()",
    ],
)
def test_allows_runtime_type_group_bindings(declaration: str) -> None:
    source = f"""
{declaration}

def parse(value: object):
    if isinstance(value, Supported):
        return scalar(value)
    elif isinstance(value, dict):
        return mapping(value)
    elif isinstance(value, list):
        return sequence(value)
    return None
"""

    assert _check(source) == []


def test_flags_proven_stdlib_ast_classes() -> None:
    source = """
import ast

def name(node: ast.AST):
    if isinstance(node, ast.Name):
        return node.id
    elif isinstance(node, ast.Attribute):
        return node.attr
    elif isinstance(node, ast.Constant):
        return str(node.value)
    return None
"""

    assert len(_check(source)) == 1


def test_flags_directly_imported_stdlib_ast_classes() -> None:
    source = """
from ast import Name, expr, operator

def name(node):
    if isinstance(node, Name):
        return node.id
    elif isinstance(node, expr):
        return "expression"
    elif isinstance(node, operator):
        return "operator"
    return None
"""

    assert len(_check(source)) == 1


def test_allows_shadowed_ast_module() -> None:
    source = """
import ast

def name(ast, node):
    if isinstance(node, ast.Name):
        return node.id
    elif isinstance(node, ast.Attribute):
        return node.attr
    elif isinstance(node, ast.Constant):
        return str(node.value)
    return None
"""

    assert _check(source) == []


def test_allows_non_type_stdlib_ast_attributes() -> None:
    source = """
import ast

def name(node):
    if isinstance(node, ast.walk):
        return "walk"
    elif isinstance(node, ast.dump):
        return "dump"
    elif isinstance(node, ast.parse):
        return "parse"
    return None
"""

    assert _check(source) == []


def test_allows_shadowed_isinstance() -> None:
    source = """
def parse(value: object, isinstance):
    if isinstance(value, str):
        return text(value)
    elif isinstance(value, bytes):
        return binary(value)
    elif isinstance(value, dict):
        return mapping(value)
    return None
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    "nested_import",
    [
        "from fake import check as isinstance",
        "from fake import Text as str",
        "import fake as ast",
    ],
)
def test_allows_function_local_import_shadow(nested_import: str) -> None:
    source = f"""
import ast

def parse(value: object):
    {nested_import}
    if isinstance(value, str):
        return text(value)
    elif isinstance(value, ast.Name):
        return name(value)
    elif isinstance(value, dict):
        return mapping(value)
    return None
"""

    assert _check(source) == []


def test_allows_wildcard_import_with_unproven_bindings() -> None:
    source = """
from fake import *

def parse(value):
    if isinstance(value, str):
        return text(value)
    elif isinstance(value, bytes):
        return binary(value)
    elif isinstance(value, dict):
        return mapping(value)
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        """
def parse(value):
    try:
        load()
    except Exception as isinstance:
        if isinstance(value, str):
            return text(value)
        elif isinstance(value, bytes):
            return binary(value)
        elif isinstance(value, dict):
            return mapping(value)
""",
        """
def parse(value):
    try:
        load()
    except Exception as str:
        if isinstance(value, str):
            return text(value)
        elif isinstance(value, bytes):
            return binary(value)
        elif isinstance(value, dict):
            return mapping(value)
""",
        """
def parse(payload, value):
    match payload:
        case {"fn": isinstance}:
            if isinstance(value, str):
                return text(value)
            elif isinstance(value, bytes):
                return binary(value)
            elif isinstance(value, dict):
                return mapping(value)
""",
        """
def parse(payload, value):
    match payload:
        case {"type": str}:
            if isinstance(value, str):
                return text(value)
            elif isinstance(value, bytes):
                return binary(value)
            elif isinstance(value, dict):
                return mapping(value)
""",
    ],
)
def test_allows_exception_and_pattern_shadow_bindings(source: str) -> None:
    assert _check(source) == []


def test_allows_issubclass_dispatch() -> None:
    source = """
def classify(cls: type):
    if issubclass(cls, Text):
        return "text"
    elif issubclass(cls, Binary):
        return "binary"
    elif issubclass(cls, Mapping):
        return "mapping"
    return None
"""

    assert _check(source) == []


def test_allows_locally_caught_validation_raise() -> None:
    source = """
def parse(value: object):
    try:
        if value is None:
            raise ValueError("required")
        return value
    except ValueError:
        return None
"""

    assert _check(source) == []


def test_sequential_passthrough_dispatch_requires_match() -> None:
    source = """
def parse(value: object):
    if value is None:
        return value
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        return value
    return coerce(value)
"""

    assert len(_check(source)) == 1


def test_allows_repeated_captures_in_existing_match() -> None:
    source = """
def body(node):
    match node:
        case Function(body=body) | Class(body=body):
            mutate(node)
            return body
    return []
"""

    assert _check(source) == []


def test_allows_generated_source() -> None:
    source = """# Generated by OpenAPI generator. Do not edit.
def parse(value: object):
    if isinstance(value, str):
        return text(value)
    elif isinstance(value, bytes):
        return binary(value)
    elif isinstance(value, dict):
        return mapping(value)
    return None
"""

    assert _check(source) == []


def test_reports_multiple_dispatches_in_source_order() -> None:
    source = """
def first(value: object):
    if isinstance(value, str):
        return text(value)
    elif isinstance(value, bytes):
        return binary(value)
    elif isinstance(value, dict):
        return mapping(value)

def second(value: object):
    if isinstance(value, int):
        return integer(value)
    elif isinstance(value, float):
        return floating(value)
    elif isinstance(value, complex):
        return number(value)
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 2
    assert [(item.line, item.col) for item in diagnostics] == sorted((item.line, item.col) for item in diagnostics)


def test_finds_valid_child_ladder_under_unrelated_outer_if() -> None:
    source = """
def parse(value: object):
    if ready:
        return cached()
    elif isinstance(value, str):
        return text(value)
    elif isinstance(value, bytes):
        return binary(value)
    elif isinstance(value, dict):
        return mapping(value)
    return None
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert diagnostics[0].line == 5


@pytest.mark.parametrize("source", ["", "# comment\n", "def f(:\n    pass"])
def test_trivial_or_invalid_source_is_ignored(source: str) -> None:
    assert _check(source) == []


def test_accepts_deep_union_type_arm_without_recursion() -> None:
    group = " | ".join(["dict"] * 1500 + ["list"])
    source = f"""
def parse(value: object):
    if isinstance(value, (str, bytes)):
        return scalar(value)
    elif isinstance(value, {group}):
        return collection(value)
    elif isinstance(value, int):
        return number(value)
    return None
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("condition", "count"),
    [
        ("isinstance(value, str) or isinstance(value, bytes)", 1),
        ("isinstance(value, (str, bytes)) or isinstance(value, int)", 1),
        ("isinstance(value, str) or isinstance(value, int) or isinstance(value, list)", 1),
        ("isinstance(value, str | bytes)", 0),
        ("isinstance(value, (str, bytes))", 0),
        ("isinstance(value, str) or isinstance(other, bytes)", 0),
        ("isinstance(value, str) or ready", 0),
        ("isinstance(value, str) or (isinstance(value, bytes) and ready)", 0),
        ("isinstance(value, str) and isinstance(value, bytes)", 0),
        ("not isinstance(value, str) or not isinstance(value, bytes)", 0),
        ("isinstance(factory(), str) or isinstance(factory(), bytes)", 0),
        ("isinstance(value, str) or isinstance(value, str)", 0),
    ],
)
def test_repeated_or_type_checks_require_class_patterns(condition: str, count: int) -> None:
    source = f"def classify(value, other, ready):\n    if {condition}:\n        return True\n    return False\n"
    findings = _check(source)
    assert len(findings) == count
    assert all(finding.severity.value == "error" and not finding.fixes for finding in findings)


def test_grouped_or_tail_is_owned_by_the_complete_dispatch() -> None:
    source = "def label(value):\n    if isinstance(value, int):\n        return 'number'\n    elif isinstance(value, str) or isinstance(value, bytes):\n        return 'text'\n    return 'other'\n"
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].line == 2


_REVIEW_PATH = Path("app/models.py")


def _review_check(source: str) -> list[Diagnostic]:
    return _check(source, str(_REVIEW_PATH))


@pytest.mark.parametrize(
    "body",
    [
        "if isinstance(value, str):\n    return value\nif isinstance(value, bytes):\n    return value.decode()\nreturn value",
        "if isinstance(value, str):\n    consume(value)\nelif isinstance(value, bytes):\n    consume(value)\nreturn None",
    ],
    ids=["terminating-siblings", "if-elif"],
)
def test_builtin_two_arm_dispatch_retains_native_error(body: str) -> None:
    source = "def normalize(value: object):\n" + "\n".join("    " + line for line in body.splitlines()) + "\n"
    findings = _review_check(source)
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


def test_native_only_try_dispatch_retains_upstream_abstention() -> None:
    source = """def normalize(value):
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        try:
            return str(value)
        except ValueError:
            return value
    return value
"""
    assert _review_check(source) == []


def test_pydantic_shapes_are_proven_classes() -> None:
    source = """from pydantic import BaseModel
class Added(BaseModel):
    language: str
class Removed(BaseModel):
    language: str
class Changed(BaseModel):
    language: str

def apply(value: Added | Removed | Changed):
    if isinstance(value, Added):
        return 'add'
    if isinstance(value, Removed):
        return 'remove'
    return 'change'
"""
    findings = _review_check(source)
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize(
    ("first", "second"),
    [("Language", "str"), ("str", "Language")],
    ids=["enum-first", "builtin-first"],
)
def test_local_enum_dispatch_with_builtin_fallback(first: str, second: str) -> None:
    source = f"""from enum import StrEnum
class Language(StrEnum):
    ENGLISH = 'en'
def normalize(value: object):
    if isinstance(value, {first}):
        return value
    if isinstance(value, {second}):
        return Language(value)
    return value
"""
    [finding] = _review_check(source)
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        "def f(value):\n    if isinstance(value, str):\n        consume(value)\n    if isinstance(value, object):\n        consume(value)\n",
        "def f(value):\n    if isinstance(value, str) and ready():\n        return value\n    if isinstance(value, bytes):\n        return value\n",
        "def f(value):\n    if isinstance(value, str):\n        return value\n    if isinstance(value, str):\n        return value\n",
        "def f(value, other):\n    if isinstance(value, str):\n        return value\n    if isinstance(other, bytes):\n        return other\n",
        "def f(value):\n    if isinstance(value.part, str):\n        return value\n    if isinstance(value.part, bytes):\n        return value\n",
        "from unknown import First, Second\ndef f(value):\n    if isinstance(value, First):\n        return value\n    if isinstance(value, Second):\n        return value\n",
        "def f(value, isinstance):\n    if isinstance(value, str):\n        return value\n    if isinstance(value, bytes):\n        return value\n",
        "def f(value, kinds):\n    if isinstance(value, kinds):\n        return value\n    if isinstance(value, bytes):\n        return value\n",
    ],
)
def test_unsafe_or_non_dispatch_checks_remain(source: str) -> None:
    assert _review_check(source) == []


def test_established_three_arm_error_does_not_gain_duplicate_warning() -> None:
    source = "def f(value):\n    if isinstance(value, str):\n        return 1\n    if isinstance(value, bytes):\n        return 2\n    if isinstance(value, int):\n        return 3\n"
    findings = _review_check(source)
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


def test_source_proven_model_dispatch_error_has_no_automatic_fix() -> None:
    source = """from pydantic import BaseModel
class Added(BaseModel):
    language: str
class Removed(BaseModel):
    language: str

def apply(value: Added | Removed):
    if isinstance(value, Added):
        return 'added'
    elif isinstance(value, Removed):
        return 'removed'
    return 'other'
"""
    [finding] = check_source([PreferMatchTypeDispatch()], _REVIEW_PATH, source)
    assert finding.severity is Severity.ERROR
    assert finding.fixes == ()


def test_unrelated_terminal_guards_preserve_a_two_arm_dispatch_suffix() -> None:
    guards = "".join(f"    if value == {number}:\n        return 'guard'\n" for number in range(128))
    source = (
        "def normalize(value):\n" + guards + "    if isinstance(value, str):\n        return 'text'\n"
        "    if isinstance(value, bytes):\n        return 'binary'\n"
        "    return 'fallback'\n"
    )
    [finding] = _review_check(source)
    assert (finding.line, finding.col, finding.severity) == (len(guards.splitlines()) + 2, 5, Severity.ERROR)


@pytest.mark.parametrize(
    "prefix",
    ["isinstance(value, Unknown)", "isinstance(other, int)", "isinstance(value, (str, int))"],
    ids=["unsupported-type", "different-subject", "overlapping-types"],
)
def test_rejected_dispatch_prefix_preserves_its_valid_tail(prefix: str) -> None:
    source = f"""from vendor import Unknown
def normalize(value, other):
    if {prefix}:
        return 'prefix'
    if isinstance(value, str):
        return 'text'
    if isinstance(value, bytes):
        return 'binary'
    return 'fallback'
"""
    findings = _review_check(source)
    assert [(item.line, item.col, item.severity) for item in findings] == [(5, 5, Severity.ERROR)]


def test_native_only_mixed_tail_retains_the_upstream_ladder_anchor() -> None:
    source = """def normalize(value):
    if isinstance(value, str):
        return 'text'
    if isinstance(value, bytes):
        consume(value)
    elif isinstance(value, int):
        consume(value)
    else:
        if isinstance(value, float):
            return 'float'
        elif isinstance(value, complex):
            return 'complex'
    return 'fallback'
"""
    findings = _review_check(source)
    assert [(item.line, item.col, item.severity) for item in findings] == [(4, 5, Severity.ERROR)]


@pytest.mark.parametrize(
    ("preamble", "first", "second"),
    [
        ("import builtins", "builtins.str", "builtins.bytes"),
        ("import builtins as native", "native.str", "native.bytes"),
        ("from builtins import str as Text, bytes as Binary", "Text", "Binary"),
        ("from builtins import str as int, bytes", "int", "bytes"),
        ("import builtins as native", "(native.str, native.bytes)", "native.int"),
        ("import builtins as native", "native.str | native.bytes", "native.int"),
    ],
)
def test_dispatch_accepts_proven_builtin_imports(preamble: str, first: str, second: str) -> None:
    source = f"""{preamble}
def normalize(value):
    if isinstance(value, {first}): return 'first'
    elif isinstance(value, {second}): return 'second'
    return 'other'
"""
    [finding] = check_source([PreferMatchTypeDispatch()], _REVIEW_PATH, source)
    assert finding.severity is Severity.ERROR
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "mutation",
    [
        "native.str = (str, bytes)",
        "del native.str",
        "setattr(native, 'str', (str, bytes))",
        "delattr(native, 'str')",
        "setattr(native, field, object)",
        "native.__dict__['str'] = (str, bytes)",
        "vars(native)['str'] = (str, bytes)",
        "native.isinstance = custom_check",
        "setattr(native, 'isinstance', custom_check)",
        "native = object()",
    ],
)
def test_builtin_import_dispatch_requires_stable_namespace(mutation: str) -> None:
    source = f"""import builtins as native
{mutation}
def normalize(value):
    if isinstance(value, native.str): return 'text'
    elif isinstance(value, native.bytes): return 'bytes'
    return 'other'
"""
    assert _review_check(source) == []


@pytest.mark.parametrize("symbol", ["PyCF_ONLY_AST", "PyCF_OPTIMIZED_AST", "MissingType", "walk"])
def test_stdlib_ast_reference_requires_an_exported_class(symbol: str) -> None:
    source = f"""import ast
def normalize(value):
    if isinstance(value, ast.{symbol}): return 'first'
    elif isinstance(value, ast.Name): return 'name'
    return 'other'
"""
    assert _review_check(source) == []


@pytest.mark.parametrize(
    ("first", "second"),
    [("expr", "stmt"), ("NodeVisitor", "NodeTransformer"), ("Name", "Attribute")],
)
def test_known_stdlib_ast_classes_remain_eligible(first: str, second: str) -> None:
    source = f"""import ast as syntax
def normalize(value):
    if isinstance(value, syntax.{first}): return 'first'
    elif isinstance(value, syntax.{second}): return 'second'
    return 'other'
"""
    [finding] = _review_check(source)
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "mutation",
    ["setattr(syntax, 'Name', (str, bytes))", "delattr(syntax, 'Name')", "setattr(syntax, field, object)"],
)
def test_ast_attribute_mutators_invalidate_class_identity(mutation: str) -> None:
    source = f"""import ast as syntax
{mutation}
def normalize(value):
    if isinstance(value, syntax.Name): return 'name'
    elif isinstance(value, syntax.Attribute): return 'attribute'
    return 'other'
"""
    assert _review_check(source) == []


@pytest.mark.parametrize("base", ["Enum", "IntEnum", "StrEnum", "BaseModel"])
def test_model_review_requires_proven_ancestor_import_identity(base: str) -> None:
    module = "pydantic" if base == "BaseModel" else "enum"
    source = f"""from {module} import {base}
{base} = object
class Kind({base}): pass
def normalize(value):
    if isinstance(value, Kind): return 'kind'
    elif isinstance(value, str): return 'text'
    return 'other'
"""
    assert _review_check(source) == []


def test_model_review_excludes_inherited_factory_metaclass() -> None:
    source = """from enum import Enum, EnumType
class Factory(EnumType):
    def __new__(mcls, name, bases, namespace):
        if name == 'Child': return (str, bytes)
        return super().__new__(mcls, name, bases, namespace)
class Parent(Enum, metaclass=Factory): pass
class Child(Parent): pass
def normalize(value):
    if isinstance(value, Child): return 'text'
    elif isinstance(value, int): return 'number'
    return 'other'
def replacement(value):
    match value:
        case Child(): return 'text'
        case int(): return 'number'
    return 'other'
assert normalize('value') == 'text'
try:
    replacement('value')
except TypeError:
    pass
else:
    raise AssertionError('An inherited factory metaclass can replace its class with a runtime tuple')
"""
    exec(  # ruff: ignore[exec] -- execute the authored runtime-contract proof without external inputs.
        compile(  # sarj-noqa: SARJ557 -- Compile reviewed fixtures to validate compiler behavior and transformation equivalence.
            source, "<reviewed-enum-metaclass-example>", "exec"
        ),
        {},
    )
    assert _review_check(source) == []


def test_model_review_preserves_stable_inheritance_and_nominal_mixins() -> None:
    source = """from pydantic import BaseModel
class Mixin: pass
class Parent(BaseModel): pass
class Child(Parent, Mixin): pass
def normalize(value):
    if isinstance(value, Child): return 'model'
    elif isinstance(value, str): return 'text'
    return 'other'
"""
    [finding] = check_source([PreferMatchTypeDispatch()], _REVIEW_PATH, source)
    assert finding.severity is Severity.ERROR
    assert finding.fixes == ()


def test_builtin_import_dispatch_respects_exact_suppression() -> None:
    source = """import builtins as native
def normalize(value):
    if isinstance(value, native.str):  # sarj-noqa: SARJ080 — legacy adapter boundary
        return 'text'
    elif isinstance(value, native.bytes):
        return 'bytes'
    return 'other'
"""
    assert check_source([PreferMatchTypeDispatch()], _REVIEW_PATH, source) == []


def test_native_owned_sequence_retains_one_error_before_independent_model_dispatch() -> None:
    declarations = "".join(f"class Type{index}: pass\n" for index in range(64))
    branches = "".join(f"    if isinstance(value, Type{index}): return {index}\n" for index in range(64))
    source = (
        "from enum import Enum\n"
        + declarations
        + "class Kind(Enum): ITEM = 1\n"
        + "def normalize(value):\n"
        + branches
        + "    return 'other'\n"
        + "def describe(value):\n"
        + "    if isinstance(value, Kind): return 'kind'\n"
        + "    elif isinstance(value, str): return 'text'\n"
        + "    return 'other'\n"
    )
    findings = check_source([PreferMatchTypeDispatch()], _REVIEW_PATH, source)
    assert [finding.severity for finding in findings] == [Severity.ERROR, Severity.ERROR]
    assert all(finding.fixes == () for finding in findings)


_SINGLE_MODEL_HEADER = "from pydantic import BaseModel\nclass Session(BaseModel):\n    allowed: bool\n"

_SINGLE_MODEL_CASES = tuple(
    EvaluationCase(
        case_id,
        Language.PYTHON,
        ("# @generated\n" if case_id == "generated" else "") + _SINGLE_MODEL_HEADER + source,
        expected,
    )
    for case_id, source, expected in (
        (
            "nested-authorization",
            "def authorize(subject):\n    if isinstance(subject, Session):\n        if not subject.allowed:\n            raise PermissionError\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "fallback",
            "def authorize(subject):\n    if isinstance(subject, Session):\n        return subject.allowed\n    else:\n        return False\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "nested-dependency",
            "def require_scope():\n    def dependency(subject):\n        if isinstance(subject, Session):\n            check(subject.allowed)\n        elif isinstance(subject, str):\n            check(subject)\n    return dependency\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "predicate",
            "def is_session(subject):\n    return isinstance(subject, Session)\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "assertion",
            "def authorize(subject):\n    assert isinstance(subject, Session)\n    check(subject.allowed)\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "negated-validation",
            "def authorize(subject):\n    if not isinstance(subject, Session):\n        raise TypeError\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "compound-guard",
            "def authorize(subject, enabled):\n    if isinstance(subject, Session) and enabled:\n        check(subject.allowed)\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "attribute-subject",
            "def authorize(request):\n    if isinstance(request.subject, Session):\n        check(request.subject.allowed)\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "conditional-expression",
            "def authorize(subject):\n    return subject.allowed if isinstance(subject, Session) else False\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "shadowed-isinstance",
            "def authorize(subject, isinstance):\n    if isinstance(subject, Session):\n        check(subject.allowed)\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "runtime-type-group",
            "Session = (str, bytes)\ndef authorize(subject):\n    if isinstance(subject, Session):\n        check(subject)\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "class-pattern",
            "def authorize(subject):\n    match subject:\n        case Session():\n            if not subject.allowed:\n                raise PermissionError\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "generated",
            "def authorize(subject):\n    if isinstance(subject, Session):\n        check(subject.allowed)\n",
            ExpectedOutcome.NO_MATCH,
        ),
        ("malformed", "def authorize(subject):\n    if\n", ExpectedOutcome.NO_MATCH),
    )
)


@pytest.mark.parametrize("case", _SINGLE_MODEL_CASES, ids=tuple(case.case_id for case in _SINGLE_MODEL_CASES))
def test_single_model_dispatch_cases(case: EvaluationCase) -> None:
    findings = _review_check(case.source)
    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)
    assert len(findings) <= 1
    assert all(finding.severity is Severity.ERROR and finding.fixes == () for finding in findings)


@pytest.mark.parametrize(
    ("suppression", "minimum", "expected"),
    [
        ("", "3.14", 1),
        ("  # sarj-noqa: SARJ080 -- preserve this adapter's instance check", "3.14", 0),
        ("  # sarj-noqa: SARJ453 -- unrelated rule", "3.14", 1),
        ("", "3.9", 0),
    ],
    ids=["blocking-imported-model", "exact-suppression", "unrelated-suppression", "pre-match-python"],
)
def test_imported_single_model_dispatch_cli(
    tmp_path: Path, capsys: CaptureFixture[str], suppression: str, minimum: str, expected: int
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">={minimum}"\n'
    )
    (tmp_path / "models.py").write_text(_SINGLE_MODEL_HEADER)
    path = tmp_path / "authorization.py"
    path.write_text(
        "from models import Session as AuthenticatedSession\n"
        "def authorize(subject):\n"
        f"    if isinstance(subject, AuthenticatedSession):{suppression}\n"
        "        if not subject.allowed:\n            raise PermissionError\n"
        "    elif isinstance(subject, str):\n        raise PermissionError\n"
    )

    assert main(["check", "--rule", "prefer-match-type-dispatch", str(path)]) == expected
    output = capsys.readouterr()
    assert not output.err
    assert output.out.count("SARJ080") == expected


_REUSE_CONSTRUCTION_CASES = tuple(
    EvaluationCase(case_id, Language.PYTHON, source, expected)
    for case_id, source, expected in (
        (
            "simple",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "install-after-construction",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n        install(ready)\n    return ready\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "work-after-reuse",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n        observe(ready)\n    else:\n        ready = Handler()\n        install(ready)\n    return ready\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "non-capitalized-class",
            "class handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, handler):\n        ready = candidate\n    else:\n        ready = handler()\n    return ready\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "typed-normalizer",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate: object, token=None) -> Handler:\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "match-args-not-read",
            "class Handler:\n    __match_args__ = 7\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "different-target",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        other = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "different-constructed-class",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\nclass Other: pass\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Other()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "before-reuse-effect",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        observe(candidate)\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "before-construction-effect",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        prepare()\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "later-output-reassignment",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n        ready = object()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "nested-constructor-call-argument",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler(make_token())\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "class-attribute-mutation",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\nHandler.status = True\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "class-setattr-mutation",
            'class Handler:\n    def __init__(self, token=None):\n        self.token = token\nsetattr(Handler, "status", True)\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n',
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "class-escaped",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\nregister_type(Handler)\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "class-dict-exposed",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\nattributes = Handler.__dict__\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "elif-in-established-ladder",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate):\n    if isinstance(candidate, bytes):\n        return candidate\n    elif isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "pydantic-existing-error",
            "from pydantic import BaseModel\nclass Handler(BaseModel): pass\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "enum-existing-error",
            "from enum import Enum\nclass Handler(Enum): ITEM = 1\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "already-match",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate):\n    match candidate:\n        case Handler():\n            ready = candidate\n        case _:\n            ready = Handler()\n            install(ready)\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "exact-suppression",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):  # sarj-noqa: SARJ080 -- preserve this normalization boundary.\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "unrelated-suppression",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    if isinstance(candidate, Handler):  # sarj-noqa: SARJ453 -- unrelated rule.\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "global-output-target",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\ndef normalize(candidate, token=None):\n    global ready\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n    return ready\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "classbody-normalization",
            "class Handler:\n    def __init__(self, token=None):\n        self.token = token\nclass Settings:\n    if isinstance(candidate, Handler):\n        ready = candidate\n    else:\n        ready = Handler()\n",
            ExpectedOutcome.NO_MATCH,
        ),
    )
)
_REUSE_CONSTRUCTION_ERROR_CASES = frozenset({"elif-in-established-ladder"})


@pytest.mark.parametrize(
    "case", _REUSE_CONSTRUCTION_CASES, ids=tuple(case.case_id for case in _REUSE_CONSTRUCTION_CASES)
)
def test_reuse_or_construction_normalization_cases(case: EvaluationCase) -> None:
    findings = [
        finding
        for finding in check_source([PreferMatchTypeDispatch()], Path("app/normalization.py"), case.source)
        if _SINGLE_CHECK not in finding.message
    ]
    expected_count = 1 if case.expected is ExpectedOutcome.MATCH else 0
    assert len(findings) == expected_count
    expected_severity = Severity.ERROR if case.case_id in _REUSE_CONSTRUCTION_ERROR_CASES else Severity.WARNING
    assert all(finding.severity is expected_severity and finding.fixes == () for finding in findings)


@pytest.mark.parametrize(("minimum", "warning_count"), [("3.9", 0), ("3.10", 1), ("3.14", 1)])
def test_normalization_warning_respects_python_target_and_keeps_cli_success(
    tmp_path: Path, capsys: CaptureFixture[str], minimum: str, warning_count: int
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "normalization-fixture"\nversion = "0.0.0"\nrequires-python = ">={minimum}"\n'
    )
    path = tmp_path / "normalization.py"
    source = next(case.source for case in _REUSE_CONSTRUCTION_CASES if case.case_id == "install-after-construction")
    path.write_text(source)

    assert main(["check", "--rule", "prefer-match-type-dispatch", str(path)]) == 0
    output = capsys.readouterr()
    assert not output.err
    assert output.out.count("SARJ080") == warning_count
    assert output.out.count("warning:") == warning_count


def test_normalization_native_entry_rejects_invalid_source() -> None:
    with pytest.raises(ValueError, match="could not be parsed"):
        check_source([PreferMatchTypeDispatch()], Path("app/normalization.py"), "def normalize(candidate):\n    if\n")


@pytest.mark.parametrize(
    "guard",
    ["node.id == 'x'", "node.id == 'x' and ready"],
)
def test_guarded_ast_dispatch_requires_manual_match_conversion(guard: str) -> None:
    source = f"import ast\ndef inspect(node, ready):\n    if isinstance(node, ast.Name) and {guard}:\n        return 1\n    elif isinstance(node, ast.Attribute) and node.attr == 'x':\n        return 2\n    return None\n"
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert "guards" in findings[0].message
    assert fix_source(Path("app/parser.py"), source, rule_ids=["prefer-match-type-dispatch"]) == source


@pytest.mark.parametrize(
    "condition",
    [
        "isinstance(node, ast.Name) and (node := other)",
        "ready and isinstance(node, ast.Name)",
        "isinstance(node, Imported) and ready",
    ],
)
def test_effectful_reordered_and_unproven_guarded_dispatch_remains(condition: str) -> None:
    source = f"import ast\nfrom external import Imported\ndef inspect(node, ready, other):\n    if {condition}:\n        return 1\n    elif isinstance(node, ast.Attribute) and node.attr == 'x':\n        return 2\n    return None\n"
    assert _check(source) == []


def test_guarded_ast_siblings_inside_parent_walk_require_match() -> None:
    source = "import ast\ndef owner(current, parent):\n    while parent is not None:\n        if isinstance(parent, ast.Lambda | ast.ListComp):\n            return current\n        if isinstance(parent, ast.arg) and current is parent.annotation:\n            return parent\n        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef) and current is parent.returns:\n            return parent\n        parent = None\n    return current\n"
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR
    assert finding.line == 4
    assert fix_source(Path("app/parser.py"), source, rule_ids=["prefer-match-type-dispatch"]) == source


_STABLE_LOCAL = "import ast\ndef inspect(node, ready):\n"


@pytest.mark.parametrize(
    "body",
    [
        "    if isinstance(node, ast.Name) and ready():\n        return 1\n    elif isinstance(node, ast.Attribute):\n        return 2\n    return None\n",
        "    if isinstance(node, ast.Name):\n        return node.id\n    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):\n        return node.attr\n    return None\n",
        "    if isinstance(node, ast.arg):\n        return node.arg\n    if isinstance(node, ast.Name):\n        if ready(node):\n            return node.id\n    return None\n",
        "    if isinstance(node, ast.Name) and node.id == 'x':\n        return 1\n    if isinstance(node, ast.Name) and ready(node):\n        return 2\n    return None\n",
        "    for child in ast.walk(node):\n        if isinstance(child, ast.Lambda):\n            continue\n        if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):\n            yield child\n",
    ],
    ids=["call-guard", "nested-field-guard", "terminating-prefix-final-arm", "repeated-guarded-type", "loop-filter"],
)
def test_stable_local_dispatch_with_calls_or_fallthrough_warns(body: str) -> None:
    source = _STABLE_LOCAL + body
    [finding] = _check(source)
    assert finding.severity is Severity.WARNING
    assert fix_source(Path("app/parser.py"), source, rule_ids=["prefer-match-type-dispatch"]) == source


@pytest.mark.parametrize(
    "source",
    [
        "import ast\ndef inspect(ready):\n    global node\n    if isinstance(node, ast.Name) and ready():\n        return 1\n    if isinstance(node, ast.Attribute):\n        return 2\n",
        "import ast\nif isinstance(node, ast.Name) and ready():\n    x = 1\nelif isinstance(node, ast.Attribute):\n    x = 2\n",
        "import ast\ndef inspect(node):\n    def reset():\n        nonlocal node\n        node = None\n        return True\n    if isinstance(node, ast.Name) and reset():\n        return 1\n    if isinstance(node, ast.Attribute):\n        return 2\n",
        "import ast\ndef inspect(node):\n    if isinstance(node, ast.Name):\n        return 1\n    if isinstance(node, ast.Name) and ready(node):\n        return 2\n",
        "import ast\ndef inspect(node):\n    if isinstance(node, ast.Name):\n        log(node)\n    if isinstance(node, ast.Attribute) and ready(node):\n        return 2\n",
        "import ast\ndef inspect(a, b):\n    if isinstance(a, ast.Name) and ready(a):\n        return 1\n    if isinstance(b, ast.Name):\n        return 2\n",
        "import ast\ndef inspect(node, ast):\n    if isinstance(node, ast.Name) and ready(node):\n        return 1\n    if isinstance(node, ast.Attribute):\n        return 2\n",
        "import ast\ndef inspect(node):\n    if isinstance(node, ast.Name) and ready(node):\n        return 1\n    return 0\n",
    ],
    ids=[
        "global",
        "module",
        "nonlocal",
        "dead-unguarded-repeat",
        "nonterminating-prefix",
        "two-subjects",
        "shadowed-ast",
        "single-arm",
    ],
)
def test_unstable_or_non_dispatch_sequences_remain(source: str) -> None:
    assert _check(source) == []


_CALL_GUARD_ORIGINAL = """import ast
def original(node, seen):
    if isinstance(node, ast.Lambda):
        return 'lambda'
    if isinstance(node, ast.Attribute) and seen(node) and isinstance(node.value, ast.Name):
        return node.attr
    if isinstance(node, ast.Attribute) and seen(node):
        seen(node.value)
    return 'fallback'
"""
_CALL_GUARD_MATCH = """import ast
def converted(node, seen):
    match node:
        case ast.Lambda():
            return 'lambda'
        case ast.Attribute() if seen(node) and isinstance(node.value, ast.Name):
            return node.attr
        case ast.Attribute() if seen(node):
            seen(node.value)
        case _:
            pass
    return 'fallback'
"""


type _Dispatch = Callable[[ast.expr, Callable[[ast.AST], bool]], object]


class _GuardLog:
    def __init__(self) -> None:
        self.names: list[str] = []

    def __call__(self, item: ast.AST) -> bool:
        self.names.append(type(item).__name__)
        return True


def _compiled(fixture: str, name: str) -> _Dispatch:
    namespace: dict[str, _Dispatch] = {}
    exec(  # ruff: ignore[exec] -- execute reviewed equivalence fixtures without external inputs.
        compile(  # sarj-noqa: SARJ557 -- Compile reviewed fixtures to validate transformation equivalence.
            fixture, "<reviewed-example>", "exec"
        ),
        namespace,
    )
    return namespace[name]


@pytest.mark.parametrize("source", ["lambda: 0", "a.b", "a().b", "a", "f(x)"])
def test_call_guard_match_preserves_results_and_guard_calls(source: str) -> None:
    assert len(_check(_CALL_GUARD_ORIGINAL)) == 1
    node = ast.parse(source, mode="eval").body
    original_log, converted_log = _GuardLog(), _GuardLog()
    assert _compiled(_CALL_GUARD_ORIGINAL, "original")(node, original_log) == _compiled(_CALL_GUARD_MATCH, "converted")(
        node, converted_log
    )
    assert original_log.names == converted_log.names


def test_none_arm_joins_stable_local_type_dispatch() -> None:
    source = "import ast\ndef inspect(node, ready):\n    if node is None:\n        return 0\n    if isinstance(node, ast.Name) and ready(node):\n        return 1\n    if isinstance(node, ast.Attribute):\n        return 2\n    return 3\n"
    [finding] = _check(source)
    assert (finding.line, finding.severity) == (3, Severity.WARNING)


@pytest.mark.parametrize(
    "source",
    [
        "import ast\ndef inspect(node, ready):\n    if node is None:\n        return 0\n    if isinstance(node, ast.Name) and ready(node):\n        return 1\n    return 3\n",
        "def inspect(value, ready):\n    if value is None:\n        return 0\n    if isinstance(value, str) and ready(value):\n        return 1\n    if isinstance(value, bytes):\n        return 2\n    return 3\n",
    ],
    ids=["single-class-arm", "builtin-only"],
)
def test_none_arm_requires_identity_and_class_dispatch(source: str) -> None:
    assert _check(source) == []


def test_none_prefix_keeps_single_existing_ladder_finding() -> None:
    source = "import ast\ndef inspect(node):\n    if node is None:\n        return 0\n    elif isinstance(node, ast.Name):\n        return 1\n    elif isinstance(node, ast.Attribute):\n        return 2\n    return 3\n"
    [finding] = _check(source)
    assert (finding.line, finding.severity) == (5, Severity.ERROR)


def test_equality_none_is_not_a_none_pattern_arm() -> None:
    source = "import ast\ndef inspect(node, ready):\n    if node == None:\n        return 0\n    if isinstance(node, ast.Name) and ready(node):\n        return 1\n    if isinstance(node, ast.Attribute):\n        return 2\n    return 3\n"
    assert [finding.line for finding in _check(source)] == [5]


def test_guarded_run_ending_in_reported_elif_ladder_has_one_finding() -> None:
    source = "import ast\ndef f(x, p):\n    if isinstance(x, ast.Name) and p(x):\n        return 1\n    if isinstance(x, ast.Call):\n        a = 1\n    elif isinstance(x, ast.Attribute):\n        a = 2\n    return a\n"
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("source", "line", "subject"),
    [
        (
            (
                "from app.models import HttpReadFailure, TransportReadFailure\n"
                "def retry(self):\n"
                "    if isinstance(self.failure, TransportReadFailure):\n        return True\n"
                "    if isinstance(self.failure, HttpReadFailure):\n        return self.failure.retryable\n"
                "    return False\n"
            ),
            3,
            "self.failure",
        ),
        (
            (
                "from pydantic import BaseModel\n"
                "class LookupIssue(BaseModel):\n    pass\n"
                "class VerificationDeadline(BaseModel):\n    pass\n"
                "class VerificationSuccess(BaseModel):\n    pass\n"
                "def classify(detail):\n"
                "    if isinstance(detail, LookupIssue | VerificationDeadline):\n        kind = 'failed'\n"
                "    elif isinstance(detail, VerificationSuccess):\n        kind = 'passed'\n"
                "    else:\n        kind = 'unknown'\n"
                "    return kind\n"
            ),
            9,
            "detail",
        ),
        (
            (
                "import httpx\n"
                "class UnexpectedStatus(Exception):\n    pass\n"
                "def status(exc):\n"
                "    if isinstance(exc, UnexpectedStatus):\n        return exc.status_code\n"
                "    if isinstance(exc, httpx.HTTPStatusError):\n        return exc.response.status_code\n"
                "    return None\n"
            ),
            5,
            "exc",
        ),
    ],
    ids=["attribute-subject", "model-union", "imported-exception"],
)
def test_flags_multi_arm_statement_type_dispatch_as_error(source: str, line: int, subject: str) -> None:
    [finding] = _check_all(source)
    assert (finding.line, finding.col, finding.severity) == (line, 5, Severity.ERROR)
    assert finding.message == (
        f"Use match/case class patterns for this isinstance dispatch on '{subject}'; "
        "keep other conditions as case guards, and end with `case _` for a fallback or "
        "assert_never for a closed union."
    )


@pytest.mark.parametrize(
    "body",
    [
        (
            "    if isinstance(e, ValueError) and cond:\n        return 1\n"
            "    if isinstance(e, RequestError):\n        return 2\n"
            "    if isinstance(e, ResponseError):\n        return 3\n"
        ),
        (
            "    if isinstance(e, ValueError):\n        return 1\n"
            "    elif cond:\n        return 2\n"
            "    elif isinstance(e, RequestError):\n        return 3\n"
        ),
    ],
    ids=["guarded-first-arm", "unrelated-second-arm"],
)
def test_warns_when_an_initial_class_test_is_guarded_or_missing(body: str) -> None:
    source = f"from pkg import RequestError, ResponseError\ndef classify(e, cond):\n{body}"
    [finding] = _check_all(source)
    assert (finding.line, finding.col, finding.severity) == (3, 5, Severity.WARNING)
    assert _SINGLE_CHECK in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "    ready = isinstance(session, Adapter) and session.ready\n    return isinstance(session, Adapter) and ready\n",
        "    if isinstance(session.tts, Adapter):\n        index = session.tts.index\n    elif session.tts is None:\n        index = None\n",
        "    a = session if isinstance(session, (Adapter, Other)) else None\n    b = 1 if isinstance(session, Other) else 2\n",
        "    value: object = 1 if not isinstance(session, Adapter) else 2\n    other = session.x if isinstance(session, Other) else 3\n",
        "    if session is None or isinstance(session, Adapter) or isinstance(session, Other):\n        return 1\n",
        "    if isinstance(session, mod.Thing) and session.ready:\n        return 1\n    if isinstance(session, Adapter):\n        return 2\n",
        "    if session is None:\n        return 0\n    elif isinstance(session, Local):\n        return 1\n    return 2\n",
    ],
    ids=[
        "return-conjunct",
        "attribute-subject",
        "ternary-tuple",
        "negated-ternary",
        "none-or",
        "module-class",
        "elif",
    ],
)
def test_flags_single_statement_type_check_as_warning(body: str) -> None:
    source = f"from pkg import Adapter, Other, mod\nclass Local:\n    pass\ndef f(session):\n{body}"
    [finding] = _check_all(source)
    assert finding.severity == Severity.WARNING
    assert _SINGLE_CHECK in finding.message


def test_terminating_checks_on_different_subjects_are_not_dispatch() -> None:
    source = "def parse(first, second):\n    if isinstance(first, list):\n        return 1\n    if isinstance(second, dict):\n        return 2\n"
    assert _check_all(source) == []


@pytest.mark.parametrize(
    "body",
    [
        "    if not isinstance(value, Adapter):\n        raise TypeError(value)\n",
        "    assert isinstance(value, Adapter)\n",
        "    return [item for item in value if isinstance(item, Adapter)]\n",
        "    return any(isinstance(item, Adapter) for item in value)\n",
        "    return isinstance(value, Adapter)\n",
        "    return call(1 if isinstance(value, Adapter) else 2)\n",
        "    while isinstance(value, Adapter):\n        value = value.parent\n",
        "    if value.ready and isinstance(value, Adapter):\n        return 1\n",
        "    if isinstance(load(value), Adapter):\n        return 1\n",
        "    if isinstance(value, Mapping):\n        return 1\n",
        "    if isinstance(value, TYPE_GROUP):\n        return 1\n",
        "    if isinstance(value, kind):\n        return 1\n",
        "    if isinstance(value, Adapter) or value.ready:\n        return 1\n",
        "    if isinstance(value, Adapter):\n        consume(value)\n",
        "    if isinstance(value, Adapter) and value.ready:\n        return 1\n    return 2\n",
        "    if value is None or isinstance(value, Adapter):\n        return 1\n",
        "    if isinstance(value, list):\n        return 1\n    if not isinstance(value, dict):\n        return 2\n",
        "    return value.x if isinstance(value, Adapter) else None\n",
        "    return isinstance(value, str) and bool(PATTERN.match(value))\n",
        "    a = value.x if isinstance(value, Adapter) else None\n    return a\n",
        "    a = value.x if isinstance(value, Adapter) else None\n    b = kind.y if isinstance(kind, Adapter) else None\n",
        "    if not isinstance(value, Exception):\n        a = 1\n    else:\n        a = 2\n    return a\n",
        "    if isinstance(value, Adapter):\n        return 1\n    else:\n        return 2\n",
        "    if isinstance(value, Adapter):\n        return 1\n    elif value.ready:\n        return 2\n",
    ],
    ids=[
        "negated-guard",
        "assert",
        "comprehension",
        "any",
        "bare-predicate",
        "nested-ternary",
        "while",
        "non-leading-conjunct",
        "call-subject",
        "typing-alias",
        "constant-tuple",
        "variable-type",
        "foreign-disjunct",
        "single-guard",
        "guarded-fallthrough",
        "none-or-single-class",
        "positive-then-negated",
        "single-ternary",
        "single-conjunct",
        "ternary-then-plain",
        "ternaries-on-different-subjects",
        "negated-else",
        "single-else",
        "elif-on-other-condition",
    ],
)
def test_allows_type_checks_without_clean_match_statement(body: str) -> None:
    source = f"from typing import Mapping\nfrom pkg import Adapter, TYPE_GROUP\ndef f(value, kind, call, load):\n{body}"
    assert _check_all(source) == []


def test_terminating_same_subject_sequence_reports_first_check_once() -> None:
    source = "from pkg import A, B\ndef f(value):\n    if isinstance(value, A):\n        return 1\n    if isinstance(value, B):\n        return 2\n    if isinstance(value, A):\n        consume(value)\n"
    assert [finding.line for finding in _check_all(source)] == [3]


def test_nonterminating_same_subject_checks_are_not_dispatch() -> None:
    source = "from pkg import A, B\ndef f(value):\n    if isinstance(value, A):\n        consume(value)\n    if isinstance(value, B):\n        consume(value)\n"
    assert _check_all(source) == []


def test_consecutive_same_subject_values_report_first_once() -> None:
    source = "from pkg import A\ndef f(value):\n    a = value.x if isinstance(value, A) else None\n    b = value.y if isinstance(value, A) else None\n    c = value.z if isinstance(value, A) else None\n"
    assert [finding.line for finding in _check_all(source)] == [3]


_OPTIONAL_MATCH = """\
class Speaker:
    pass
def restore(state):
    match state.target:
        case Speaker() as speaker if state.prompt is not None:
            speaker.prompt = state.prompt
"""
_PASS_ARM = "        case _:\n            pass\n"


@pytest.mark.parametrize("fallback", ["", _PASS_ARM], ids=["implicit-fallback", "wildcard-pass"])
def test_single_class_optional_update_is_one_manual_warning(fallback: str) -> None:
    source = _OPTIONAL_MATCH + fallback
    path = Path("app/playback.py")
    [finding] = check_source([PreferMatchTypeDispatch(), PreferMatchNoneCheck()], path, source)
    assert (finding.line, finding.code, finding.severity) == (4, "SARJ080", Severity.WARNING)
    assert "isinstance first" in finding.message
    assert fix_source(path, source, rule_ids=["prefer-match-type-dispatch"]) == source


@pytest.mark.parametrize("read", ["(prompt := state.prompt)", "state.prompt", "known_prompt"])
def test_single_optional_if_stays_clear_of_both_rules(read: str) -> None:
    source = (
        "class Speaker:\n    pass\ndef restore(state, known_prompt):\n"
        f"    if isinstance(state.target, Speaker) and {read} is not None:\n"
        "        use(state.target)\n"
    )
    assert check_source([PreferMatchTypeDispatch(), PreferMatchNoneCheck()], Path("app/playback.py"), source) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("state.target:", "resolve(state):"),
        ("Speaker()", "Speaker(prompt=value)"),
        ("Speaker()", "Speaker() | Other()"),
        ("state.prompt is not None", "state.prompt"),
        ("state.prompt is not None", "state.prompt != None"),
        ("state.prompt is not None", "state.prompt is not None and state.ready"),
        ("state.prompt is not None", "fetch(state) is not None"),
        ("speaker.prompt = state.prompt", "speaker.prompt = state.fallback"),
        ("speaker.prompt = state.prompt", "reset(state)\n            speaker.prompt = state.prompt"),
        ("speaker.prompt = state.prompt", "consume(lambda: state.prompt)"),
        ("            pass", "            recover(state)"),
        ("case _:", "case _ if state.ready:"),
        ("case _:", "case Other():"),
        ("def restore(state):", "def restore(state, isinstance):"),
    ],
)
def test_optional_match_excludes_structural_dispatch_and_effects(old: str, new: str) -> None:
    source = (_OPTIONAL_MATCH + _PASS_ARM).replace(old, new)
    assert _check_all(source) == []


@pytest.mark.parametrize("after", ["    return speaker\n", "    return locals()\n"])
def test_optional_class_capture_cannot_escape_the_guard(after: str) -> None:
    assert _check_all(_OPTIONAL_MATCH + after) == []


def test_plain_class_optional_match_without_capture() -> None:
    source = _OPTIONAL_MATCH.replace(" as speaker", "").replace("speaker.prompt = state.prompt", "emit(state.prompt)")
    [finding] = _check_all(source)
    assert finding.severity == Severity.WARNING


@pytest.mark.parametrize(
    "condition_and_body",
    [
        "and (prompt := state.prompt):\n        use(prompt)\n    elif state.target is None:\n        fallback()",
        "and (prompt := state.prompt) is not None:\n        use(prompt)\n    elif state.target is None:\n        fallback()",
        "and (prompt := state.prompt) is not None:\n        use(prompt)\n    elif isinstance(state.target, int):\n        fallback()",
    ],
    ids=["truthiness-drops-empty-values", "meaningful-fallback", "second-class-arm"],
)
def test_single_presence_exception_requires_identity_and_one_action(condition_and_body: str) -> None:
    source = f"class Speaker:\n    pass\ndef restore(state):\n    if isinstance(state.target, Speaker) {condition_and_body}\n"
    [finding] = _check_all(source)
    assert _SINGLE_CHECK in finding.message
