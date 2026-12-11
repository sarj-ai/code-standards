from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._statement_blocks import statement_blocks


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_RAW_ANNOTATIONS: Final = frozenset({"str", "str | None", "None | str", "int", "float", "Decimal"})
_NONE_VALIDATOR_NAME: Final = re.compile(r"^_?(?:validate|check|ensure|verify|assert)")
_SCRIPT_PATH: Final = re.compile(r"(?:^|/)(?:scripts?|tools|bin|release|benchmark)/")
_LOGGER_ROOTS: Final = frozenset({"logger", "log", "logging"})
_MESSAGE: Final = (
    "Return a refined witness type from this validator instead of discarding its result and passing the raw value on."
)
_BAD: Final = (
    "import re\n\n"
    "class OtpFormatError(ValueError):\n"
    "    pass\n\n"
    "def validate_otp_code(otp: str) -> bool:\n"
    '    if not re.fullmatch(r"\\d{6}", otp):\n'
    "        raise OtpFormatError(otp)\n"
    "    return True\n\n"
    "async def send_otp(client: object, passcode: str) -> None:\n"
    "    validate_otp_code(passcode)\n"
    "    await client.create_beneficiary_otp(otp=passcode)\n"
)
_GOOD: Final = (
    "import re\n"
    "from typing import NewType\n\n"
    'OtpCode = NewType("OtpCode", str)\n\n'
    "class OtpFormatError(ValueError):\n"
    "    pass\n\n"
    "def parse_otp_code(otp: str) -> OtpCode:\n"
    '    if not re.fullmatch(r"\\d{6}", otp):\n'
    "        raise OtpFormatError(otp)\n"
    "    return OtpCode(otp)\n\n"
    "async def send_otp(client: object, passcode: str) -> None:\n"
    "    otp = parse_otp_code(passcode)\n"
    "    await client.create_beneficiary_otp(otp=otp)\n"
)


@dataclass(frozen=True, slots=True)
class _ValidatorCatalog:
    module_functions: frozenset[tuple[str, str]]
    method_names: frozenset[str]


@dataclass(frozen=True, slots=True)
class _BlockAnalysis:
    context: PythonFileContext
    project: ProjectIndexSet
    catalog: _ValidatorCatalog
    local_validators: frozenset[str]


@final
class ValidatorReturnsWitness(ProjectRule):
    id = "validator-returns-witness"
    code = "SARJ798"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Return a refined witness type from a validator instead of discarding its result and passing the raw value on.",
        rationale=(
            "When a validator raises on invalid input and returns True or None, the fact that a value was validated "
            "exists only in statement order. Callers can pass the raw unvalidated value onward or bypass the check."
        ),
        remediation=(
            "Turn the validator into a parser returning a refined type (such as a NewType, constrained model, or value "
            "object) and pass that returned witness into downstream consumers."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Identifies first-party validators whose first non-self/cls parameter is annotated as bare str, "
                "str | None, int, float, or Decimal, that contain a raise statement, and either return literal True "
                "on every return path (-> bool) or are named validate_/check_/ensure_/verify_/assert* (-> None)."
            ),
            (
                "Reports expression-statement calls whose first positional argument expression is passed unchanged "
                "to a non-logger call in a later statement dominated by the validator call in the same block."
            ),
            (
                "Abstains on tests, generated files, script/tools/bin/release/benchmark paths, logger-only consumers, "
                "branch-local validators that do not dominate the consumer, and validators whose consumer does not "
                "depend on the refined format."
            ),
        ),
        examples={
            "discarded-validator-raw-forwarded": RuleExample(
                title="A true-or-raise validator is discarded and the raw string is passed onward",
                outcome=ExampleOutcome.MATCH,
                files={"app/otp.py": _BAD},
                focus_path="app/otp.py",
                expected_count=1,
                public=True,
            ),
            "parser-returns-witness": RuleExample(
                title="A parser returns a typed witness passed to the downstream client",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/otp.py": _GOOD},
                focus_path="app/otp.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        super().__init__()
        self._catalog_key: int | None = None
        self._catalog: _ValidatorCatalog | None = None

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if is_test_path(context.path) or is_test_support_path(context.path) or context.generated:
            return []
        if context.tree is None or _SCRIPT_PATH.search(PurePosixPath(str(context.path)).as_posix()):
            return []
        project = self.project_indexes or ProjectIndexSet.single(context.path, context.source)
        catalog = self._validator_catalog(project)
        local_validators = _local_validator_names(context.tree)
        if not catalog.module_functions and not catalog.method_names and not local_validators:
            return []
        analysis = _BlockAnalysis(context, project, catalog, local_validators)
        findings: list[Diagnostic] = []
        seen_lines: set[int] = set()
        for block in statement_blocks(context.tree):
            _check_block(block, analysis, findings, seen_lines)
        return sorted(findings, key=lambda finding: (finding.line, finding.col))

    def _validator_catalog(self, project: ProjectIndexSet) -> _ValidatorCatalog:
        key = id(project)
        if self._catalog_key == key and self._catalog is not None:
            return self._catalog
        catalog = _build_validator_catalog(project)
        self._catalog_key = key
        self._catalog = catalog
        return catalog


def _build_validator_catalog(project: ProjectIndexSet) -> _ValidatorCatalog:
    module_functions: set[tuple[str, str]] = set()
    method_verdicts: dict[str, set[bool]] = {}
    for unit in project.source_units:
        if unit.tree is None or is_test_path(unit.path) or is_test_support_path(unit.path):
            continue
        _collect_unit_validators(unit.tree, unit.module, module_functions, method_verdicts)
    unique_methods = frozenset(name for name, verdicts in method_verdicts.items() if verdicts == {True})
    return _ValidatorCatalog(frozenset(module_functions), unique_methods)


def _collect_unit_validators(
    tree: ast.Module,
    module_name: str | None,
    module_functions: set[tuple[str, str]],
    method_verdicts: dict[str, set[bool]],
) -> None:
    for node in tree.body:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if module_name is not None and _is_validator_definition(
                node
            ):
                module_functions.add((module_name, node.name))
            case ast.ClassDef(body=members):
                _collect_class_validators(members, method_verdicts)
            case _:
                pass


def _collect_class_validators(members: Sequence[ast.stmt], method_verdicts: dict[str, set[bool]]) -> None:
    for member in members:
        match member:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if not name.startswith("__"):
                method_verdicts.setdefault(name, set()).add(_is_validator_definition(member))
            case _:
                pass


def _local_validator_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in tree.body:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if _is_validator_definition(node):
                names.add(node.name)
            case _:
                pass
    return frozenset(names)


def _is_validator_definition(fn: _Function) -> bool:
    if fn.name.startswith("test"):
        return False
    params = [arg for arg in fn.args.args if arg.arg not in {"self", "cls"}]
    if not params or params[0].annotation is None or ast.unparse(params[0].annotation) not in _RAW_ANNOTATIONS:
        return False
    if fn.returns is None or not _has_own_raise(fn):
        return False
    ret_text = ast.unparse(fn.returns)
    if ret_text == "bool":
        returns = _own_returns(fn)
        return bool(returns) and all(isinstance(ret.value, ast.Constant) and ret.value.value is True for ret in returns)
    return ret_text == "None" and _NONE_VALIDATOR_NAME.match(fn.name) is not None


def _has_own_raise(fn: _Function) -> bool:
    return any(isinstance(node, ast.Raise) for node in _own_body_nodes(fn))


def _own_returns(fn: _Function) -> list[ast.Return]:
    return [node for node in _own_body_nodes(fn) if isinstance(node, ast.Return)]


def _own_body_nodes(fn: _Function) -> list[ast.AST]:
    collected: list[ast.AST] = []
    stack: list[ast.AST] = list(fn.body)
    while stack:
        current = stack.pop()
        collected.append(current)
        if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        stack.extend(ast.iter_child_nodes(current))
    return collected


def _check_block(
    block: Sequence[ast.stmt],
    analysis: _BlockAnalysis,
    findings: list[Diagnostic],
    seen_lines: set[int],
) -> None:
    for index, stmt in enumerate(block):
        if (call := _discarded_call(stmt)) is None or not call.args or call.lineno in seen_lines:
            continue
        if analysis.context.suppressions.is_suppressed(call.lineno, ValidatorReturnsWitness.code):
            continue
        if not _is_validator_call(call.func, analysis):
            continue
        arg_text = ast.unparse(call.args[0])
        if _raw_passed_in_later_stmts(block[index + 1 :], arg_text):
            seen_lines.add(call.lineno)
            findings.append(
                Diagnostic(
                    analysis.context.path,
                    call.lineno,
                    call.col_offset + 1,
                    ValidatorReturnsWitness.code,
                    _MESSAGE,
                    Severity.WARNING,
                )
            )


def _discarded_call(stmt: ast.stmt) -> ast.Call | None:
    match stmt:
        case ast.Expr(value=ast.Await(value=ast.Call() as call)) | ast.Expr(value=ast.Call() as call):
            return call
        case _:
            return None


def _is_validator_call(func: ast.expr, analysis: _BlockAnalysis) -> bool:
    if isinstance(func, ast.Name) and func.id in analysis.local_validators:
        return True
    if (
        (unit := analysis.project.unit(analysis.context.path)) is not None
        and (symbol := analysis.project.resolve(unit, func)) is not None
        and (symbol.module, symbol.name) in analysis.catalog.module_functions
    ):
        return True
    return isinstance(func, ast.Attribute) and func.attr in analysis.catalog.method_names


def _raw_passed_in_later_stmts(later_stmts: Sequence[ast.stmt], arg_text: str) -> bool:
    for stmt in later_stmts:
        for node in ast.walk(stmt):
            if not isinstance(node, ast.Call) or _is_logger_call(node):
                continue
            if any(ast.unparse(expr) == arg_text for expr in (*node.args, *(kw.value for kw in node.keywords))):
                return True
    return False


def _is_logger_call(call: ast.Call) -> bool:
    root = call.func
    while isinstance(root, ast.Attribute):
        root = root.value
    return isinstance(root, ast.Name) and root.id in _LOGGER_ROOTS
