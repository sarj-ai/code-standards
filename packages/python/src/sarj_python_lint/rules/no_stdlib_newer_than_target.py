import ast
from dataclasses import dataclass
from itertools import chain, takewhile
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._comments import script_metadata
from sarj_python_lint.rules._constant_annotation import has_future_annotations
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_ADDED_MODULES: Final[Mapping[int, frozenset[str]]] = {
    11: frozenset({"tomllib", "wsgiref.types"}),
    14: frozenset({"annotationlib", "compression", "concurrent.interpreters", "pathlib.types", "string.templatelib"}),
}
_ADDED_NAMES: Final[Mapping[int, Mapping[str, str]]] = {
    11: {
        "asyncio": "Barrier BrokenBarrierError Runner TaskGroup Timeout timeout timeout_at",
        "builtins": "BaseExceptionGroup ExceptionGroup",
        "contextlib": "chdir",
        "datetime": "UTC",
        "enum": "EnumCheck FlagBoundary ReprEnum StrEnum global_enum member nonmember verify",
        "hashlib": "file_digest",
        "http": "HTTPMethod",
        "logging": "getLevelNamesMapping",
        "math": "cbrt exp2",
        "operator": "call",
        "re": "NOFLAG",
        "sys": "exception",
        "typing": (
            "LiteralString Never NotRequired Required Self TypeVarTuple Unpack assert_never assert_type "
            "clear_overloads dataclass_transform get_overloads reveal_type"
        ),
    },
    12: {
        "asyncio": "create_eager_task_factory eager_task_factory",
        "calendar": "Day Month",
        "collections.abc": "Buffer",
        "csv": "QUOTE_NOTNULL QUOTE_STRINGS",
        "inspect": "markcoroutinefunction",
        "itertools": "batched",
        "logging": "getHandlerByName getHandlerNames",
        "math": "sumprod",
        "os.path": "isjunction splitroot",
        "random": "binomialvariate",
        "types": "get_original_bases",
        "typing": "TypeAliasType override",
    },
    13: {
        "asyncio": "QueueShutDown",
        "base64": "z85decode z85encode",
        "builtins": "PythonFinalizationError",
        "configparser": "UNNAMED_SECTION",
        "copy": "replace",
        "glob": "translate",
        "math": "fma",
        "mimetypes": "guess_file_type",
        "pathlib": "UnsupportedOperation",
        "queue": "ShutDown",
        "re": "PatternError",
        "statistics": "kde kde_random",
        "typing": "NoDefault ReadOnly TypeIs get_protocol_members is_protocol",
        "unittest.mock": "ThreadingMock",
        "warnings": "deprecated",
    },
    14: {
        "asyncio": "capture_call_graph format_call_graph print_call_graph",
        "concurrent.futures": "InterpreterPoolExecutor",
        "functools": "Placeholder",
        "heapq": "heapify_max heappop_max heappush_max heappushpop_max heapreplace_max",
        "http.server": "HTTPSServer ThreadingHTTPSServer",
        "io": "Reader Writer",
        "operator": "is_none is_not_none",
        "typing": "evaluate_forward_ref",
        "uuid": "MAX NIL uuid6 uuid7 uuid8",
        "zipfile": "ZIP_ZSTANDARD",
    },
}
ADDED_IN: Final[Mapping[str, int]] = {
    f"{module}.{name}": minor
    for minor, modules in _ADDED_NAMES.items()
    for module, names in modules.items()
    for name in names.split()
}
ADDED_MODULE_IN: Final[Mapping[str, int]] = {
    module: minor for minor, modules in _ADDED_MODULES.items() for module in modules
}
_LAST_NAMES: Final = frozenset(name.rpartition(".")[2] for name in ADDED_IN)
_BUILTIN_NAMES: Final = frozenset(name.removeprefix("builtins.") for name in ADDED_IN if name.startswith("builtins."))
_NEWEST_LISTED_MINOR: Final = max(ADDED_IN.values(), default=0)
_IMPORT_ERRORS: Final = frozenset({"BaseException", "Exception", "ImportError", "ModuleNotFoundError"})
_LOOKUP_ERRORS: Final = frozenset({"AttributeError", "NameError"})


@dataclass(frozen=True, slots=True)
class _Use:
    name: str
    minor: int
    node: ast.expr | ast.alias


@dataclass(frozen=True, slots=True)
class _Step:
    child: ast.AST
    parent: ast.AST


@final
class NoStdlibNewerThanTarget(Rule):
    id = "no-stdlib-newer-than-target"
    code = "SARJ894"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not use a standard library name that the oldest supported Python lacks.",
        rationale=(
            "`requires-python` tells installers which Python versions may install the package. When the code uses a "
            "name that a version in that range does not have, the install succeeds and the import fails there, or the "
            "call fails later with AttributeError. Tests and type checks that run on a newer Python do not show it."
        ),
        remediation=(
            "Raise `requires-python` to the version that added the name, or use a backport such as "
            "`typing_extensions`. Then run the type checker or the tests on the oldest version the project allows."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only common module-level names and modules added in Python 3.11 to 3.14 are known. New methods, such as `Path.walk`, new parameters and new syntax are not checked; Ruff reports the syntax.",
            "The version comes from `[project].requires-python` in the nearest pyproject.toml. Projects without it, or with setup.py, setup.cfg or Poetry settings only, are not checked, and neither are scripts with inline metadata.",
            "Generated files, `.pyi` stubs and files that mention `version_info` or `hexversion` are not checked. Neither is a name that the file passes to `hasattr` or assigns itself.",
            "An import is accepted in `if TYPE_CHECKING`, and in a `try` or `suppress` that catches ImportError. Another use is accepted only where AttributeError or NameError is caught by name, because a broad handler hides the failure. Exceptions kept in a variable are not followed.",
            "Annotations that Python does not evaluate are accepted: those of variables inside functions, and all of them under `from __future__ import annotations`.",
            "Each name is reported once per file. Names reached through `getattr` or another variable are not reported, and a wildcard import limits the check to import statements.",
        ),
        examples={
            "import-missing-on-oldest": RuleExample(
                title="Python 3.10 may install this package but cannot import it",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pyproject.toml": '[project]\nname = "client"\nversion = "1.0"\nrequires-python = ">=3.10"\n',
                    "client.py": (
                        "from typing import Never\n\n\n"
                        "def refuse(reason: str) -> Never:\n"
                        "    raise ValueError(reason)\n"
                    ),
                },
                focus_path="client.py",
                expected_count=1,
                public=True,
            ),
            "oldest-version-has-the-name": RuleExample(
                title="The package asks for the version that added the name",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "pyproject.toml": '[project]\nname = "client"\nversion = "1.0"\nrequires-python = ">=3.11"\n',
                    "client.py": (
                        "from typing import Never\n\n\n"
                        "def refuse(reason: str) -> Never:\n"
                        "    raise ValueError(reason)\n"
                    ),
                },
                focus_path="client.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            _chooses_its_own_python(context)
            or not _allows_python_before(context, _NEWEST_LISTED_MINOR)
            or context.tree is None
            or context.generated
        ):
            return []
        provided = _provided_names(context)
        first_uses: dict[str, _Use] = {}
        for use in sorted(
            chain(_newer_imports(context), _newer_references(context)),
            key=lambda use: (use.node.lineno, use.node.col_offset),
        ):
            if (
                use.name not in first_uses
                and use.name.rpartition(".")[2] not in provided
                and _allows_python_before(context, use.minor)
                and not _is_guarded(use.node, context)
                and not _is_project_module(use.name, context)
            ):
                first_uses[use.name] = use
        return [
            Diagnostic(
                path=context.path,
                line=use.node.lineno,
                col=use.node.col_offset + 1,
                code=self.code,
                message=(
                    f"`{use.name.removeprefix('builtins.')}` was added in Python 3.{use.minor}, but `requires-python` "
                    "also allows an older version, where this fails; raise `requires-python` or use a backport."
                ),
                severity=Severity.WARNING,
            )
            for use in first_uses.values()
        ]


def _chooses_its_own_python(context: PythonFileContext) -> bool:
    return (
        context.path.suffix == ".pyi"
        or "version_info" in context.source
        or "hexversion" in context.source
        or script_metadata(context.source) is not None
    )


def _allows_python_before(context: PythonFileContext, minor: int) -> bool:
    return context.session.python_target.has_declared_support_before(context.path, (3, minor))


def _newer_imports(context: PythonFileContext) -> Iterator[_Use]:
    for statement in context.nodes(ast.Import):
        for alias in statement.names:
            yield from _newer_import(alias.name, alias)
    for statement in context.nodes(ast.ImportFrom):
        if statement.level == 0 and statement.module is not None:
            for alias in statement.names:
                yield from _newer_import(f"{statement.module}.{alias.name}", alias)


def _newer_import(name: str, alias: ast.alias) -> Iterator[_Use]:
    if (module := _newer_module(name)) is not None:
        yield _Use(module, ADDED_MODULE_IN[module], alias)
    elif (minor := ADDED_IN.get(name)) is not None:
        yield _Use(name, minor, alias)


def _newer_references(context: PythonFileContext) -> Iterator[_Use]:
    names = RuntimeNames(context)
    for attribute in context.nodes(ast.Attribute):
        if isinstance(attribute.ctx, ast.Load) and attribute.attr in _LAST_NAMES:
            name = names.imported_qualified(attribute) or ""
            if (minor := ADDED_IN.get(name)) is not None:
                yield _Use(name, minor, attribute)
    for reference in context.nodes(ast.Name):
        if reference.id in _BUILTIN_NAMES and names.builtin(reference):
            name = f"builtins.{reference.id}"
            yield _Use(name, ADDED_IN[name], reference)


def _newer_module(name: str) -> str | None:
    return next((module for module in ADDED_MODULE_IN if name == module or name.startswith(f"{module}.")), None)


def _provided_names(context: PythonFileContext) -> frozenset[str]:
    assigned = {node.attr for node in context.nodes(ast.Attribute) if isinstance(node.ctx, ast.Store)}
    probed: set[str] = set()
    for call in context.nodes(ast.Call):
        match call:
            case ast.Call(func=ast.Name(id="hasattr"), args=[_, ast.Constant(value=str() as name)]):
                probed.add(name)
            case _:
                continue
    return frozenset(assigned | probed)


def _is_project_module(name: str, context: PythonFileContext) -> bool:
    if name not in ADDED_MODULE_IN:
        return False
    top = name.partition(".")[0]
    for folder in context.path.absolute().parents:
        if (folder / top).is_dir() or (folder / f"{top}.py").is_file():
            return True
        if (folder / "pyproject.toml").is_file():
            return False
    return False


def _is_guarded(node: ast.expr | ast.alias, context: PythonFileContext) -> bool:
    steps = tuple(_ancestry(node, context))
    return (
        any(map(_runs_only_for_type_checkers, steps))
        or _is_never_evaluated(steps, context)
        or _is_failure_handled(steps, imported=isinstance(node, ast.alias))
    )


def _ancestry(node: ast.AST, context: PythonFileContext) -> Iterator[_Step]:
    while (parent := context.parents.get(node)) is not None:
        yield _Step(node, parent)
        node = parent


def _runs_only_for_type_checkers(step: _Step) -> bool:
    match step.parent:
        case ast.If(test=test, body=body) if step.child in body:
            return _requires_type_checking(test)
        case ast.If(test=ast.UnaryOp(op=ast.Not(), operand=test), orelse=orelse) if step.child in orelse:
            return _requires_type_checking(test)
        case _:
            return False


def _is_never_evaluated(steps: Sequence[_Step], context: PythonFileContext) -> bool:
    for index, step in enumerate(steps):
        match step.parent:
            case ast.TypeAlias() | ast.TypeVar() | ast.ParamSpec() | ast.TypeVarTuple():
                return True
            case ast.AnnAssign(annotation=annotation) if annotation is step.child:
                return _has_lazy_annotations(context) or _is_inside_function(steps[index + 1 :])
            case (
                ast.arg(annotation=annotation)
                | ast.FunctionDef(returns=annotation)
                | ast.AsyncFunctionDef(returns=annotation)
            ) if annotation is step.child:
                return _has_lazy_annotations(context)
            case _:
                continue
    return False


def _has_lazy_annotations(context: PythonFileContext) -> bool:
    return context.tree is not None and has_future_annotations(context.tree)


def _is_inside_function(steps: Sequence[_Step]) -> bool:
    scope = next(
        (
            step.parent
            for step in steps
            if isinstance(step.parent, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        ),
        None,
    )
    return isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef)


def _is_failure_handled(steps: Sequence[_Step], *, imported: bool) -> bool:
    return any(_handles_failure(step, imported=imported) for step in takewhile(_runs_at_once, steps))


def _runs_at_once(step: _Step) -> bool:
    match step.parent:
        case ast.Lambda():
            return False
        case ast.FunctionDef(body=body) | ast.AsyncFunctionDef(body=body):
            return step.child not in body
        case _:
            return True


def _handles_failure(step: _Step, *, imported: bool) -> bool:
    errors = _IMPORT_ERRORS if imported else _LOOKUP_ERRORS
    match step.parent:
        case ast.Try(body=body, handlers=handlers) if step.child in body or step.child in handlers:
            return any(_catches(handler.type, errors, bare=imported) for handler in handlers)
        case ast.With(items=items, body=body) if step.child in body:
            return any(_suppresses(item.context_expr, errors) for item in items)
        case _:
            return False


def _catches(caught: ast.expr | None, errors: frozenset[str], *, bare: bool) -> bool:
    return (
        bare
        if caught is None
        else any(isinstance(node, ast.expr) and terminal_name(node) in errors for node in walk(caught))
    )


def _suppresses(manager: ast.expr, errors: frozenset[str]) -> bool:
    return (
        isinstance(manager, ast.Call)
        and terminal_name(manager.func) == "suppress"
        and any(_catches(argument, errors, bare=False) for argument in manager.args)
    )


def _requires_type_checking(test: ast.expr) -> bool:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(map(_requires_type_checking, values))
        case _:
            return terminal_name(test) == "TYPE_CHECKING"
