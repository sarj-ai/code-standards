from __future__ import annotations

import ast
from collections.abc import Sequence, Set as AbstractSet
from dataclasses import dataclass
from functools import cached_property
from itertools import starmap
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_node as _root
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._logging import LOG_METHODS
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import SymbolRef
from sarj_python_lint.rules.prefer_class_row import PreferClassRow


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ClassSummary, ProjectIndexSet


_BASE_MODELS = frozenset({"pydantic.BaseModel", "pydantic.main.BaseModel"})
_VALIDATION_ERRORS = frozenset({"pydantic.ValidationError", "pydantic_core.ValidationError"})
_SEQUENCES = frozenset({"typing.List", "typing.Tuple", "typing.Sequence", "collections.abc.Sequence"})
_ROW_FACTORIES = frozenset({"psycopg.rows.dict_row", "psycopg.rows.class_row"})
_SCOPES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_ROOT_MODELS = frozenset({"pydantic.RootModel", "pydantic.root_model.RootModel"})
_GENERIC_BASES = frozenset({"typing.Generic", "typing_extensions.Generic"})
_LITERAL_NAMES = frozenset({"typing.Literal", "typing_extensions.Literal"})
_TYPING_MODULES = frozenset({"typing", "typing_extensions", "collections.abc"})
_BUILTIN_TYPE_NAMES = frozenset(
    {
        "bool",
        "bytearray",
        "bytes",
        "complex",
        "dict",
        "float",
        "frozenset",
        "int",
        "list",
        "memoryview",
        "object",
        "set",
        "str",
        "tuple",
    }
)
_BUILTIN_GENERIC_NAMES = frozenset({"dict", "frozenset", "list", "set", "tuple"})
_PROJECT_MODEL_BASES = frozenset(
    starmap(SymbolRef, (qualified.rpartition(".")[::2] for qualified in _BASE_MODELS | _ROOT_MODELS))
)
_MAX_ANCESTRY = 8
_BATCH_SAFE_OPTIONS = frozenset({("from_attributes", True), ("strict", False)})
_MIN_POSITIONAL_FIELDS = 2
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_LAZY_LOOP = (
    ast.Break,
    ast.Return,
    ast.Raise,
    ast.Await,
    ast.AsyncFor,
    ast.AsyncWith,
    ast.Yield,
    ast.YieldFrom,
)
type _Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp


@dataclass(frozen=True)
class _Batch:
    factory: ast.expr | None = None


@dataclass(frozen=True)
class _Builder:
    name: str
    initializer: ast.Assign | ast.AnnAssign
    owner: ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class _ValidatedAppend:
    value: ast.expr
    local: str | None = None


@final
class PreferDeclarativeBatchValidation(ProjectRule):
    id = "prefer-declarative-batch-validation"
    code = "SARJ494"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Validate a homogeneous Pydantic batch with a declared collection contract.",
        rationale=(
            "Per-record validation comprehensions and catch/log/drop builders spread a collection contract "
            "across repeated model calls and mutable error-handling scaffolding. A named collection schema "
            "makes the batch's error policy explicit."
        ),
        remediation=(
            "Use class_row(Model) for unchanged Psycopg model rows, or validate the collection once with a "
            "module-level TypeAdapter(list[Model]) or a named RootModel[list[Model]]. Declare whether invalid records "
            "reject the batch or are intentionally omitted (for example with OnErrorOmit). Preserve required logging "
            "and rejection reports. When each item is another model's dump, give both models one shared field type so "
            "no per-item conversion is needed. When rows are read by position, declare the row as a NamedTuple (or a "
            "model, for named rows), nest one for inner rows, and validate the rows once."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Locally proven, undecorated Pydantic BaseModel classes, local inheritance, unique aliases, and parameterized generic models with static type arguments are recognized, as are first-party models imported (absolutely or relatively) under an unrebound name whose project-indexed ancestry reaches BaseModel or RootModel. Dynamic ancestry and third-party models remain unreported.",
            "Two per-item shapes are also reported in any comprehension: re-validating each item's model_dump() as another proven model, and building a proven model from two or more positional fields of each row (or unpacking a proven RootModel's rows into names). Merged dumps abstain.",
            "Positional fields are integer subscripts, a zip with the row, or names unpacked from it. Unpacked names and for loops are reported only over a materialized .result_rows attribute. Both must build the model from the row and module constants alone, without calls, and a generator must be collected by list() or tuple(). A loop must also validate the row in its first statement and never break, return, raise, await or yield in its body.",
            "Inputs must be a literal collection, an unambiguous list/tuple/Sequence declaration, materialized rows from a locally bound Psycopg dict_row/class_row cursor, a slice of one of these, or a decoded JSON body (a no-argument .json() call, optionally awaited and subscripted with string keys). Unknown and streaming iterables are excluded.",
            "Comprehensions must have one synchronous generator and no filter: a list comprehension, or a generator expression passed as the only argument to builtin list() or tuple(). Loops require an adjacent fresh list and one validation-only try block with a proven ValidationError handler that only logs and drops a record.",
            "Changing models or context, preprocessing, rejection reports, secondary effects, observable loop locals, and validation options other than literal from_attributes=True and strict=False are excluded; strict=True also rejects a non-list batch.",
            "Simple append loops remain owned by Ruff PERF401; its resulting model-validation comprehension is checked here. Proven SARJ013 cursor conversions take precedence over this warning.",
            "There is no autofix: collection validation can change error aggregation, record omission, logging, evaluation after the first invalid record, and failure timing. Tests, generated files and vendor sources are excluded.",
        ),
        examples={
            "homogeneous-validation-comprehension": RuleExample(
                title="Declare collection validation once",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/batches.py": "from pydantic import BaseModel\nclass Item(BaseModel):\n    value: int\n"
                    "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]\n"
                },
                focus_path="app/batches.py",
                expected_count=1,
            ),
            "per-item-dump-revalidation": RuleExample(
                title="Each item is dumped and re-validated as another model",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/sinks.py": "from pydantic import BaseModel\nclass Update(BaseModel):\n    name: str\n"
                    "class Field(BaseModel):\n    name: str\n"
                    "def convert(updates: list[Update]):\n"
                    "    return [Field.model_validate(update.model_dump()) for update in updates]\n"
                },
                focus_path="app/sinks.py",
                expected_count=1,
                public=True,
            ),
            "named-batch-validation": RuleExample(
                title="A named collection schema owns the batch",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/batches.py": "from pydantic import BaseModel, RootModel\nclass Item(BaseModel):\n    value: int\n"
                    "class Items(RootModel[list[Item]]):\n    pass\n"
                    "def load(rows: list[object]):\n    return Items.model_validate(rows).root\n"
                },
                focus_path="app/batches.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or is_test_path(context.path)
            or not {"vendor", "vendored", "third_party"}.isdisjoint(context.path.parts)
            or "model_validate" not in context.symbol_source
            or context.tree is None
        ):
            return []
        candidates = [
            node for node in context.nodes(ast.ListComp, ast.GeneratorExp, ast.For) if _may_validate_batch(node)
        ]
        shaped = [node for node in context.nodes(*_COMPREHENSIONS, ast.For) if _may_reshape(node)]
        if not candidates and not shaped:
            return []
        facts = _Facts(context)
        if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return []
        findings = [
            *self._reshape_findings(context, shaped, facts),
            *self._batch_findings(context, candidates, facts),
        ]
        return sorted(findings, key=lambda finding: (finding.line, finding.col))

    def _reshape_findings(
        self, context: PythonFileContext, shaped: Sequence[_Comprehension | ast.For], facts: _Facts
    ) -> list[Diagnostic]:
        return [
            Diagnostic(
                path=context.path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=message,
            )
            for node in shaped
            if (message := _reshape_message(node, facts)) is not None
            and not context.suppressions.is_suppressed(node.lineno, self.code)
        ]

    def _batch_findings(
        self, context: PythonFileContext, candidates: Sequence[ast.ListComp | ast.GeneratorExp | ast.For], facts: _Facts
    ) -> list[Diagnostic]:
        findings: list[Diagnostic] = []
        for node in candidates:
            matched = _drop_loop(node, facts) if isinstance(node, ast.For) else _comprehension(node, facts)
            if matched is None:
                continue
            model, batch = matched
            if (
                batch.factory is not None
                and (batch.factory.lineno, batch.factory.col_offset + 1) in facts.database_owners
            ):
                continue
            if context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        f"per-record validation of `{model}` builds a homogeneous batch; use class_row({model}) "
                        f"for unchanged database rows, or validate the collection once with a module-level "
                        f"TypeAdapter(list[{model}]) or a named RootModel collection with an explicit reject-or-omit policy; "
                        "preserve required error reporting and logging"
                    ),
                )
            )
        return findings


class _Facts:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.provenance = context.static_resource_provenance
        self.imports = {
            statement: ImportIndex.from_tree(ast.Module(body=[statement], type_ignores=[]))
            for statement in context.nodes(ast.Import, ast.ImportFrom)
        }
        self._binding_cache: dict[tuple[str, ast.AST | None], tuple[ast.AST, ...]] = {}
        self._read_cache: dict[ast.AST, tuple[ast.Name, ...]] = {}
        self._import_cache: dict[ast.alias, bool] = {}
        self._type_cache: dict[ast.AST, bool] = {}

    @cached_property
    def database_owners(self) -> set[tuple[int, int]]:
        return {(finding.line, finding.col) for finding in PreferClassRow().check_context(self.context)}

    def bindings(self, name: str, at: ast.AST) -> tuple[ast.AST, ...]:
        scope = self.provenance.scope(at)
        key = (name, scope)
        if key not in self._binding_cache:
            self._binding_cache[key] = self._lexical_bindings(name, scope)
        return self._binding_cache[key]

    def _lexical_bindings(self, name: str, scope: ast.AST | None) -> tuple[ast.AST, ...]:
        initial = scope
        while scope is not None:
            if (scope is initial or not isinstance(scope, ast.ClassDef)) and (
                nodes := self.provenance.bindings.get(scope, {}).get(name)
            ):
                return tuple(nodes)
            scope = self.provenance.scope(scope)
        return ()

    def _reads_for(self, name: str, binding: ast.AST) -> tuple[ast.Name, ...]:
        if binding not in self._read_cache:
            self._read_cache[binding] = tuple(
                read for read in self.provenance.reads.get(name, ()) if self.bindings(name, read) == (binding,)
            )
        return self._read_cache[binding]

    def qualified(self, expression: ast.expr) -> str | None:
        root = _root(expression)
        if root is None or root.id in self.provenance.mutated | self.provenance.external_bindings:
            return None
        bindings = self.bindings(root.id, expression)
        if len(bindings) != 1 or not isinstance(bindings[0], ast.alias):
            return None
        owner = self.context.parents.get(bindings[0])
        index = self.imports.get(owner) if isinstance(owner, (ast.Import, ast.ImportFrom)) else None
        if index is None or not self._import_untouched(root.id, bindings[0], index):
            return None
        return _import_name(expression, index)

    def _import_untouched(self, name: str, binding: ast.alias, index: ImportIndex) -> bool:
        if binding not in self._import_cache:
            self._import_cache[binding] = all(
                self._safe_import_read(read, index) for read in self._reads_for(name, binding)
            )
        return self._import_cache[binding]

    def _safe_import_read(self, read: ast.Name, index: ImportIndex) -> bool:
        reference: ast.expr = read
        parent = self.context.parents.get(reference)
        while isinstance(parent, ast.Attribute) and parent.value is reference:
            reference, parent = parent, self.context.parents.get(parent)
        match parent:
            case ast.Call(func=func) if func is reference:
                return not (isinstance(reference, ast.Attribute) and reference.attr in {"__setattr__", "__delattr__"})
            case ast.ClassDef(bases=bases):
                return reference in bases
            case ast.Subscript():
                return True
            case ast.BinOp(op=ast.BitOr()):
                return _in_annotation(reference, self)
            case ast.Tuple():
                return _in_annotation(reference, self) or (
                    isinstance(grandparent := self.context.parents.get(parent), ast.ExceptHandler)
                    and grandparent.type is parent
                )
            case (
                ast.arg(annotation=slot)
                | ast.AnnAssign(annotation=slot)
                | ast.FunctionDef(returns=slot)
                | ast.AsyncFunctionDef(returns=slot)
                | ast.ExceptHandler(type=slot)
            ):
                return slot is reference
            case ast.keyword(arg="row_factory"):
                return self._row_factory_reference(reference, parent, index)
            case _:
                return False

    def _row_factory_reference(self, reference: ast.expr, keyword: ast.keyword, index: ImportIndex) -> bool:
        call = self.context.parents.get(keyword)
        return (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "cursor"
            and _import_name(reference, index) in _ROW_FACTORIES
        )

    def module_constant(self, name: ast.Name) -> bool:
        bindings = self.bindings(name.id, name)
        return len(bindings) == 1 and bindings == tuple(
            self.provenance.bindings.get(self.context.tree, {}).get(name.id, ())
        )

    def builtin(self, name: str, at: ast.AST) -> bool:
        return not self.bindings(name, at) and self.provenance.builtin_namespace_untouched

    def model(
        self,
        expression: ast.expr,
        seen: frozenset[ast.AST] = frozenset(),
        *,
        subscripted: bool = False,
        excluded: AbstractSet[str] = frozenset(),
    ) -> bool:
        if isinstance(expression, ast.Subscript):
            return (
                not subscripted
                and isinstance(expression.value, ast.Name)
                and self.static_type_argument(expression.slice, expression, excluded)
                and self.model(expression.value, seen, subscripted=True, excluded=excluded)
            )
        if not isinstance(expression, ast.Name) or expression.id in self.provenance.external_bindings:
            return False
        bindings = self.bindings(expression.id, expression)
        if len(bindings) != 1 or self._has_subscript_mutation(expression.id, bindings[0]):
            return False
        binding = bindings[0]
        if isinstance(binding, ast.alias):
            return self.project_model(expression, subscripted=subscripted)
        if binding in seen or not self._safe_type_binding(binding, seen):
            return False
        if isinstance(binding, ast.Name):
            value = self.provenance.assignment_value(binding, expression)
            return value is not None and self.model(value, seen | {binding}, subscripted=subscripted, excluded=excluded)
        return isinstance(binding, ast.ClassDef) and self._local_class_model(
            binding, seen, subscripted=subscripted, excluded=excluded
        )

    def _local_class_model(
        self,
        binding: ast.ClassDef,
        seen: frozenset[ast.AST],
        *,
        subscripted: bool,
        excluded: AbstractSet[str],
    ) -> bool:
        if (
            not isinstance(self.context.parents.get(binding), (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef))
            or binding.decorator_list
            or binding.keywords
        ):
            return False
        bases = [base for base in binding.bases if not self._is_generic_base(base)]
        if (
            len(bases) != 1
            or any(_binds_validation(member) for member in binding.body)
            or (subscripted and any(_binds_name(member, "__class_getitem__") for member in binding.body))
        ):
            return False
        base = bases[0]
        return self.qualified(base) in _BASE_MODELS or self.model(
            base, seen | {binding}, subscripted=subscripted, excluded=excluded
        )

    def _is_generic_base(self, base: ast.expr) -> bool:
        target = base.value if isinstance(base, ast.Subscript) else base
        return self.qualified(target) in _GENERIC_BASES

    def _has_subscript_mutation(self, name: str, binding: ast.AST) -> bool:
        for read in self._reads_for(name, binding):
            parent = self.context.parents.get(read)
            if not (isinstance(parent, ast.Subscript) and parent.value is read):
                continue
            node: ast.AST = parent
            while isinstance(node, (ast.Subscript, ast.Attribute)):
                if isinstance(node.ctx, (ast.Store, ast.Del)) or (
                    isinstance(node, ast.Attribute) and node.attr in {"__setattr__", "__delattr__"}
                ):
                    return True
                next_parent = self.context.parents.get(node)
                if next_parent is None:
                    break
                node = next_parent
        return False

    def static_type_argument(self, node: ast.expr, at: ast.AST, excluded: AbstractSet[str]) -> bool:
        forbidden = excluded | self._enclosing_type_params(at)
        return self._is_static_type_arg(node, forbidden)

    def _enclosing_type_params(self, at: ast.AST) -> frozenset[str]:
        names: set[str] = set()
        node: ast.AST | None = at
        while node is not None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.update(
                    param.name
                    for param in node.type_params
                    if isinstance(param, (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))
                )
            node = self.context.parents.get(node)
        return frozenset(names)

    def _is_static_type_arg(self, node: ast.expr, forbidden: AbstractSet[str]) -> bool:
        match node:
            case ast.Constant(value=value) if value is None or value is ...:
                return True
            case ast.Name():
                return self._is_static_type_name(node, forbidden)
            case ast.Attribute():
                return self.qualified(node) is not None
            case ast.Subscript(value=value, slice=slice_):
                if not self._is_static_type_constructor(value, forbidden):
                    return False
                if self.qualified(value) in _LITERAL_NAMES:
                    return _is_literal_slice(slice_)
                return self._is_static_type_arg(slice_, forbidden)
            case ast.Tuple(elts=elts):
                return bool(elts) and all(self._is_static_type_arg(elt, forbidden) for elt in elts)
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                return self._is_static_type_arg(left, forbidden) and self._is_static_type_arg(right, forbidden)
            case _:
                return False

    def _is_static_type_name(self, node: ast.Name, forbidden: AbstractSet[str]) -> bool:
        name = node.id
        if name in forbidden or name in self.provenance.mutated | self.provenance.external_bindings:
            return False
        if name in _BUILTIN_TYPE_NAMES and self.builtin(name, node):
            return True
        bindings = self.bindings(name, node)
        if len(bindings) != 1:
            return False
        match bindings[0]:
            case ast.ClassDef() | ast.TypeAlias() as binding:
                return isinstance(self.context.parents.get(binding), ast.Module)
            case ast.alias() as binding:
                import_stmt = self.context.parents.get(binding)
                return import_stmt is not None and isinstance(self.context.parents.get(import_stmt), ast.Module)
            case _:
                return False

    def _is_static_type_constructor(self, value: ast.expr, forbidden: AbstractSet[str]) -> bool:
        match value:
            case ast.Name(id=name):
                if name in forbidden or name in self.provenance.mutated | self.provenance.external_bindings:
                    return False
                if name in _BUILTIN_GENERIC_NAMES and self.builtin(name, value):
                    return True
                qualified = self.qualified(value)
                if qualified is not None and qualified.rpartition(".")[0] in _TYPING_MODULES:
                    return True
                bindings = self.bindings(name, value)
                if len(bindings) != 1:
                    return False
                match bindings[0]:
                    case ast.ClassDef() | ast.TypeAlias() as binding:
                        return isinstance(self.context.parents.get(binding), ast.Module)
                    case ast.alias():
                        return self._project_class(value) is not None
                    case _:
                        return False
            case ast.Attribute():
                qualified = self.qualified(value)
                return qualified is not None and qualified.rpartition(".")[0] in _TYPING_MODULES
            case _:
                return False

    def _project_class(self, expression: ast.Name) -> ClassSummary | None:
        project = self.context.session.project
        tree = self.context.tree
        if project is None or tree is None or expression.id in self.provenance.mutated:
            return None
        if (unit := project.unit_or_source(self.context.path, self.context.source, tree)) is None:
            return None
        summary = project.class_for(unit, expression)
        if summary is None and (symbol := project.resolve(unit, expression)) is not None:
            target = project.source_unit(symbol.module)
            summary = project.class_for(target, ast.Name(id=symbol.name, ctx=ast.Load())) if target else None
        return summary

    def project_model(self, expression: ast.Name, *, subscripted: bool = False) -> bool:
        project = self.context.session.project
        if project is None or (summary := self._project_class(expression)) is None:
            return False
        return _pydantic_ancestry(project, summary, _MAX_ANCESTRY, check_class_getitem=subscripted)

    def declared_model(
        self, expression: ast.expr, bases: frozenset[str] = _BASE_MODELS | _ROOT_MODELS, depth: int = _MAX_ANCESTRY
    ) -> bool:
        match expression:
            case ast.Name(id=name) if depth and name not in self.provenance.external_bindings:
                pass
            case _:
                return False
        match self.bindings(name, expression):
            case (ast.alias(),):
                return self.project_model(expression)
            case (ast.ClassDef(decorator_list=[]) as binding,) if not any(
                _binds_validation(member) for member in binding.body
            ):
                return any(
                    self.qualified(base.value if isinstance(base, ast.Subscript) else base) in bases
                    or self.declared_model(base, bases, depth - 1)
                    for base in binding.bases
                )
            case _:
                return False

    def _safe_type_binding(self, binding: ast.AST, seen: frozenset[ast.AST]) -> bool:
        name = (
            binding.name if isinstance(binding, ast.ClassDef) else binding.id if isinstance(binding, ast.Name) else None
        )
        if name is None or name in self.provenance.mutated | self.provenance.external_bindings:
            return False
        if self.bindings(name, binding) != (binding,):
            return False
        if binding not in self._type_cache:
            self._type_cache[binding] = all(
                self._safe_type_read(read, seen | {binding}) for read in self._reads_for(name, binding)
            )
        return self._type_cache[binding]

    def _safe_type_read(self, read: ast.Name, seen: frozenset[ast.AST]) -> bool:
        parent = self.context.parents.get(read)
        match parent:
            case ast.Attribute(value=value, attr="model_validate"):
                return value is read
            case ast.ClassDef(bases=bases):
                return read in bases
            case ast.Call():
                return parent.func is read or self._class_row_consumer(parent, read)
            case ast.Subscript() if parent.value is read and _is_safe_subscript_use(parent, self):
                return True
            case ast.Subscript() | ast.Tuple() | ast.BinOp(op=ast.BitOr()) | ast.arg():
                return _in_annotation(read, self) or _in_safe_subscript_slice(read, self)
            case ast.Assign() | ast.AnnAssign():
                return _in_annotation(read, self) or self._type_alias(parent, read, seen)
            case _:
                return False

    def _class_row_consumer(self, call: ast.Call, read: ast.Name) -> bool:
        return call.args == [read] and not call.keywords and self.qualified(call.func) == "psycopg.rows.class_row"

    def _type_alias(self, assignment: ast.Assign | ast.AnnAssign, read: ast.Name, seen: frozenset[ast.AST]) -> bool:
        if assignment.value is not read:
            return False
        targets = assignment.targets if isinstance(assignment, ast.Assign) else [assignment.target]
        if len(targets) != 1 or not isinstance(targets[0], ast.Name):
            return False
        return targets[0] in seen or self._safe_type_binding(targets[0], seen)

    def batch(self, expression: ast.expr, seen: frozenset[ast.AST] = frozenset()) -> _Batch | None:
        match expression:
            case ast.List() | ast.Tuple():
                return _Batch()
            case ast.Name():
                return self._named_batch(expression, seen)
            case ast.Subscript(value=value, slice=ast.Slice()):
                return self.batch(value, seen)
            case _ if _decoded_json(expression):
                return _Batch()
            case _:
                pass
        value = expression.value if isinstance(expression, ast.Await) else expression
        if (
            not isinstance(value, ast.Call)
            or not isinstance(value.func, ast.Attribute)
            or value.func.attr not in {"fetchall", "fetchmany"}
            or not isinstance(value.func.value, ast.Name)
        ):
            return None
        return self._materialized_batch(value, value.func.value)

    def _named_batch(self, expression: ast.Name, seen: frozenset[ast.AST]) -> _Batch | None:
        bindings = self.bindings(expression.id, expression)
        if len(bindings) != 1 or bindings[0] in seen or expression.id in self.provenance.external_bindings:
            return None
        binding = bindings[0]
        if isinstance(binding, ast.Name):
            value = self._batch_assignment(binding, expression)
            if value is not None and (batch := self.batch(value, seen | {binding})) is not None:
                return batch
        parent = self.context.parents.get(binding)
        annotation = (
            binding.annotation
            if isinstance(binding, ast.arg)
            else (
                parent.annotation if isinstance(parent, ast.AnnAssign) and parent.lineno < expression.lineno else None
            )
        )
        return _Batch() if annotation is not None and self._sequence_annotation(annotation) else None

    def _batch_assignment(self, binding: ast.Name, at: ast.Name) -> ast.expr | None:
        value = self.provenance.assignment_value(binding, at)
        if value is not None:
            return value
        assignment = self.context.parents.get(binding)
        if not isinstance(assignment, (ast.Assign, ast.AnnAssign)) or assignment.lineno >= at.lineno:
            return None
        match self.context.parents.get(assignment):
            case ast.With() | ast.AsyncWith():
                return assignment.value
            case ast.If() | ast.Try() | ast.TryStar() if (
                assignment.value is not None and _is_cursor_fetch(assignment.value)
            ):
                return assignment.value
            case _:
                return None

    def _materialized_batch(self, fetch: ast.Call, receiver: ast.Name) -> _Batch | None:
        if receiver.id in self.provenance.mutated | self.provenance.external_bindings:
            return None
        cursor = self._cursor_definition(receiver, fetch)
        if (
            not isinstance(cursor, ast.Call)
            or not isinstance(cursor.func, ast.Attribute)
            or cursor.func.attr != "cursor"
        ):
            return None
        factory = next((keyword.value for keyword in cursor.keywords if keyword.arg == "row_factory"), None)
        reference = factory.func if isinstance(factory, ast.Call) else factory
        return _Batch(factory) if reference is not None and self.qualified(reference) in _ROW_FACTORIES else None

    def _cursor_definition(self, receiver: ast.Name, at: ast.Call) -> ast.expr | None:
        bindings = self.bindings(receiver.id, at)
        if len(bindings) != 1:
            return None
        binding = bindings[0]
        parent = self.context.parents.get(binding)
        if isinstance(parent, ast.withitem):
            owner = self.context.parents.get(parent)
            return parent.context_expr if self.provenance.contains(owner, at) else None
        return self.provenance.assignment_value(binding, at) if isinstance(binding, ast.Name) else None

    def _sequence_annotation(self, annotation: ast.expr) -> bool:
        if not isinstance(annotation, ast.Subscript):
            return False
        value = annotation.value
        return (
            isinstance(value, ast.Name) and value.id in {"list", "tuple"} and self.builtin(value.id, value)
        ) or self.qualified(value) in _SEQUENCES

    def logging(self, statement: ast.stmt, error: str | None) -> bool:
        if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
            return False
        call = statement.value
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in LOG_METHODS:
            return False
        if self.qualified(call.func) not in {f"loguru.logger.{call.func.attr}", f"logging.{call.func.attr}"}:
            return False
        for value in (*call.args, *(keyword.value for keyword in call.keywords)):
            for node in walk_ast(value):
                if isinstance(node, (ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr, ast.Lambda)):
                    return False
                if isinstance(node, ast.Call) and not (
                    isinstance(node.func, ast.Name)
                    and node.func.id == "str"
                    and self.builtin("str", node)
                    and len(node.args) == 1
                    and not node.keywords
                    and isinstance(node.args[0], ast.Name)
                    and node.args[0].id == error
                ):
                    return False
        return not any(keyword.arg is None for keyword in call.keywords)


def _pydantic_ancestry(
    project: ProjectIndexSet, summary: ClassSummary, depth: int, *, check_class_getitem: bool
) -> bool:
    if depth == 0 or (check_class_getitem and not _class_has_no_custom_class_getitem(project, summary.symbol)):
        return False
    for base in summary.bases:
        if base in _PROJECT_MODEL_BASES:
            return True
        unit = project.source_unit(base.module)
        parent = project.class_for(unit, ast.Name(id=base.name, ctx=ast.Load())) if unit is not None else None
        if parent is not None and _pydantic_ancestry(
            project, parent, depth - 1, check_class_getitem=check_class_getitem
        ):
            return True
    return False


def _class_has_no_custom_class_getitem(project: ProjectIndexSet, symbol: SymbolRef) -> bool:
    unit = project.source_unit(symbol.module)
    if unit is None or unit.tree is None:
        return False
    for statement in unit.tree.body:
        if isinstance(statement, ast.ClassDef) and statement.name == symbol.name:
            return not any(_binds_name(member, "__class_getitem__") for member in statement.body)
    return False


def _may_reshape(node: _Comprehension | ast.For) -> bool:
    if isinstance(node, ast.For):
        return _loop_validation(node) is not None
    generator = node.generators[0]
    return (
        len(node.generators) == 1
        and not generator.is_async
        and (isinstance(generator.target, ast.Tuple) or _is_validation_call(_element(node)))
    )


def _element(node: _Comprehension) -> ast.expr:
    return node.value if isinstance(node, ast.DictComp) else node.elt


def _loop_validation(loop: ast.For) -> ast.expr | None:
    match loop.body[0]:
        case (
            ast.Assign(value=value)
            | ast.AnnAssign(value=value)
            | ast.Expr(value=ast.Call(func=ast.Attribute(attr="append"), args=[value]))
        ) if value is not None and _is_validation_call(value):
            lazy = any(isinstance(node, _LAZY_LOOP) for statement in loop.body for node in walk_ast(statement))
            return None if lazy or not _materialized_rows(loop.iter) else value
        case _:
            return None


def _materialized_rows(rows: ast.expr) -> bool:
    return isinstance(rows, ast.Attribute) and rows.attr == "result_rows"


def _reshape_message(node: _Comprehension | ast.For, facts: _Facts) -> str | None:
    if isinstance(node, ast.For):
        target, rows, value = node.target, node.iter, _loop_validation(node)
    else:
        generator = node.generators[0]
        if (unpacked := _unpacked_root_rows(generator, facts)) is not None:
            return unpacked
        target, rows, value = generator.target, generator.iter, _element(node)
    match value:
        case ast.Call(func=ast.Attribute(value=model, attr="model_validate"), args=[argument], keywords=[]) if (
            facts.declared_model(model)
        ):
            name = ast.unparse(model)
        case _:
            return None
    if isinstance(node, ast.For) or isinstance(target, ast.Tuple):
        lazy = isinstance(node, ast.GeneratorExp) and not _collected(node, facts)
        if lazy or not _reads_only_the_row(argument, target, facts):
            return None
    elif isinstance(target, ast.Name) and _dump_of(argument, target.id) is not None:
        return (
            f"each `{target.id}` is dumped and re-validated as `{name}`; give both models one shared field type so no "
            f"per-item conversion is needed, or validate the dumped list once with a module-level "
            f"TypeAdapter(list[{name}]); or use a named RootModel[list[{name}]]"
        )
    if _positional_fields(argument, target, rows) >= _MIN_POSITIONAL_FIELDS:
        return (
            f"`{name}` is built from positional fields of each `{ast.unparse(target)}`; read named rows and "
            f"validate them once with a module-level TypeAdapter(list[{name}]) so the loop stops re-deriving structure; "
            "or use a named RootModel[list[Row]] whose Row is a NamedTuple with these fields"
        )
    return None


def _reads_only_the_row(argument: ast.expr, target: ast.expr, facts: _Facts) -> bool:
    fields = {node.id for node in walk_ast(target) if isinstance(node, ast.Name)}
    for node in walk_ast(argument):
        match node:
            case ast.Call(func=ast.Name(id="dict" | "zip")) | ast.Name(id="dict" | "zip"):
                pass
            case ast.Await() | ast.Call():
                return False
            case ast.Name(id=name) if name not in fields and not facts.module_constant(node):
                return False
            case _:
                pass
    return True


def _unpacked_root_rows(generator: ast.comprehension, facts: _Facts) -> str | None:
    rows = generator.iter
    if not (
        isinstance(generator.target, ast.Tuple)
        and isinstance(rows, ast.Attribute)
        and rows.attr == "root"
        and isinstance(rows.value, ast.Call)
        and isinstance(rows.value.func, ast.Attribute)
        and rows.value.func.attr in {"model_validate", "model_validate_json"}
        and facts.declared_model(rows.value.func.value, _ROOT_MODELS)
    ):
        return None
    name = ast.unparse(rows.value.func.value)
    return (
        f"rows of `{name}` are unpacked by position; declare a row model with named fields (nested models for inner "
        "rows) and validate the rows once, so the loop reads fields by name"
    )


def _dump_of(argument: ast.expr, target: str) -> ast.Call | None:
    match argument:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="model_dump"), args=[]) if name == target:
            return argument
        case _:
            return None


def _positional_fields(argument: ast.expr, target: ast.expr, rows: ast.expr) -> int:
    match target:
        case ast.Name(id=row):
            return _subscripted_fields(argument, row)
        case ast.Tuple() if _materialized_rows(rows):
            return _unpacked_fields(argument, target)
        case _:
            return 0


def _unpacked_fields(argument: ast.expr, target: ast.Tuple) -> int:
    names = {node.id for node in walk_ast(target) if isinstance(node, ast.Name)}
    match argument:
        case ast.Dict(keys=keys, values=values) if all(isinstance(key, ast.Constant) for key in keys):
            read = {node.id for value in values for node in walk_ast(value) if isinstance(node, ast.Name)}
            return len(names & read)
        case _:
            return 0


def _subscripted_fields(argument: ast.expr, target: str) -> int:
    match argument:
        case ast.Dict(keys=keys, values=values) if all(isinstance(key, ast.Constant) for key in keys):
            return sum(_positional_read(value, target) for value in values)
        case ast.Call(func=ast.Name(id="dict"), args=[ast.Call(func=ast.Name(id="zip"), args=[_, ast.Name(id=name)])]):
            return _MIN_POSITIONAL_FIELDS if name == target else 0
        case _:
            return 0


def _positional_read(value: ast.expr, target: str) -> bool:
    return any(
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == target
        and isinstance(node.slice, ast.Constant)
        and isinstance(node.slice.value, int)
        for node in walk_ast(value)
    )


def _import_name(expression: ast.expr, index: ImportIndex) -> str | None:
    root = _root(expression)
    target = index.bindings.get(root.id) if root is not None else None
    if target is None:
        return None
    parts: list[str] = []
    while isinstance(expression, ast.Attribute):
        parts.append(expression.attr)
        expression = expression.value
    return ".".join((target.module, *((target.symbol,) if target.symbol else ()), *reversed(parts)))


def _binds_validation(statement: ast.stmt) -> bool:
    return _binds_name(statement, "model_validate")


def _binds_name(statement: ast.stmt, target: str) -> bool:
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return statement.name == target
    for node in walk_ast(statement):
        match node:
            case (
                ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.ClassDef(name=name)
                | ast.Name(id=name, ctx=(ast.Store() | ast.Del()))
                | ast.ExceptHandler(name=name)
                | ast.MatchAs(name=name)
            ) if name == target:
                return True
            case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
                if any((alias.asname or alias.name.partition(".")[0]) == target for alias in aliases):
                    return True
            case _:
                pass
    return False


def _is_safe_subscript_use(node: ast.expr, facts: _Facts) -> bool:
    parent = facts.context.parents.get(node)
    if isinstance(parent, ast.Call) and parent.func is node:
        return True
    if not (
        isinstance(parent, ast.Attribute)
        and parent.value is node
        and parent.attr == "model_validate"
        and isinstance(parent.ctx, ast.Load)
    ):
        return False
    call = facts.context.parents.get(parent)
    return isinstance(call, ast.Call) and call.func is parent


def _in_safe_subscript_slice(node: ast.AST, facts: _Facts) -> bool:
    child = node
    parent = facts.context.parents.get(child)
    while parent is not None and not isinstance(parent, _SCOPES):
        if isinstance(parent, ast.Subscript) and parent.slice is child and _is_safe_subscript_use(parent, facts):
            return True
        if not isinstance(parent, (ast.Subscript, ast.Tuple, ast.BinOp)):
            return False
        child, parent = parent, facts.context.parents.get(parent)
    return False


def _is_literal_slice(node: ast.expr) -> bool:
    match node:
        case ast.Constant():
            return True
        case ast.Tuple(elts=elts):
            return bool(elts) and all(isinstance(elt, ast.Constant) for elt in elts)
        case _:
            return False


def _is_cursor_fetch(expression: ast.expr) -> bool:
    value = expression.value if isinstance(expression, ast.Await) else expression
    return (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Attribute)
        and value.func.attr in {"fetchall", "fetchmany"}
        and isinstance(value.func.value, ast.Name)
    )


def _in_annotation(node: ast.AST, facts: _Facts) -> bool:
    context = facts.context
    child = node
    parent = context.parents.get(child)
    while parent is not None and not isinstance(parent, _SCOPES):
        match parent:
            case ast.arg() | ast.AnnAssign():
                return parent.annotation is child
            case ast.Call():
                return False
            case _:
                pass
        child, parent = parent, context.parents.get(parent)
    if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return parent.returns is child
    return (
        isinstance(parent, ast.ClassDef)
        and child in parent.bases
        and isinstance(child, ast.Subscript)
        and facts.qualified(child.value) in {"pydantic.RootModel", "pydantic.root_model.RootModel"}
    )


def _validation(value: ast.expr, item: str, facts: _Facts, *, excluded: AbstractSet[str] = frozenset()) -> str | None:
    if (
        not isinstance(value, ast.Call)
        or not isinstance(value.func, ast.Attribute)
        or value.func.attr != "model_validate"
    ):
        return None
    forbidden = excluded | {item}
    if (
        not _validates_single_item(value, item)
        or any(isinstance(node, ast.Name) and node.id in forbidden for node in walk_ast(value.func.value))
        or not facts.model(value.func.value, excluded=forbidden)
        or not _has_batch_safe_options(value.keywords)
    ):
        return None
    return ast.unparse(value.func.value)


def _validates_single_item(call: ast.Call, item: str) -> bool:
    return len(call.args) == 1 and isinstance(call.args[0], ast.Name) and call.args[0].id == item


def _has_batch_safe_options(keywords: Sequence[ast.keyword]) -> bool:
    return all(
        isinstance(keyword.value, ast.Constant)
        and isinstance(keyword.value.value, bool)
        and (keyword.arg, keyword.value.value) in _BATCH_SAFE_OPTIONS
        for keyword in keywords
    )


def _comprehension(node: ast.ListComp | ast.GeneratorExp, facts: _Facts) -> tuple[str, _Batch] | None:
    if len(node.generators) != 1 or (isinstance(node, ast.GeneratorExp) and not _collected(node, facts)):
        return None
    generator = node.generators[0]
    if generator.is_async or generator.ifs or not isinstance(generator.target, ast.Name):
        return None
    batch = facts.batch(generator.iter)
    if batch is None:
        return None
    model = _validation(node.elt, generator.target.id, facts)
    return (model, batch) if model is not None else None


def _collected(node: ast.GeneratorExp, facts: _Facts) -> bool:
    match facts.context.parents.get(node):
        case ast.Call(func=ast.Name(id="list" | "tuple") as builtin, args=[argument], keywords=[]):
            return argument is node and facts.builtin(builtin.id, builtin)
        case _:
            return False


def _decoded_json(expression: ast.expr) -> bool:
    match expression:
        case ast.Subscript(value=value, slice=ast.Constant(value=str())) | ast.Await(value=value):
            return _decoded_json(value)
        case ast.Call(func=ast.Attribute(attr="json"), args=[], keywords=[]):
            return True
        case _:
            return False


def _may_validate_batch(node: ast.ListComp | ast.GeneratorExp | ast.For) -> bool:
    if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
        return _is_validation_call(node.elt)
    if not node.body or not isinstance(node.body[0], ast.Try):
        return False
    match node.body[0].body:
        case (
            [ast.Assign(value=value), *_]
            | [ast.AnnAssign(value=value), *_]
            | [
                ast.Expr(value=ast.Call(func=ast.Attribute(attr="append"), args=[value])),
                *_,
            ]
        ) if value is not None:
            return _is_validation_call(value)
        case _:
            return False


def _is_validation_call(value: ast.expr) -> bool:
    return isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "model_validate"


def _drop_loop(loop: ast.For, facts: _Facts) -> tuple[str, _Batch] | None:
    if loop.orelse or not isinstance(loop.target, ast.Name):
        return None
    builder = _fresh_builder(loop, facts)
    if builder is None:
        return None
    attempt = _logged_attempt(loop, facts)
    if attempt is None:
        return None
    appended = _validated_append(loop, attempt, builder.name)
    if appended is None:
        return None
    locals_ = {loop.target.id, *(() if appended.local is None else (appended.local,))}
    if _locals_observed(loop, locals_, facts) or _collection_observed(
        loop, builder.initializer, builder.owner, builder.name, facts
    ):
        return None
    batch = facts.batch(loop.iter)
    if batch is None:
        return None
    model = _validation(appended.value, loop.target.id, facts, excluded=locals_)
    return (model, batch) if model is not None else None


def _fresh_builder(loop: ast.For, facts: _Facts) -> _Builder | None:
    parent = facts.context.parents.get(loop)
    if not isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.With, ast.AsyncWith)):
        return None
    owner: ast.AST | None = parent
    while owner is not None and not isinstance(owner, _SCOPES):
        owner = facts.context.parents.get(owner)
    if not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    position = parent.body.index(loop)
    if position == 0:
        return None
    initializer = parent.body[position - 1]
    match initializer:
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=value)
            | ast.AnnAssign(target=ast.Name(id=name), value=value, simple=1)
        ) if value is not None and _is_empty_list(value, facts):
            return _Builder(name, initializer, owner)
        case _:
            return None


def _is_empty_list(value: ast.expr, facts: _Facts) -> bool:
    match value:
        case ast.List(elts=[]):
            return True
        case ast.Call(func=ast.Name(id="list") as call_name, args=[], keywords=[]):
            return facts.builtin("list", call_name)
        case _:
            return False


def _logged_attempt(loop: ast.For, facts: _Facts) -> ast.Try | None:
    if not loop.body or not isinstance(loop.body[0], ast.Try):
        return None
    attempt = loop.body[0]
    if attempt.finalbody or len(attempt.handlers) != 1:
        return None
    handler = attempt.handlers[0]
    if handler.type is None or not _is_validation_error_type(handler.type, facts):
        return None
    logging = handler.body[:-1] if isinstance(handler.body[-1], ast.Continue) else handler.body
    if not logging or not all(facts.logging(statement, handler.name) for statement in logging):
        return None
    return attempt


def _is_validation_error_type(node: ast.expr, facts: _Facts) -> bool:
    match node:
        case ast.Tuple(elts=[single]):
            return facts.qualified(single) in _VALIDATION_ERRORS
        case _:
            return facts.qualified(node) in _VALIDATION_ERRORS


def _validated_append(loop: ast.For, attempt: ast.Try, name: str) -> _ValidatedAppend | None:
    if len(attempt.body) == 1 and not attempt.orelse and len(loop.body) == 1:
        value = _append(attempt.body[0], name)
        if value is not None:
            return _ValidatedAppend(value)
    match attempt.body[0]:
        case (
            ast.Assign(targets=[ast.Name(id=local)], value=value)
            | ast.AnnAssign(target=ast.Name(id=local), value=value, simple=1)
        ) if value is not None:
            pass
        case _:
            return None
    tail = [*attempt.body[1:], *attempt.orelse, *loop.body[1:]]
    if len(tail) != 1:
        return None
    appended = _append(tail[0], name)
    if (
        not isinstance(appended, ast.Name)
        or appended.id != local
        or (len(loop.body) > 1 and not isinstance(attempt.handlers[0].body[-1], ast.Continue))
    ):
        return None
    return _ValidatedAppend(value, local)


def _append(statement: ast.stmt, name: str) -> ast.expr | None:
    match statement:
        case ast.Expr(
            value=ast.Call(func=ast.Attribute(value=ast.Name(id=receiver), attr="append"), args=[value], keywords=[])
        ) if receiver == name:
            return value
        case _:
            return None


def _locals_observed(loop: ast.For, names: AbstractSet[str], facts: _Facts) -> bool:
    inside = frozenset(walk_ast(loop))
    return any(
        read not in inside and facts.bindings(name, read) == facts.bindings(name, loop)
        for name in names
        for read in facts.provenance.reads.get(name, ())
    )


def _collection_observed(loop: ast.For, initializer: ast.stmt, owner: ast.AST, name: str, facts: _Facts) -> bool:
    bindings = facts.bindings(name, loop)
    if len(bindings) != 1 or facts.context.parents.get(bindings[0]) is not initializer:
        return True
    inside = frozenset(walk_ast(loop))
    return any(
        read not in inside
        and facts.bindings(name, read) == bindings
        and not (isinstance(facts.context.parents.get(read), ast.Return) and facts.provenance.scope(read) is owner)
        for read in facts.provenance.reads.get(name, ())
    )
