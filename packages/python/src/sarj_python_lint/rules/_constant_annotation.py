import ast
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._abc_import_edit import missing_abc_import, missing_typing_import
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._declared_types import DeclaredTypes
from sarj_python_lint.rules._enum_declarations import class_enum_members
from sarj_python_lint.rules._enum_resolver import ClassResolver, ResolvedClass
from sarj_python_lint.rules.prefer_literal_mapping_value import fixed_tokens


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_ABC_SOURCES: Final = frozenset({"collections.abc", "typing"})
_TYPING_SOURCES: Final = frozenset({"typing", "typing_extensions"})
_LAZY_ANNOTATIONS: Final = (3, 14)
_TYPE_COMMENT: Final = re.compile(r"#\s*type:(?!\s*ignore)")
_LITERAL_TYPES: Final = frozenset({"bool", "bytes", "float", "int", "str"})
_ANNOTATION_INTROSPECTION_NAMES: Final = frozenset(
    {"__annotations__", "get_type_hints", "get_annotations", "annotationlib"}
)


@final
@dataclass(frozen=True, slots=True)
class _Import:
    edits: tuple[TextEdit, ...] = ()


@final
class ConstantAnnotations:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._tree = context.tree
        self._classes: ClassResolver | None = None
        self._types = DeclaredTypes(context)
        self._opaque: bool = (
            context.has_wildcard_import or context.rebinds_names or has_annotation_introspection(context)
        )
        self._lazy: bool = self._tree is not None and (
            has_future_annotations(self._tree) or has_lazy_annotations(context)
        )

    def bare_final(self, statement: ast.Assign | ast.AnnAssign) -> tuple[Fix, ...]:
        match statement:
            case ast.Assign(targets=[ast.Name() as target]) if self._plain_target(target):
                edits = (_insertion(target, ": Final"),)
            case ast.AnnAssign(
                target=ast.Name() as target,
                annotation=ast.Subscript(value=ast.Name(id="dict" | "list" | "set" as head)) as annotation,
                simple=1,
            ) if self._builtin(head) and self._wrappable(annotation):
                edits = (_replacement(annotation.value, f"Final[{head}"), _insertion(annotation, "]"))
            case _:
                return ()
        if not self._settled(target.id, statement) or (added := self._final_import(statement)) is None:
            return ()
        return self._built(target.id, (*added.edits, *edits))

    def final_mapping(self, statement: ast.Assign | ast.AnnAssign) -> tuple[Fix, ...]:
        if statement.value is None or (items := self._mapping_items(statement.value)) is None:
            return ()
        match statement:
            case ast.Assign(targets=[ast.Name() as target], value=ast.Dict() as value) if self._plain_target(
                target
            ) and not fixed_tokens(value):
                edits = (_insertion(target, f": Final[Mapping[{items}]]"),)
            case ast.AnnAssign(target=ast.Name() as target, annotation=ast.Subscript() as annotation, simple=1) if (
                self._builtin("dict") and self._wrappable(annotation) and ast.unparse(annotation) == f"dict[{items}]"
            ):
                edits = (_replacement(annotation.value, "Final[Mapping"), _insertion(annotation, "]"))
            case _:
                return ()
        mapping_import, final_import = self._mapping_import(statement), self._final_import(statement)
        if not self._settled(target.id, statement) or mapping_import is None or final_import is None:
            return ()
        imports = _merged(mapping_import.edits, final_import.edits)
        return self._built(target.id, (*imports, *edits))

    def subscripted_final(self, statement: ast.AnnAssign) -> tuple[Fix, ...]:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.Dict() as value) if not fixed_tokens(value):
                items = self._mapping_items(value)
            case _:
                return ()
        if items is None or not self._settled(name, statement) or (added := self._mapping_import(statement)) is None:
            return ()
        return self._built(name, (*added.edits, _insertion(statement.annotation, f"[Mapping[{items}]]")))

    def _settled(self, name: str, statement: ast.stmt) -> bool:
        lines = self._context.source_lines[statement.lineno - 1 : statement.end_lineno]
        return not self._opaque and self._bound_once(name) and _TYPE_COMMENT.search("\n".join(lines)) is None

    def _built(self, name: str, edits: tuple[TextEdit, ...]) -> tuple[Fix, ...]:
        return (
            Fix(
                f"Declare `{name}` as a `Final` constant",
                AutofixPolicy.SAFE,
                python_source_hash(self._context.source),
                edits,
            ),
        )

    def _bound_once(self, name: str) -> bool:
        inventory = self._context.binding_inventory
        return (
            name not in inventory.external_bindings
            and self._tree is not None
            and len(inventory.bindings.get(self._tree, {}).get(name, ())) == 1
        )

    def _plain_target(self, target: ast.Name) -> bool:
        line = self._context.source_lines[target.lineno - 1].encode("utf-8")
        return line[target.end_col_offset :].lstrip().startswith(b"=") and not (
            target.lineno == 1 and self._context.source.startswith("\ufeff")
        )

    def _wrappable(self, annotation: ast.expr) -> bool:
        return not any(
            (isinstance(node, ast.Name | ast.Attribute) and _tail(node) in {"ClassVar", "Final", "TypeAlias"})
            or (isinstance(node, ast.Constant) and isinstance(node.value, str))
            for node in walk_ast(annotation)
        ) and not (annotation.lineno == 1 and self._context.source.startswith("\ufeff"))

    def _final_import(self, statement: ast.stmt) -> _Import | None:
        if (present := self._imported("Final", _TYPING_SOURCES, statement)) is not None:
            return present
        added = missing_typing_import("Final", self._context, before_line=self._owner_line(statement))
        return _Import((added,)) if added is not None else None

    def _mapping_import(self, statement: ast.stmt) -> _Import | None:
        if (present := self._imported("Mapping", _ABC_SOURCES, statement)) is not None:
            return present
        added = missing_abc_import("Mapping", self._context, before_line=self._owner_line(statement))
        return _Import((added,)) if added is not None else None

    def _imported(self, symbol: str, sources: frozenset[str], statement: ast.stmt) -> _Import | None:
        inventory = self._context.binding_inventory
        bound = [node for names in inventory.bindings.values() for node in names.get(symbol, ())]
        if (
            self._tree is None
            or not bound
            or symbol in inventory.external_bindings
            or symbol in self._context.type_parameter_names
        ):
            return None
        sites = [self._import_site(node, symbol, sources) for node in bound]
        if any(site is None for site in sites):
            return None
        line = self._owner_line(statement)
        above = [site for site in sites if _starts_before(site, line)]
        return _Import() if any(self._lazy or site in self._tree.body for site in above) else None

    def _import_site(self, node: ast.AST, symbol: str, sources: frozenset[str]) -> ast.stmt | None:
        match node, self._context.parents.get(node):
            case ast.alias(name=name), ast.ImportFrom(module=str() as module, level=0) as statement if (
                name == symbol and module in sources and self._module_level(statement)
            ):
                return statement
            case _:
                return None

    def _module_level(self, statement: ast.stmt) -> bool:
        if self._tree is None:
            return False
        return statement in self._tree.body or any(
            statement in owner.body
            for owner in self._tree.body
            if isinstance(owner, ast.If)
            and self._context.imports.resolves(owner.test, sources=_TYPING_SOURCES, symbol="TYPE_CHECKING")
        )

    def _owner_line(self, statement: ast.stmt) -> int:
        owner: ast.AST = statement
        while (parent := self._context.parents.get(owner)) is not None and not isinstance(parent, ast.Module):
            owner = parent
        return owner.lineno if isinstance(owner, ast.stmt) else statement.lineno

    def _mapping_items(self, value: ast.expr) -> str | None:
        if not isinstance(value, ast.Dict) or not value.keys or self._omits_enum_members(value):
            return None
        return self._dict_items(value)

    def _omits_enum_members(self, value: ast.Dict) -> bool:
        match value.keys:
            case [ast.Attribute(value=ast.Name() as receiver), *_] as keys if declared := self._class(receiver):
                covered = {key.attr for key in keys if isinstance(key, ast.Attribute)}
                return not class_enum_members(declared.node) <= covered
            case _:
                return False

    def _dict_items(self, value: ast.Dict) -> str | None:
        keys = [key for key in value.keys if key is not None]
        if len(keys) != len(value.keys):
            return None
        key, item = self._common(keys), self._common(value.values)
        return f"{key}, {item}" if key is not None and item is not None else None

    def _common(self, items: Sequence[ast.expr]) -> str | None:
        if _is_record_column(items):
            return None
        present = [item for item in items if not (isinstance(item, ast.Constant) and item.value is None)]
        filled = [item for item in present if not (isinstance(item, ast.Tuple) and not item.elts)]
        types = {self._type(item) for item in filled}
        shared = types.pop() if len(types) == 1 else None
        if len(filled) < len(present) and not (shared or "").startswith("tuple["):
            return None
        return f"{shared} | None" if shared is not None and len(present) < len(items) else shared

    def _type(self, node: ast.expr) -> str | None:
        match node:
            case ast.Constant(value=value):
                return self._builtin_name(type(value).__name__)
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() | float() as value)) if not isinstance(
                value, bool
            ):
                return self._builtin_name(type(value).__name__)
            case ast.JoinedStr():
                return self._builtin_name("str")
            case ast.Tuple(elts=elements) if self._builtin("tuple"):
                item = self._common(elements)
                return f"tuple[{item}, ...]" if item is not None else None
            case ast.List(elts=[_, *_] as elements) if self._builtin("list"):
                return self._collection("list", self._common(elements))
            case ast.Set(elts=elements) if self._builtin("set"):
                return self._collection("set", self._common(elements))
            case ast.Dict(keys=[_, *_]) if self._builtin("dict"):
                return self._collection("dict", self._dict_items(node))
            case ast.Attribute(value=ast.Name() as receiver, attr=field):
                declared = self._class(receiver)
                return receiver.id if declared is not None and _plain_member(declared, field) else None
            case ast.Name() | ast.Call():
                return self._class_name(node)
            case _:
                return None

    def _class_name(self, node: ast.Name | ast.Call) -> str | None:
        if (name := self._types.class_name(node)) is None:
            return None
        known = self._types.of(node)
        if (known is None and not self._types.is_built_by_imported_type(node, name)) or (
            known is not None and self._types.named(name) != known
        ):
            return None
        inventory = self._context.binding_inventory
        sites = [site for names in inventory.bindings.values() for site in names.get(name, ())]
        return name if len(sites) == 1 and self._is_available(sites[0], node.lineno) else None

    def _is_available(self, site: ast.AST, line: int) -> bool:
        statement = site if isinstance(site, ast.ClassDef) else self._context.parents.get(site)
        if self._tree is None or not isinstance(statement, ast.stmt):
            return False
        above = statement in self._tree.body and statement.lineno < line
        return above or (self._lazy and self._module_level(statement))

    @staticmethod
    def _collection(kind: str, inner: str | None) -> str | None:
        return f"{kind}[{inner}]" if inner is not None else None

    def _class(self, receiver: ast.Name) -> ResolvedClass | None:
        if self._classes is None:
            self._classes = ClassResolver(self._context)
        declared = self._classes.runtime_reference(receiver, self._classes.local, receiver)
        if declared is None and not self._context.rebinds_names:
            site = self._types.bare_class(receiver, self._context)
            declared = None if site is None else ResolvedClass(site.node, AnnotationOrigins(site.context))
        return declared if declared is not None and self._classes.is_enum(declared) else None

    def _builtin_name(self, name: str) -> str | None:
        return name if name in _LITERAL_TYPES and self._builtin(name) else None

    def _builtin(self, name: str) -> bool:
        context = self._context
        return (
            context.imports.builtin_is_unshadowed(name)
            and context.annotation_imports.builtin_is_unshadowed(name)
            and name not in context.type_parameter_names
        )


def _is_record_column(items: Sequence[ast.expr]) -> bool:
    lengths = {len(item.elts) for item in items if isinstance(item, ast.Tuple)}
    return len(lengths) == 1 and lengths != {1}


def _starts_before(site: ast.stmt | None, line: int) -> bool:
    return site is not None and site.lineno < line


def _tail(node: ast.Name | ast.Attribute) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr


def _insertion(node: ast.expr, text: str) -> TextEdit:
    line, column = node.end_lineno or node.lineno, (node.end_col_offset or 0) + 1
    return TextEdit(line, column, line, column, text)


def _replacement(node: ast.expr, text: str) -> TextEdit:
    return TextEdit(
        node.lineno, node.col_offset + 1, node.end_lineno or node.lineno, (node.end_col_offset or 0) + 1, text
    )


def _plain_member(declared: ResolvedClass, field: str) -> bool:
    values = [
        statement.value
        for statement in declared.node.body
        if isinstance(statement, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == field for target in statement.targets)
    ]
    match values:
        case [ast.Constant()]:
            return not field.startswith("_")
        case [ast.Call(func=function, args=[], keywords=[])]:
            return not field.startswith("_") and declared.facts.qualified(function, function) == "enum.auto"
        case _:
            return False


def _merged(first: tuple[TextEdit, ...], second: tuple[TextEdit, ...]) -> tuple[TextEdit, ...]:
    match first, second:
        case ([above], [below]) if (above.start_line, above.start_col) == (below.start_line, below.start_col):
            text = _joined_imports(above.replacement, below.replacement)
            return (TextEdit(above.start_line, above.start_col, above.end_line, above.end_col, text),)
        case _:
            return (*first, *second)


def _joined_imports(above: str, below: str) -> str:
    body = above.rstrip("\r\n")
    ending = above[len(body) :]
    return f"{body}{ending[: 2 if ending.startswith('\r') else 1]}{below.lstrip('\r\n')}"


def has_lazy_annotations(context: PythonFileContext) -> bool:
    return context.session.python_target.has_declared_minimum(context.path, _LAZY_ANNOTATIONS)


def has_annotation_introspection(context: PythonFileContext) -> bool:
    return any(
        _node_references_annotation_introspection(node)
        for node in context.nodes(ast.Name, ast.Attribute, ast.Import, ast.ImportFrom, ast.Constant)
    )


def _node_references_annotation_introspection(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name):
            return name in _ANNOTATION_INTROSPECTION_NAMES
        case ast.Attribute(attr=attr):
            return attr in _ANNOTATION_INTROSPECTION_NAMES
        case ast.Import(names=aliases):
            return _aliases_reference_introspection(aliases)
        case ast.ImportFrom(module=module, names=aliases):
            return (
                module is not None and module.partition(".")[0] in _ANNOTATION_INTROSPECTION_NAMES
            ) or _aliases_reference_introspection(aliases)
        case ast.Constant(value=str() as text):
            return text in _ANNOTATION_INTROSPECTION_NAMES
        case _:
            return False


def _aliases_reference_introspection(aliases: Sequence[ast.alias]) -> bool:
    return any(
        alias.name.partition(".")[0] in _ANNOTATION_INTROSPECTION_NAMES
        or alias.name in _ANNOTATION_INTROSPECTION_NAMES
        or alias.asname in _ANNOTATION_INTROSPECTION_NAMES
        for alias in aliases
    )


def has_future_annotations(tree: ast.Module) -> bool:
    return any(
        isinstance(statement, ast.ImportFrom)
        and statement.module == "__future__"
        and statement.level == 0
        and any(alias.name == "annotations" for alias in statement.names)
        for statement in tree.body
    )
