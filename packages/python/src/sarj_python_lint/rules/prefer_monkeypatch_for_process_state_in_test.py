from __future__ import annotations

import ast
from itertools import pairwise
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_parts, root_name
from sarj_python_lint.rules._ast_position import AstPosition, ast_position
from sarj_python_lint.rules._attribute_writes import attribute_writes
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._namespace_access import dynamic_file_namespace
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex


_OS = frozenset({"os"})
_SYS = frozenset({"sys"})
_PROCESS_STATE_MODULES = _OS | _SYS
_MOCK_FACTORIES = frozenset(
    {
        "unittest.mock.AsyncMock",
        "unittest.mock.MagicMock",
        "unittest.mock.Mock",
        "unittest.mock.NonCallableMagicMock",
        "unittest.mock.NonCallableMock",
    }
)
_SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


class _Mutation(NamedTuple):
    node: ast.expr
    family: str
    subject: str
    remedy: str
    identity: str | None = None


@final
class PreferMonkeypatchForProcessStateInTest(Rule):
    id = "prefer-monkeypatch-for-process-state-in-test"
    code = "SARJ446"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Test mutates process-wide state without a restoring test scope.",
        rationale=(
            "The working directory and Python import registries are shared by every test in the process. A direct "
            "mutation can survive an assertion or setup failure, making later tests depend on execution order."
        ),
        remediation=(
            "Establish restoration in setup with pytest's monkeypatch.chdir, monkeypatch.syspath_prepend, "
            "monkeypatch.setitem, or monkeypatch.delitem so the original state is recorded before the mutation. "
            "Alternatively, explicitly restore the original state with a matching try/finally. Adding monkeypatch "
            "operations only during teardown can undo intended cleanup: undoing a teardown deletion can reinstall "
            "a temporary sys.modules entry. Intentional cleanup with established ownership may use a local, "
            "reasoned SARJ446 suppression."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Teardown ownership and original-state restoration across yield are not inferred. Valid cleanup or restoration may still warn and require a reasoned local suppression.",
            "Only maintained test paths are analyzed. At module scope, standalone sys.modules.setdefault calls in the import block require a literal module name and a direct unittest.mock constructor with literal options.",
            "At collection, file imports require a literal spec name, direct importlib.util factories and a sys.modules[spec.name] assignment immediately followed by spec.loader.exec_module on that module. Cleanup after execution can be skipped on failure.",
            "Earlier dynamic namespace access, registry lookups, dynamic attribute writes or writes to an attribute named like the registry import can hide a file import finding.",
            "The rule covers os.chdir, sys.path.insert(0, ...), and direct sys.modules set, delete, or unused pop operations with an equivalent pytest restoring helper.",
            "Environment variables remain owned by Ruff TID251/B003; argv, locale, timezone, warning filters, and process APIs without an equivalent helper are outside this rule.",
            "Imports and import aliases are resolved conservatively. Indirect container aliases and dynamically selected modules are not inferred.",
        ),
        examples={
            "direct-module-registry-mutation": RuleExample(
                title="Test installs a module without guaranteed restoration",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_plugin.py": "import sys\n\ndef test_plugin(fake_plugin):\n    sys.modules['optional_plugin'] = fake_plugin\n"
                },
                focus_path="tests/test_plugin.py",
                expected_count=1,
                public=True,
            ),
            "scoped-module-registry-mutation": RuleExample(
                title="Pytest restores the module registry after the test",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_plugin.py": "import sys\n\ndef test_plugin(monkeypatch, fake_plugin):\n"
                    "    monkeypatch.setitem(sys.modules, 'optional_plugin', fake_plugin)\n"
                },
                focus_path="tests/test_plugin.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_test_path(path) or context.generated:
            return []
        tree = context.tree
        if tree is None or not _imports_process_state(context):
            return []

        mutations = [
            mutation
            for function in _functions(tree, node_index=context.node_index)
            for mutation in _function_mutations(function, _enclosing_imports(function, context))
        ]
        mutations.extend(_bootstrap_mutations(tree, context))
        mutations.extend(_file_module_mutations(tree, context))
        diagnostics = [
            Diagnostic(
                path=path,
                line=mutation.node.lineno,
                col=mutation.node.col_offset + 1,
                code=self.code,
                message=(
                    f"Direct {mutation.subject} mutation can leak into later tests when this scope exits early. "
                    f"Establish restoration before the setup mutation using {mutation.remedy}, or explicitly restore "
                    "the original state. Teardown-only monkeypatch use can undo intended cleanup."
                ),
                severity=Severity.ERROR,
            )
            for mutation in mutations
        ]
        diagnostics.sort(key=lambda diagnostic: (diagnostic.line, diagnostic.col))
        return diagnostics


def _direct_import(node: ast.expr, context: PythonFileContext) -> str | None:
    root = root_name(node)
    provenance = context.resource_provenance
    if root is None or provenance.wildcard:
        return None
    binding = provenance.runtime_binding(root, node)
    if not isinstance(binding, ast.alias) or _position(binding) >= _position(node):
        return None
    return import_name_for_binding(node, binding, context.parents[binding])


def _imported_modules(statement: ast.Import | ast.ImportFrom) -> Iterator[str]:
    match statement:
        case ast.Import():
            modules = [alias.name for alias in statement.names]
        case ast.ImportFrom(module=str(module)):
            modules = [module, *(f"{module}.{alias.name}" for alias in statement.names)]
        case _:
            return
    for qualified in modules:
        name = qualified
        while name:
            yield name
            name = name.rpartition(".")[0]


def _literal_mock(call: ast.Call, context: PythonFileContext) -> bool:
    return (
        not call.args
        and _direct_import(call.func, context) in _MOCK_FACTORIES
        and all(option.arg is not None and isinstance(option.value, ast.Constant) for option in call.keywords)
    )


def _bootstrap_mutations(tree: ast.Module, context: PythonFileContext) -> Iterator[_Mutation]:
    if "setdefault" not in context.source:
        return
    loaded = {"__main__", "builtins", "sys"}
    for statement in tree.body:
        match statement:
            case ast.Import() | ast.ImportFrom(level=0):
                loaded.update(_imported_modules(statement))
            case ast.Expr(value=ast.Constant()):
                continue
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=registry, attr=method), keywords=[]) as call) if (
                _direct_import(registry, context) == "sys.modules"
            ):
                match method, call.args:
                    case "pop", [ast.Constant(value=str(name)), ast.Constant(value=None)]:
                        loaded.discard(name)
                    case "setdefault", [ast.Constant(value=str(name)), ast.Call() as default] if _literal_mock(
                        default, context
                    ):
                        if name not in loaded:
                            yield _Mutation(
                                call,
                                "modules",
                                "sys.modules.setdefault",
                                "a with patch.dict(sys.modules) block around the mock setup and dependent imports",
                            )
                            loaded.add(name)
                    case _:
                        return
            case _:
                return


def _unchanged_import(node: ast.expr, context: PythonFileContext) -> str | None:
    if root_name(node) in context.resource_provenance.mutated:
        return None
    return _direct_import(node, context)


def _file_module_spec(module: ast.Name, context: PythonFileContext) -> str | None:
    provenance = context.resource_provenance
    match provenance.constructor(module, module):
        case ast.Call(func=factory, args=[ast.Name() as spec], keywords=[]) if (
            _unchanged_import(factory, context) == "importlib.util.module_from_spec"
            and spec.id not in provenance.mutated
        ):
            match provenance.constructor(spec, spec):
                case ast.Call(func=source, args=[ast.Constant(value=str()), _], keywords=[]) if (
                    _unchanged_import(source, context) == "importlib.util.spec_from_file_location"
                ):
                    return spec.id
                case _:
                    return None
        case _:
            return None


def _registry_may_be_rebound(registry: ast.expr, earlier: list[ast.stmt], context: PythonFileContext) -> bool:
    root = root_name(registry)
    return dynamic_file_namespace(_descendants(earlier), context.imports, context.parents) or any(
        (writes := attribute_writes(statement)) is None or root in writes for statement in earlier
    )


def _file_module_mutations(tree: ast.Module, context: PythonFileContext) -> Iterator[_Mutation]:
    if "module_from_spec" not in context.source:
        return
    for index, (registration, execution) in enumerate(pairwise(tree.body)):
        match registration, execution:
            case (
                ast.Assign(targets=[ast.Subscript() as target], value=ast.Name() as module),
                ast.Expr(value=ast.Call(func=execute, args=[ast.Name(id=argument)], keywords=[])),
            ) if (
                module.id == argument
                and _unchanged_import(target.value, context) == "sys.modules"
                and (spec := _file_module_spec(module, context)) is not None
                and dotted_parts(target.slice) == (spec, "name")
                and dotted_parts(execute) == (spec, "loader", "exec_module")
                and not _registry_may_be_rebound(target.value, tree.body[:index], context)
            ):
                yield _Mutation(
                    target,
                    "modules",
                    "sys.modules",
                    "a normal package import or a pytest.MonkeyPatch.context() block with "
                    "patch.setitem(sys.modules, spec.name, module) before exec_module for dataclass lookup, "
                    "keeping dependent imports and uses in scope",
                )
            case _:
                continue


def _imports_process_state(context: PythonFileContext) -> bool:
    for node in context.nodes(ast.Import, ast.ImportFrom):
        if isinstance(node, ast.Import):
            if any(alias.name.partition(".")[0] in _PROCESS_STATE_MODULES for alias in node.names):
                return True
        elif node.level == 0 and node.module in _PROCESS_STATE_MODULES:
            return True
    return False


def _enclosing_imports(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> ImportIndex:
    scopes: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    parent = context.parents.get(function)
    while parent is not None:
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scopes.append(parent)
        parent = context.parents.get(parent)
    imports = context.module_imports
    for scope in reversed(scopes):
        local = _local_imports(scope)
        bindings = {name: target for name, target in imports.bindings.items() if name not in local.shadowed_names}
        bindings.update(local.bindings)
        imports = ImportIndex(MappingProxyType(bindings), imports.shadowed_names | local.shadowed_names)
    return imports


def _local_imports(function: ast.FunctionDef | ast.AsyncFunctionDef) -> ImportIndex:
    imports = ImportIndex.from_tree(ast.Module(body=[function, *function.body], type_ignores=[]))
    imported_names = {
        node.asname or node.name.partition(".")[0] for node in _lexical_nodes(function) if isinstance(node, ast.alias)
    }
    return ImportIndex(imports.bindings, imports.shadowed_names | (imported_names - imports.bindings.keys()))


def _functions(
    tree: ast.Module, *, node_index: NodeIndex | None = None
) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    yield from nodes(tree, ast.FunctionDef, ast.AsyncFunctionDef, index=node_index)


def _function_mutations(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    module_imports: ImportIndex,
) -> list[_Mutation]:
    local_imports = _local_imports(function)
    nodes = tuple(_lexical_nodes(function))
    parents = {child: parent for parent in nodes for child in child_nodes(parent)}
    mutations: list[_Mutation] = []
    for node in nodes:
        mutation = _mutation(node, parents, module_imports, local_imports)
        if mutation is None or _import_root_rebound_before(function, mutation.node, module_imports, local_imports):
            continue
        mutations.append(mutation)
    restored = _restored_mutations(nodes, mutations, module_imports, local_imports)
    return [mutation for mutation in mutations if mutation.node not in restored]


def _lexical_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    stack: list[ast.AST] = [node for node in reversed(function.body) if not isinstance(node, _SCOPE_NODES)]
    while stack:
        node = stack.pop()
        yield node
        for child in reversed(list(child_nodes(node))):
            if isinstance(child, _SCOPE_NODES):
                continue
            stack.append(child)


def _mutation(
    node: ast.AST,
    parents: dict[ast.AST, ast.AST],
    module_imports: ImportIndex,
    local_imports: ImportIndex,
) -> _Mutation | None:
    if (
        isinstance(node, ast.Call)
        and (mutation := _call_mutation(node, parents, module_imports, local_imports)) is not None
    ):
        return mutation
    target: ast.expr | None = None
    match node:
        case ast.Assign():
            target = next(
                (item for item in node.targets if _is_modules_item(item, module_imports, local_imports)), None
            )
        case ast.AnnAssign() | ast.AugAssign():
            target = node.target
        case _:
            pass
    if target is not None and _is_modules_item(target, module_imports, local_imports):
        return _Mutation(
            target,
            "modules",
            "sys.modules",
            "monkeypatch.setitem(sys.modules, key, value)",
            _item_key(target),
        )
    if isinstance(node, ast.Delete):
        target = next((item for item in node.targets if _is_modules_item(item, module_imports, local_imports)), None)
        if target is not None:
            return _Mutation(
                target,
                "modules",
                "sys.modules",
                "monkeypatch.delitem(sys.modules, key)",
                _item_key(target),
            )
    return None


def _call_mutation(
    call: ast.Call,
    parents: dict[ast.AST, ast.AST],
    module_imports: ImportIndex,
    local_imports: ImportIndex,
) -> _Mutation | None:
    if _resolves(call.func, module_imports, local_imports, sources=_OS, symbol="chdir"):
        return _Mutation(call, "cwd", "working-directory", "monkeypatch.chdir(path)")
    if (
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "insert"
        and _resolves(call.func.value, module_imports, local_imports, sources=_SYS, symbol="path")
        and call.args
        and _is_zero(call.args[0])
    ):
        identity = ast.dump(call.args[1], include_attributes=False) if len(call.args) > 1 else None
        return _Mutation(call, "path", "sys.path", "monkeypatch.syspath_prepend(path)", identity)
    if (
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "pop"
        and _resolves(call.func.value, module_imports, local_imports, sources=_SYS, symbol="modules")
        and isinstance(parents.get(call), ast.Expr)
    ):
        identity = ast.dump(call.args[0], include_attributes=False) if call.args else None
        return _Mutation(
            call,
            "modules",
            "sys.modules",
            "monkeypatch.delitem(sys.modules, key, raising=False)",
            identity,
        )
    return None


def _is_modules_item(node: ast.expr, module_imports: ImportIndex, local_imports: ImportIndex) -> bool:
    return isinstance(node, ast.Subscript) and _resolves(
        node.value,
        module_imports,
        local_imports,
        sources=_SYS,
        symbol="modules",
    )


def _item_key(node: ast.expr) -> str | None:
    return ast.dump(node.slice, include_attributes=False) if isinstance(node, ast.Subscript) else None


def _is_zero(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and not isinstance(node.value, bool) and node.value == 0


def _resolves(
    node: ast.expr,
    module_imports: ImportIndex,
    local_imports: ImportIndex,
    *,
    sources: frozenset[str],
    symbol: str,
) -> bool:
    root = node
    while isinstance(root, ast.Attribute):
        root = root.value
    if isinstance(root, ast.Name) and (root.id in local_imports.bindings or root.id in local_imports.shadowed_names):
        return local_imports.resolves(node, sources=sources, symbol=symbol)
    return module_imports.resolves(node, sources=sources, symbol=symbol)


def _import_root_rebound_before(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    use: ast.AST,
    module_imports: ImportIndex,
    local_imports: ImportIndex,
) -> bool:
    roots = {
        node.id
        for node in walk_ast(use)
        if isinstance(node, ast.Name) and (node.id in module_imports.bindings or node.id in local_imports.bindings)
    }
    parameters = {
        argument.arg
        for argument in (
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
        )
    }
    if not roots.isdisjoint(parameters):
        return True
    use_position = _position(use)
    return any(
        isinstance(node, ast.Name)
        and isinstance(node.ctx, (ast.Store, ast.Del))
        and node.id in roots
        and _position(node) < use_position
        for node in _lexical_nodes(function)
    )


def _position(node: ast.AST) -> AstPosition:
    return ast_position(node, missing=0)


def _restored_mutations(
    nodes: tuple[ast.AST, ...],
    mutations: list[_Mutation],
    module_imports: ImportIndex,
    local_imports: ImportIndex,
) -> set[ast.AST]:
    restored: set[ast.AST] = set()
    for node in nodes:
        if not isinstance(node, (ast.Try, ast.TryStar)) or not node.finalbody:
            continue
        restored.update(_restored_for_try(node, mutations, module_imports, local_imports))
    return restored


def _restored_for_try(
    node: ast.Try | ast.TryStar,
    mutations: list[_Mutation],
    module_imports: ImportIndex,
    local_imports: ImportIndex,
) -> set[ast.AST]:
    protected_nodes = set(_descendants(node.body))
    final_nodes = set(_descendants(node.finalbody))
    protected = [mutation for mutation in mutations if mutation.node in protected_nodes]
    final = [mutation for mutation in mutations if mutation.node in final_nodes]
    restored: set[ast.AST] = set()
    for mutation in protected:
        matching = next((item for item in final if _same_state(mutation, item)), None)
        if matching is not None:
            restored.update((mutation.node, matching.node))
            continue
        if mutation.family == "path" and _finalbody_removes_path(
            node.finalbody,
            mutation.identity,
            module_imports,
            local_imports,
        ):
            restored.add(mutation.node)
    return restored


def _descendants(statements: Iterable[ast.stmt]) -> Iterator[ast.AST]:
    for statement in statements:
        yield from walk_ast(statement)


def _same_state(left: _Mutation, right: _Mutation) -> bool:
    return left.family == right.family and (left.identity is None or left.identity == right.identity)


def _finalbody_removes_path(
    statements: list[ast.stmt],
    identity: str | None,
    module_imports: ImportIndex,
    local_imports: ImportIndex,
) -> bool:
    if identity is None:
        return False
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "remove"
        and _resolves(node.func.value, module_imports, local_imports, sources=_SYS, symbol="path")
        and bool(node.args)
        and ast.dump(node.args[0], include_attributes=False) == identity
        for statement in statements
        for node in walk_ast(statement)
    )
