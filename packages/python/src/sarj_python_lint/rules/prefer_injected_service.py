from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_index import has_own_yield, walk as walk_ast
from sarj_python_lint.rules._ast_names import self_field as _self_field
from sarj_python_lint.rules._declared_contracts import DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._fixture_contracts import PORT_BASES, abstract_contract
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._value_models import value_model
from sarj_python_lint.rules.require_explicit_service_contract import (
    is_service_role,
    operations_for_fields,
    psycopg_handle_fields,
)
from sarj_python_lint.rules.require_port_for_service import class_methods, is_data_type, self_stored_parameters


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import SourceUnit


_WORKER = "class Worker:\n    def __init__(self, store):\n        self.store = store\n    def run(self):\n        return self.store.load()\n"
_BAD = (
    _WORKER
    + "class Consumer:\n    def __init__(self, store):\n        self.store = store\n    def run(self):\n        return Worker(self.store).run()\n"
)
_GOOD = (
    _WORKER
    + "class Consumer:\n    def __init__(self, worker):\n        self.worker = worker\n    def run(self):\n        return self.worker.run()\n\ndef compose(store):\n    return Consumer(Worker(store))\n"
)
_CONTRACTED = (
    "import abc\nfrom typing import override\n\n\n"
    "class RateSource(abc.ABC):\n    @abc.abstractmethod\n    def rate(self, currency): ...\n\n\n"
    "class StoredRates(RateSource):\n    def __init__(self, store):\n        self.store = store\n\n"
    "    @override\n    def rate(self, currency):\n        return self.store.latest(currency)\n\n\n"
)
_OWNED_RATES = _CONTRACTED + (
    "class Invoices:\n    def __init__(self, store):\n        self.rates = StoredRates(store)\n\n"
    "    def total(self, invoice):\n        return invoice.amount * self.rates.rate(invoice.currency)\n"
)
_INJECTED_RATES = _CONTRACTED + (
    "class Invoices:\n    def __init__(self, rates: RateSource):\n        self.rates = rates\n\n"
    "    def total(self, invoice):\n        return invoice.amount * self.rates.rate(invoice.currency)\n"
)
_IO_SUFFIXES = ("Store", "Service", "Repository")
_RECORD_SOURCES: Final = frozenset({"dataclasses"})
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


@final
class PreferInjectedService(ProjectRule):
    id = "prefer-injected-service"
    code = "SARJ564"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Inject a service instead of constructing it from dependencies already available to the consumer.",
        rationale="Hardwired collaborator construction hides its lifetime and prevents callers from substituting the service directly.",
        remediation="Construct the collaborator at the application's composition boundary with the appropriate lifetime and inject it into the consumer. Do not introduce a global singleton or share request-specific state.",
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Warning-stage Python policy, based on resolved first-party class behavior rather than service names. A collaborator must directly retain constructor arguments and invoke them through a public operation.",
            "Covers construction retained by the consumer's constructor or immediately followed by a service operation. All arguments must be constructor parameters or directly retained consumer dependencies. Runtime arguments, returned factories, composition containers, tests and generated files are excluded.",
            "A collaborator that implements first-party abstract classes, or a NamedTuple or frozen dataclass whose methods call a service held in one of its fields, is a warning, and only when the consumer's constructor retains it. A field counts as a service when its annotation names a first-party class that is not a data type.",
            "Other inherited implementations, decorated methods, class-level state or descriptors, resource lifecycles, generators, instance-field reassignment, expanded arguments, reexports, unknown constructors and ambiguous bindings abstain. Local construction followed by later local-variable use is not inferred.",
            "Inside a method of a store or service class (a service role or a class retaining a psycopg handle), constructing a first-party class that retains a psycopg connection, cursor or pool, or whose name ends in Store, Service or Repository, is reported whatever its arguments. A directly returned construction is treated as a factory and excluded.",
            "Source inspection cannot establish every ownership or lifetime requirement. Review warning findings before changing composition; no automatic rewrite is offered.",
        ),
        examples={
            "constructs-service-during-operation": RuleExample(
                title="The consumer hardwires a collaborator using an existing dependency",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": _BAD},
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "injects-composed-service": RuleExample(
                title="The composition boundary supplies the collaborator",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/service.py": _GOOD},
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "constructs-contract-implementation": RuleExample(
                title="The constructor builds an implementation of a contract",
                outcome=ExampleOutcome.MATCH,
                files={"app/invoices.py": _OWNED_RATES},
                focus_path="app/invoices.py",
                expected_count=1,
                public=True,
                scenario="contract",
            ),
            "injects-contract": RuleExample(
                title="The consumer takes the contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/invoices.py": _INJECTED_RATES},
                focus_path="app/invoices.py",
                expected_count=0,
                public=True,
                scenario="contract",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        if context.has_wildcard_import or context.dynamic_namespace:
            return []
        contracts: DeclaredContracts | None = None
        diagnostics: list[Diagnostic] = []
        changed_fields: dict[ast.ClassDef, frozenset[str]] = {}
        services: dict[ast.ClassDef, bool] = {}
        for call in context.nodes(ast.Call):
            method = _enclosing_method(call, context)
            owner = context.parents.get(method) if method is not None else None
            if method is None or not isinstance(owner, ast.ClassDef):
                continue
            if contracts is None:
                contracts = DeclaredContracts(context)
            severity = Severity.ERROR
            if (name := _composed_service(call, method, owner, contracts, changed_fields)) is not None:
                message = _composition_message(name)
            elif (name := _io_collaborator(call, owner, contracts, services)) is not None:
                message = f"Inject {name} through the constructor instead of constructing this I/O collaborator inside a store or service method; compose it once at the application boundary."
            elif (name := _retained_service(call, method, owner, contracts, changed_fields)) is not None:
                message = _composition_message(name)
                severity = Severity.WARNING
            else:
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=severity,
                    message=message,
                )
            )
        return diagnostics


def _composition_message(name: str) -> str:
    return f"Inject {name} instead of constructing it from the consumer's dependencies; compose it with the appropriate lifetime at the application boundary."


def _composed_service(
    call: ast.Call,
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    owner: ast.ClassDef,
    contracts: DeclaredContracts,
    changed_fields: dict[ast.ClassDef, frozenset[str]],
) -> str | None:
    if (
        not _stable_arguments(call, method, owner, contracts.context, changed_fields)
        or (collaborator := contracts.class_type(call.func, at=call)) is None
    ):
        return None
    operations = _service_operations(collaborator.declaration)
    if not operations or not _used_as_service(call, owner, operations, contracts.context):
        return None
    return collaborator.declaration.name


def _retained_service(
    call: ast.Call,
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    owner: ast.ClassDef,
    contracts: DeclaredContracts,
    changed_fields: dict[ast.ClassDef, frozenset[str]],
) -> str | None:
    context = contracts.context
    if (
        contracts.unit is None
        or method.name != "__init__"
        or not isinstance(context.parents.get(call), ast.Assign | ast.AnnAssign)
        or not _stable_arguments(call, method, owner, context, changed_fields)
        or (collaborator := _first_party_class(call.func, contracts, contracts.unit)) is None
    ):
        return None
    operations = _contract_operations(collaborator, contracts) or _record_operations(collaborator, contracts)
    if not operations or not _used_as_service(call, owner, operations, context):
        return None
    return collaborator.declaration.name


def _first_party_class(expression: ast.expr, contracts: DeclaredContracts, unit: SourceUnit) -> DeclaredClass | None:
    summary = contracts.project.class_for(unit, expression)
    provider = contracts.project.source_unit(summary.symbol.module) if summary is not None else None
    if summary is None or provider is None or provider.tree is None:
        return None
    return next(
        (
            DeclaredClass(provider, item)
            for item in provider.tree.body
            if isinstance(item, ast.ClassDef) and item.name == summary.symbol.name
        ),
        None,
    )


def _contract_operations(model: DeclaredClass, contracts: DeclaredContracts) -> frozenset[str]:
    node = model.declaration
    imports = contracts.imports_for(model.unit)
    constructor = next((method for method in class_methods(node) if method.name == "__init__"), None)
    if (
        constructor is None
        or not node.bases
        or node.keywords
        or any(not imports.resolves(item, sources=TYPING_SOURCES, symbol="final") for item in node.decorator_list)
        or any(
            (parent := _first_party_class(base, contracts, model.unit)) is None
            or not contracts.inherits(parent, PORT_BASES)
            or not abstract_contract(parent, contracts)
            for base in node.bases
        )
    ):
        return frozenset()
    return _stateless_operations(node, _constructor_fields(constructor), imports)


def _record_operations(model: DeclaredClass, contracts: DeclaredContracts) -> frozenset[str]:
    node = model.declaration
    imports = contracts.imports_for(model.unit)
    if not _immutable_record(node, imports):
        return frozenset()
    services = frozenset(
        item.target.id
        for item in node.body
        if isinstance(item, ast.AnnAssign)
        and isinstance(item.target, ast.Name)
        and (declared := _first_party_class(item.annotation, contracts, model.unit)) is not None
        and not is_data_type(declared.declaration)
        and not value_model(declared, contracts)
    )
    return _stateless_operations(node, services, imports)


def _immutable_record(node: ast.ClassDef, imports: ImportIndex) -> bool:
    match node:
        case ast.ClassDef(bases=[base], decorator_list=[]):
            return imports.resolves(base, sources=TYPING_SOURCES, symbol="NamedTuple")
        case ast.ClassDef(bases=[], decorator_list=[ast.Call(func=decorator, keywords=options)]):
            return imports.resolves(decorator, sources=_RECORD_SOURCES, symbol="dataclass") and any(
                option.arg == "frozen" and isinstance(option.value, ast.Constant) and option.value.value is True
                for option in options
            )
        case _:
            return False


def _stateless_operations(node: ast.ClassDef, fields: frozenset[str], imports: ImportIndex) -> frozenset[str]:
    if any(
        isinstance(item, ast.Assign | ast.AugAssign) or (isinstance(item, ast.AnnAssign) and item.value is not None)
        for item in node.body
    ) or any(
        method.name.startswith("__")
        or has_own_yield(method)
        or _written_fields(method)
        or any(not imports.resolves(item, sources=TYPING_SOURCES, symbol="override") for item in method.decorator_list)
        for method in class_methods(node)
        if method.name != "__init__"
    ):
        return frozenset()
    return operations_for_fields(node, fields, imports)


def _io_collaborator(
    call: ast.Call, owner: ast.ClassDef, contracts: DeclaredContracts, services: dict[ast.ClassDef, bool]
) -> str | None:
    context = contracts.context
    if contracts.unit is None or isinstance(context.parents.get(call), ast.Return):
        return None
    if owner not in services:
        services[owner] = is_service_role(owner, context) or bool(psycopg_handle_fields(owner, context.imports))
    if not services[owner]:
        return None
    collaborator = _first_party_class(call.func, contracts, contracts.unit)
    if collaborator is None or collaborator.declaration is owner:
        return None
    declaration = collaborator.declaration
    if psycopg_handle_fields(declaration, contracts.imports_for(collaborator.unit)) or (
        declaration.name.endswith(_IO_SUFFIXES) and not is_data_type(declaration)
    ):
        return declaration.name
    return None


def _enclosing_method(call: ast.Call, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    node: ast.AST = call
    while (parent := context.parents.get(node)) is not None:
        if not isinstance(parent, _SCOPES):
            node = parent
            continue
        if not isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
            return None
        owner = context.parents.get(parent)
        if not isinstance(owner, ast.ClassDef) or is_data_type(owner):
            return None
        if any(item.name in {"__enter__", "__aenter__", "__exit__", "__aexit__"} for item in class_methods(owner)):
            return None
        positional = [*parent.args.posonlyargs, *parent.args.args]
        if (
            all(
                context.imports.resolves(item, sources=TYPING_SOURCES, symbol="override")
                for item in parent.decorator_list
            )
            and not has_own_yield(parent)
            and positional
            and positional[0].arg == "self"
        ):
            return parent
        return None
    return None


def _stable_arguments(
    call: ast.Call,
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    owner: ast.ClassDef,
    context: PythonFileContext,
    changed_fields: dict[ast.ClassDef, frozenset[str]],
) -> bool:
    values = [*call.args, *(keyword.value for keyword in call.keywords)]
    if not values or any(keyword.arg is None for keyword in call.keywords):
        return False
    constructor = next((item for item in class_methods(owner) if item.name == "__init__"), None)
    if constructor is None:
        return False
    arguments = [*constructor.args.posonlyargs, *constructor.args.args, *constructor.args.kwonlyargs]
    parameters = set(arguments[1:])
    stored = self_stored_parameters(constructor, context.imports)
    fields = frozenset(field for names in stored.fields_by_parameter.values() for field in names)
    changed = changed_fields.get(owner)
    if changed is None:
        changed = _nonconstructor_written_fields(owner, constructor)
        changed_fields[owner] = changed
    provenance = context.static_resource_provenance
    receiver = (method.args.posonlyargs + method.args.args)[0]
    return all(
        (isinstance(value, ast.Name) and method is constructor and provenance.binding(value.id, value) in parameters)
        or (
            isinstance(value, ast.Attribute)
            and _self_field(value) in fields - changed
            and provenance.binding("self", value) is receiver
        )
        for value in values
    )


def _nonconstructor_written_fields(
    owner: ast.ClassDef, constructor: ast.FunctionDef | ast.AsyncFunctionDef
) -> frozenset[str]:
    return frozenset(
        field for method in class_methods(owner) if method is not constructor for field in _written_fields(method)
    )


def _written_fields(method: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    return frozenset(
        field
        for node in walk_ast(method)
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store | ast.Del)
        if (field := _self_field(node)) is not None
    )


def _service_operations(node: ast.ClassDef) -> frozenset[str]:
    if node.bases or node.keywords or is_data_type(node):
        return frozenset()
    if any(isinstance(item, ast.Assign | ast.AnnAssign | ast.AugAssign) for item in node.body):
        return frozenset()
    methods = class_methods(node)
    if any(method.decorator_list or (method.name.startswith("__") and method.name != "__init__") for method in methods):
        return frozenset()
    constructor = next((method for method in methods if method.name == "__init__"), None)
    if constructor is None or constructor.decorator_list or constructor.args.vararg or constructor.args.kwarg:
        return frozenset()
    if any(has_own_yield(method) or _written_fields(method) for method in methods if method is not constructor):
        return frozenset()
    fields = _constructor_fields(constructor)
    return operations_for_fields(node, fields, ImportIndex.from_tree(ast.Module(body=[node], type_ignores=[])))


def _constructor_fields(constructor: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    parameters = {
        item.arg for item in (*constructor.args.posonlyargs, *constructor.args.args, *constructor.args.kwonlyargs)
    } - {"self"}
    fields: set[str] = set()
    for statement in constructor.body:
        if (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        ):
            continue
        if not isinstance(statement, ast.Assign | ast.AnnAssign) or not isinstance(statement.value, ast.Name):
            return frozenset()
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        if statement.value.id not in parameters:
            return frozenset()
        for target in targets:
            field = _self_field(target)
            if field is None:
                return frozenset()
            fields.add(field)
    return frozenset(fields)


def _used_as_service(
    call: ast.Call, owner: ast.ClassDef, operations: frozenset[str], context: PythonFileContext
) -> bool:
    parent = context.parents.get(call)
    match parent:
        case ast.Attribute() if parent.value is call and parent.attr in operations:
            operation = context.parents.get(parent)
            return isinstance(operation, ast.Call) and operation.func is parent
        case ast.Assign() | ast.AnnAssign() if parent.value is call:
            method = _enclosing_method(call, context)
            if method is None or method.name != "__init__":
                return False
            targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
            fields = frozenset(field for target in targets if (field := _self_field(target)) is not None)
            return bool(operations_for_fields(owner, fields, context.imports))
        case _:
            pass
    return False
