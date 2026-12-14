from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, Literal, final, override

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
    from collections.abc import Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _ValidatorKind = Literal["raising", "passthrough", "predicate"]

_RAW_ANNOTATIONS: Final = frozenset(
    {
        "str",
        "str | None",
        "None | str",
        "Optional[str]",
        "bytes",
        "bytes | None",
        "None | bytes",
        "Optional[bytes]",
        "UUID",
        "UUID | None",
        "None | UUID",
        "Optional[UUID]",
        "int",
        "int | None",
        "None | int",
        "Optional[int]",
        "float",
        "float | None",
        "None | float",
        "Optional[float]",
        "Decimal",
        "Decimal | None",
        "None | Decimal",
        "Optional[Decimal]",
    }
)
_NONE_VALIDATOR_NAME: Final = re.compile(r"^_?(?:validate|check|ensure|verify|assert)")
_PREDICATE_VALIDATOR_NAME: Final = re.compile(r"^_?(?:validate|is_valid|check|verify)_")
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
class _ValidatorSpec:
    kind: _ValidatorKind
    param_name: str
    single_param: bool


@dataclass(frozen=True, slots=True)
class _ValidatorCatalog:
    module_functions: Mapping[tuple[str, str], _ValidatorSpec]
    method_specs: Mapping[str, _ValidatorSpec]


@dataclass(frozen=True, slots=True)
class _BlockAnalysis:
    context: PythonFileContext
    project: ProjectIndexSet
    catalog: _ValidatorCatalog
    local_validators: Mapping[str, _ValidatorSpec]


@final
class ValidatorReturnsWitness(ProjectRule):
    id = "validator-returns-witness"
    code = "SARJ798"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Return a refined witness type from a validator instead of discarding its result and passing the raw value on.",
        rationale=(
            "When a validator raises on invalid input and returns True, None, or the same raw primitive, or when a "
            "caller branches on a boolean validator predicate only to raise, the fact that a value was validated "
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
                "Identifies first-party validators whose first non-self/cls parameter is annotated as bare str, bytes, "
                "UUID, int, float, or Decimal (or their nullable equivalents): raising validators returning literal "
                "True (-> bool) or named validate_/check_/ensure_/verify_/assert* (-> None), pass-through validators "
                "returning the raw parameter unchanged with the same primitive annotation, and boolean predicate "
                "validators named validate_/is_valid_/check_/verify_*."
            ),
            (
                "Reports discarded calls (positional or keyword argument), assigned pass-through calls, and "
                "`if not validator(raw): raise ...` guards whose raw argument is forwarded to a non-logger call, "
                "returned, or stored on `self` in a later statement dominated by the check in the same block."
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
        self._cached_catalog: tuple[int, _ValidatorCatalog] | None = None

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if is_test_path(context.path) or is_test_support_path(context.path) or context.generated:
            return []
        if context.tree is None or _SCRIPT_PATH.search(PurePosixPath(str(context.path)).as_posix()):
            return []
        project = self.project_indexes or ProjectIndexSet.single(context.path, context.source)
        catalog = self._validator_catalog(project)
        local_validators = _local_validator_specs(context.tree)
        if not catalog.module_functions and not catalog.method_specs and not local_validators:
            return []
        analysis = _BlockAnalysis(context, project, catalog, local_validators)
        findings: list[Diagnostic] = []
        seen_lines: set[int] = set()
        for block in statement_blocks(context.tree):
            _check_block(block, analysis, findings, seen_lines)
        return sorted(findings, key=lambda finding: (finding.line, finding.col))

    def _validator_catalog(self, project: ProjectIndexSet) -> _ValidatorCatalog:
        key = id(project)
        match self._cached_catalog:
            case (cached_key, cached) if cached_key == key:
                return cached
            case _:
                pass
        catalog = _build_validator_catalog(project)
        self._cached_catalog = (key, catalog)
        return catalog


def _build_validator_catalog(project: ProjectIndexSet) -> _ValidatorCatalog:
    module_functions: dict[tuple[str, str], _ValidatorSpec] = {}
    method_verdicts: dict[str, set[_ValidatorSpec | None]] = {}
    for unit in project.source_units:
        if unit.tree is None or is_test_path(unit.path) or is_test_support_path(unit.path):
            continue
        _collect_unit_validators(unit.tree, unit.module, module_functions, method_verdicts)
    unique_methods: dict[str, _ValidatorSpec] = {}
    for name, verdicts in method_verdicts.items():
        if len(verdicts) == 1:
            sole = next(iter(verdicts))
            if sole is not None:
                unique_methods[name] = sole
    return _ValidatorCatalog(module_functions, unique_methods)


def _collect_unit_validators(
    tree: ast.Module,
    module_name: str | None,
    module_functions: dict[tuple[str, str], _ValidatorSpec],
    method_verdicts: dict[str, set[_ValidatorSpec | None]],
) -> None:
    for node in tree.body:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if module_name is not None:
                spec = _classify_validator(node)
                if spec is not None:
                    module_functions[module_name, node.name] = spec
            case ast.ClassDef(body=members):
                _collect_class_validators(members, method_verdicts)
            case _:
                pass


def _collect_class_validators(
    members: Sequence[ast.stmt], method_verdicts: dict[str, set[_ValidatorSpec | None]]
) -> None:
    for member in members:
        match member:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if not name.startswith("__"):
                method_verdicts.setdefault(name, set()).add(_classify_validator(member))
            case _:
                pass


def _local_validator_specs(tree: ast.Module) -> dict[str, _ValidatorSpec]:
    specs: dict[str, _ValidatorSpec] = {}
    for node in tree.body:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                spec = _classify_validator(node)
                if spec is not None:
                    specs[node.name] = spec
            case _:
                pass
    return specs


def _classify_validator(fn: _Function) -> _ValidatorSpec | None:
    if fn.name.startswith("test") or fn.returns is None:
        return None
    params = [
        arg for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs) if arg.arg not in {"self", "cls"}
    ]
    if not params:
        return None
    first_param = params[0]
    first_annotation = first_param.annotation
    if first_annotation is None:
        return None
    param_ann = ast.unparse(first_annotation)
    if param_ann not in _RAW_ANNOTATIONS:
        return None
    ret_text = ast.unparse(fn.returns)
    has_raise = _has_own_raise(fn)
    single_param = len(params) == 1
    if ret_text == "bool":
        return _classify_bool_validator(fn, first_param.arg, has_raise=has_raise, single_param=single_param)
    if (
        ret_text == "None"
        and has_raise
        and _NONE_VALIDATOR_NAME.match(fn.name) is not None
        and _param_is_tested(fn, first_param.arg, include_returns=False)
    ):
        return _ValidatorSpec("raising", first_param.arg, single_param)
    return _classify_passthrough_validator(
        fn, first_param.arg, param_ann=param_ann, ret_text=ret_text, has_raise=has_raise, single_param=single_param
    )


def _classify_bool_validator(
    fn: _Function, param_name: str, *, has_raise: bool, single_param: bool
) -> _ValidatorSpec | None:
    returns = _own_returns(fn)
    all_true = bool(returns) and all(isinstance(ret.value, ast.Constant) and ret.value.value is True for ret in returns)
    if has_raise and all_true and _param_is_tested(fn, param_name, include_returns=False):
        return _ValidatorSpec("raising", param_name, single_param)
    if (
        not all_true
        and _PREDICATE_VALIDATOR_NAME.match(fn.name) is not None
        and _param_is_tested(fn, param_name, include_returns=True)
    ):
        return _ValidatorSpec("predicate", param_name, single_param)
    return None


def _classify_passthrough_validator(
    fn: _Function,
    param_name: str,
    *,
    param_ann: str,
    ret_text: str,
    has_raise: bool,
    single_param: bool,
) -> _ValidatorSpec | None:
    if not (
        has_raise
        and _NONE_VALIDATOR_NAME.match(fn.name) is not None
        and ret_text in _RAW_ANNOTATIONS
        and _same_primitive_family(param_ann, ret_text)
        and _param_is_tested(fn, param_name, include_returns=False)
    ):
        return None
    returns = _own_returns(fn)
    if returns and all(isinstance(ret.value, ast.Name) and ret.value.id == param_name for ret in returns):
        return _ValidatorSpec("passthrough", param_name, single_param)
    return None


def _param_is_tested(fn: _Function, param_name: str, *, include_returns: bool) -> bool:
    for node in _own_body_nodes(fn):
        match node:
            case ast.If(test=expr) | ast.Assert(test=expr) | ast.Match(subject=expr):
                if _mentions_name_outside_fstring(expr, param_name):
                    return True
            case ast.Try(body=try_body) | ast.TryStar(body=try_body):
                if any(_mentions_name_outside_fstring(stmt, param_name) for stmt in try_body):
                    return True
            case ast.Return(value=expr) if include_returns and expr is not None:
                if _mentions_name_outside_fstring(expr, param_name):
                    return True
            case _:
                pass
    return False


def _mentions_name_outside_fstring(root: ast.AST, name: str) -> bool:
    stack: list[ast.AST] = [root]
    while stack:
        match stack.pop():
            case ast.JoinedStr():
                continue
            case ast.Name(id=found) if found == name:
                return True
            case current:
                stack.extend(ast.iter_child_nodes(current))
    return False


def _same_primitive_family(param_ann: str, ret_ann: str) -> bool:
    return _strip_optional_text(param_ann) == _strip_optional_text(ret_ann)


def _strip_optional_text(text: str) -> str:
    cleaned = text.replace(" | None", "").replace("None | ", "")
    if cleaned.startswith("Optional[") and cleaned.endswith("]"):
        return cleaned[len("Optional[") : -1]
    return cleaned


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
        later = block[index + 1 :]
        if not later:
            continue
        hit = _match_validator_statement(stmt, later, analysis, seen_lines)
        if hit is not None:
            seen_lines.add(hit.line)
            findings.append(hit)


def _match_validator_statement(
    stmt: ast.stmt,
    later: Sequence[ast.stmt],
    analysis: _BlockAnalysis,
    seen_lines: set[int],
) -> Diagnostic | None:
    if (call := _discarded_call(stmt)) is not None:
        return _check_call_site(
            call, later, analysis, seen_lines, allowed_kinds={"raising", "passthrough"}, extra_targets=()
        )
    if (assigned := _assigned_passthrough_call(stmt)) is not None:
        target_name, call = assigned
        return _check_call_site(
            call, later, analysis, seen_lines, allowed_kinds={"passthrough"}, extra_targets=(target_name,)
        )
    if (pred_call := _predicate_raise_guard_call(stmt)) is not None:
        return _check_call_site(
            pred_call, later, analysis, seen_lines, allowed_kinds={"predicate", "raising"}, extra_targets=()
        )
    return None


def _check_call_site(
    call: ast.Call,
    later: Sequence[ast.stmt],
    analysis: _BlockAnalysis,
    seen_lines: AbstractSet[int],
    *,
    allowed_kinds: AbstractSet[_ValidatorKind],
    extra_targets: tuple[str, ...],
) -> Diagnostic | None:
    if call.lineno in seen_lines or analysis.context.suppressions.is_suppressed(
        call.lineno, ValidatorReturnsWitness.code
    ):
        return None
    spec = _resolve_validator_spec(call.func, analysis)
    if spec is None or spec.kind not in allowed_kinds:
        return None
    if (arg_expr := _extract_validated_arg(call, spec)) is None:
        return None
    tracked = {ast.unparse(arg_expr), *extra_targets}
    if any(_raw_passed_in_later_stmts(later, expr_text) for expr_text in tracked):
        return Diagnostic(
            analysis.context.path,
            call.lineno,
            call.col_offset + 1,
            ValidatorReturnsWitness.code,
            _MESSAGE,
            Severity.WARNING,
        )
    return None


def _extract_validated_arg(call: ast.Call, spec: _ValidatorSpec) -> ast.expr | None:
    if call.args:
        return call.args[0]
    for kw in call.keywords:
        if kw.arg == spec.param_name:
            return kw.value
    if spec.single_param and len(call.keywords) == 1 and call.keywords[0].arg is not None:
        return call.keywords[0].value
    return None


def _unwrap_call(expr: ast.expr | None) -> ast.Call | None:
    match expr:
        case ast.Call() as call:
            return call
        case ast.Await(value=ast.Call() as call):
            return call
        case _:
            return None


def _discarded_call(stmt: ast.stmt) -> ast.Call | None:
    if isinstance(stmt, ast.Expr):
        return _unwrap_call(stmt.value)
    return None


def _assigned_passthrough_call(stmt: ast.stmt) -> tuple[str, ast.Call] | None:
    match stmt:
        case ast.Assign(targets=[ast.Name(id=target)], value=value):
            call = _unwrap_call(value)
            return (target, call) if call is not None else None
        case ast.AnnAssign(target=ast.Name(id=target), value=value):
            call = _unwrap_call(value)
            return (target, call) if call is not None else None
        case _:
            return None


def _predicate_raise_guard_call(stmt: ast.stmt) -> ast.Call | None:
    match stmt:
        case ast.If(test=ast.UnaryOp(op=ast.Not(), operand=operand), body=body, orelse=[]) if body and isinstance(
            body[-1], ast.Raise
        ):
            return _unwrap_call(operand)
        case _:
            return None


def _resolve_validator_spec(func: ast.expr, analysis: _BlockAnalysis) -> _ValidatorSpec | None:
    if isinstance(func, ast.Name) and (spec := analysis.local_validators.get(func.id)) is not None:
        return spec
    if (
        (unit := analysis.project.unit(analysis.context.path)) is not None
        and (symbol := analysis.project.resolve(unit, func)) is not None
        and (spec := analysis.catalog.module_functions.get((symbol.module, symbol.name))) is not None
    ):
        return spec
    if isinstance(func, ast.Attribute) and (spec := analysis.catalog.method_specs.get(func.attr)) is not None:
        return spec
    return None


def _raw_passed_in_later_stmts(later_stmts: Sequence[ast.stmt], arg_text: str) -> bool:
    return any(_node_consumes_raw(node, arg_text) for stmt in later_stmts for node in ast.walk(stmt))


def _node_consumes_raw(node: ast.AST, arg_text: str) -> bool:
    match node:
        case ast.Call() if not _is_logger_call(node):
            return _call_receives_arg(node, arg_text)
        case ast.Return(value=value) if value is not None:
            return ast.unparse(value) == arg_text
        case ast.Assign(targets=targets, value=value) if ast.unparse(value) == arg_text:
            return any(_is_self_attr(target) for target in targets)
        case ast.AnnAssign(target=target, value=value) if value is not None and ast.unparse(value) == arg_text:
            return _is_self_attr(target)
        case _:
            return False


def _call_receives_arg(call: ast.Call, arg_text: str) -> bool:
    return any(ast.unparse(expr) == arg_text for expr in (*call.args, *(kw.value for kw in call.keywords)))


def _is_self_attr(node: ast.expr) -> bool:
    return isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self"


def _is_logger_call(call: ast.Call) -> bool:
    root = call.func
    while isinstance(root, ast.Attribute):
        root = root.value
    return isinstance(root, ast.Name) and root.id in _LOGGER_ROOTS
