from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import module_rebindings, scope_bound_names
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_values, assignment_names, expression_root, terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Container, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_NON_SLOT_ANNOTATIONS: Final = frozenset(
    {
        "dataclasses.InitVar",
        "dataclasses.KW_ONLY",
        "typing.ClassVar",
        "typing_extensions.ClassVar",
    }
)
_FINAL_DECORATORS: Final = frozenset({"typing.final", "typing_extensions.final"})
_GENERIC_BASES: Final = frozenset({"typing.Generic", "typing_extensions.Generic"})
_CACHED_PROPERTY_DECORATORS: Final = frozenset({"functools.cached_property"})
_CUSTOM_ATTR_DUNDERS: Final = frozenset(
    {
        "__delattr__",
        "__getattr__",
        "__getattribute__",
        "__getstate__",
        "__setattr__",
        "__setstate__",
    }
)
_REFLECTIVE_NAMES: Final = frozenset({"delattr", "setattr", "vars"})
_REFLECTIVE_ATTRS: Final = frozenset({"__delattr__", "__dict__", "__orig_class__", "__setattr__"})
_OBJECT_SETATTR_ARITY: Final = 3

_INERT_METHOD_DECORATORS: Final = frozenset(
    {
        "abc.abstractmethod",
        "builtins.classmethod",
        "builtins.property",
        "builtins.staticmethod",
        "contextlib.asynccontextmanager",
        "contextlib.contextmanager",
        "functools.cache",
        "functools.lru_cache",
        "typing.final",
        "typing.overload",
        "typing.override",
        "typing_extensions.final",
        "typing_extensions.overload",
        "typing_extensions.override",
    }
)
_BUILTIN_NAMES: Final = frozenset(dir(builtins))
_PROPERTY_ACCESSORS: Final = frozenset({"deleter", "getter", "setter"})
_FIELD_SPECIFIERS: Final = frozenset({"dataclasses.field", "pydantic.Field"})

_WEAKREF_ADVICE: Final = " Also add `weakref_slot=True` if its instances are weakly referenced."

_BAD_EXAMPLE = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class _Scheduled:
    token: str
    deadline: float
"""

_GOOD_EXAMPLE = """\
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class _Scheduled:
    token: str
    deadline: float
"""


@dataclass(frozen=True, slots=True)
class _ParsedDecorators:
    dataclass_decorator: ast.expr
    is_final: bool


@final
class PreferDataclassSlots(ProjectRule):
    id = "prefer-dataclass-slots"
    code = "SARJ712"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare slots=True on compatible dataclasses to forbid dynamic attributes and cut per-instance memory.",
        rationale=(
            "Without `slots=True`, every dataclass instance allocates a mutable `__dict__`. That increases memory "
            "overhead and allows misspelled or ad-hoc attribute assignments to attach undeclared state at runtime."
        ),
        remediation=(
            "Add `slots=True` to `@dataclass(...)`, plus `weakref_slot=True` when instances are weakly referenced, "
            "or pass `slots=False` explicitly when a `__dict__` is required."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Checks module-level `dataclasses.dataclass` classes with no base classes other than "
                "`Generic[...]`, no extra decorators beyond `@final`, and no explicit `slots` or `weakref_slot` keyword."
            ),
            (
                "Skips classes that define `__slots__`, use `@cached_property`, define custom attribute or pickle "
                "dunders, write undeclared attributes on `self`, reference `__dict__`/`vars`/`setattr`/`delattr`/"
                "`__orig_class__`/`super`, or may be subclassed in the project."
            ),
            (
                "Safe autofixes are emitted for non-generic private (`_Name`) or `@final` dataclasses with single-line "
                "or comment-free multi-line decorators in modules without reflective attribute access "
                "(`__dict__`, `__orig_class__`, `vars`, `setattr`, `delattr`) or `weakref`. A class is left for review "
                "when slots could change it: its own `__init__` or `init=False`, a method named like a field, an unknown method "
                "decorator, a default that may be a descriptor, a field read on the class itself, a class with a "
                "field default that is assigned, returned, stored in a collection or passed to a call, a public class with a field "
                "default, which another file may read as `Name.field`, or a function that stores an attribute the class "
                "doesn't declare on a parameter of this class, or on another variable when it has an untyped parameter, "
                "is defined in the class, or reaches the class through a name, a module variable, a field or a function "
                "of the file. Other undeclared attributes, such as those stored by another file, are not seen."
            ),
            (
                "On Python 3.10, calling a frozen slotted generic through a subscript (`Box[int](1)`) raises "
                "`TypeError`; construct it without the subscript."
            ),
            "Tests, test-support modules, and generated files are excluded.",
        ),
        examples={
            "dataclass-without-slots": RuleExample(
                title="A compatible dataclass omits slots=True",
                outcome=ExampleOutcome.MATCH,
                files={"app/states.py": _BAD_EXAMPLE},
                focus_path="app/states.py",
                expected_count=1,
                public=True,
                fixed_files={"app/states.py": _GOOD_EXAMPLE},
            ),
            "dataclass-with-slots": RuleExample(
                title="A slotted dataclass forbids dynamic attributes",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/states.py": _GOOD_EXAMPLE},
                focus_path="app/states.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "dataclass" not in context.symbol_source
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        tree = context.tree
        if tree is None or context.has_wildcard_import:
            return []
        candidates = [node for node in tree.body if isinstance(node, ast.ClassDef) and not node.keywords]
        if not candidates:
            return []
        return self._findings(context, tree, candidates)

    def _findings(
        self,
        context: PythonFileContext,
        tree: ast.Module,
        candidates: Sequence[ast.ClassDef],
    ) -> list[Diagnostic]:
        origins = AnnotationOrigins(context)
        rebound = module_rebindings(tree)
        uses_weakref = _module_uses_weakref(tree)
        module_clean = not uses_weakref and not _module_has_reflective_access(tree)
        local_bases = _local_base_names(tree)
        findings: list[Diagnostic] = []
        for node in candidates:
            if (
                node.name in rebound
                or not _has_only_generic_bases(node, origins)
                or (parsed := _parse_decorators(node, origins)) is None
            ):
                continue
            decorator = parsed.dataclass_decorator
            if (
                _is_suppressed(context, self.code, node.lineno, decorator.lineno)
                or not _is_slots_compatible(node, context, origins)
                or node.name in local_bases
                or _is_subclassed_in_project(context, node.name)
            ):
                continue
            fixes = (
                _build_fix(decorator, context)
                if module_clean
                and not node.bases
                and (node.name.startswith("_") or parsed.is_final)
                and not _disables_init(decorator)
                and _slots_keep_behaviour(node, context, origins)
                else ()
            )
            findings.append(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    (
                        f"Add `slots=True` to dataclass `{node.name}` to prevent dynamic attributes "
                        "and reduce per-instance memory."
                        f"{_WEAKREF_ADVICE if uses_weakref else ''}"
                    ),
                    severity=Severity.ERROR,
                    fixes=fixes,
                )
            )
        return findings


def _disables_init(decorator: ast.expr) -> bool:
    return isinstance(decorator, ast.Call) and any(
        keyword.arg == "init" and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is True)
        for keyword in decorator.keywords
    )


def _slots_keep_behaviour(node: ast.ClassDef, context: PythonFileContext, origins: AnnotationOrigins) -> bool:
    if (tree := context.tree) is None:
        return False
    slots = _declared_slot_fields(node, context)
    fields = {
        statement.target.id: statement.value
        for statement in node.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and statement.target.id in slots
    }
    methods = [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]
    has_defaults = any(_sets_class_attribute(value, node, origins) for value in fields.values())
    return (
        not any(method.name in fields or method.name == "__init__" for method in methods)
        and all(_is_inert_decorator(item, method, origins) for method in methods for item in method.decorator_list)
        and all(_is_plain_default(value, node, tree, origins) for value in fields.values())
        and (node.name.startswith("_") or not has_defaults)
        and not any(_reads_class_state(child, node.name, fields) for child in walk_ast(tree))
        and not _is_used_beyond_slots(node, slots, context, has_defaults=has_defaults)
    )


def _is_used_beyond_slots(
    node: ast.ClassDef, slots: AbstractSet[str], context: PythonFileContext, *, has_defaults: bool
) -> bool:
    writable = slots | _property_setter_names(node)
    return any(
        _adds_instance_attribute(child, node, writable, context)
        or (has_defaults and _hands_out_class(child, node.name, context))
        for child in context.nodes(ast.Attribute, ast.Name)
    )


def _is_inert_decorator(decorator: ast.expr, method: ast.AST, origins: AnnotationOrigins) -> bool:
    match decorator:
        case ast.Attribute(value=ast.Name(), attr=attr) if attr in _PROPERTY_ACCESSORS:
            return True
        case ast.Call(func=target):
            return _qualified(target, method, origins) in _INERT_METHOD_DECORATORS
        case _:
            return _qualified(decorator, method, origins) in _INERT_METHOD_DECORATORS


def _is_plain_default(value: ast.expr | None, node: ast.ClassDef, tree: ast.Module, origins: AnnotationOrigins) -> bool:
    match value:
        case ast.Call(func=target, keywords=keywords) if _qualified(target, node, origins) in _FIELD_SPECIFIERS:
            defaults = [*value.args, *(keyword.value for keyword in keywords if keyword.arg in {None, "default"})]
            return all(_is_plain_value(default, node, tree, origins) for default in defaults)
        case None:
            return True
        case _:
            return _is_plain_value(value, node, tree, origins)


def _sets_class_attribute(value: ast.expr | None, node: ast.ClassDef, origins: AnnotationOrigins) -> bool:
    match value:
        case ast.Call(func=target, keywords=keywords) if _qualified(target, node, origins) in _FIELD_SPECIFIERS:
            return bool(value.args) or any(keyword.arg in {None, "default"} for keyword in keywords)
        case _:
            return value is not None


def _is_plain_value(value: ast.expr, node: ast.ClassDef, tree: ast.Module, origins: AnnotationOrigins) -> bool:
    match value:
        case ast.Call():
            return _is_builtin_value_call(value, node, origins)
        case ast.Name(id=name):
            return all(
                _is_builtin_value_call(assigned, node, origins)
                for target, assigned in assigned_values(tree.body)
                if name in assignment_names(target) and isinstance(assigned, ast.Call)
            )
        case _:
            return True


def _is_builtin_value_call(call: ast.Call, node: ast.ClassDef, origins: AnnotationOrigins) -> bool:
    qualified = _qualified(call.func, node, origins) or ""
    return qualified.startswith("builtins.") and qualified not in _INERT_METHOD_DECORATORS


def _qualified(target: ast.expr, node: ast.AST, origins: AnnotationOrigins) -> str | None:
    if isinstance(target, ast.Name) and target.id in _BUILTIN_NAMES and origins.builtin(target, target.id, node):
        return f"builtins.{target.id}"
    return origins.qualified(target, node)


def _reads_class_state(node: ast.AST, class_name: str, fields: Container[str]) -> bool:
    match node:
        case ast.Name(id="__class__"):
            return True
        case ast.Attribute(value=ast.Name(id=owner), attr=attr):
            return owner in {class_name, "cls"} and attr in fields
        case ast.Attribute(value=ast.Call(func=ast.Name(id="type")) | ast.Attribute(attr="__class__"), attr=attr):
            return attr in fields
        case ast.Call(func=target):
            return terminal_name(target) == "update_wrapper"
        case _:
            return False


def _adds_instance_attribute(
    node: ast.AST, owner: ast.ClassDef, writable: Container[str], context: PythonFileContext
) -> bool:
    match node:
        case ast.Attribute(value=ast.Name(id="self")) if _is_in_class(node, context):
            return False
        case ast.Attribute(value=receiver, attr=attr, ctx=ast.Store() | ast.Del()) if attr not in writable:
            return _may_hold_instance(receiver, owner, context)
        case _:
            return False


def _is_in_class(node: ast.AST, context: PythonFileContext) -> bool:
    owner = context.parents.get(node)
    while owner is not None and not isinstance(owner, ast.ClassDef):
        owner = context.parents.get(owner)
    return owner is not None


def _may_hold_instance(receiver: ast.expr, owner: ast.ClassDef, context: PythonFileContext) -> bool:
    function = context.parents.get(receiver)
    while function is not None and not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        function = context.parents.get(function)
    holders = _holders(owner, context)
    if function is None:
        return _module_variable_reaches(expression_root(receiver) or "", holders, context)
    parameters = {node.arg: node.annotation for node in walk_ast(function.args) if isinstance(node, ast.arg)}
    if isinstance(receiver, ast.Name) and receiver.id in parameters:
        annotation = parameters[receiver.id]
        return annotation is None or _names_any(annotation, {owner.name, "object", "Any"})
    return (
        any(annotation is None and name not in {"cls", "self"} for name, annotation in parameters.items())
        or _reaches(function, holders, context)
        or any(node is function for node in walk_ast(owner))
    )


def _holders(owner: ast.ClassDef, context: PythonFileContext) -> frozenset[str]:
    fields = (
        (item.name, field.annotation)
        for item in context.nodes(ast.ClassDef)
        for field in item.body
        if isinstance(field, ast.AnnAssign)
    )
    return frozenset({owner.name, *(name for name, annotation in fields if _names_any(annotation, {owner.name}))})


def _module_variable_reaches(name: str, holders: AbstractSet[str], context: PythonFileContext) -> bool:
    bound = context.binding_inventory.bindings.get(context.tree, {}).get(name, ())
    statements = [context.parents.get(node) for node in bound if not isinstance(node, ast.alias)]
    return not bound or any(statement is None or _reaches(statement, holders, context) for statement in statements)


def _reaches(tree: ast.AST, holders: AbstractSet[str], context: PythonFileContext) -> bool:
    called = {
        name for node in walk_ast(tree) if isinstance(node, ast.Call) and (name := terminal_name(node.func)) is not None
    }
    module = context.binding_inventory.bindings.get(context.tree, {})
    loaded = {node.id for node in walk_ast(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    globals_read = (
        statement
        for name in loaded
        for node in module.get(name, ())
        if isinstance(node, ast.Name) and (statement := context.parents.get(node)) is not None
    )
    return (
        _names_any(tree, holders)
        or any(_names_any(statement, holders) for statement in globals_read)
        or any(
            _names_any(node, holders)
            for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if node.name in called
        )
    )


def _names_any(tree: ast.AST, names: AbstractSet[str]) -> bool:
    for node in walk_ast(tree):
        match node:
            case ast.Name(id=name) if name in names:
                return True
            case ast.Constant(value=str() as text) if any(name in text for name in names):
                return True
            case _:
                pass
    return False


def _hands_out_class(node: ast.AST, class_name: str, context: PythonFileContext) -> bool:
    if not isinstance(node, ast.Name) or node.id != class_name or not isinstance(node.ctx, ast.Load):
        return False
    parent = context.parents.get(node)
    while isinstance(parent, ast.Tuple | ast.List | ast.Set | ast.Dict | ast.IfExp | ast.BoolOp | ast.Starred):
        parent = context.parents.get(parent)
    match parent:
        case ast.AnnAssign(value=value):
            return value is not None and any(child is node for child in walk_ast(value))
        case ast.Call(func=function, args=arguments):
            return terminal_name(function) not in {"cast", "isinstance", "issubclass"} and any(
                child is node for argument in arguments for child in walk_ast(argument)
            )
        case ast.keyword(arg=name):
            return name != "default_factory"
        case ast.arguments() | (
            ast.Assign()
            | ast.AugAssign()
            | ast.Lambda()
            | ast.NamedExpr()
            | ast.Return()
            | ast.Yield()
            | ast.For()
            | ast.comprehension()
            | ast.DictComp()
        ):
            return True
        case _:
            return False


def _has_only_generic_bases(node: ast.ClassDef, origins: AnnotationOrigins) -> bool:
    for base in node.bases:
        match base:
            case ast.Subscript(value=target) if origins.qualified(target, node) in _GENERIC_BASES:
                pass
            case _:
                return False
    return True


def _is_subclassed_in_project(context: PythonFileContext, class_name: str) -> bool:
    if (project := context.session.project) is None or (unit := project.unit(context.path)) is None:
        return False
    if unit.module is None or project.source_unit(unit.module) is not unit:
        return False
    return project.may_be_subclassed(unit, class_name)


def _is_suppressed(context: PythonFileContext, code: str, class_line: int, decorator_line: int) -> bool:
    return context.suppressions.is_suppressed(class_line, code) or context.suppressions.is_suppressed(
        decorator_line, code
    )


def _local_base_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.ClassDef(bases=bases):
                for base in bases:
                    match base:
                        case ast.Subscript(value=target):
                            pass
                        case _:
                            target = base
                    if (name := terminal_name(target)) is not None:
                        names.add(name)
            case _:
                pass
    return frozenset(names)


def _parse_decorators(node: ast.ClassDef, origins: AnnotationOrigins) -> _ParsedDecorators | None:
    dc_decorator: ast.expr | None = None
    is_final = False
    for decorator in node.decorator_list:
        match decorator:
            case ast.Call(func=target):
                is_call = True
            case _:
                target = decorator
                is_call = False
        qualified = origins.qualified(target, node)
        if qualified == "dataclasses.dataclass":
            if dc_decorator is not None or not _dataclass_call_omits_slots(decorator):
                return None
            dc_decorator = decorator
        elif qualified in _FINAL_DECORATORS and not is_call:
            is_final = True
        else:
            return None
    if dc_decorator is None:
        return None
    return _ParsedDecorators(dataclass_decorator=dc_decorator, is_final=is_final)


def _dataclass_call_omits_slots(decorator: ast.expr) -> bool:
    match decorator:
        case ast.Call(args=args, keywords=keywords):
            return (
                not args
                and all(kw.arg is not None for kw in keywords)
                and not any(kw.arg in {"slots", "weakref_slot"} for kw in keywords)
            )
        case _:
            return True


def _is_slots_compatible(node: ast.ClassDef, context: PythonFileContext, origins: AnnotationOrigins) -> bool:
    bound = scope_bound_names(node.body)
    if "__slots__" in bound or not _CUSTOM_ATTR_DUNDERS.isdisjoint(bound):
        return False
    writable = _declared_slot_fields(node, context) | _property_setter_names(node)
    for statement in node.body:
        match statement:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if _has_cached_property(statement, origins) or not _method_body_compatible(statement, writable):
                    return False
            case _:
                if not _class_statement_compatible(statement):
                    return False
    return True


def _declared_slot_fields(node: ast.ClassDef, context: PythonFileContext) -> frozenset[str]:
    names: set[str] = set()
    for statement in node.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=field_name), annotation=raw_annotation):
                annotation = context.annotation_semantics.resolve_alias(raw_annotation)
                if annotation is not None and _resolved_annotation_name(annotation, context) in _NON_SLOT_ANNOTATIONS:
                    continue
                names.add(field_name)
            case _:
                pass
    return frozenset(names)


def _property_setter_names(node: ast.ClassDef) -> frozenset[str]:
    names: set[str] = set()
    for statement in node.body:
        match statement:
            case ast.FunctionDef(name=name, decorator_list=decorators):
                if any(isinstance(decorator, ast.Attribute) and decorator.attr == "setter" for decorator in decorators):
                    names.add(name)
            case _:
                pass
    return frozenset(names)


def _has_cached_property(method: ast.FunctionDef | ast.AsyncFunctionDef, origins: AnnotationOrigins) -> bool:
    for decorator in method.decorator_list:
        match decorator:
            case ast.Call(func=target):
                pass
            case _:
                target = decorator
        if (
            origins.qualified(target, method) in _CACHED_PROPERTY_DECORATORS
            or terminal_name(target) == "cached_property"
        ):
            return True
    return False


def _class_statement_compatible(statement: ast.stmt) -> bool:
    return all(not _is_forbidden_node(child) for child in walk_ast(statement))


def _method_body_compatible(method: ast.FunctionDef | ast.AsyncFunctionDef, writable: frozenset[str]) -> bool:
    receiver = (
        method.args.posonlyargs[0].arg
        if method.args.posonlyargs
        else (method.args.args[0].arg if method.args.args else None)
    )
    allowed_setattr_calls: set[int] = set()
    for child in walk_ast(method):
        match child:
            case ast.Call() as call if _is_safe_object_setattr(call, receiver, writable):
                allowed_setattr_calls.add(id(call))
                allowed_setattr_calls.add(id(call.func))
            case _:
                pass
    for child in walk_ast(method):
        if id(child) in allowed_setattr_calls:
            continue
        if (
            _is_forbidden_node(child)
            or _is_super_call(child)
            or _is_undeclared_receiver_write(child, receiver, writable)
        ):
            return False
    return True


def _is_super_call(node: ast.AST) -> bool:
    match node:
        case ast.Call(func=ast.Name(id="super")):
            return True
        case _:
            return False


def _is_undeclared_receiver_write(node: ast.AST, receiver: str | None, writable: frozenset[str]) -> bool:
    if receiver is None:
        return False
    match node:
        case ast.Attribute(value=ast.Name(id=target), attr=attr, ctx=(ast.Store() | ast.Del())):
            return target == receiver and attr not in writable
        case _:
            return False


def _is_safe_object_setattr(node: ast.Call, receiver: str | None, writable: frozenset[str]) -> bool:
    if receiver is None or len(node.args) != _OBJECT_SETATTR_ARITY or node.keywords:
        return False
    match node.func, node.args:
        case (
            ast.Attribute(value=ast.Name(id="object"), attr="__setattr__"),
            [ast.Name(id=target), ast.Constant(value=str() as attr_name), _],
        ):
            return target == receiver and attr_name in writable
        case _:
            return False


def _is_forbidden_node(node: ast.AST) -> bool:
    match node:
        case ast.Attribute(attr=name) if name in _REFLECTIVE_ATTRS:
            return True
        case ast.Name(id=name, ctx=ast.Load()) if name in _REFLECTIVE_NAMES:
            return True
        case ast.Constant(value=str() as name) if name in _REFLECTIVE_ATTRS:
            return True
        case _:
            return False


def _module_uses_weakref(tree: ast.Module) -> bool:
    for node in walk_ast(tree):
        match node:
            case ast.Import(names=aliases) if any(
                alias.name == "weakref" or alias.name.startswith("weakref.") for alias in aliases
            ):
                return True
            case ast.ImportFrom(module=module) if module is not None and (
                module == "weakref" or module.startswith("weakref.")
            ):
                return True
            case _:
                pass
    return False


def _module_has_reflective_access(tree: ast.Module) -> bool:
    for node in walk_ast(tree):
        match node:
            case ast.Attribute(attr=name) if name in _REFLECTIVE_ATTRS:
                return True
            case ast.Name(id=name, ctx=ast.Load()) if name in _REFLECTIVE_NAMES:
                return True
            case ast.ImportFrom(module="builtins", level=0, names=aliases) if any(
                alias.name in _REFLECTIVE_NAMES or alias.name == "*" for alias in aliases
            ):
                return True
            case ast.Constant(value=str() as name) if name in _REFLECTIVE_ATTRS:
                return True
            case _:
                pass
    return False


def _resolved_annotation_name(expression: ast.expr, context: PythonFileContext) -> str | None:
    match expression:
        case ast.Subscript(value=base):
            pass
        case _:
            base = expression
    origins = context.module_imports
    match base:
        case ast.Name(id=name) if origins.builtin_is_unshadowed(name):
            return f"builtins.{name}"
        case _:
            return origins.resolved_qualified_name(base)


def _build_fix(decorator: ast.expr, context: PythonFileContext) -> tuple[Fix, ...]:
    if decorator.end_lineno is None or decorator.end_col_offset is None:
        return ()
    match decorator:
        case ast.Call():
            edit = _call_decorator_edit(decorator, context.source)
        case _:
            edit = TextEdit(
                decorator.end_lineno,
                decorator.end_col_offset + 1,
                decorator.end_lineno,
                decorator.end_col_offset + 1,
                "(slots=True)",
            )
    if edit is None:
        return ()
    return (Fix("Add slots=True to dataclass", AutofixPolicy.SAFE, python_source_hash(context.source), (edit,)),)


def _call_decorator_edit(decorator: ast.Call, source: str) -> TextEdit | None:
    if decorator.end_lineno is None or decorator.end_col_offset is None:
        return None
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if decorator.end_lineno - 1 >= len(lines):
        return None
    end_line = lines[decorator.end_lineno - 1]
    if decorator.end_col_offset > len(end_line) or end_line[decorator.end_col_offset - 1] != ")":
        return None
    if not decorator.keywords:
        return _empty_call_decorator_edit(decorator, lines)
    last_kw = decorator.keywords[-1]
    if last_kw.end_lineno is None or last_kw.end_col_offset is None or last_kw.end_lineno > decorator.end_lineno:
        return None
    if decorator.lineno == decorator.end_lineno:
        return _single_line_keyword_edit(decorator, last_kw, end_line)
    return _multiline_keyword_edit(decorator, last_kw, lines)


def _empty_call_decorator_edit(decorator: ast.Call, lines: Sequence[str]) -> TextEdit | None:
    if decorator.end_lineno is None or decorator.end_col_offset is None or decorator.lineno != decorator.end_lineno:
        return None
    line_text = lines[decorator.lineno - 1]
    func_end = decorator.func.end_col_offset
    if func_end is None or line_text[func_end : decorator.end_col_offset].strip() != "()":
        return None
    return TextEdit(
        decorator.end_lineno,
        decorator.end_col_offset,
        decorator.end_lineno,
        decorator.end_col_offset,
        "slots=True",
    )


def _single_line_keyword_edit(decorator: ast.Call, last_kw: ast.keyword, line_text: str) -> TextEdit | None:
    if decorator.end_lineno is None or decorator.end_col_offset is None or last_kw.end_col_offset is None:
        return None
    between = line_text[last_kw.end_col_offset : decorator.end_col_offset - 1]
    if "#" in between:
        return None
    if "," in between:
        return TextEdit(
            decorator.end_lineno,
            decorator.end_col_offset,
            decorator.end_lineno,
            decorator.end_col_offset,
            " slots=True",
        )
    return TextEdit(
        decorator.end_lineno,
        last_kw.end_col_offset + 1,
        decorator.end_lineno,
        last_kw.end_col_offset + 1,
        ", slots=True",
    )


def _multiline_keyword_edit(decorator: ast.Call, last_kw: ast.keyword, lines: Sequence[str]) -> TextEdit | None:
    if (
        decorator.end_lineno is None
        or decorator.end_col_offset is None
        or last_kw.end_lineno is None
        or last_kw.end_col_offset is None
    ):
        return None
    if last_kw.end_lineno == decorator.end_lineno:
        return _single_line_keyword_edit(decorator, last_kw, lines[decorator.end_lineno - 1])
    span_tail = _tail_between_last_keyword_and_close(last_kw, decorator, lines)
    if "#" in span_tail:
        return None
    last_kw_line = lines[last_kw.lineno - 1]
    indent = last_kw_line[: len(last_kw_line) - len(last_kw_line.lstrip(" \t"))]
    if "," in span_tail:
        comma_offset = lines[last_kw.end_lineno - 1].find(",", last_kw.end_col_offset)
        if comma_offset == -1:
            return None
        return TextEdit(
            last_kw.end_lineno,
            comma_offset + 2,
            last_kw.end_lineno,
            comma_offset + 2,
            f"\n{indent}slots=True,",
        )
    return TextEdit(
        last_kw.end_lineno,
        last_kw.end_col_offset + 1,
        last_kw.end_lineno,
        last_kw.end_col_offset + 1,
        f",\n{indent}slots=True",
    )


def _tail_between_last_keyword_and_close(last_kw: ast.keyword, decorator: ast.Call, lines: Sequence[str]) -> str:
    if (
        last_kw.end_lineno is None
        or last_kw.end_col_offset is None
        or decorator.end_lineno is None
        or decorator.end_col_offset is None
    ):
        return "#"
    return "\n".join(
        [
            lines[last_kw.end_lineno - 1][last_kw.end_col_offset :],
            *lines[last_kw.end_lineno : decorator.end_lineno - 1],
            lines[decorator.end_lineno - 1][: decorator.end_col_offset - 1],
        ]
    )
