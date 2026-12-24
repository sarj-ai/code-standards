import ast
from itertools import pairwise
from textwrap import dedent
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_values
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._first_party import FirstPartyFacts


_SEQUENCE_LAUNCHERS = frozenset(
    {"subprocess.Popen", "subprocess.call", "subprocess.check_call", "subprocess.check_output", "subprocess.run"}
)
_VARIADIC_LAUNCHERS = frozenset({"asyncio.create_subprocess_exec"})
_PARAMETRIZE = "pytest.mark.parametrize"
_FILES: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "shop"\n',
    "shop/__init__.py": "NAME = 'shop'\n",
    "shop/main.py": "def start(region):\n    return region\n",
}
_BAD = """import subprocess
import sys

import pytest


@pytest.mark.parametrize("region", ["eu", "me"])
def test_starts_in_each_region(region):
    started = subprocess.run([sys.executable, "-c", "import shop.main"], env={"REGION": region})
    assert started.returncode == 0
"""
_GOOD = """import subprocess
import sys

_START_IN_EACH_REGION = "import shop.main; [shop.main.start(region) for region in ('eu', 'me')]"


def test_starts_in_each_region():
    started = subprocess.run([sys.executable, "-c", _START_IN_EACH_REGION])
    assert started.returncode == 0
"""


@final
class NoAppImportPerTestCase(Rule):
    id: str = "no-app-import-per-test-case"
    code: str = "SARJ803"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Start one interpreter for all cases instead of importing the application again for each parametrized case.",
        rationale=(
            "A fresh interpreter that imports the application takes seconds, and pytest pays that for every "
            "parameter. These tests are also the first to spike on a busy runner, so they fail unrelated changes."
        ),
        remediation=(
            "Import the application once and check every case in that process, or start it in a module-scoped fixture "
            "and assert on its report. Keep separate processes when each case needs import-time state, with a "
            "SARJ803 suppression naming that state."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reads only direct subprocess and asyncio launches of sys.executable inside the parametrized test.",
            "The program must be a string literal, a dedented literal or a module constant, or a literal -m module.",
            "Programs that import a module named by an argument, and launches hidden in helpers, are not reported.",
            "Launching a standalone script is not reported, because it does not import the application.",
            "A package counts as the application when it is importable from its distribution root or src directory.",
        ),
        examples={
            "import-per-case": RuleExample(
                title="Every region imports the application again",
                outcome=ExampleOutcome.MATCH,
                files={**_FILES, "tests/test_start.py": _BAD},
                focus_path="tests/test_start.py",
                expected_count=1,
                public=True,
            ),
            "one-import": RuleExample(
                title="One process checks every region",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_FILES, "tests/test_start.py": _GOOD},
                focus_path="tests/test_start.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not is_test_path(context.path)
            or context.generated
            or "executable" not in context.symbol_source
            or "parametrize" not in context.symbol_source
            or context.tree is None
        ):
            return []
        constants = _string_constants(context.tree)
        findings: list[Diagnostic] = []
        for test in collected_tests(context.tree.body):
            if not _runs_several_cases(test, context):
                continue
            for launch in walk_ast(test):
                if not isinstance(launch, ast.Call):
                    continue
                module = _application_import(launch, constants, context)
                if module is None or context.suppressions.is_suppressed(launch.lineno, self.code):
                    continue
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=launch.lineno,
                        col=launch.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message=(
                            f"`{test.name}` imports `{module}` in a new interpreter for every case; "
                            "import it once and check all cases in that process"
                        ),
                    )
                )
        return findings


def _runs_several_cases(test: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    for decorator in test.decorator_list:
        if (
            isinstance(decorator, ast.Call)
            and context.imports.resolved_qualified_name(decorator.func) == _PARAMETRIZE
            and len(decorator.args) > 1
        ):
            values = decorator.args[1]
            if not isinstance(values, ast.List | ast.Tuple | ast.Set) or len(values.elts) > 1:
                return True
    return False


def _application_import(launch: ast.Call, constants: Mapping[str, str], context: PythonFileContext) -> str | None:
    for option, value in pairwise(_arguments(launch, context)):
        if not isinstance(option, ast.Constant) or option.value not in {"-c", "-m"}:
            continue
        if (text := _text(value, constants)) is None:
            return None
        modules = [text] if option.value == "-m" else _imported_modules(text)
        return next((module for module in modules if _is_application_module(module, context)), None)
    return None


def _arguments(launch: ast.Call, context: PythonFileContext) -> Sequence[ast.expr]:
    launcher = context.imports.resolved_qualified_name(launch.func)
    if launcher in _VARIADIC_LAUNCHERS:
        arguments: Sequence[ast.expr] = launch.args
    elif launcher in _SEQUENCE_LAUNCHERS and launch.args and isinstance(launch.args[0], ast.List | ast.Tuple):
        arguments = launch.args[0].elts
    else:
        return ()
    if not arguments or context.imports.resolved_qualified_name(arguments[0]) != "sys.executable":
        return ()
    return arguments[1:]


def _is_application_module(module: str, context: PythonFileContext) -> bool:
    facts = context.session.first_party
    root = facts.project_root(context.path)
    if root is None:
        return False
    segments = tuple(module.split("."))
    return any(
        (import_path := _import_path(package.resolve(), facts)) and segments[: len(import_path)] == import_path
        for _, package in facts.first_party_packages(root)
    )


def _import_path(package: Path, facts: FirstPartyFacts) -> tuple[str, ...]:
    if (distribution := distribution_root(package, facts=facts)) is None:
        return ()
    parts = package.relative_to(distribution).parts
    return parts[1:] if len(parts) > 1 and parts[0] == "src" else parts


def _text(node: ast.expr, constants: Mapping[str, str]) -> str | None:
    match node:
        case ast.Constant(value=str(value)):
            return value
        case ast.Name(id=name):
            return constants.get(name)
        case ast.Call(args=[ast.Constant(value=str(value))], keywords=[]) if ast.unparse(node.func).endswith("dedent"):
            return value
        case _:
            return None


def _string_constants(tree: ast.Module) -> dict[str, str]:
    constants: dict[str, str] = {}
    for target, value in assigned_values(tree.body):
        if isinstance(target, ast.Name) and value is not None and (text := _text(value, {})) is not None:
            constants[target.id] = text
    return constants


def _imported_modules(program: str) -> list[str]:
    try:
        tree = ast.parse(dedent(program))
    except SyntaxError:
        return []
    modules: list[str] = []
    for node in walk_ast(tree):
        match node:
            case ast.Import(names=names):
                modules.extend(alias.name for alias in names)
            case ast.ImportFrom(module=str(module), level=0):
                modules.append(module)
            case _:
                pass
    return modules
