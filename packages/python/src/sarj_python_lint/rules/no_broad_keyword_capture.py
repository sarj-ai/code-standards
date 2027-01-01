from __future__ import annotations

import ast
from dataclasses import replace
from io import StringIO
import tokenize
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, final

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    DiagnosticSeverity,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, scope_bound_names
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules.no_hidden_constructor_fallback import LocalBindingCollector, scope_bindings


if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_MIN_OVERLOAD_DECLARATIONS = 2
_OVERLOAD_DECORATORS = frozenset({"typing.overload", "typing_extensions.overload"})
_KNOWN_DECORATORS = _OVERLOAD_DECORATORS | {
    "builtins.classmethod",
    "builtins.staticmethod",
    "abc.abstractmethod",
    "typing.final",
    "typing.override",
    "typing_extensions.final",
    "typing_extensions.override",
}


@final
class NoBroadKeywordCapture(Rule):
    id = "no-broad-keyword-capture"
    code = "SARJ477"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Prefer precise keyword interfaces over missing, Any- or object-valued captures.",
        rationale=(
            "Replacing a fixed typed interface with broad **kwargs can erase required keyword names and per-key "
            "value types, making test doubles accept calls the real implementation rejects. object remains a safe "
            "typed top type, and deliberately open data interfaces can be valid; this strict interface policy "
            "requires a precise contract or a documented open-boundary exception."
        ),
        remediation=(
            "Keep explicit typed parameters at fixed interfaces. Preserve required keyword names with named unused "
            "local bindings. Use ParamSpec for forwarding, Unpack[TypedDict] for named schemas, or a precise "
            "homogeneous value type. Document genuinely open interfaces with an exact-code reasoned suppression."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Safe fixes remove only an unused keyword capture with no annotation or proven builtin object on a private unescaped nested synchronous nongenerator helper when every direct call already satisfies the remaining declared signature. They preserve every caller argument and bare-star keyword-only contract. Module/public/callback contracts, other annotations, extra keywords, expanded calls, captures, decorators, type parameters and namespace/frame access remain review-only. Known frame and metadata capabilities, their import aliases and metadata field access prevent fixes.",
            "Containing callables must also be ordinary synchronous nongenerators with proven inert execution; unknown callouts, properties, overloads, reachable frame-exporting exceptions, and helper references crossing additional function, class, lambda, or comprehension scopes prevent fixes.",
            "This strict interface policy is not proof of incorrect behavior or a universal ban on the object type; genuinely open boundaries use a reasoned exact-code exception.",
            "Reports missing, Any- or object-valued keyword captures whether discarded, read or forwarded, apart from two undecorated local callables that fail on a wrong call as the original does: one that only ends in `raise AssertionError`, and one that passes all its arguments, unchanged and unconditionally, to `getattr(owner, name)` where `name` is a parameter of the enclosing function, so no annotation can state the signature.",
            "A local callable that raises another exception stays reported, because the code under test may handle that failure and so hide a wrong keyword.",
            "Precise or unresolved decorated signature-declaration families and functions with unresolved decorator effects are excluded; known classmethod/staticmethod/abstractmethod/final/override declarations remain eligible.",
            "Homogeneous keyword types constrain values but allow arbitrary names; ParamSpec preserves only its target's existing contract.",
            "Generated/vendor source and stubs are excluded. Unresolved imports, wildcard imports, conflicting imports, actual global or definition-time writes and shadowed annotation provenance are conservative. Identical imports and read-only global declarations remain eligible.",
            "Cross-file aliases, external stubs, generated signatures and runtime reflection are not resolved; transparent annotation metadata and ambiguous decorated declaration families can cause conservative false negatives.",
            "Open or used captures still require an explicit intended contract. Dynamic payload/formatting APIs can intentionally need an exact-code exception.",
            "Runtime special methods other than __init__ and canonical override declarations retain WARNING because framework and inherited signatures can require an open keyword contract; constructors and ordinary declared interfaces use ERROR.",
        ),
        examples={
            "safe-private-nested-autofix": RuleExample(
                title="A closed nested helper has no extra keyword contract to capture",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/adapter.py": "def adapt(value):\n    def _adapt(value, *, strict=True, **kwargs):\n        return value, strict\n    return _adapt(value, strict=False)\n"
                },
                fixed_files={
                    "app/adapter.py": "def adapt(value):\n    def _adapt(value, *, strict=True):\n        return value, strict\n    return _adapt(value, strict=False)\n"
                },
                focus_path="app/adapter.py",
                expected_count=1,
                public=False,
            ),
            "discarded-session-keywords": RuleExample(
                title="An ignored catch-all weakens a fake's contract",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/fakes/session.py": "class Session:\n    async def start(self, **_kwargs: object) -> None:\n        self.start_count += 1\n"
                },
                focus_path="tests/fakes/session.py",
                expected_count=1,
                public=True,
            ),
            "typed-unused-keywords": RuleExample(
                title="Preserve named typed keywords with a named unused binding",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/fakes/session.py": "class Session:\n    async def start(self, *, room: Room, agent: Agent) -> None:\n        _unused_inputs = room, agent\n        self.start_count += 1\n"
                },
                focus_path="tests/fakes/session.py",
                expected_count=0,
                public=True,
            ),
            "broad-forwarding-arguments": RuleExample(
                title="Forwarding broad arguments still loses the callable contract",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/adapter.py": "def wrapper(*args: object, **kwargs: object):\n    return target(*args, **kwargs)\n"
                },
                focus_path="app/adapter.py",
                expected_count=1,
                public=True,
                scenario="forwarding",
            ),
            "typed-forwarding-arguments": RuleExample(
                title="ParamSpec preserves the forwarded callable contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/adapter.py": "from collections.abc import Callable\ndef wrapper[**P, R](target: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:\n    return target(*args, **kwargs)\n"
                },
                focus_path="app/adapter.py",
                expected_count=0,
                public=True,
                scenario="forwarding",
            ),
            "local-double-that-rejects-every-call": RuleExample(
                title="A double that fails the test on any call hides no wrong keyword",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_order.py": "def test_no_order_is_sent(bank):\n    def forbidden(**_kwargs: object) -> None:\n        raise AssertionError\n\n    bank.send = forbidden\n    assert bank.preview()\n"
                },
                focus_path="tests/test_order.py",
                expected_count=0,
                public=True,
                scenario="rejecting-double",
            ),
            "local-double-that-simulates-an-outage": RuleExample(
                title="An outage the caller handles hides a wrong keyword",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_order.py": "def test_outage_is_reported(bank):\n    def unavailable(**_kwargs: object) -> None:\n        raise TimeoutError\n\n    bank.send = unavailable\n    assert bank.order() is None\n"
                },
                focus_path="tests/test_order.py",
                expected_count=1,
                public=True,
                scenario="rejecting-double",
            ),
            "open-template-fields": RuleExample(
                title="A deliberately open formatting interface still requests policy review",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/templates.py": "def render(template: str, **values: object) -> str:\n    return template.format(**values)\n"
                },
                focus_path="app/templates.py",
                expected_count=1,
                public=True,
                scenario="dynamic-boundary",
            ),
            "documented-open-template-fields": RuleExample(
                title="Document why template fields require an open object-valued interface",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/templates.py": "def render(template: str, **values: object) -> str:  # sarj-noqa: SARJ477 — template supplies dynamic field names and object formatting\n    return template.format(**values)\n"
                },
                focus_path="app/templates.py",
                expected_count=0,
                public=True,
                scenario="dynamic-boundary",
            ),
        },
    )
    description = documentation.summary

    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "*" not in context.source or context.generated or context.path.suffix == ".pyi":
            return []
        if context.tree is None:
            return []
        semantics = _stable_annotation_semantics(context)
        mutated_members = _mutated_annotation_members(context, semantics)
        overloads: set[ast.FunctionDef | ast.AsyncFunctionDef] | None = None
        findings: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            argument = function.args.kwarg
            if argument is None:
                continue
            if not _is_broad(argument.annotation, semantics):
                continue
            if _uncertain_annotation(argument.annotation, function, context, semantics, mutated_members):
                continue
            if _unknown_decorator(function, context, semantics, mutated_members):
                continue
            if overloads is None:
                overloads = _overload_implementations(context, semantics, mutated_members)
            if function in overloads or _rejects_wrong_calls(function, context, semantics):
                continue
            if (
                context.suppressions.is_suppressed(argument.lineno, self.code)
                or context.suppressions.is_suppressed(function.lineno, self.code)
                or _signature_end_suppressed(function, context, self.code)
            ):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=argument.lineno,
                    col=argument.col_offset + 1,
                    code=self.code,
                    severity=_interface_severity(function, context, semantics, mutated_members),
                    message=(
                        f"keyword capture `{argument.arg}` has no declared names or narrow value type; "
                        "prefer an explicit typed interface or document a deliberately open contract."
                    ),
                )
            )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _rejects_wrong_calls(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    semantics: AnnotationSemantics,
) -> bool:
    owner = _lexical_scope(function, context)
    if function.decorator_list or not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    *setup, last = function.body
    if not all(isinstance(statement, (ast.Expr, ast.Assign, ast.AugAssign)) for statement in setup):
        return False
    captures = {argument.arg for argument in (function.args.vararg, function.args.kwarg) if argument is not None}
    if any(
        isinstance(node, (ast.Yield, ast.YieldFrom)) or (isinstance(node, ast.Name) and node.id in captures)
        for statement in setup
        for node in walk(statement)
    ):
        return False
    match last:
        case ast.Raise(exc=ast.Name(id="AssertionError") | ast.Call(func=ast.Name(id="AssertionError"))):
            return semantics.imports.builtin_is_unshadowed("AssertionError") and not captures & {
                node.id for node in walk(last) if isinstance(node, ast.Name)
            }
        case ast.Return(value=ast.expr() as value):
            return _forwards_every_argument(value, function, owner, semantics)
        case _:
            return False


def _forwards_every_argument(
    value: ast.expr,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    owner: ast.FunctionDef | ast.AsyncFunctionDef,
    semantics: AnnotationSemantics,
) -> bool:
    call = value.args[0] if isinstance(value, ast.Call) and not value.keywords and len(value.args) == 1 else value
    call = call.value if isinstance(call, ast.Await) else call
    forwarded = ast.arguments(
        posonlyargs=[],
        args=[],
        vararg=function.args.vararg,
        kwonlyargs=[],
        kw_defaults=[],
        kwarg=function.args.kwarg,
        defaults=[],
    )
    if (
        not isinstance(call, ast.Call)
        or not isinstance(call.func, ast.Name)
        or ast.unparse(function.args) != ast.unparse(forwarded)
        or [ast.unparse(argument) for argument in (*call.args, *call.keywords)]
        != [f"{stars}{name.arg}" for stars, name in (("*", function.args.vararg), ("**", function.args.kwarg)) if name]
    ):
        return False
    return semantics.imports.builtin_is_unshadowed("getattr") and _bound_once_to_computed_attribute(
        call.func.id, function, owner
    )


def _bound_once_to_computed_attribute(
    target: str, function: ast.FunctionDef | ast.AsyncFunctionDef, owner: ast.FunctionDef | ast.AsyncFunctionDef
) -> bool:
    parameters = {node.arg for node in walk(owner.args) if isinstance(node, ast.arg)}
    if target in parameters or target in scope_bindings(function) or "getattr" in scope_bindings(owner):
        return False
    writes = [node.id for node in walk(owner) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)]
    unwritten = parameters - set(writes)
    return writes.count(target) == 1 and any(
        isinstance(statement, ast.Assign)
        and ast.unparse(statement.targets[0]) == target
        and _reads_attribute_named_by(statement.value, unwritten)
        for statement in owner.body
    )


def _reads_attribute_named_by(value: ast.expr, parameters: Collection[str]) -> bool:
    match value:
        case ast.Call(func=ast.Name(id="getattr"), args=[_, ast.Name(id=name)], keywords=[]):
            return name in parameters
        case _:
            return False


def _signature_end_suppressed(
    function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext, code: str
) -> bool:
    first_statement = function.body[0]
    header = context.source_lines[function.lineno - 1 : first_statement.lineno]
    if not any("sarj-noqa" in line.lower() for line in header):
        return False
    header[-1] = header[-1].encode("utf-8")[: first_statement.col_offset].decode("utf-8")
    try:
        line = _signature_end_line(header, function.lineno)
    except tokenize.TokenError, SyntaxError:
        return False
    return line is not None and context.suppressions.is_suppressed(line, code)


def _signature_end_line(header: Sequence[str], start_line: int) -> int | None:
    depth = 0
    line = None
    for token in tokenize.generate_tokens(StringIO("\n".join(header)).readline):
        if token.type == tokenize.NEWLINE:
            return line
        if token.type != tokenize.OP:
            continue
        if token.string in {"(", "[", "{"}:
            depth += 1
        elif token.string in {")", "]", "}"}:
            depth -= 1
        elif token.string == ":" and depth == 0:
            line = start_line + token.start[0] - 1
    return line


def _interface_severity(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    semantics: AnnotationSemantics,
    mutated_members: frozenset[str],
) -> DiagnosticSeverity:
    if function.name != "__init__" and function.name.startswith("__") and function.name.endswith("__"):
        return Severity.WARNING
    if any(
        _known_decorator(decorator, function, context, semantics, mutated_members)
        in {"typing.override", "typing_extensions.override"}
        for decorator in function.decorator_list
    ):
        return Severity.WARNING
    return Severity.ERROR


def _stable_annotation_semantics(context: PythonFileContext) -> AnnotationSemantics:
    semantics = context.annotation_semantics
    unstable = _conflicting_annotation_imports(context, semantics) | _annotation_binding_writes(context)
    if not unstable:
        return semantics
    imports = replace(
        semantics.imports,
        bindings=MappingProxyType(
            {name: target for name, target in semantics.imports.bindings.items() if name not in unstable}
        ),
        shadowed_names=semantics.imports.shadowed_names | unstable,
    )
    return replace(
        semantics,
        imports=imports,
        aliases=MappingProxyType({name: value for name, value in semantics.aliases.items() if name not in unstable}),
    )


def _conflicting_annotation_imports(context: PythonFileContext, semantics: AnnotationSemantics) -> set[str]:
    conflicts: set[str] = set()
    for statement in context.nodes(ast.Import, ast.ImportFrom):
        if not isinstance(_lexical_scope(statement, context), ast.Module):
            continue
        for alias in statement.names:
            name = alias.asname or alias.name.partition(".")[0]
            binding = semantics.imports.bindings.get(name)
            if binding is not None and _import_reference(statement, alias) != (binding.module, binding.symbol):
                conflicts.add(name)
    return conflicts


def _import_reference(statement: ast.Import | ast.ImportFrom, alias: ast.alias) -> tuple[str, str | None] | None:
    if isinstance(statement, ast.ImportFrom):
        return (statement.module, alias.name) if not statement.level and statement.module is not None else None
    return (alias.name if alias.asname else alias.name.partition(".")[0], None)


def _annotation_binding_writes(context: PythonFileContext) -> set[str]:
    writes: set[str] = set()
    for owner in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda):
        if isinstance(_lexical_scope(owner, context), ast.Module):
            header = LocalBindingCollector()
            header.visit(owner)
            if not isinstance(owner, ast.Lambda):
                header.names.discard(owner.name)
            writes.update(header.names)
        if not isinstance(owner, ast.Lambda):
            body = LocalBindingCollector()
            for statement in owner.body:
                body.visit(statement)
            writes.update(body.names & body.globals)
    return writes


def _mutated_annotation_members(context: PythonFileContext, semantics: AnnotationSemantics) -> frozenset[str]:
    members: set[str] = set()
    for node in context.nodes(ast.Attribute):
        if not isinstance(node.ctx, (ast.Store, ast.Del)) or _shadowed_annotation(node, node, context, semantics):
            continue
        qualified = semantics.imports.resolved_qualified_name(node)
        if qualified is not None:
            members.add(qualified)
    return frozenset(members)


def _uses_mutated_member(annotation: ast.expr, semantics: AnnotationSemantics, mutated_members: frozenset[str]) -> bool:
    if not mutated_members:
        return False
    pending = [annotation]
    seen: set[str] = set()
    while pending:
        parsed = semantics.parse(pending.pop())
        if parsed is None:
            continue
        for node in walk(parsed):
            match node:
                case ast.Attribute() if semantics.imports.resolved_qualified_name(node) in mutated_members:
                    return True
                case ast.Name() if node.id in semantics.aliases and node.id not in seen:
                    seen.add(node.id)
                    pending.append(semantics.aliases[node.id])
                case _:
                    pass
    return False


def _is_broad(annotation: ast.expr | None, semantics: AnnotationSemantics) -> bool:
    if annotation is None:
        return True
    return any(
        (isinstance(member, ast.Name) and member.id == "object" and semantics.imports.builtin_is_unshadowed("object"))
        or semantics.imports.resolved_qualified_name(member)
        in {"typing.Any", "typing_extensions.Any", "builtins.object"}
        for member in semantics.transparent_members(annotation)
    )


def _shadowed_annotation(
    annotation: ast.expr | None,
    function: ast.AST,
    context: PythonFileContext,
    semantics: AnnotationSemantics,
) -> bool:
    names = _uses_names(annotation, semantics)
    if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and names & _type_parameter_names(
        function
    ):
        return True
    parent = context.parents.get(function)
    while parent is not None:
        if isinstance(
            parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        ) and names & _scope_bindings(parent):
            return True
        parent = context.parents.get(parent)
    return False


def _scope_bindings(owner: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda) -> set[str]:
    if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        bound = set(scope_bindings(owner))
    else:
        collector = LocalBindingCollector()
        for statement in owner.body:
            collector.visit(statement)
        bound = collector.names - collector.globals
    if not isinstance(owner, ast.Lambda):
        bound.update(_type_parameter_names(owner))
    return bound


def _has_wildcard_import(context: PythonFileContext) -> bool:
    return any(alias.name == "*" for node in context.nodes(ast.ImportFrom) for alias in node.names)


def _uncertain_annotation(
    annotation: ast.expr | None,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    semantics: AnnotationSemantics,
    mutated_members: frozenset[str],
) -> bool:
    if annotation is None:
        return False
    if _has_wildcard_import(context) or _uses_mutated_member(annotation, semantics, mutated_members):
        return True
    if context.tree is not None:
        unknown = scope_bound_names(context.tree.body) - set(semantics.imports.bindings) - set(semantics.aliases)
        if _uses_names(annotation, semantics) & unknown:
            return True
    return _shadowed_annotation(annotation, function, context, semantics)


def _type_parameter_names(owner: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> set[str]:
    return {
        parameter.name
        for parameter in owner.type_params
        if isinstance(parameter, (ast.TypeVar, ast.TypeVarTuple, ast.ParamSpec))
    }


def _uses_names(expression: ast.expr | None, semantics: AnnotationSemantics) -> set[str]:
    parsed = semantics.parse(expression)
    return {node.id for node in walk(parsed) if isinstance(node, ast.Name)} if parsed is not None else set()


def _known_decorator(
    decorator: ast.expr,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    semantics: AnnotationSemantics,
    mutated_members: frozenset[str],
) -> str | None:
    if _has_wildcard_import(context) or _uses_mutated_member(decorator, semantics, mutated_members):
        return None
    if _shadowed_annotation(decorator, function, context, semantics):
        return None
    if isinstance(decorator, ast.Name) and decorator.id in {"classmethod", "staticmethod"}:
        if context.tree is not None and decorator.id in scope_bound_names(context.tree.body):
            return None
        if semantics.imports.builtin_is_unshadowed(decorator.id):
            return "builtins." + decorator.id
    return semantics.imports.resolved_qualified_name(decorator)


def _unknown_decorator(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    semantics: AnnotationSemantics,
    mutated_members: frozenset[str],
) -> bool:
    return any(
        _known_decorator(decorator, function, context, semantics, mutated_members) not in _KNOWN_DECORATORS
        for decorator in function.decorator_list
    )


def _overload_implementations(
    context: PythonFileContext,
    semantics: AnnotationSemantics,
    mutated_members: frozenset[str],
) -> set[ast.FunctionDef | ast.AsyncFunctionDef]:
    families: dict[tuple[ast.AST | None, str], list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
    implementations: set[ast.FunctionDef | ast.AsyncFunctionDef] = set()
    events = context.nodes(ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Name, ast.Import, ast.ImportFrom)
    for node in sorted(events, key=lambda item: (item.lineno, item.col_offset)):
        scope = _lexical_scope(node, context)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            key = scope, node.name
            if _signature_declaration(node, context, semantics, mutated_members):
                families.setdefault(key, []).append(node)
            else:
                family = families.pop(key, [])
                if _precise_family(family, semantics):
                    implementations.add(node)
        else:
            for name in _rebound_names(node):
                families.pop((scope, name), None)
    return implementations


def _lexical_scope(node: ast.AST, context: PythonFileContext) -> ast.AST | None:
    parent = context.parents.get(node)
    while parent is not None and not isinstance(
        parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    ):
        parent = context.parents.get(parent)
    return parent


def _precise_family(family: Sequence[ast.FunctionDef | ast.AsyncFunctionDef], semantics: AnnotationSemantics) -> bool:
    return len(family) >= _MIN_OVERLOAD_DECLARATIONS and all(
        f.args.kwarg is None or not _is_broad(f.args.kwarg.annotation, semantics) for f in family
    )


def _rebound_names(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        return {node.id}
    match node:
        case ast.ClassDef():
            return {node.name}
        case ast.Import() | ast.ImportFrom():
            return scope_bound_names([node])
        case _:
            pass
    return set()


def _signature_declaration(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    semantics: AnnotationSemantics,
    mutated_members: frozenset[str],
) -> bool:
    decorators = {
        _known_decorator(decorator, function, context, semantics, mutated_members)
        for decorator in function.decorator_list
    }
    return not _OVERLOAD_DECORATORS.isdisjoint(decorators) or not decorators <= _KNOWN_DECORATORS
