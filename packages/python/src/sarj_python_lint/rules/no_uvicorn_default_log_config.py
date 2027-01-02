import ast
import re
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
from sarj_python_lint.rules._ast_names import is_none, root_name
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._uvicorn_server import CONFIG_TARGETS, public_uvicorn_calls


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._binding_inventory import BindingInventory


_OPTION: Final = "log_config"
_CONFIG_LOG_CONFIG_INDEX: Final = 16
_LOGGING_CONFIG_CALLS: Final = frozenset(
    {
        "logging.basicConfig",
        "logging.config.dictConfig",
        "logging.config.fileConfig",
    }
)
_LOGURU_MODULES: Final = frozenset({"loguru"})
_LOGURU_CONFIG_METHODS: Final = frozenset({"add", "remove", "configure"})
_GET_LOGGER_CALLS: Final = frozenset({"logging.getLogger"})
_ROOT_LOGGER_SYMBOLS: Final = frozenset({"logging.root"})
_IMPORT_MODULE_CALLS: Final = frozenset({"importlib.import_module"})
_DEFAULT_LOG_CONFIG_SYMBOLS: Final = frozenset({"uvicorn.config.LOGGING_CONFIG"})
_LOGGING_SETUP_NAME: Final = re.compile(r"^_?(?:configure|setup|init|install)_(?:[a-z0-9]+_)*log(?:ger|ging)$")
_HANDLER_LIST_MUTATIONS: Final = frozenset({"append", "clear", "extend", "insert", "pop", "remove"})
_CONTAINER_MUTATIONS: Final = frozenset(
    {"append", "clear", "extend", "insert", "pop", "popitem", "remove", "setdefault", "update"}
)
_MESSAGE: Final = (
    "Uvicorn's default log_config runs dictConfig with propagate=False and plain-text handlers, "
    "bypassing this module's logging setup; pass log_config=None or a custom log_config."
)
_REJECTED: Final = """\
import logging
import uvicorn

logging.basicConfig(level=logging.INFO, force=True)
uvicorn.run("app.web:app", host="0.0.0.0", port=8080)
"""
_ACCEPTED: Final = """\
import logging
import uvicorn

logging.basicConfig(level=logging.INFO, force=True)
uvicorn.run("app.web:app", host="0.0.0.0", port=8080, log_config=None)
"""


@final
class NoUvicornDefaultLogConfig(Rule):
    id = "no-uvicorn-default-log-config"
    code = "SARJ895"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Override Uvicorn's default log_config when the module configures logging.",
        rationale=(
            "When `log_config` is omitted or left at `uvicorn.config.LOGGING_CONFIG`, Uvicorn calls "
            "`logging.config.dictConfig(LOGGING_CONFIG)` on startup and installs plain-text stream handlers on "
            "`uvicorn` and `uvicorn.access` with `propagate=False`. That overwrites the service's root logging "
            "adapter or `InterceptHandler`, emitting unstructured text and unredacted tracebacks instead of "
            "structured JSON logs."
        ),
        remediation=(
            "Pass `log_config=None` to keep Uvicorn loggers propagating to the configured root handler or "
            "`InterceptHandler`, or pass an explicit custom `log_config` dictionary or file path."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks public `uvicorn.run`, `uvicorn.Config`, and defaulted `uvicorn.run` parameter calls in "
                "modules that also configure the stdlib root or `uvicorn*` loggers, Loguru sinks, or call a "
                "`configure_logging`/`setup_logging`-style helper."
            ),
            (
                "Reports when `log_config` is omitted or bound directly to unmodified "
                "`uvicorn.config.LOGGING_CONFIG`. `log_config=None`, custom dicts, copied or mutated configs, and "
                "file paths are accepted."
            ),
            (
                "Servers on loopback addresses, calls with literal `reload=True`, calls unpacking "
                "`*args`/`**kwargs`, imports made inside functions, modules whose logging is configured solely in "
                "another imported module, Uvicorn CLI/Dockerfile invocations, and tests are not reported."
            ),
        ),
        examples={
            "default-log-config-after-logging-setup": RuleExample(
                title="Default Uvicorn log_config bypasses the module's logging setup",
                outcome=ExampleOutcome.MATCH,
                files={"app/main.py": _REJECTED},
                focus_path="app/main.py",
                expected_count=1,
                public=True,
            ),
            "log-config-none-preserves-logging-setup": RuleExample(
                title="log_config=None keeps Uvicorn on the configured logging adapter",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/main.py": _ACCEPTED},
                focus_path="app/main.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None:
            return []
        calls = public_uvicorn_calls(context)
        if not calls:
            return []
        shadowed = ambiguous_import_names(context)
        inventory = context.binding_inventory
        if not _module_configures_logging(context, shadowed, inventory):
            return []
        default_config_mutated = _default_log_config_mutated(context, shadowed, inventory)
        diagnostics: list[Diagnostic] = []
        for call in calls:
            if _is_inactive_branch(call, context) or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            value = _log_config_argument(call, context, shadowed)
            match value:
                case None:
                    uses_default = True
                case _ if _is_default_log_config_expr(value, context, shadowed):
                    uses_default = not default_config_mutated
                case ast.Name():
                    uses_default = not default_config_mutated and _name_resolves_to_default_log_config(
                        value, call=call, context=context, shadowed=shadowed, inventory=inventory
                    )
                case _:
                    uses_default = False
            if uses_default:
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=call.lineno,
                        col=call.col_offset + 1,
                        code=self.code,
                        message=_MESSAGE,
                        severity=Severity.WARNING,
                    )
                )
        return diagnostics


def _module_configures_logging(
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    if any(_call_configures_logging(call, context, shadowed, inventory) for call in context.nodes(ast.Call)):
        return True
    return any(
        _stmt_configures_logging(stmt, context, shadowed, inventory)
        for stmt in context.nodes(ast.Assign, ast.AugAssign, ast.Delete)
    )


def _call_configures_logging(
    call: ast.Call,
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    if _is_inactive_branch(call, context):
        return False
    if _resolved_qualified(call.func, context, shadowed) in _LOGGING_CONFIG_CALLS:
        return True
    return _call_target_configures_logging(call.func, context, shadowed, inventory)


def _call_target_configures_logging(
    func: ast.expr,
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    match func:
        case ast.Name(id=name) if _LOGGING_SETUP_NAME.fullmatch(name):
            return True
        case ast.Attribute(value=receiver, attr=method) if _is_loguru_config_call(receiver, method, context, shadowed):
            return True
        case ast.Attribute(value=receiver, attr="addHandler"):
            return _is_root_or_uvicorn_logger(receiver, context, shadowed, inventory)
        case ast.Attribute(value=ast.Attribute(value=receiver, attr="handlers"), attr=method) if (
            method in _HANDLER_LIST_MUTATIONS
        ):
            return _is_root_or_uvicorn_logger(receiver, context, shadowed, inventory)
        case ast.Attribute(value=receiver, attr=attr) if _LOGGING_SETUP_NAME.fullmatch(attr):
            return _is_module_setup_call(func, receiver, context, shadowed, inventory)
        case _:
            return False


def _is_loguru_config_call(
    receiver: ast.expr,
    method: str,
    context: PythonFileContext,
    shadowed: frozenset[str],
) -> bool:
    return (
        method in _LOGURU_CONFIG_METHODS
        and root_name(receiver) not in shadowed
        and context.imports.resolves(receiver, sources=_LOGURU_MODULES, symbol="logger")
    )


def _is_module_setup_call(
    func: ast.Attribute,
    receiver: ast.expr,
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    if _resolved_qualified(receiver, context, shadowed) in CONFIG_TARGETS:
        return False
    if _resolved_qualified(func, context, shadowed) is not None:
        return True
    if not isinstance(receiver, ast.Name):
        return False
    bindings = _resolve_scoped_bindings(receiver, receiver, inventory)
    return bool(bindings) and all(
        _binding_is_import_module(binding, inventory.parents, context, shadowed) for binding in bindings
    )


def _binding_is_import_module(
    binding: ast.AST,
    parents: Mapping[ast.AST, ast.AST],
    context: PythonFileContext,
    shadowed: frozenset[str],
) -> bool:
    rhs = _binding_rhs(binding, parents)
    return isinstance(rhs, ast.Call) and _resolved_qualified(rhs.func, context, shadowed) in _IMPORT_MODULE_CALLS


def _stmt_configures_logging(
    stmt: ast.Assign | ast.AugAssign | ast.Delete,
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    if _is_inactive_branch(stmt, context):
        return False
    match stmt:
        case ast.Assign(targets=targets) | ast.Delete(targets=targets):
            return any(_targets_logger_handlers(target, context, shadowed, inventory) for target in targets)
        case ast.AugAssign(target=target):
            return _targets_logger_handlers(target, context, shadowed, inventory)


def _targets_logger_handlers(
    target: ast.expr,
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    match target:
        case (
            ast.Attribute(value=receiver, attr="handlers")
            | ast.Subscript(value=ast.Attribute(value=receiver, attr="handlers"))
        ):
            return _is_root_or_uvicorn_logger(receiver, context, shadowed, inventory)
        case _:
            return False


def _is_root_or_uvicorn_logger(
    expr: ast.expr,
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    if _resolved_qualified(expr, context, shadowed) in _ROOT_LOGGER_SYMBOLS or _is_root_or_uvicorn_get_logger_call(
        expr, context, shadowed
    ):
        return True
    if not isinstance(expr, ast.Name):
        return False
    bindings = _resolve_scoped_bindings(expr, expr, inventory)
    return bool(bindings) and all(
        _binding_is_root_or_uvicorn_logger(binding, inventory.parents, context, shadowed) for binding in bindings
    )


def _binding_is_root_or_uvicorn_logger(
    binding: ast.AST,
    parents: Mapping[ast.AST, ast.AST],
    context: PythonFileContext,
    shadowed: frozenset[str],
) -> bool:
    if (rhs := _binding_rhs(binding, parents)) is None:
        return False
    return _resolved_qualified(rhs, context, shadowed) in _ROOT_LOGGER_SYMBOLS or _is_root_or_uvicorn_get_logger_call(
        rhs, context, shadowed
    )


def _is_root_or_uvicorn_get_logger_call(
    expr: ast.expr,
    context: PythonFileContext,
    shadowed: frozenset[str],
) -> bool:
    if (
        not isinstance(expr, ast.Call)
        or _resolved_qualified(expr.func, context, shadowed) not in _GET_LOGGER_CALLS
        or any(isinstance(arg, ast.Starred) for arg in expr.args)
        or any(kw.arg is None for kw in expr.keywords)
    ):
        return False
    if not expr.args and not expr.keywords:
        return True
    arg = expr.args[0] if expr.args else next((kw.value for kw in expr.keywords if kw.arg == "name"), None)
    if arg is None or is_none(arg):
        return True
    match arg:
        case ast.Constant(value=str(name)):
            return name in {"", "uvicorn"} or name.startswith("uvicorn.")
        case _:
            return False


def _is_inactive_branch(node: ast.AST, context: PythonFileContext) -> bool:
    current: ast.AST | None = node
    while current is not None:
        parent = context.parents.get(current)
        if isinstance(parent, ast.If) and _is_dead_if_branch(current, parent, context):
            return True
        current = parent
    return False


def _is_dead_if_branch(child: ast.AST, parent: ast.If, context: PythonFileContext) -> bool:
    if child in parent.body:
        return (isinstance(parent.test, ast.Constant) and parent.test.value is False) or context.imports.resolves(
            parent.test, sources=frozenset({"typing", "typing_extensions"}), symbol="TYPE_CHECKING"
        )
    return child in parent.orelse and isinstance(parent.test, ast.Constant) and parent.test.value is True


def _resolved_qualified(node: ast.expr, context: PythonFileContext, shadowed: frozenset[str]) -> str | None:
    if root_name(node) in shadowed:
        return None
    if (direct := context.imports.resolved_qualified_name(node)) is not None:
        return direct
    match node:
        case ast.Attribute(value=base, attr=attr):
            if (prefix := _resolved_qualified(base, context, shadowed)) is not None:
                return f"{prefix}.{attr}"
            return None
        case _:
            return None


def _log_config_argument(
    call: ast.Call,
    context: PythonFileContext,
    shadowed: frozenset[str],
) -> ast.expr | None:
    for keyword in call.keywords:
        if keyword.arg == _OPTION:
            return keyword.value
    if (
        _resolved_qualified(call.func, context, shadowed) in CONFIG_TARGETS
        and len(call.args) > _CONFIG_LOG_CONFIG_INDEX
    ):
        return call.args[_CONFIG_LOG_CONFIG_INDEX]
    return None


def _is_default_log_config_expr(
    expr: ast.expr,
    context: PythonFileContext,
    shadowed: frozenset[str],
) -> bool:
    return _resolved_qualified(expr, context, shadowed) in _DEFAULT_LOG_CONFIG_SYMBOLS


def _default_log_config_mutated(
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    for stmt in context.nodes(ast.Assign, ast.AugAssign, ast.Delete):
        if _is_inactive_branch(stmt, context):
            continue
        if _stmt_mutates_default_log_config(stmt, context, shadowed, inventory):
            return True
    for call in context.nodes(ast.Call):
        if _is_inactive_branch(call, context):
            continue
        if (
            isinstance(call.func, ast.Attribute)
            and call.func.attr in _CONTAINER_MUTATIONS
            and _expr_is_default_log_config_ref(_strip_subscripts(call.func.value), context, shadowed, inventory)
        ):
            return True
    return False


def _stmt_mutates_default_log_config(
    stmt: ast.Assign | ast.AugAssign | ast.Delete,
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    match stmt:
        case ast.Assign(targets=targets) | ast.Delete(targets=targets):
            return any(
                isinstance(target, ast.Subscript)
                and _expr_is_default_log_config_ref(_strip_subscripts(target.value), context, shadowed, inventory)
                for target in targets
            )
        case ast.AugAssign(target=ast.Subscript(value=value)):
            return _expr_is_default_log_config_ref(_strip_subscripts(value), context, shadowed, inventory)
        case _:
            return False


def _strip_subscripts(expr: ast.expr) -> ast.expr:
    current = expr
    while isinstance(current, ast.Subscript):
        current = current.value
    return current


def _expr_is_default_log_config_ref(
    expr: ast.expr,
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    if _is_default_log_config_expr(expr, context, shadowed):
        return True
    if not isinstance(expr, ast.Name):
        return False
    return _name_resolves_to_default_log_config(
        expr, call=expr, context=context, shadowed=shadowed, inventory=inventory
    )


def _name_resolves_to_default_log_config(
    value: ast.Name,
    *,
    call: ast.AST,
    context: PythonFileContext,
    shadowed: frozenset[str],
    inventory: BindingInventory,
) -> bool:
    bindings = _resolve_scoped_bindings(value, call, inventory)
    return bool(bindings) and all(
        _binding_is_default_log_config(binding, inventory.parents, context, shadowed) for binding in bindings
    )


def _resolve_scoped_bindings(
    value: ast.Name,
    use_node: ast.AST,
    inventory: BindingInventory,
) -> tuple[ast.AST, ...]:
    name = value.id
    if name in inventory.external_bindings:
        return ()
    immediate_scope = inventory.scope(use_node)
    scope = immediate_scope
    while scope is not None:
        if (not isinstance(scope, ast.ClassDef) or scope is immediate_scope) and name in inventory.bindings.get(
            scope, {}
        ):
            return inventory.bindings[scope][name]
        scope = inventory.scope(scope)
    return ()


def _binding_is_default_log_config(
    binding: ast.AST,
    parents: Mapping[ast.AST, ast.AST],
    context: PythonFileContext,
    shadowed: frozenset[str],
) -> bool:
    rhs = _binding_rhs(binding, parents)
    return rhs is not None and _is_default_log_config_expr(rhs, context, shadowed)


def _binding_rhs(binding: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> ast.expr | None:
    if not isinstance(binding, ast.Name):
        return None
    match parents.get(binding):
        case ast.Assign(targets=[target], value=rhs) if target is binding:
            return rhs
        case ast.AnnAssign(target=target, value=rhs) if target is binding and rhs is not None:
            return rhs
        case _:
            return None
