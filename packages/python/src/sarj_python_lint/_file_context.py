from __future__ import annotations

import ast
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING, final

from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._source import python_source_lines, symbol_prefilter_source
from sarj_python_lint.rule_base import SuppressionIndex
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._ast_index import NodeIndex, SharedModule, share_module
from sarj_python_lint.rules._binding_inventory import BindingInventory
from sarj_python_lint.rules._fastapi import FastapiIndex
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._namespace_access import dynamic_file_namespace, names_can_be_rebound
from sarj_python_lint.rules._paths import is_generated
from sarj_python_lint.rules._runtime_bindings import RuntimeBindings


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from sarj_python_lint.rules._copy_on_write import CopyOnWriteAnalysis
    from sarj_python_lint.rules._domain_boundaries import DomainBoundaries
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance
    from sarj_python_lint.rules._store_sql import StoreQuery
    from sarj_python_lint.rules._test_provenance import TestProvenance


@final  # ruff: ignore[too-many-public-methods] -- one file owns the lazy fact caches and their shared lifetime; splitting providers would duplicate semantic state.
class PythonFileContext:
    def __init__(self, path: Path, source: str, session: AnalysisSession | None = None) -> None:
        self.path = path
        self.source = source
        self.session = session if session is not None else AnalysisSession()
        self.store_queries: tuple[StoreQuery, ...] | None = None

    @cached_property
    def symbol_source(self) -> str:
        return symbol_prefilter_source(self.source)

    @cached_property
    def tree(self) -> ast.Module | None:
        if self.session.project is not None:
            unit = self.session.project.unit(self.path)
            if unit is not None and unit.source == self.source:
                return unit.tree
        try:
            return ast.parse(self.source, filename=str(self.path))
        except SyntaxError, UnicodeError:
            return None

    @cached_property
    def source_lines(self) -> list[str]:
        return python_source_lines(self.source)

    @cached_property
    def suppressions(self) -> SuppressionIndex:
        return SuppressionIndex(self.source_lines)

    @cached_property
    def generated(self) -> bool:
        return is_generated(self.path, self.source, facts=self.session.generated_paths)

    @cached_property
    def _shared_module(self) -> SharedModule:
        return share_module(self._valid_tree())

    @cached_property
    def node_index(self) -> NodeIndex:
        return self._shared_module.index

    def nodes[NodeT: ast.AST](self, *types: type[NodeT]) -> list[NodeT]:
        return [node for node in self.node_index.query(types) if isinstance(node, types)]

    @cached_property
    def has_wildcard_import(self) -> bool:
        return any(alias.name == "*" for node in self.nodes(ast.ImportFrom) for alias in node.names)

    @cached_property
    def consumed_docstring_names(self) -> frozenset[str]:
        from sarj_python_lint.rules._docstrings import consumed_docstring_names  # ruff: ignore[import-outside-top-level] -- share runtime docstring analysis only when requested.

        return consumed_docstring_names(self._valid_tree(), node_index=self.node_index)

    @cached_property
    def docstring_node_ids(self) -> frozenset[int]:
        result: set[int] = set()
        for owner in self.nodes(ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef):
            if not owner.body or not isinstance(owner.body[0], ast.Expr):
                continue
            value = owner.body[0].value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                result.add(id(value))
        return frozenset(result)

    @property
    def parents(self) -> Mapping[ast.AST, ast.AST]:
        return self.node_index.parents

    @cached_property
    def binding_inventory(self) -> BindingInventory:
        module = self._shared_module
        if module.binding_inventory is None:
            module.binding_inventory = BindingInventory.from_context(self)
        return module.binding_inventory

    @cached_property
    def runtime_bindings(self) -> RuntimeBindings:
        return RuntimeBindings(self, self.binding_inventory.bindings)

    @cached_property
    def imports(self) -> ImportIndex:
        return ImportIndex.from_tree(self._valid_tree())

    @cached_property
    def module_imports(self) -> ImportIndex:
        return ImportIndex.from_tree(self._valid_tree(), module_scope_only=True)

    @cached_property
    def annotation_imports(self) -> ImportIndex:
        """Include type-checking imports with the runtime index's shadowing guarantees."""
        runtime = self.imports
        module = self.module_imports
        bindings = {name: target for name, target in module.bindings.items() if name not in runtime.shadowed_names}
        return ImportIndex(MappingProxyType(bindings), runtime.shadowed_names, runtime.shared_model_configs)

    @cached_property
    def annotation_semantics(self) -> AnnotationSemantics:
        return AnnotationSemantics.from_imports(self._valid_tree(), self.module_imports)

    @cached_property
    def type_parameter_names(self) -> frozenset[str]:
        return frozenset(node.name for node in self.nodes(ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))

    @cached_property
    def domain_boundaries(self) -> DomainBoundaries:
        from sarj_python_lint.rules._domain_boundaries import DomainBoundaries  # ruff: ignore[import-outside-top-level] -- share scoped domain facts without a context import cycle.

        return DomainBoundaries(self)

    @cached_property
    def dynamic_namespace(self) -> bool:
        module = self._shared_module
        if module.dynamic_namespace is None:
            module.dynamic_namespace = dynamic_file_namespace(self.nodes(ast.AST), self.imports, self.parents)
        return module.dynamic_namespace

    @cached_property
    def rebinds_names(self) -> bool:
        return self.dynamic_namespace and names_can_be_rebound(self.nodes(ast.AST), self.imports, self.parents)

    @cached_property
    def fastapi(self) -> FastapiIndex:
        return FastapiIndex(self._valid_tree(), path=self.path)

    @cached_property
    def test_provenance(self) -> TestProvenance:
        from sarj_python_lint.rules._test_provenance import TestProvenance  # ruff: ignore[import-outside-top-level] — defer test analysis until requested

        return TestProvenance(self, borrow_context=True)

    def _valid_tree(self) -> ast.Module:
        tree = self.tree
        if tree is None:
            msg = "syntax-dependent facts require a successfully parsed source file"
            raise ValueError(msg)
        return tree

    @cached_property
    def copy_on_write(self) -> CopyOnWriteAnalysis:
        from sarj_python_lint.rules._copy_on_write import CopyOnWriteAnalysis  # ruff: ignore[import-outside-top-level] — share ownership analysis only when requested

        return CopyOnWriteAnalysis(self, borrow_context=True)

    @cached_property
    def resource_provenance(self) -> ResourceProvenance:
        from sarj_python_lint.rules._resource_provenance import ResourceProvenance  # ruff: ignore[import-outside-top-level] -- file-owned binding facts are lazy.

        return ResourceProvenance(self, borrow_context=True)

    @cached_property
    def static_resource_provenance(self) -> ResourceProvenance:
        from sarj_python_lint.rules._resource_provenance import ResourceProvenance  # ruff: ignore[import-outside-top-level] -- keep static-namespace policy in a separate cached analysis.

        return ResourceProvenance(self, require_static_namespace=True, borrow_context=True)
