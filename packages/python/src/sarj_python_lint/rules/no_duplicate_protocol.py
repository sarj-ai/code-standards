import ast
import builtins
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override
from weakref import WeakKeyDictionary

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
from sarj_python_lint.rules._alias_structures import structure
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MINIMUM_MEMBERS: Final = 2
_RECORD_FIELDS: Final = 2
_BUILTIN_NAMES: Final = frozenset(dir(builtins))
_FULL_PROTOCOL_SCAN_THRESHOLD: Final = 64


@dataclass(slots=True)
class _ProtocolIndex:
    by_name: dict[str, Mapping[str, tuple[str, ...]]]
    complete: Mapping[str, tuple[str, ...]] | None = None


_PROJECT_PROTOCOLS: WeakKeyDictionary[ProjectIndexSet, _ProtocolIndex] = WeakKeyDictionary()


@dataclass(frozen=True, slots=True)
class _PlainProtocol:
    declared: ast.ClassDef
    members: frozenset[str]
    names_a_role: bool


_ORIGINAL = """\
from typing import Protocol

from google.auth.transport.requests import Request


class _TokenSource(Protocol):
    @property
    def valid(self) -> bool: ...

    def refresh(self, request: Request) -> None: ...
"""
_COPY = """\
from typing import Protocol

from google.auth.transport.requests import Request


class _TokenSource(Protocol):
    \"\"\"Credentials that mint a bearer token.\"\"\"

    @property
    def valid(self) -> bool: ...

    def refresh(self, request: Request, /) -> None: ...
"""
_DIFFERENT = _COPY.replace(
    "    def refresh(", "    @property\n    def token(self) -> str | None: ...\n\n    def refresh("
)
_REPEATED_PART = """\
from typing import Protocol

from app.orders import Order, OrderId


class _OrderReads(Protocol):
    async def find(self, order_id: OrderId) -> Order | None: ...


class OrderApi(Protocol):
    async def find(self, order_id: OrderId) -> Order | None: ...

    async def cancel(self, order_id: OrderId) -> None: ...
"""
_INHERITED_PART = _REPEATED_PART.replace(
    "class OrderApi(Protocol):\n    async def find(self, order_id: OrderId) -> Order | None: ...\n\n",
    "class OrderApi(_OrderReads, Protocol):\n",
)
_SHARED: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/__init__.py": '"""Application."""\n',
    "app/logs.py": _ORIGINAL,
}


@final
class NoDuplicateProtocol(ProjectRule):
    id = "no-duplicate-protocol"
    code = "SARJ737"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Reuse one Protocol instead of declaring its members again, in another module or in the same one.",
        rationale=(
            "Two modules that each declare a Protocol with the same name, bases and members describe one interface "
            "twice. A later change to one copy, such as a new member or a narrower signature, silently leaves the "
            "other behind, and readers cannot tell that both describe the same collaborator. The same happens inside one "
            "module when a wider Protocol writes out every member of a narrower one."
        ),
        remediation=(
            "Keep one definition in a module both users can import, or annotate with the library type the "
            "Protocol describes, and delete the copy. In one module, let the wider Protocol inherit the narrower one, "
            "or delete the narrower one when every caller already passes the wider one."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Compares module-level typing.Protocol classes with at least two members in non-test, non-generated "
                "modules of the analyzed project. Name, decorators, bases and every member except docstrings must "
                "match; a positional-only marker is ignored and stub bodies are equal; imported names are compared by "
                "their qualified origin."
            ),
            "Protocols with two or more annotated fields are left to no-duplicate-record-class.",
            "The definition in the first module by dotted name is treated as the shared one; every other copy is reported.",
            (
                "Within one module, a Protocol that repeats every member of another is a warning, whatever the two are "
                "called. Both must have typing.Protocol as their only base. A narrower Protocol is left alone when it "
                "has only special methods, such as a callback's __call__, two or more annotated fields, or one member "
                "too common to name a role: no parameter, and a result of None or a builtin type, such as close()."
            ),
        ),
        examples={
            "copied-protocol": RuleExample(
                title="A second module redeclares a private Protocol",
                outcome=ExampleOutcome.MATCH,
                files={**_SHARED, "app/models.py": _COPY},
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "different-protocol": RuleExample(
                title="The second Protocol declares another member",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_SHARED, "app/models.py": _DIFFERENT},
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "repeated-part": RuleExample(
                title="A wider Protocol writes out the members of a narrower one",
                outcome=ExampleOutcome.MATCH,
                files={**_SHARED, "app/models.py": _REPEATED_PART},
                focus_path="app/models.py",
                expected_count=1,
            ),
            "inherited-part": RuleExample(
                title="The wider Protocol inherits the narrower one",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_SHARED, "app/models.py": _INHERITED_PART},
                focus_path="app/models.py",
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or not _production(context):
            return []
        if "Protocol" not in context.source and context.source.isascii():
            return []
        imports = ImportIndex.from_tree(context.tree, module_scope_only=True)
        return [
            *self._repeated_from_other_modules(context, context.tree, imports),
            *self._repeated_in_module(context, context.tree, imports),
        ]

    def _repeated_in_module(
        self, context: PythonFileContext, tree: ast.Module, imports: ImportIndex
    ) -> list[Diagnostic]:
        plain = [
            protocol
            for declared in tree.body
            if isinstance(declared, ast.ClassDef) and (protocol := _plain_protocol(declared, imports)) is not None
        ]
        findings: list[Diagnostic] = []
        for position, wider in enumerate(plain):
            narrower = _repeated_by(position, plain)
            if not narrower or context.suppressions.is_suppressed(wider.declared.lineno, self.code):
                continue
            names = " and ".join(f"`{other.declared.name}`" for other in narrower)
            findings.append(
                Diagnostic(
                    context.path,
                    wider.declared.lineno,
                    wider.declared.col_offset + 1,
                    self.code,
                    f"`{wider.declared.name}` declares every member of {names} again; "
                    f"inherit {'it' if len(narrower) == 1 else 'them'}, or keep one Protocol.",
                    severity=Severity.WARNING,
                )
            )
        return findings

    def _repeated_from_other_modules(
        self, context: PythonFileContext, tree: ast.Module, imports: ImportIndex
    ) -> list[Diagnostic]:
        project = self.project_indexes
        if project is None or (unit := project.unit(context.path)) is None or unit.module is None:
            return []
        local = [
            (declared, key)
            for declared in tree.body
            if isinstance(declared, ast.ClassDef)
            and not context.suppressions.is_suppressed(declared.lineno, self.code)
            and (key := _protocol_key(declared, imports)) is not None
        ]
        if not local:
            return []
        findings: list[Diagnostic] = []
        for declared, key in local:
            modules = _protocol_modules(project, declared.name, key)
            if modules is None or modules[0] == unit.module:
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    declared.lineno,
                    declared.col_offset + 1,
                    self.code,
                    f"`{declared.name}` repeats the Protocol of the same name in `{modules[0]}`; "
                    "import that definition instead of redeclaring it.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _production(context: PythonFileContext) -> bool:
    return not (context.generated or _test_module(context.path))


def _test_module(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path)


def _protocol_modules(project: ProjectIndexSet, name: str, key: str) -> tuple[str, ...] | None:
    index = _PROJECT_PROTOCOLS.get(project)
    if index is None:
        index = _ProtocolIndex({})
        _PROJECT_PROTOCOLS[project] = index
    if index.complete is not None:
        return index.complete.get(key)
    if (by_key := index.by_name.get(name)) is not None:
        return by_key.get(key)
    if len(index.by_name) >= _FULL_PROTOCOL_SCAN_THRESHOLD:
        index.complete = _project_protocols(project)
        return index.complete.get(key)
    built = _project_protocols_for_name(project, name)
    index.by_name[name] = built
    return built.get(key)


def _project_protocols_for_name(project: ProjectIndexSet, name: str) -> Mapping[str, tuple[str, ...]]:
    class_pattern = re.compile(rf"^[ \t]*class[ \t]+{re.escape(name)}\b", re.MULTILINE) if name.isascii() else None
    class_bytes_pattern = (
        re.compile(rf"^[ \t]*class[ \t]+{re.escape(name)}\b".encode("ascii"), re.MULTILINE) if name.isascii() else None
    )
    grouped: dict[str, set[str]] = {}
    for unit in project.source_units:
        if _protocol_unit_matches(unit, name, class_bytes_pattern, class_pattern, project):
            _collect_unit_protocols(unit, grouped, name=name)
    return {key: tuple(sorted(modules)) for key, modules in grouped.items() if len(modules) > 1}


def _protocol_unit_matches(
    unit: SourceUnit,
    name: str,
    class_bytes_pattern: re.Pattern[bytes] | None,
    class_pattern: re.Pattern[str] | None,
    project: ProjectIndexSet,
) -> bool:
    if (
        unit.module is None
        or _test_module(unit.path)
        or not project.unit_may_contain_all(unit, (name, "Protocol", "class"))
    ):
        return False
    matches_class = (
        class_bytes_pattern is None
        or class_pattern is None
        or project.unit_may_match_regex(unit, class_bytes_pattern, class_pattern)
    )
    return matches_class and not project.is_generated_unit(unit)


def _collect_unit_protocols(unit: SourceUnit, grouped: dict[str, set[str]], *, name: str | None = None) -> None:
    if unit.module is None or (tree := unit.tree) is None:
        return
    classes = [
        declared
        for declared in tree.body
        if isinstance(declared, ast.ClassDef) and (name is None or declared.name == name)
    ]
    if not classes:
        return
    imports = ImportIndex.from_tree(tree, module_scope_only=True)
    for declared in classes:
        if (key := _protocol_key(declared, imports)) is not None:
            grouped.setdefault(key, set()).add(unit.module)


def _project_protocols(project: ProjectIndexSet) -> Mapping[str, tuple[str, ...]]:
    grouped: dict[str, set[str]] = {}
    for unit in project.source_units:
        if (
            unit.module is None
            or _test_module(unit.path)
            or not project.unit_may_contain_all(unit, ("Protocol", "class"))
            or project.is_generated_unit(unit)
        ):
            continue
        _collect_unit_protocols(unit, grouped)
    return {key: tuple(sorted(modules)) for key, modules in grouped.items() if len(modules) > 1}


def _protocol_key(declared: ast.ClassDef, imports: ImportIndex) -> str | None:
    if declared.keywords or declared.type_params or not any(_protocol_base(base, imports) for base in declared.bases):
        return None
    members = [statement for statement in declared.body if not _docstring(statement)]
    fields = [
        statement
        for statement in members
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
    ]
    if len(members) < _MINIMUM_MEMBERS or len(fields) >= _RECORD_FIELDS:
        return None
    parts = [
        declared.name,
        *(f"@{structure(decorator, imports)}" for decorator in declared.decorator_list),
        *(f"<{structure(base, imports)}" for base in declared.bases),
        *(_member(statement, imports) for statement in members),
    ]
    return "\n".join(parts)


def _plain_protocol(declared: ast.ClassDef, imports: ImportIndex) -> _PlainProtocol | None:
    if (
        declared.keywords
        or declared.type_params
        or len(declared.bases) != 1
        or not imports.resolves(declared.bases[0], sources=TYPING_SOURCES, symbol="Protocol")
    ):
        return None
    members = [statement for statement in declared.body if not _docstring(statement)]
    if not members:
        return None
    return _PlainProtocol(
        declared, frozenset(_member(statement, imports) for statement in members), _names_a_role(members)
    )


def _names_a_role(members: Sequence[ast.stmt]) -> bool:
    methods = [member for member in members if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)]
    if len(members) - len(methods) >= _RECORD_FIELDS or all(_special(method.name) for method in methods):
        return False
    return len(members) >= _MINIMUM_MEMBERS or _names_more_than_builtins(methods[0])


def _special(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _names_more_than_builtins(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    arguments = method.args
    if len([*arguments.posonlyargs, *arguments.args]) > 1 or arguments.kwonlyargs or arguments.vararg:
        return True
    return method.returns is not None and any(
        isinstance(node, ast.Attribute) or (isinstance(node, ast.Name) and node.id not in _BUILTIN_NAMES)
        for node in walk_ast(method.returns)
    )


def _repeated_by(position: int, plain: Sequence[_PlainProtocol]) -> list[_PlainProtocol]:
    wider = plain[position]
    return _widest(
        [
            other
            for index, other in enumerate(plain)
            if other.names_a_role
            and (other.members < wider.members or (other.members == wider.members and index < position))
        ]
    )


def _widest(protocols: Sequence[_PlainProtocol]) -> list[_PlainProtocol]:
    return [
        protocol
        for position, protocol in enumerate(protocols)
        if not any(
            protocol.members < other.members or (protocol.members == other.members and index < position)
            for index, other in enumerate(protocols)
        )
    ]


def _protocol_base(base: ast.expr, imports: ImportIndex) -> bool:
    target = base.value if isinstance(base, ast.Subscript) else base
    return imports.resolves(target, sources=TYPING_SOURCES, symbol="Protocol")


def _member(statement: ast.stmt, imports: ImportIndex) -> str:
    match statement:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return _signature(statement, imports)
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=value):
            rendered = structure(annotation, imports)
            return f"{name}: {rendered} = {structure(value, imports)}" if value is not None else f"{name}: {rendered}"
        case _:
            return ast.dump(statement, annotate_fields=False)


def _signature(function: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> str:
    arguments = function.args

    def parameter(argument: ast.arg) -> str:
        return f"{argument.arg}: {_optional(argument.annotation, imports)}"

    positional = [*arguments.posonlyargs, *arguments.args]
    defaults = [_optional(default, imports) for default in arguments.defaults]
    keyword_defaults = [_optional(default, imports) for default in arguments.kw_defaults]
    body = [statement for statement in function.body if not _docstring(statement)]
    stub = all(
        isinstance(statement, ast.Pass)
        or (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and statement.value.value is ...
        )
        for statement in body
    )
    return "|".join(
        [
            type(function).__name__,
            function.name,
            *(f"@{structure(decorator, imports)}" for decorator in function.decorator_list),
            ",".join(parameter(argument) for argument in positional),
            ",".join(defaults),
            f"*{parameter(arguments.vararg)}" if arguments.vararg is not None else "*",
            ",".join(parameter(argument) for argument in arguments.kwonlyargs),
            ",".join(keyword_defaults),
            f"**{parameter(arguments.kwarg)}" if arguments.kwarg is not None else "**",
            _optional(function.returns, imports),
            "..." if stub else "".join(ast.dump(statement, annotate_fields=False) for statement in body),
        ]
    )


def _optional(node: ast.expr | None, imports: ImportIndex) -> str:
    return "" if node is None else structure(node, imports)


def _docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )
