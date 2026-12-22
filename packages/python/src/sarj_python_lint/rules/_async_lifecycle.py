from __future__ import annotations

import ast
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, final

from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_GLOBAL_REAPERS = frozenset({"wait", "waitpid", "waitid", "wait3", "wait4"})


_ATTRIBUTE_REFLECTION = frozenset({"getattr", "setattr", "delattr"})
_INTROSPECTION = frozenset({"__dict__", "__setattr__", "__delattr__", "__getattribute__"})


@dataclass(frozen=True, slots=True)
class _LocalAssignment:
    binding: ast.Name
    value: ast.expr


@final
class AsyncApiProof:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.provenance = context.static_resource_provenance
        self._namespace_safety: dict[str, bool] = {}
        self._origins: dict[str, set[str]] = {}
        for node in context.nodes(ast.Import, ast.ImportFrom):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.asname or alias.name.partition(".")[0]
                    target = alias.name if alias.asname else alias.name.partition(".")[0]
                    self._origins.setdefault(name, set()).add(target)
            elif node.level == 0 and node.module is not None:
                for alias in node.names:
                    self._origins.setdefault(alias.asname or alias.name, set()).add(f"{node.module}.{alias.name}")

    def imported(self, expression: ast.expr, qualified: str) -> bool:
        root = expression
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return False
        if (
            self.context.dynamic_namespace
            or self.provenance.wildcard
            or root.id in self.provenance.mutated
            or root.id in self.provenance.external_bindings
        ):
            return False
        binding = self.provenance.binding(root.id, expression)
        if (
            not isinstance(binding, ast.alias)
            or not isinstance(self.provenance.scope(binding), ast.Module)
            or import_name_for_binding(expression, binding, self.context.parents.get(binding)) != qualified
        ):
            return False
        declaration = self.context.parents.get(binding)
        if not isinstance(declaration, ast.Import | ast.ImportFrom) or not isinstance(
            self.context.parents.get(declaration), ast.Module
        ):
            return False
        if qualified not in self._namespace_safety:
            self._namespace_safety[qualified] = self._namespace_untouched(qualified)
        return self._namespace_safety[qualified]

    def _namespace_untouched(self, qualified: str) -> bool:
        for node in self.context.nodes(ast.Name, ast.Attribute):
            targets = self._targets(node)
            if not any(
                target == qualified or target.startswith(qualified + ".") or qualified.startswith(target + ".")
                for target in targets
            ):
                continue
            if not isinstance(node.ctx, ast.Load) or not self._safe_api_read(node, qualified):
                return False
        return True

    def _targets(self, expression: ast.Name | ast.Attribute) -> tuple[str, ...]:
        parts: list[str] = []
        root: ast.expr = expression
        while isinstance(root, ast.Attribute):
            parts.append(root.attr)
            root = root.value
        if not isinstance(root, ast.Name):
            return ()
        suffix = ".".join(reversed(parts))
        return tuple(f"{origin}.{suffix}" if suffix else origin for origin in self._origins.get(root.id, ()))

    def _safe_api_read(self, node: ast.Name | ast.Attribute, qualified: str) -> bool:
        parent = self.context.parents.get(node)
        match parent:
            case ast.Attribute() if parent.value is node:
                return parent.attr not in _INTROSPECTION
            case ast.Call() if parent.func is node:
                return True
            case ast.Subscript() if parent.value is node:
                return True
            case ast.arg() | ast.AnnAssign() if parent.annotation is node:
                return True
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return parent.returns is node or (
                    qualified == "contextlib.asynccontextmanager" and node in parent.decorator_list
                )
            case _:
                pass
        return isinstance(parent, ast.ExceptHandler) and parent.type is node

    def assignment(self, name: ast.Name, at: ast.AST) -> _LocalAssignment | None:
        binding = self.provenance.binding(name.id, at)
        if (
            not isinstance(binding, ast.Name)
            or name.id in self.provenance.mutated
            or name.id in self.provenance.external_bindings
        ):
            return None
        value = self.provenance.assignment_value(binding, at)
        return _LocalAssignment(binding=binding, value=value) if value is not None else None

    def method_class(self, receiver: ast.Name) -> ast.ClassDef | None:
        binding = self.provenance.binding(receiver.id, receiver)
        arguments = self.context.parents.get(binding) if isinstance(binding, ast.arg) else None
        method = self.context.parents.get(arguments) if isinstance(arguments, ast.arguments) else None
        if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) or not isinstance(arguments, ast.arguments):
            return None
        positional = [*arguments.posonlyargs, *arguments.args]
        owner = self.context.parents.get(method)
        if not positional or positional[0] is not binding or not isinstance(owner, ast.ClassDef):
            return None
        static = any(
            isinstance(decorator, ast.Name) and decorator.id == "staticmethod" for decorator in method.decorator_list
        )
        return None if static else owner


def method_receiver(call: ast.Call, methods: frozenset[str]) -> ast.Name | None:
    callee = call.func
    if isinstance(callee, ast.Attribute) and callee.attr in methods and isinstance(callee.value, ast.Name):
        return callee.value
    return None


def reflected_attributes(context: PythonFileContext) -> frozenset[str] | None:
    names: set[str] = set()
    for call in context.nodes(ast.Call):
        if not isinstance(call.func, ast.Name) or call.func.id not in _ATTRIBUTE_REFLECTION:
            continue
        match call.args:
            case [_, ast.Constant(value=str() as name), *_]:
                names.add(name)
            case _:
                return None
    return frozenset(names)


def child_owner_namespaces(context: PythonFileContext) -> dict[str, set[str]]:
    namespaces: dict[str, set[str]] = {}
    for node in context.nodes(ast.Import):
        for alias in node.names:
            if alias.name in {"os", "signal"}:
                namespaces.setdefault(alias.asname or alias.name, set()).add(alias.name)
    return namespaces


def child_owner_member(node: ast.Attribute, namespaces: Mapping[str, set[str]]) -> bool:
    root: ast.expr = node.value
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name):
        return False
    modules = namespaces.get(root.id, set())
    return ("os" in modules and node.attr in _GLOBAL_REAPERS) or ("signal" in modules and node.attr == "SIGCHLD")
