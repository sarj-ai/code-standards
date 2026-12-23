from __future__ import annotations

import ast
from dataclasses import dataclass, field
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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import ProjectIndexSet, SymbolRef
from sarj_python_lint.rules._statement_blocks import statement_blocks


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import SourceUnit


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
_STDLIB_LEAF_MODULES: Final = frozenset(
    {
        "argparse",
        "asyncio",
        "base64",
        "csv",
        "datetime",
        "decimal",
        "gzip",
        "hashlib",
        "hmac",
        "http",
        "io",
        "ipaddress",
        "json",
        "logging",
        "math",
        "os",
        "pathlib",
        "random",
        "re",
        "secrets",
        "shutil",
        "socket",
        "sqlite3",
        "ssl",
        "subprocess",
        "sys",
        "tarfile",
        "tempfile",
        "threading",
        "time",
        "tomllib",
        "traceback",
        "urllib",
        "uuid",
        "warnings",
        "zipfile",
        "zlib",
        "zoneinfo",
    }
)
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


@dataclass(slots=True)
class _ValidatorCatalog:
    project: ProjectIndexSet
    _class_units: tuple[SourceUnit, ...] | None
    module_units_loaded: set[str]
    module_functions: dict[tuple[str, str], _ValidatorSpec]
    method_specs: dict[str, _ValidatorSpec | None]
    scanned_methods: set[str]
    complete_methods: Mapping[str, _ValidatorSpec] | None = None
    _project_top_modules: frozenset[str] | None = None
    _rebound_names: dict[Path, frozenset[str]] = field(default_factory=dict)

    def rebound_names(self, path: Path, tree: ast.Module) -> frozenset[str]:
        if (names := self._rebound_names.get(path)) is None:
            names = self._rebound_names[path] = _rebound_names(tree)
        return names

    @property
    def project_top_modules(self) -> frozenset[str]:
        if self._project_top_modules is None:
            self._project_top_modules = frozenset(
                unit.module.partition(".")[0] for unit in self.project.source_units if unit.module
            )
        return self._project_top_modules

    @property
    def class_units(self) -> tuple[SourceUnit, ...]:
        if self._class_units is None:
            self._class_units = tuple(
                unit
                for unit in self.project.source_units
                if not is_test_path(unit.path) and not is_test_support_path(unit.path)
            )
        return self._class_units

    def module_function(self, module: str, name: str) -> _ValidatorSpec | None:
        if module not in self.module_units_loaded:
            self.module_units_loaded.add(module)
            self._load_module_validators(module)
        return self.module_functions.get((module, name))

    def _load_module_validators(self, module: str) -> None:
        unit = self.project.source_unit(module)
        candidates = (
            (unit,) if unit is not None else tuple(item for item in self.project.source_units if item.module == module)
        )
        for candidate in candidates:
            if is_test_path(candidate.path) or is_test_support_path(candidate.path) or "def" not in candidate.source:
                continue
            if (tree := candidate.tree) is None:
                continue
            for node in tree.body:
                if (
                    isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                    and (spec := _classify_validator(node)) is not None
                ):
                    self.module_functions[module, node.name] = spec

    def method_spec(self, name: str, *, local_tree: ast.Module | None = None) -> _ValidatorSpec | None:
        if name.startswith(("__", "test")):
            return None
        if self.complete_methods is not None:
            return self.complete_methods.get(name)
        if name in self.method_specs:
            return self.method_specs[name]
        if local_tree is not None and _local_class_disqualifies_method(local_tree, name):
            self.method_specs[name] = None
            return None
        if len(self.scanned_methods) >= _FULL_METHOD_SCAN_THRESHOLD:
            self.complete_methods = _build_method_specs(self.class_units)
            return self.complete_methods.get(name)
        self.scanned_methods.add(name)
        sole = _scoped_method_spec(self.project, self.class_units, name)
        self.method_specs[name] = sole
        return sole


def _local_class_disqualifies_method(tree: ast.Module, name: str) -> bool:
    local_methods = _named_class_methods(tree, name)
    if not local_methods:
        return False
    verdicts: set[_ValidatorSpec | None] = set()
    for member in local_methods:
        if (verdict := _classify_validator(member)) is None:
            return True
        verdicts.add(verdict)
        if len(verdicts) > 1:
            return True
    return False


def _scoped_method_spec(
    project: ProjectIndexSet, class_units: Sequence[SourceUnit], name: str
) -> _ValidatorSpec | None:
    def_pattern = re.compile(rf"\bdef\s+{re.escape(name)}\s*\(") if name.isascii() else None
    def_bytes_pattern = re.compile(rf"\bdef\s+{re.escape(name)}\s*\(".encode("ascii")) if name.isascii() else None
    is_named_validator = (
        _NONE_VALIDATOR_NAME.match(name) is not None or _PREDICATE_VALIDATOR_NAME.match(name) is not None
    )
    if not is_named_validator:
        return _unnamed_validator_method_spec(project, class_units, name, def_bytes_pattern, def_pattern)
    matching_units = _units_matching_method_def(
        project, class_units, (name, "def", "class"), def_bytes_pattern, def_pattern
    )
    return _unique_method_spec(matching_units, name) if matching_units else None


def _unnamed_validator_method_spec(
    project: ProjectIndexSet,
    class_units: Sequence[SourceUnit],
    name: str,
    def_bytes_pattern: re.Pattern[bytes] | None,
    def_pattern: re.Pattern[str] | None,
) -> _ValidatorSpec | None:
    validator_units = _units_matching_method_def(
        project, class_units, (name, "def", "class", "raise", "True", "bool"), def_bytes_pattern, def_pattern
    )
    if not validator_units:
        return None
    verdicts: set[_ValidatorSpec | None] = set()
    seen_paths: set[Path] = set()
    if not _collect_method_verdicts(validator_units, name, verdicts, seen_paths) or not verdicts or None in verdicts:
        return None
    remaining_units = _units_matching_method_def(
        project, class_units, (name, "def", "class"), def_bytes_pattern, def_pattern
    )
    if not _collect_method_verdicts(remaining_units, name, verdicts, seen_paths):
        return None
    return next(iter(verdicts)) if len(verdicts) == 1 else None


def _collect_method_verdicts(
    units: Sequence[SourceUnit],
    name: str,
    verdicts: set[_ValidatorSpec | None],
    seen_paths: set[Path],
) -> bool:
    for unit in units:
        if unit.path in seen_paths:
            continue
        seen_paths.add(unit.path)
        if (tree := unit.tree) is None:
            continue
        for member in _named_class_methods(tree, name):
            verdicts.add(_classify_validator(member))
            if len(verdicts) > 1:
                return False
    return True


def _units_matching_method_def(
    project: ProjectIndexSet,
    class_units: Sequence[SourceUnit],
    tokens: tuple[str, ...],
    def_bytes_pattern: re.Pattern[bytes] | None,
    def_pattern: re.Pattern[str] | None,
) -> list[SourceUnit]:
    return [
        unit
        for unit in class_units
        if project.unit_may_contain_all(unit, tokens)
        and (
            def_bytes_pattern is None
            or def_pattern is None
            or project.unit_may_match_regex(unit, def_bytes_pattern, def_pattern)
        )
    ]


def _unique_method_spec(matching_units: Sequence[SourceUnit], name: str) -> _ValidatorSpec | None:
    verdicts: set[_ValidatorSpec | None] = set()
    for unit in matching_units:
        if (tree := unit.tree) is None:
            continue
        for member in _named_class_methods(tree, name):
            verdicts.add(_classify_validator(member))
            if len(verdicts) > 1:
                return None
    return next(iter(verdicts)) if len(verdicts) == 1 else None


def _named_class_methods(tree: ast.Module, name: str) -> list[_Function]:
    return [
        member
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        for member in node.body
        if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name == name
    ]


_FULL_METHOD_SCAN_THRESHOLD: Final = 64


@dataclass(frozen=True, slots=True)
class _BlockAnalysis:
    context: PythonFileContext
    project: ProjectIndexSet
    catalog: _ValidatorCatalog
    local_validators: Mapping[str, _ValidatorSpec]

    def rebinds(self, name: str) -> bool:
        tree = self.context.tree
        return tree is not None and name in self.catalog.rebound_names(self.context.path, tree)


@final
class ValidatorReturnsWitness(ProjectRule):
    id = "validator-returns-witness"
    code = "SARJ798"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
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
                "returned, or stored on `self` in a later statement dominated by the check in the same block, or "
                "after a `try` whose handlers all leave the block. Validators called through an imported module are "
                "resolved to that module."
            ),
            (
                "Abstains on tests, generated files, script/tools/bin/release/benchmark paths, logger-only consumers, "
                "branch-local validators that do not dominate the consumer, raising validators whose every `if`, `assert` or "
                "`match` test on the value also reads another required argument, and validators whose consumer does not depend on the refined format."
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
        analysis = _BlockAnalysis(
            context,
            project,
            self._validator_catalog(project),
            _local_validator_specs(context.tree),
        )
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
        catalog = _ValidatorCatalog(project, None, set(), {}, {}, set())
        self._cached_catalog = (key, catalog)
        return catalog


def _build_method_specs(class_units: Sequence[SourceUnit]) -> Mapping[str, _ValidatorSpec]:
    method_verdicts: dict[str, set[_ValidatorSpec | None]] = {}
    for unit in class_units:
        if not ProjectIndexSet.unit_may_contain_all(unit, ("class", "def")) or unit.tree is None:
            continue
        for node in unit.tree.body:
            if isinstance(node, ast.ClassDef):
                _collect_class_validators(node.body, method_verdicts)
    unique_methods: dict[str, _ValidatorSpec] = {}
    for name, verdicts in method_verdicts.items():
        if len(verdicts) == 1:
            sole = next(iter(verdicts))
            if sole is not None:
                unique_methods[name] = sole
    return unique_methods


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
    required_peers = _required_param_names(fn) - {param_name}
    for node in _own_body_nodes(fn):
        match node:
            case ast.If(test=expr) | ast.Assert(test=expr) | ast.Match(subject=expr):
                if _tests_only_param(expr, param_name, required_peers):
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


def _tests_only_param(expr: ast.expr, param_name: str, required_peers: AbstractSet[str]) -> bool:
    return _mentions_name_outside_fstring(expr, param_name) and not any(
        _mentions_name_outside_fstring(expr, peer) for peer in required_peers
    )


def _required_param_names(fn: _Function) -> frozenset[str]:
    positional = [*fn.args.posonlyargs, *fn.args.args]
    required = positional[: len(positional) - len(fn.args.defaults)]
    required.extend(
        arg for arg, default in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True) if default is None
    )
    return frozenset(arg.arg for arg in required if arg.arg not in {"self", "cls"})


def _mentions_name_outside_fstring(root: ast.AST, name: str) -> bool:
    stack: list[ast.AST] = [root]
    while stack:
        match stack.pop():
            case ast.JoinedStr():
                continue
            case ast.Name(id=found) if found == name:
                return True
            case current:
                stack.extend(child_nodes(current))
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
        stack.extend(child_nodes(current))
    return collected


def _check_block(
    block: Sequence[ast.stmt],
    analysis: _BlockAnalysis,
    findings: list[Diagnostic],
    seen_lines: set[int],
    *,
    tail: Sequence[ast.stmt] = (),
) -> None:
    for index, stmt in enumerate(block):
        later = (*block[index + 1 :], *tail)
        if isinstance(stmt, ast.Try) and all(_exits_block(handler.body[-1]) for handler in stmt.handlers):
            _check_block((*stmt.body, *stmt.orelse), analysis, findings, seen_lines, tail=later)
        if not later:
            continue
        hit = _match_validator_statement(stmt, later, analysis, seen_lines)
        if hit is not None:
            seen_lines.add(hit.line)
            findings.append(hit)


def _exits_block(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Return | ast.Raise | ast.Continue | ast.Break)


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
    if allowed_kinds == {"passthrough"}:
        target_name = (
            call.func.attr
            if isinstance(call.func, ast.Attribute)
            else (call.func.id if isinstance(call.func, ast.Name) else None)
        )
        if target_name is not None and _NONE_VALIDATOR_NAME.match(target_name) is None:
            return None
    possible_args = _possible_validated_arg_texts(call)
    if not possible_args or not any(
        _raw_passed_in_later_stmts(later, expr_text) for expr_text in (*possible_args, *extra_targets)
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
            Severity.ERROR,
        )
    return None


def _possible_validated_arg_texts(call: ast.Call) -> tuple[str, ...]:
    if call.args:
        return (ast.unparse(call.args[0]),)
    return tuple(dict.fromkeys(ast.unparse(kw.value) for kw in call.keywords if kw.arg is not None))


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


def _rebound_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(tree):
        if isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
    return frozenset(names)


def _resolve_validator_spec(func: ast.expr, analysis: _BlockAnalysis) -> _ValidatorSpec | None:
    if isinstance(func, ast.Name) and (spec := analysis.local_validators.get(func.id)) is not None:
        return spec
    unit = analysis.project.unit(analysis.context.path)
    if unit is not None and (
        symbol := analysis.project.resolve(unit, func) or _imported_submodule_symbol(func, unit, analysis)
    ):
        spec = analysis.catalog.module_function(symbol.module, symbol.name)
        if spec is not None or isinstance(func, ast.Attribute):
            return spec
    if (
        isinstance(func, ast.Attribute)
        and (unit is None or not _is_stdlib_leaf_receiver(func, unit, analysis))
        and (spec := analysis.catalog.method_spec(func.attr, local_tree=analysis.context.tree)) is not None
    ):
        return spec
    return None


def _imported_submodule_symbol(func: ast.expr, unit: SourceUnit, analysis: _BlockAnalysis) -> SymbolRef | None:
    match func:
        case ast.Attribute(value=ast.Name(id=receiver), attr=name):
            imported = unit.imports.get(receiver)
        case _:
            return None
    if imported is None or not imported.name or analysis.rebinds(receiver):
        return None
    module = f"{imported.module}.{imported.name}"
    if analysis.project.source_unit(module) is None:
        return None
    package = analysis.project.source_unit(imported.module)
    if (
        package is not None
        and package.tree is not None
        and (
            package.imports.get(imported.name, imported) not in {imported, SymbolRef(module, "")}
            or imported.name in analysis.catalog.rebound_names(package.path, package.tree)
        )
    ):
        return None
    return SymbolRef(module, name)


def _is_stdlib_leaf_receiver(func: ast.Attribute, unit: SourceUnit, analysis: _BlockAnalysis) -> bool:
    root: ast.expr = func.value
    while isinstance(root, ast.Attribute | ast.Call):
        root = root.value if isinstance(root, ast.Attribute) else root.func
    if not isinstance(root, ast.Name) or (imported := unit.imports.get(root.id)) is None or analysis.rebinds(root.id):
        return False
    top = imported.module.partition(".")[0]
    return top in _STDLIB_LEAF_MODULES and top not in analysis.catalog.project_top_modules


def _raw_passed_in_later_stmts(later_stmts: Sequence[ast.stmt], arg_text: str) -> bool:
    return any(_node_consumes_raw(node, arg_text) for stmt in later_stmts for node in walk_ast(stmt))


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
