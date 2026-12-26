from __future__ import annotations

import ast
from functools import cached_property
import re
from typing import TYPE_CHECKING, ClassVar, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_names import argument_names as _argument_names
from sarj_python_lint.rules._constant_annotation import ConstantAnnotations
from sarj_python_lint.rules._constant_reads import exported_names, is_read
from sarj_python_lint.rules._constant_uses import ConstantUses
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_CONSTANT_NAME = re.compile(r"^_?[A-Z][A-Z0-9_]*$")
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_MUTATING_METHODS = frozenset(
    {
        "add",
        "append",
        "clear",
        "difference_update",
        "discard",
        "extend",
        "insert",
        "intersection_update",
        "pop",
        "popitem",
        "remove",
        "reverse",
        "setdefault",
        "sort",
        "symmetric_difference_update",
        "update",
        "__delitem__",
        "__setitem__",
    }
)
_CONCRETE_COLLECTION_METHODS = _MUTATING_METHODS | {"copy"}
_COLLECTION_BUILTINS = frozenset({"dict", "list", "set", "sorted"})
_SPLIT_METHODS = frozenset({"split", "rsplit", "splitlines"})
_NON_ESCAPING_CALLS = frozenset(
    {
        "all",
        "any",
        "dict",
        "enumerate",
        "frozenset",
        "iter",
        "len",
        "list",
        "max",
        "min",
        "reversed",
        "set",
        "sorted",
        "sum",
        "tuple",
    }
)
_ITERATING_CALLS = frozenset({"filter", "map", "zip"})
_SET_READING_METHODS = frozenset(
    {
        "difference",
        "intersection",
        "isdisjoint",
        "issubset",
        "issuperset",
        "symmetric_difference",
        "union",
    }
)

_PRIVATE_MAPPING = """\
import os

_ROLE_LABELS = {"admin": "Can edit", "member": "Can view"}


def label() -> str:
    return _ROLE_LABELS[os.environ["ROLE"]]
"""
_PRIVATE_FINAL_MAPPING = """\
from collections.abc import Mapping
import os
from typing import Final

_ROLE_LABELS: Final[Mapping[str, str]] = {"admin": "Can edit", "member": "Can view"}


def label() -> str:
    return _ROLE_LABELS[os.environ["ROLE"]]
"""


class PreferImmutableModuleConstant(Rule):
    id: str = "prefer-immutable-module-constant"
    code: str = "SARJ096"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary=(
            "Module collection constants should use native immutable containers or declare their bindings as Final."
        ),
        rationale=(
            "Tuple and frozenset protect collection membership. Final makes a collection's constant binding explicit "
            "without changing its runtime type, identity, serialization, or concrete collection API."
        ),
        remediation=(
            "When the concrete list or set API is not part of the contract, use a tuple for ordered values or a frozenset "
            "for membership. Preserve a concrete list or set contract with Final[list[T]] or Final[set[T]]. Annotate a "
            "dictionary that is only read as Final[Mapping[K, V]], and keep Final[dict[K, V]] when code needs the "
            "concrete dict API. Final prevents reassignment in type-checked code but does not "
            "freeze contents. Use MappingProxyType when runtime mapping write protection is required."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Empty collections and collections intentionally mutated or passed to unknown calls are not reported. Calls that only read a collection, such as `len`, `map`, `dict.fromkeys`, a literal separator's `join` and set methods such as `union`, are recognised by name.",
            "`sorted(...)`, splitting a string literal, and conditional expressions whose branches build the same kind of collection are reported; a list added to a value of unknown type is not.",
            "Direct declarations and declarations in module-level if/try suites are checked; repeated bindings, loops, functions, and class bodies are excluded.",
            "Final has no runtime enforcement and permits item mutation on collections; tuple and frozenset are shallow.",
            "Changing a list or set to an immutable type can affect consumers, serialization, and concrete API methods.",
            "Test, test-support, and generated files are excluded.",
            (
                "The autofix declares a list or set as `Final` with its type unchanged. A dictionary that the "
                "module only reads, and that a Git search shows no other file writes to or passes on, becomes `Final[Mapping[K, V]]` when literals and enum members of the same file prove "
                "its types and any annotation says the same. Tuple values, other dictionaries, names bound twice, and modules that inspect "
                "annotations are left for review."
            ),
        ),
        examples={
            "mutable-module-constant": RuleExample(
                title="Mutable collection exposed as a module constant",
                outcome=ExampleOutcome.MATCH,
                files={"settings.py": 'ROLE_NAMES = ["admin", "member"]\n'},
                focus_path="settings.py",
                expected_count=1,
                public=True,
            ),
            "immutable-module-constant": RuleExample(
                title="Immutable tuple used for a module constant",
                outcome=ExampleOutcome.NO_MATCH,
                files={"settings.py": 'ROLE_NAMES = ("admin", "member")\n'},
                focus_path="settings.py",
                expected_count=0,
                public=True,
            ),
            "mutable-module-mapping": RuleExample(
                scenario="keyed-values",
                title="Dictionary exposed as a module constant",
                outcome=ExampleOutcome.MATCH,
                files={"settings.py": 'ROLE_LABELS = {"admin": "Administrator"}\n'},
                focus_path="settings.py",
                expected_count=1,
                public=True,
            ),
            "immutable-module-mapping": RuleExample(
                scenario="keyed-values",
                title="Final read-only mapping used for keyed values",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "settings.py": 'from collections.abc import Mapping\nfrom typing import Final\n\nROLE_LABELS: Final[Mapping[str, str]] = {"admin": "Administrator"}\n'
                },
                focus_path="settings.py",
                expected_count=0,
                public=True,
            ),
            "private-module-mapping": RuleExample(
                title="Private dictionary that the module only reads",
                outcome=ExampleOutcome.MATCH,
                files={"settings.py": _PRIVATE_MAPPING},
                focus_path="settings.py",
                expected_count=1,
                fixed_files={"settings.py": _PRIVATE_FINAL_MAPPING},
            ),
            "conditional-module-mapping": RuleExample(
                scenario="conditional-factory",
                title="Conditional dictionary factory needs constant intent",
                outcome=ExampleOutcome.MATCH,
                files={
                    "settings.py": 'if voice_enabled:\n    TOOL_LABELS = dict.fromkeys(("call", "transfer"), "Voice")\n'
                },
                focus_path="settings.py",
                expected_count=1,
                public=True,
            ),
            "final-conditional-module-mapping": RuleExample(
                scenario="conditional-factory",
                title="Conditional dictionary factory declares a Final binding",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "settings.py": 'from collections.abc import Mapping\nfrom typing import Final\n\nif voice_enabled:\n    TOOL_LABELS: Final[Mapping[str, str]] = dict.fromkeys(("call", "transfer"), "Voice")\n'
                },
                focus_path="settings.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if is_test_path(path) or is_test_support_path(path) or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        mutated = _mutated_names(tree)
        module_names = _module_bound_names(tree)
        shadowed_builtins = _COLLECTION_BUILTINS if "*" in module_names else module_names & _COLLECTION_BUILTINS
        statements = tuple(_module_statements(tree.body))
        final_names = _final_names(statements, context)
        findings: list[Diagnostic] = []
        fixes = _ConstantFixes(context, tree)
        for statement in statements:
            for name, value in _bindings(statement):
                kind = _mutable_literal_kind(value, shadowed_builtins=shadowed_builtins)
                if kind is None or name in mutated or not _CONSTANT_NAME.fullmatch(name) or name.startswith("__"):
                    continue
                if name in final_names:
                    continue
                findings.append(
                    Diagnostic(
                        path,
                        statement.lineno,
                        statement.col_offset + 1,
                        self.code,
                        _message(name, kind),
                        Severity.ERROR,
                        fixes=fixes.of(statement, name, kind),
                    )
                )
        return findings


class _ConstantFixes:
    def __init__(self, context: PythonFileContext, tree: ast.Module) -> None:
        self._context = context
        self._exported = exported_names(tree)
        self._annotations: ConstantAnnotations | None = None
        self._tree = tree

    def of(self, statement: ast.stmt, name: str, kind: str) -> tuple[Fix, ...]:
        if not isinstance(statement, ast.Assign | ast.AnnAssign):
            return ()
        if self._annotations is None:
            self._annotations = ConstantAnnotations(self._context)
        annotations = self._annotations
        if kind != "dict" or self._written(name):
            return annotations.bare_final(statement)
        if name in self._exported or not (fixes := annotations.final_mapping(statement)):
            return ()
        settled = not self._uses.may_be_written(name) if name.startswith("_") else self._uses.only_read(name)
        return fixes if settled else ()

    @cached_property
    def _uses(self) -> ConstantUses:
        statements = _module_statements(self._tree.body)
        bound = [name for statement in statements for name, value in _bindings(statement) if _builds_a_dict(value)]
        return ConstantUses(self._context, [name for name in bound if _CONSTANT_NAME.fullmatch(name)])

    def _written(self, name: str) -> bool:
        parents = self._context.parents
        return any(not is_read(node, parents) for node in self._context.binding_inventory.reads.get(name, ()))


def _builds_a_dict(value: ast.expr) -> bool:
    return _mutable_literal_kind(value, shadowed_builtins=frozenset()) == "dict"


def _module_statements(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for statement in body:
        yield statement
        match statement:
            case ast.If():
                yield from _module_statements(statement.body)
                yield from _module_statements(statement.orelse)
            case ast.Try() | ast.TryStar():
                yield from _module_statements(statement.body)
                for handler in statement.handlers:
                    yield from _module_statements(handler.body)
                yield from _module_statements(statement.orelse)
                yield from _module_statements(statement.finalbody)
            case _:
                pass


def _final_names(statements: tuple[ast.stmt, ...], context: PythonFileContext) -> frozenset[str]:
    annotations = [
        statement
        for statement in statements
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
    ]
    tree = context.tree
    if not annotations or tree is None:
        return frozenset()
    non_import_bindings = _scope_bound_names(tree.body, include_imports=False)
    return frozenset(
        statement.target.id
        for statement in annotations
        if isinstance(statement.target, ast.Name)
        and _is_final_annotation(statement.annotation, context, non_import_bindings)
    )


def _is_final_annotation(
    annotation: ast.expr, context: PythonFileContext, non_import_bindings: AbstractSet[str]
) -> bool:
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            annotation = ast.parse(annotation.value.strip(), mode="eval").body
        except SyntaxError:
            return False
    while (
        isinstance(annotation, ast.Subscript)
        and isinstance(annotation.slice, ast.Tuple)
        and annotation.slice.elts[1:]
        and _root_name(annotation.value) not in non_import_bindings
        and context.module_imports.resolves(annotation.value, sources=_TYPING_SOURCES, symbol="Annotated")
    ):
        annotation = annotation.slice.elts[0]
    if isinstance(annotation, ast.Subscript):
        if isinstance(annotation.slice, ast.Tuple):
            return False
        annotation = annotation.value
    return _root_name(annotation) not in non_import_bindings and context.module_imports.resolves(
        annotation, sources=_TYPING_SOURCES, symbol="Final"
    )


def _bindings(statement: ast.stmt) -> tuple[tuple[str, ast.expr], ...]:
    match statement:
        case ast.Assign(targets=targets, value=value):
            return tuple((target.id, value) for target in targets if isinstance(target, ast.Name))
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value):
            return ((name, value),)
        case _:
            return ()


def _mutable_literal_kind(value: ast.expr, *, shadowed_builtins: AbstractSet[str]) -> str | None:
    match value:
        case ast.List(elts=[]):
            return None
        case ast.ListComp() | ast.List():
            return "list"
        case ast.SetComp() | ast.Set():
            return "set"
        case ast.Dict(keys=[]):
            return None
        case ast.DictComp() | ast.Dict():
            return "dict"
        case ast.Call(func=ast.Name(id=kind), args=[], keywords=[]) if (
            kind in {"set", "dict", "list"} and kind not in shadowed_builtins
        ):
            return None
        case ast.Call(func=ast.Name(id=kind)) if kind in {"set", "dict", "list"} and kind not in shadowed_builtins:
            return kind
        case ast.Call(func=ast.Attribute(value=ast.Name(id="dict"), attr="fromkeys"), args=args, keywords=[]) if (
            "dict" not in shadowed_builtins
            and len(args) in {1, 2}
            and not any(isinstance(argument, ast.Starred) for argument in args)
        ):
            return None if _empty_literal(args[0]) else "dict"
        case ast.Call(func=ast.Name(id="sorted")) if "sorted" not in shadowed_builtins:
            return "list"
        case ast.Call(func=ast.Attribute(value=ast.Constant(value=str() | bytes() as text), attr=method)) if (
            text and method in _SPLIT_METHODS
        ):
            return "list"
        case ast.BinOp():
            return _mutable_binop_kind(value, shadowed_builtins=shadowed_builtins)
        case ast.IfExp(body=body, orelse=orelse):
            return _same_kind(body, orelse, allowed={"dict", "list", "set"}, shadowed_builtins=shadowed_builtins)
        case _:
            return None


def _mutable_binop_kind(node: ast.BinOp, *, shadowed_builtins: AbstractSet[str]) -> str | None:
    match node.op:
        case ast.BitOr():
            return _left_operand_kind(node, allowed={"dict", "set"}, shadowed_builtins=shadowed_builtins)
        case ast.BitAnd() | ast.Sub() | ast.BitXor():
            return _left_operand_kind(node, allowed={"set"}, shadowed_builtins=shadowed_builtins)
        case ast.Add():
            return _same_kind(node.left, node.right, allowed={"list"}, shadowed_builtins=shadowed_builtins)
        case ast.Mult():
            return _list_repeat_kind(node.left, node.right, shadowed_builtins=shadowed_builtins)
        case _:
            return None


def _left_operand_kind(
    node: ast.BinOp, *, allowed: AbstractSet[str], shadowed_builtins: AbstractSet[str]
) -> str | None:
    kind = _container_operand_kind(node.left, shadowed_builtins=shadowed_builtins)
    return kind if kind in allowed and not (_empty_literal(node.left) and _empty_literal(node.right)) else None


def _same_kind(
    left: ast.expr,
    right: ast.expr,
    *,
    allowed: AbstractSet[str],
    shadowed_builtins: AbstractSet[str],
) -> str | None:
    left_kind = _container_operand_kind(left, shadowed_builtins=shadowed_builtins)
    right_kind = _container_operand_kind(right, shadowed_builtins=shadowed_builtins)
    if (
        left_kind is None
        or left_kind != right_kind
        or left_kind not in allowed
        or (_empty_literal(left) and _empty_literal(right))
    ):
        return None
    return left_kind


def _container_operand_kind(value: ast.expr, *, shadowed_builtins: AbstractSet[str]) -> str | None:
    if (kind := _mutable_literal_kind(value, shadowed_builtins=shadowed_builtins)) is not None:
        return kind
    match value:
        case ast.List(elts=[]):
            return "list"
        case ast.Dict(keys=[]):
            return "dict"
        case ast.Call(func=ast.Name(id=kind), args=[], keywords=[]) if (
            kind in {"set", "dict", "list"} and kind not in shadowed_builtins
        ):
            return kind
        case _:
            return None


def _list_repeat_kind(left: ast.expr, right: ast.expr, *, shadowed_builtins: AbstractSet[str]) -> str | None:
    if (
        _mutable_literal_kind(left, shadowed_builtins=shadowed_builtins) == "list" and _positive_int_literal(right)
    ) or (_mutable_literal_kind(right, shadowed_builtins=shadowed_builtins) == "list" and _positive_int_literal(left)):
        return "list"
    return None


def _positive_int_literal(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is int and node.value > 0


def _empty_literal(value: ast.expr) -> bool:
    match value:
        case (
            ast.List(elts=[]) | ast.Tuple(elts=[]) | ast.Set(elts=[]) | ast.Dict(keys=[]) | ast.Constant(value="" | b"")
        ):
            return True
        case _:
            return False


def _mutated_names(tree: ast.Module) -> frozenset[str]:
    mutated: set[str] = set()
    module_bindings: dict[str, int] = {}
    for statement in _module_statements(tree.body):
        if isinstance(statement, ast.Assign) and len(statement.targets) > 1:
            mutated.update(target.id for target in statement.targets if isinstance(target, ast.Name))
        for name, _ in _bindings(statement):
            module_bindings[name] = module_bindings.get(name, 0) + 1
    mutated.update(name for name, count in module_bindings.items() if count > 1)
    _MutationVisitor(mutated, _module_bound_names(tree) & (_NON_ESCAPING_CALLS | _ITERATING_CALLS)).visit(tree)
    return frozenset(mutated)


class _MutationVisitor(ast.NodeVisitor):
    def __init__(self, mutated: set[str], shadowed_non_escaping_calls: set[str]) -> None:
        self.mutated: set[str] = mutated
        self._shadowed_non_escaping_calls: AbstractSet[str] = shadowed_non_escaping_calls
        self._scopes: list[tuple[set[str], set[str]]] = []
        self._local_container_roots: list[dict[str, set[str]]] = []
        self._module_container_roots: dict[str, set[str]] = {}

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        for default in (*node.args.defaults, *(item for item in node.args.kw_defaults if item is not None)):
            self.visit(default)
        locals_ = _argument_names(node.args)
        self._scopes.append((locals_, set()))
        self._local_container_roots.append({})
        self.visit(node.body)
        self._local_container_roots.pop()
        self._scopes.pop()

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for decorator in node.decorator_list:
            self.visit(decorator)
        for default in (*node.args.defaults, *(item for item in node.args.kw_defaults if item is not None)):
            self.visit(default)
        globals_ = _scope_global_names(node.body)
        locals_ = (_scope_bound_names(node.body) | _argument_names(node.args)) - globals_
        self._scopes.append((locals_, globals_))
        self._local_container_roots.append({})
        for statement in node.body:
            self.visit(statement)
        self._local_container_roots.pop()
        self._scopes.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for expression in (*node.decorator_list, *node.bases, *(keyword.value for keyword in node.keywords)):
            self.visit(expression)
        self._scopes.append((_scope_bound_names(node.body), set()))
        self._local_container_roots.append({})
        for statement in node.body:
            self.visit(statement)
        self._local_container_roots.pop()
        self._scopes.pop()

    def visit_Assign(self, node: ast.Assign) -> None:
        self._record_targets(node.targets)
        self._remember_local_container_roots(node.targets, node.value)
        self.visit(node.value)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._record_targets((node.target,))
        if node.value is not None:
            self._remember_local_container_roots((node.target,), node.value)
            self.visit(node.value)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self._record_name(
            _mutated_target(node.target) or (node.target.id if isinstance(node.target, ast.Name) else None)
        )
        self.visit(node.value)

    def visit_Delete(self, node: ast.Delete) -> None:
        self._record_targets(node.targets)

    def visit_Call(self, node: ast.Call) -> None:
        match node.func:
            case ast.Attribute(value=value, attr=method) if method in _CONCRETE_COLLECTION_METHODS:
                self._record_name(_root_name(value))
            case ast.Name(id=name) if self._alias_roots(name):
                self.mutated.update(self._alias_roots(name))
            case _:
                pass
        if not (
            isinstance(node.func, ast.Name)
            and node.func.id in _NON_ESCAPING_CALLS
            and not self._is_shadowed(node.func.id)
        ):
            read = self._read_arguments(node)
            for argument in (*node.args, *(keyword.value for keyword in node.keywords)):
                if isinstance(argument, ast.Name) and argument in read:
                    continue
                for name in self._module_roots(argument, call_argument=True):
                    self._record_name(name)
        self.generic_visit(node)

    def _read_arguments(self, node: ast.Call) -> Sequence[ast.expr]:
        match node:
            case ast.Call(func=ast.Name(id=name)) if name in _ITERATING_CALLS and not self._is_shadowed(name):
                return node.args
            case ast.Call(func=ast.Attribute(value=ast.Name(id="dict"), attr="fromkeys")) if not self._is_shadowed(
                "dict"
            ):
                return node.args[:1]
            case ast.Call(func=ast.Attribute(value=ast.Constant(value=str() | bytes()), attr="join")):
                return node.args
            case ast.Call(func=ast.Attribute(attr=method)) if method in _SET_READING_METHODS:
                return node.args
            case _:
                return ()

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in _CONCRETE_COLLECTION_METHODS:
            self._record_name(_root_name(node.value))
        self.generic_visit(node)

    def _remember_local_container_roots(self, targets: tuple[ast.expr, ...] | list[ast.expr], value: ast.expr) -> None:
        for target in targets:
            self._remember_target_roots(target, value)

    def _remember_target_roots(self, target: ast.expr, value: ast.expr) -> None:
        if isinstance(target, (ast.Tuple, ast.List)):
            if isinstance(value, (ast.Tuple, ast.List)):
                self._remember_unpacked_roots(target, value)
            return
        if isinstance(value, ast.Subscript):
            return
        self._store_alias_roots(target, self._module_roots(value))

    def _remember_unpacked_roots(self, target: ast.Tuple | ast.List, value: ast.Tuple | ast.List) -> None:
        starred = [index for index, element in enumerate(target.elts) if isinstance(element, ast.Starred)]
        if not starred and len(target.elts) == len(value.elts):
            for target_element, value_element in zip(target.elts, value.elts, strict=True):
                self._remember_target_roots(target_element, value_element)
        elif len(starred) == 1 and len(value.elts) >= len(target.elts) - 1:
            self._remember_starred_roots(target, value, starred[0])

    def _remember_starred_roots(self, target: ast.Tuple | ast.List, value: ast.Tuple | ast.List, star: int) -> None:
        for target_element, value_element in zip(target.elts[:star], value.elts[:star], strict=True):
            self._remember_target_roots(target_element, value_element)
        suffix_length = len(target.elts) - star - 1
        captured_end = len(value.elts) - suffix_length if suffix_length else len(value.elts)
        for value_element in value.elts[star:captured_end]:
            for root in self._module_roots(value_element):
                self._record_name(root)
        if suffix_length:
            for target_element, value_element in zip(
                target.elts[-suffix_length:], value.elts[-suffix_length:], strict=True
            ):
                self._remember_target_roots(target_element, value_element)

    def _store_alias_roots(self, target: ast.expr, roots: set[str]) -> None:
        if not roots:
            return
        if not self._local_container_roots:
            for name in _target_names(target):
                self._module_container_roots.setdefault(name, set()).update(roots)
            return
        locals_ = self._scopes[-1][0]
        aliases = self._local_container_roots[-1]
        for name in _target_names(target):
            if name in locals_:
                aliases.setdefault(name, set()).update(roots)

    def _module_roots(self, value: ast.expr, *, call_argument: bool = False) -> set[str]:
        roots: set[str] = set()
        for name in _referenced_container_names(value, call_argument=call_argument):
            alias = next(
                (scope[name] for scope in reversed(self._local_container_roots) if name in scope),
                None,
            )
            if alias is None:
                alias = self._module_container_roots.get(name)
            if alias is not None:
                roots.update(alias)
            if self._is_module_reference(name):
                roots.add(name)
        return roots

    def _is_module_reference(self, name: str) -> bool:
        for locals_, globals_ in reversed(self._scopes):
            if name in globals_:
                return True
            if name in locals_:
                return False
        return True

    def _is_shadowed(self, name: str) -> bool:
        for locals_, globals_ in reversed(self._scopes):
            if name in globals_:
                return name in self._shadowed_non_escaping_calls
            if name in locals_:
                return True
        return name in self._shadowed_non_escaping_calls

    def _record_targets(self, targets: tuple[ast.expr, ...] | list[ast.expr]) -> None:
        for target in targets:
            name = _mutated_target(target)
            if name is None and isinstance(target, ast.Name) and self._scopes:
                name = target.id
            self._record_name(name)

    def _record_name(self, name: str | None) -> None:
        if name is None:
            return
        aliases = self._alias_roots(name)
        if aliases:
            self.mutated.update(aliases)
            if self._is_module_reference(name):
                self.mutated.add(name)
            return
        if not self._scopes:
            self.mutated.add(name)
            return
        for locals_, globals_ in reversed(self._scopes):
            if name in globals_:
                self.mutated.add(name)
                return
            if name in locals_:
                return
        self.mutated.add(name)

    def _alias_roots(self, name: str) -> set[str]:
        for aliases in reversed(self._local_container_roots):
            if name in aliases:
                return aliases[name]
        return self._module_container_roots.get(name, set())


def _scope_global_names(body: Sequence[ast.stmt]) -> set[str]:
    return {name for statement in body if isinstance(statement, ast.Global) for name in statement.names}


class _BoundNameCollector(ast.NodeVisitor):
    def __init__(self, *, include_imports: bool) -> None:
        self.names: set[str] = set()
        self._include_imports: bool = include_imports

    @override
    def visit_BinOp(self, node: ast.BinOp) -> None:
        pending: list[ast.AST] = [node]
        while pending:
            current = pending.pop()
            if isinstance(current, ast.BinOp):
                pending.extend((current.right, current.op, current.left))
            else:
                self.visit(current)

    def _record_target(self, target: ast.expr) -> None:
        match target:
            case ast.Name(id=name):
                self.names.add(name)
            case ast.Tuple() | ast.List():
                for element in target.elts:
                    self._record_target(element)
            case ast.Starred(value=value):
                self._record_target(value)
            case _:
                pass

    @override
    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._record_target(target)
        self.visit(node.value)

    @override
    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._record_target(node.target)
        self.visit(node.annotation)
        if node.value is not None:
            self.visit(node.value)

    @override
    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self._record_target(node.target)
        self.visit(node.value)

    @override
    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self._record_target(node.target)
        self.visit(node.value)

    @override
    def visit_For(self, node: ast.For) -> None:
        self._visit_for(node)

    @override
    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._visit_for(node)

    def _visit_for(self, node: ast.For | ast.AsyncFor) -> None:
        self._record_target(node.target)
        self.visit(node.iter)
        for statement in (*node.body, *node.orelse):
            self.visit(statement)

    @override
    def visit_With(self, node: ast.With) -> None:
        self._visit_with(node)

    @override
    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self._visit_with(node)

    def _visit_with(self, node: ast.With | ast.AsyncWith) -> None:
        for item in node.items:
            self.visit(item.context_expr)
            if item.optional_vars is not None:
                self._record_target(item.optional_vars)
        for statement in node.body:
            self.visit(statement)

    @override
    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name is not None:
            self.names.add(node.name)
        if node.type is not None:
            self.visit(node.type)
        for statement in node.body:
            self.visit(statement)

    @override
    def visit_Import(self, node: ast.Import) -> None:
        if self._include_imports:
            self.names.update(alias.asname or alias.name.split(".", maxsplit=1)[0] for alias in node.names)

    @override
    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if self._include_imports:
            self.names.update(alias.asname or alias.name for alias in node.names)

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.names.add(node.name)

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.names.add(node.name)

    @override
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.names.add(node.name)

    @override
    def visit_Lambda(self, node: ast.Lambda) -> None:
        pass

    @override
    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name is not None:
            self.names.add(node.name)
        if node.pattern is not None:
            self.visit(node.pattern)

    @override
    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        if node.name is not None:
            self.names.add(node.name)

    @override
    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest is not None:
            self.names.add(node.rest)
        self.generic_visit(node)


def _scope_bound_names(body: Sequence[ast.stmt], *, include_imports: bool = True) -> set[str]:
    collector = _BoundNameCollector(include_imports=include_imports)
    for statement in body:
        collector.visit(statement)
    return collector.names


def _module_bound_names(tree: ast.Module) -> set[str]:
    return _scope_bound_names(tree.body)


def _mutated_target(target: ast.expr) -> str | None:
    if isinstance(target, ast.Subscript | ast.Attribute):
        return _root_name(target.value)
    return None


def _root_name(value: ast.expr) -> str | None:
    match value:
        case ast.Name(id=name):
            return name
        case ast.Subscript() | ast.Attribute():
            return _root_name(value.value)
        case _:
            return None


def _referenced_container_names(value: ast.expr, *, call_argument: bool) -> tuple[str, ...]:
    if call_argument and isinstance(value, ast.Subscript):
        names = ()
    elif call_argument:
        direct_root = _root_name(value)
        names = (direct_root,) if direct_root is not None else _literal_container_root_names(value)
    elif isinstance(value, ast.Subscript):
        root = _root_name(value)
        names = (root,) if root is not None else ()
    else:
        names = _literal_container_root_names(value)
    return names


def _literal_container_root_names(value: ast.expr) -> tuple[str, ...]:
    match value:
        case ast.Name(id=name):
            return (name,)
        case ast.Attribute(value=parent, attr=method) if method in _CONCRETE_COLLECTION_METHODS:
            root = _root_name(parent)
            return (root,) if root is not None else ()
        case ast.Dict(keys=keys, values=values):
            return tuple(
                name
                for key, item in zip(keys, values, strict=True)
                for name in (
                    _spread_root_names(item)
                    if key is None
                    else (*_literal_container_root_names(key), *_literal_container_root_names(item))
                )
            )
        case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items):
            pass
        case ast.Starred(value=(ast.List() | ast.Tuple()) as item):
            items = (item,)
        case ast.IfExp(body=body, orelse=orelse):
            items = (body, orelse)
        case ast.BoolOp(values=items):
            pass
        case _:
            return ()
    return tuple(name for item in items for name in _literal_container_root_names(item))


def _spread_root_names(value: ast.expr) -> tuple[str, ...]:
    match value:
        case ast.Name():
            return ()
        case ast.IfExp(body=body, orelse=orelse):
            items = [body, orelse]
        case ast.BoolOp(values=items):
            pass
        case _:
            return _literal_container_root_names(value)
    return tuple(name for item in items for name in _spread_root_names(item))


def _message(name: str, kind: str) -> str:
    if kind == "dict":
        return (
            f"uppercase module dictionary `{name}` should declare constant intent with Final[Mapping[K, V]], "
            "or Final[dict[K, V]] when code needs the concrete dict API; "
            "Final prevents reassignment in type-checked code but does not freeze dictionary contents."
        )
    replacement = {"list": "tuple", "set": "frozenset"}[kind]
    return (
        f"uppercase module collection `{name}` should declare constant intent with Final[{kind}[T]] to preserve its "
        f"concrete API, or use {replacement} when immutable membership is intended; Final does not freeze contents."
    )


def _target_names(target: ast.expr) -> tuple[str, ...]:
    match target:
        case ast.Name(id=name):
            return (name,)
        case ast.Tuple() | ast.List():
            return tuple(name for item in target.elts for name in _target_names(item))
        case ast.Starred(value=value):
            return _target_names(value)
        case _:
            return ()
