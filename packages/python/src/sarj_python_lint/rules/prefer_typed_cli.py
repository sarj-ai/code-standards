from __future__ import annotations

import ast
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
import sys
import tomllib
from typing import TYPE_CHECKING, ClassVar, final, override

from packaging.requirements import InvalidRequirement, Requirement

from sarj_python_lint.json_boundary import is_object_mapping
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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import union_members
from sarj_python_lint.rules._ast_index import children as child_nodes, object_list, walk as walk_ast
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._test_composition import Function, call_arguments


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext

_RAW_PARSERS = frozenset({"argparse.ArgumentParser", "getopt.getopt", "getopt.gnu_getopt", "optparse.OptionParser"})
_CLICK_COMMANDS = frozenset({"click.command", "click.group", "click.Command", "click.Group"})
_MAX_DEPTH = 32
_VECTOR_METHODS = frozenset({"index", "pop", "remove"})
_PARSE_MESSAGE = (
    "Declare CLI arguments with typed Typer command parameters; this code parses the process argument vector by "
    "hand, which a suppression on the sys.argv read does not cover."
)
_SUPPRESSED_PARSE = """import sys

from deploy.environments import resolve_environment


def main(argv: list[str] | None = None) -> int:
    arguments = argv
    if arguments is None:
        arguments = sys.argv[1:]  # sarj-noqa: SARJ533 -- callers still pass the legacy argument order.
    if len(arguments) != 4 or arguments[0] != "--stack" or arguments[2] != "--ref":
        return 2
    print(resolve_environment(arguments[1], arguments[3]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
"""
_TYPED_COMMAND = """from pathlib import Path
from typing import Annotated

import typer


def main(
    stack: Annotated[str, typer.Option()],
    ref: Annotated[str, typer.Option()],
    github_output: Annotated[Path | None, typer.Option()] = None,
) -> None:
    write_environment(resolve_environment(stack, ref), github_output)


if __name__ == "__main__":
    typer.run(main)
"""
_BAD = "import sys\nfrom app.deploy import deploy\ndef main(arguments: list[str]) -> None:\n    deploy(arguments[0])\nmain(sys.argv[1:])\n"
_GOOD = "import typer\ndef main(service: str, attempts: int = 3) -> None:\n    deploy(service, attempts)\nif __name__ == '__main__':\n    typer.run(main)\n"


@final
class PreferTypedCli(Rule):
    id = "prefer-typed-cli"
    code = "SARJ533"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare CLI arguments with typed Typer commands.",
        rationale="A list of argv strings does not declare positional meaning, conversions or option validation. Typer derives those contracts from the command signature and rejects invalid arguments before calling application code.",
        remediation="Use typer.run on a command with explicit parameter types, or register typed functions with Typer.command/callback. Preserve option names, defaults, validation and exit behavior during migration.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks import-proven sys.argv reads, argparse/optparse parser construction, getopt parsing and Click command construction. sys.argv[0] and its direct nonempty guard with a literal string fallback, assignment targets and forwarding through args= to a proven local Typer application are retained. A source-proven isolated, fixed-arity path transport with a raising guard and checked Path conversion is also retained.",
            "Hand parsing of the process argument vector is reported once per function when no unsuppressed sys.argv read already reports the command line: an integer index, a compared or unpacked slice, a compared len(), a comparison with string literals, unpacking, index/pop/remove, or a loop that compares each argument. The vector is followed from a suppressed sys.argv read through local assignments, a parameter it falls back from, and arguments of same-module functions and methods; a module-level main(argv) typed as a string sequence counts without a visible read. A vector that is only indexed and also handed whole to a call is treated as a forwarded command.",
            "Checks parameters of source-visible functions passed directly to typer.run or registered with a stable local Typer application's command/callback decorator. Missing annotations and bare Any/object, including Annotated wrappers, are reported. Ordinary functions and unrelated command decorators are excluded.",
            "Stable local import and application aliases are followed. Shadowed or mutated imports, wildcard imports, dynamic namespaces and generated/vendor files abstain. Imported command functions, dynamic registrations and composite erased types require separate type checking.",
            "A module whose imports are all standard-library modules, or same-directory script modules whose own imports are all standard-library modules, is exempt unless the nearest pyproject.toml lists `typer` in `[project].dependencies`: it runs where Typer may not be installed, such as before dependency installation or under a bare interpreter. Any other import, including a relative one, keeps the module in scope.",
            "No automatic rewrite: positional/option compatibility and conversion behavior require review. This policy does not claim every argparse or Click program is incorrectly validated.",
        ),
        examples={
            "raw-argv": RuleExample(
                title="Positional strings hide the CLI contract",
                outcome=ExampleOutcome.MATCH,
                files={"app/cli.py": _BAD},
                focus_path="app/cli.py",
                expected_count=1,
                public=True,
            ),
            "typed-typer": RuleExample(
                title="The command declares each argument",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/cli.py": _GOOD},
                focus_path="app/cli.py",
                expected_count=0,
                public=True,
            ),
            "untyped-typer": RuleExample(
                scenario="command-annotations",
                title="Typer still needs parameter annotations",
                outcome=ExampleOutcome.MATCH,
                files={"app/cli.py": "import typer\ndef main(service):\n    deploy(service)\ntyper.run(main)\n"},
                focus_path="app/cli.py",
                expected_count=1,
                public=True,
            ),
            "suppressed-read-hand-parse": RuleExample(
                scenario="argument-vector-parameter",
                title="A suppressed argv read still feeds hand parsing",
                outcome=ExampleOutcome.MATCH,
                files={"scripts/resolve_environment.py": _SUPPRESSED_PARSE},
                focus_path="scripts/resolve_environment.py",
                expected_count=1,
                public=True,
            ),
            "typed-options": RuleExample(
                scenario="argument-vector-parameter",
                title="Typer declares the options the script accepted by position",
                outcome=ExampleOutcome.NO_MATCH,
                files={"scripts/resolve_environment.py": _TYPED_COMMAND},
                focus_path="scripts/resolve_environment.py",
                expected_count=0,
                public=True,
            ),
            "annotated-typer": RuleExample(
                scenario="command-annotations",
                title="Typer parses the declared parameter type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/cli.py": _GOOD},
                focus_path="app/cli.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        source = context.symbol_source
        if (
            not (
                "argv" in source or any(name in source for name in ("argparse", "optparse", "getopt", "click", "typer"))
            )
            or context.tree is None
            or context.generated
            or _typer_free_script(context.tree, context)
        ):
            return []
        facts = AnnotationOrigins(context)
        if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return []
        reads = _argv_reads(facts)
        raw = _raw_cli_inputs(facts, reads)
        nodes: set[ast.expr | ast.arg] = set(raw)
        commands: set[Function] = _registered_commands(facts) if "typer" in source else set()
        parses = _hand_parsed_vectors(facts, reads, raw, self.code, commands=commands)
        for function in commands:
            for argument in child_nodes(function.args):
                if isinstance(argument, ast.arg) and _untyped_parameter(argument, facts):
                    nodes.add(argument)
        return [
            Diagnostic(
                context.path,
                node.lineno,
                node.col_offset + 1,
                self.code,
                "Declare CLI arguments with typed Typer command parameters; do not parse raw argv or use an untyped command signature.",
                severity=Severity.ERROR,
            )
            for node in sorted(nodes, key=lambda item: (item.lineno, item.col_offset))
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ] + [
            Diagnostic(
                context.path, node.lineno, node.col_offset + 1, self.code, _PARSE_MESSAGE, severity=Severity.ERROR
            )
            for node in parses
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _stdlib_only(tree: ast.Module, directory: Path, *, siblings: bool) -> bool:
    for node in walk_ast(tree):
        match node:
            case ast.Import(names=aliases):
                modules = [alias.name for alias in aliases]
            case ast.ImportFrom(module=str() as module, level=0):
                modules = [module]
            case ast.ImportFrom():
                return False
            case _:
                continue
        if not all(_stdlib_module(module, directory, siblings=siblings) for module in modules):
            return False
    return True


def _stdlib_module(module: str, directory: Path, *, siblings: bool) -> bool:
    top = module.partition(".")[0]
    if top in sys.stdlib_module_names:
        return True
    sibling = directory / f"{top}.py"
    if not siblings or top != module or not sibling.is_file():
        return False
    try:
        return _stdlib_only(ast.parse(sibling.read_text(encoding="utf-8")), directory, siblings=False)
    except OSError, SyntaxError, UnicodeDecodeError, ValueError:
        return False


def _typer_free_script(tree: ast.Module, context: PythonFileContext) -> bool:
    return _stdlib_only(tree, context.path.parent, siblings=True) and not _declares_typer(context)


def _declares_typer(context: PythonFileContext) -> bool:
    if (root := distribution_root(context.path, facts=context.session.first_party)) is None:
        return False
    try:
        document = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, tomllib.TOMLDecodeError:
        return False
    project = document.get("project")
    dependencies = project.get("dependencies") if is_object_mapping(project) else None
    return object_list(dependencies) and any(_typer(raw) for raw in dependencies)


def _typer(raw: object) -> bool:
    if not isinstance(raw, str):
        return False
    try:
        return Requirement(raw).name.casefold() == "typer"
    except InvalidRequirement:
        return False


def _argv_reads(facts: AnnotationOrigins) -> tuple[ast.expr, ...]:
    if "argv" not in facts.context.symbol_source:
        return ()
    return tuple(
        node
        for node in facts.context.nodes(ast.Attribute, ast.Name)
        if isinstance(node.ctx, ast.Load) and facts.qualified(node, node) == "sys.argv"
    )


def _raw_cli_inputs(facts: AnnotationOrigins, reads: tuple[ast.expr, ...]) -> set[ast.expr]:
    nodes = {node for node in reads if not _retained_argv(node, facts)}
    for call in facts.context.nodes(ast.Call):
        if facts.qualified(call.func, call) in _RAW_PARSERS | _CLICK_COMMANDS:
            nodes.add(call)
    return nodes


type _Scope = ast.Module | Function


@dataclass(frozen=True, slots=True)
class _VectorCall:
    function: Function
    skip_receiver: bool = False


@dataclass(frozen=True, slots=True)
class _ParseEvidence:
    node: ast.expr
    index_only: bool = False


def _hand_parsed_vectors(
    facts: AnnotationOrigins,
    reads: tuple[ast.expr, ...],
    raw: Collection[ast.expr],
    code: str,
    *,
    commands: Collection[Function],
) -> list[ast.expr]:
    context = facts.context
    tree = context.tree
    if tree is None or "argv" not in context.symbol_source:
        return []
    seeds = {node for node in reads if node in raw and context.suppressions.is_suppressed(node.lineno, code)}
    vectors: dict[_Scope, set[str]] = {
        scope: set()
        for node in seeds
        if isinstance(scope := facts.provenance.scope(node), ast.Module | ast.FunctionDef | ast.AsyncFunctionDef)
    }
    if not reads:
        vectors.update(_declared_main_vectors(tree, facts, commands))
    return _propagate_vectors(vectors, seeds, facts)


def _declared_main_vectors(
    tree: ast.Module, facts: AnnotationOrigins, commands: Collection[Function]
) -> dict[_Scope, set[str]]:
    return {
        function: {"argv"}
        for function in tree.body
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        and function.name == "main"
        and function not in commands
        and not function.decorator_list
        and facts.binding(function.name, function) is function
        and any(
            parameter.arg == "argv" and _vector_annotation(parameter.annotation, facts)
            for parameter in _parameters(function.args)
        )
    }


def _propagate_vectors(
    vectors: dict[_Scope, set[str]], seeds: set[ast.expr], facts: AnnotationOrigins
) -> list[ast.expr]:
    bodies: dict[_Scope, list[ast.AST]] = {}
    known: dict[_Scope, set[str]] = {}
    pending = set(vectors)
    for _ in range(_MAX_DEPTH):
        if not pending:
            break
        changed: set[_Scope] = set()
        for scope in pending:
            if scope not in bodies:
                bodies[scope] = _own(scope)
            names = _vector_names(scope, bodies[scope], vectors[scope], seeds, facts)
            known[scope] = names
            changed.update(_pass_vectors(bodies[scope], names, seeds, facts, vectors))
        pending = changed
    evidence = [
        parsed
        for scope, names in known.items()
        if (parsed := _first_parse(bodies[scope], names, seeds, facts)) is not None
    ]
    return sorted(evidence, key=lambda item: (item.lineno, item.col_offset))


def _pass_vectors(
    nodes: Sequence[ast.AST],
    names: set[str],
    seeds: set[ast.expr],
    facts: AnnotationOrigins,
    vectors: dict[_Scope, set[str]],
) -> set[_Scope]:
    changed: set[_Scope] = set()
    for call in nodes:
        if not isinstance(call, ast.Call):
            continue
        target = _vector_callee(call, facts)
        if target is None:
            continue
        received = _received_vector_parameters(call, target, names, seeds, facts)
        if received and not received <= vectors.setdefault(target.function, set()):
            vectors[target.function].update(received)
            changed.add(target.function)
    return changed


def _received_vector_parameters(
    call: ast.Call, target: _VectorCall, names: set[str], seeds: set[ast.expr], facts: AnnotationOrigins
) -> set[str]:
    args = target.function.args
    positional = [*args.posonlyargs, *args.args][int(target.skip_receiver) :]
    received: set[str] = set()
    for argument, parameter in zip(call.args, positional, strict=False):
        if isinstance(argument, ast.Starred):
            break
        if _derives(argument, names, seeds, facts):
            received.add(parameter.arg)
    accepted_keywords = {parameter.arg for parameter in (*args.args, *args.kwonlyargs)}
    received.update(
        keyword.arg
        for keyword in call.keywords
        if keyword.arg is not None and keyword.arg in accepted_keywords and _derives(keyword.value, names, seeds, facts)
    )
    return received


def _own(scope: _Scope) -> list[ast.AST]:
    found: list[ast.AST] = []
    pending: list[ast.AST] = list(scope.body)
    while pending:
        node = pending.pop()
        match node:
            case (
                ast.FunctionDef()
                | ast.AsyncFunctionDef()
                | ast.ClassDef()
                | ast.Lambda()
                | ast.ListComp()
                | ast.SetComp()
                | ast.DictComp()
                | ast.GeneratorExp()
            ):
                continue
            case _:
                found.append(node)
                pending.extend(child_nodes(node))
    return found


def _parameters(arguments: ast.arguments) -> list[ast.arg]:
    return [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]


def _vector_annotation(annotation: ast.expr | None, facts: AnnotationOrigins) -> bool:
    if annotation is None or (parsed := facts.context.annotation_semantics.parse(annotation)) is None:
        return False
    union = union_members(parsed, facts.context.imports) or [parsed]
    members = [member for member in union if not isinstance(member, ast.Constant) or member.value is not None]
    return len(members) == 1 and _vector_member(members[0], annotation, facts)


def _vector_member(member: ast.expr, at: ast.expr, facts: AnnotationOrigins) -> bool:
    if not isinstance(member, ast.Subscript):
        return False
    match member.slice:
        case ast.Tuple(elts=[ast.Name() as element, ast.Constant(value=value)]) if value is Ellipsis:
            return facts.builtin(member.value, "tuple", at) and facts.builtin(element, "str", at)
        case ast.Name() as element:
            return (
                facts.builtin(member.value, "list", at)
                or facts.qualified(member.value, at) in {"typing.Sequence", "collections.abc.Sequence", "typing.List"}
            ) and facts.builtin(element, "str", at)
        case _:
            return False


def _derives(node: ast.expr, names: set[str], seeds: set[ast.expr], facts: AnnotationOrigins) -> bool:
    if node in seeds:
        return True
    match node:
        case ast.Name(id=name):
            return name in names
        case ast.Subscript(value=value, slice=ast.Slice()):
            return _derives(value, names, seeds, facts)
        case ast.Call(func=ast.Name(id="list" | "tuple") as func, args=[value], keywords=[]):
            return facts.builtin(func, func.id, node) and _derives(value, names, seeds, facts)
        case ast.IfExp(body=body, orelse=orelse):
            return _derives(body, names, seeds, facts) or _derives(orelse, names, seeds, facts)
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_derives(value, names, seeds, facts) for value in values)
        case _:
            return False


def _vector_names(
    scope: _Scope, nodes: Sequence[ast.AST], parameters: Collection[str], seeds: set[ast.expr], facts: AnnotationOrigins
) -> set[str]:
    bindings = facts.provenance.bindings.get(scope, {})
    writes = {
        name: tuple(_binding_source(binding, facts) for binding in bound if not isinstance(binding, ast.arg))
        for name, bound in bindings.items()
    }
    names = set(parameters)
    local_parameters: set[str] = (
        set() if isinstance(scope, ast.Module) else {parameter.arg for parameter in _parameters(scope.args)}
    )
    for _ in range(_MAX_DEPTH):
        added = _grow_names(nodes, writes, names, seeds, facts, parameters=local_parameters)
        if added <= names:
            break
        names.update(added)
    return _stable_vector_names(names, writes, seeds, facts)


def _binding_source(binding: ast.AST, facts: AnnotationOrigins) -> ast.expr | None:
    if not isinstance(binding, ast.Name) or binding.id in facts.provenance.external_bindings:
        return None
    parent = facts.context.parents.get(binding)
    match parent:
        case ast.Assign(value=value) | ast.AnnAssign(value=value) | ast.NamedExpr(value=value):
            return value
        case ast.Starred():
            target = facts.context.parents.get(parent)
            assignment = facts.context.parents.get(target) if target is not None else None
            return assignment.value if isinstance(assignment, ast.Assign) else None
        case _:
            return None


def _stable_vector_names(
    names: set[str],
    writes: Mapping[str, tuple[ast.expr | None, ...]],
    seeds: set[ast.expr],
    facts: AnnotationOrigins,
) -> set[str]:
    for _ in range(_MAX_DEPTH):
        invalid = {
            name
            for name in names
            if any(value is None or not _derives(value, names, seeds, facts) for value in writes.get(name, ()))
        }
        if not invalid:
            return names
        names.difference_update(invalid)
    return set()


def _grow_names(
    nodes: Sequence[ast.AST],
    writes: Mapping[str, tuple[ast.expr | None, ...]],
    names: set[str],
    seeds: set[ast.expr],
    facts: AnnotationOrigins,
    *,
    parameters: Collection[str],
) -> set[str]:
    derived = {
        name
        for name, values in writes.items()
        if any(value is not None and _derives(value, names, seeds, facts) for value in values)
    }
    fallback_inputs = [
        value for name in names | derived for value in writes.get(name, ()) if isinstance(value, ast.Name)
    ]
    for node in nodes:
        if isinstance(node, ast.IfExp | ast.BoolOp) and _derives(node, names, seeds, facts):
            fallback_inputs.extend(_fallback_names(node))
    return derived | {node.id for node in fallback_inputs if node.id in parameters}


def _fallback_names(node: ast.expr) -> list[ast.Name]:
    match node:
        case ast.IfExp(body=body, orelse=orelse):
            return [*_fallback_names(body), *_fallback_names(orelse)]
        case ast.BoolOp(op=ast.Or(), values=values):
            return [name for value in values for name in _fallback_names(value)]
        case ast.Name():
            return [node]
        case _:
            return []


def _vector_callee(call: ast.Call, facts: AnnotationOrigins) -> _VectorCall | None:
    match call.func:
        case ast.Name(id=name):
            binding = facts.binding(name, call)
            if isinstance(binding, ast.FunctionDef | ast.AsyncFunctionDef) and not binding.decorator_list:
                return _VectorCall(binding)
        case ast.Attribute(value=ast.Name(id=owner_name), attr=member):
            owner = facts.binding(owner_name, call)
            if (
                isinstance(owner, ast.ClassDef)
                and not owner.decorator_list
                and owner_name not in facts.provenance.mutated
            ):
                return _vector_class_member(owner, member, facts)
        case _:
            pass
    return None


def _vector_class_member(owner: ast.ClassDef, member: str, facts: AnnotationOrigins) -> _VectorCall | None:
    bindings = facts.provenance.bindings.get(owner, {}).get(member, ())
    if len(bindings) != 1 or not isinstance(function := bindings[0], ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    if len(function.decorator_list) != 1:
        return None
    decorator = function.decorator_list[0]
    if facts.builtin(decorator, "classmethod", decorator):
        return _VectorCall(function, skip_receiver=True)
    if facts.builtin(decorator, "staticmethod", decorator):
        return _VectorCall(function)
    return None


def _first_parse(
    nodes: Sequence[ast.AST], names: set[str], seeds: set[ast.expr], facts: AnnotationOrigins
) -> ast.expr | None:
    evidence = [item for node in nodes if (item := _parse_evidence(node, names, seeds, facts)) is not None]
    if not evidence or (all(item.index_only for item in evidence) and _forwarded_whole(nodes, names)):
        return None
    return min((item.node for item in evidence), key=lambda item: (item.lineno, item.col_offset))


def _parse_evidence(
    node: ast.AST, names: set[str], seeds: set[ast.expr], facts: AnnotationOrigins
) -> _ParseEvidence | None:
    match node:
        case ast.Subscript(value=value, ctx=ast.Load()) if _derives(value, names, seeds, facts):
            return _subscript_parse(node, seeds, facts)
        case ast.Compare() if _vector_comparison(node, names, seeds, facts):
            return _ParseEvidence(node)
        case ast.Assign(targets=[ast.Tuple() | ast.List()], value=ast.Name(id=name) as value) if name in names:
            return _ParseEvidence(value)
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=attr)) if (
            name in names and attr in _VECTOR_METHODS
        ):
            return _ParseEvidence(node)
        case ast.For(target=ast.Name(id=item), iter=iterable) if _derives(iterable, names, seeds, facts):
            if any(_compares_argument(child, item) for child in walk_ast(node)):
                return _ParseEvidence(iterable)
        case _:
            pass
    return None


def _subscript_parse(
    node: ast.Subscript, seeds: Collection[ast.expr], facts: AnnotationOrigins
) -> _ParseEvidence | None:
    index = node.slice
    if isinstance(index, ast.UnaryOp) and isinstance(index.op, ast.USub):
        index = index.operand
    if isinstance(index, ast.Constant) and type(index.value) is int and (node.value not in seeds or index.value != 0):
        return _ParseEvidence(node, index_only=True)
    if isinstance(index, ast.Slice):
        match facts.context.parents.get(node):
            case ast.Compare() | ast.Assign(targets=[ast.Tuple() | ast.List()]):
                return _ParseEvidence(node)
            case _:
                pass
    return None


def _vector_comparison(node: ast.Compare, names: set[str], seeds: set[ast.expr], facts: AnnotationOrigins) -> bool:
    operands = [node.left, *node.comparators]
    if any(_compares_vector_length(operand, names, seeds, facts) for operand in operands):
        return True
    return (
        all(isinstance(operator, ast.Eq | ast.NotEq | ast.In | ast.NotIn) for operator in node.ops)
        and any(_derives(operand, names, seeds, facts) for operand in operands)
        and any(_string_literals(operand) for operand in operands)
    )


def _compares_vector_length(node: ast.expr, names: set[str], seeds: set[ast.expr], facts: AnnotationOrigins) -> bool:
    return (
        isinstance(node, ast.Call)
        and len(node.args) == 1
        and facts.builtin(node.func, "len", node)
        and _derives(node.args[0], names, seeds, facts)
    )


def _string_literals(node: ast.expr) -> bool:
    if isinstance(node, ast.List | ast.Tuple):
        return all(isinstance(element, ast.Constant) and isinstance(element.value, str) for element in node.elts)
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _compares_argument(node: ast.AST, item: str) -> bool:
    match node:
        case ast.Compare(left=ast.Name(id=name), comparators=comparators):
            return name == item and any(_string_literals(comparator) for comparator in comparators)
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="startswith")):
            return name == item
        case _:
            return False


def _forwarded_whole(nodes: Sequence[ast.AST], names: Collection[str]) -> bool:
    return any(
        isinstance(node, ast.Call)
        and any(
            isinstance(argument, ast.Name) and argument.id in names
            for argument in (*node.args, *(keyword.value for keyword in node.keywords))
        )
        for node in nodes
    )


def _registered_commands(facts: AnnotationOrigins) -> set[ast.FunctionDef | ast.AsyncFunctionDef]:
    commands: set[ast.FunctionDef | ast.AsyncFunctionDef] = set()
    for call in facts.context.nodes(ast.Call):
        if facts.qualified(call.func, call) != "typer.run":
            continue
        arguments = call_arguments(call, ("function",))
        if arguments is None:
            continue
        callback = arguments.get("function")
        if not isinstance(callback, ast.Name):
            continue
        function = facts.provenance.binding(callback.id, call)
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            commands.add(function)
    for function in facts.context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if any(_command_decorator(decorator, facts) for decorator in function.decorator_list):
            commands.add(function)
    return commands


def _typer_app(node: ast.expr, facts: AnnotationOrigins, *, seen: frozenset[ast.AST] = frozenset()) -> bool:
    if len(seen) >= _MAX_DEPTH:
        return False
    if isinstance(node, ast.Call):
        return facts.qualified(node.func, node) == "typer.Typer"
    if not isinstance(node, ast.Name) or node.id in facts.provenance.mutated | facts.provenance.external_bindings:
        return False
    binding = facts.provenance.binding(node.id, node)
    if not isinstance(binding, ast.Name) or binding in seen:
        return False
    value = facts.provenance.assignment_value(binding, node)
    return value is not None and _typer_app(value, facts, seen=seen | {binding})


def _command_decorator(node: ast.expr, facts: AnnotationOrigins) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"command", "callback"}
        and _typer_app(node.func.value, facts)
    )


def _retained_argv(node: ast.expr, facts: AnnotationOrigins) -> bool:
    parent = facts.context.parents.get(node)
    if isinstance(parent, ast.Subscript) and parent.value is node:
        if isinstance(parent.ctx, ast.Store | ast.Del):
            return True
        if isinstance(parent.slice, ast.Constant) and type(parent.slice.value) is int and parent.slice.value == 0:
            return True
        parent = facts.context.parents.get(parent)
    match parent:
        case ast.IfExp(
            test=test,
            body=ast.Subscript(value=arguments, slice=ast.Constant(value=index)),
            orelse=ast.Constant(value=str()),
        ):
            return (
                test is node
                and type(index) is int
                and index == 0
                and facts.qualified(arguments, arguments) == "sys.argv"
            )
        case _:
            pass
    if isinstance(parent, ast.keyword) and parent.arg == "args":
        call = facts.context.parents.get(parent)
        if isinstance(call, ast.Call) and _typer_app(call.func, facts):
            return True
    return _isolated_path_transport(node, facts)


def _isolated_path_transport(node: ast.expr, facts: AnnotationOrigins) -> bool:
    selection = facts.context.parents.get(node)
    alternative = facts.context.parents.get(selection) if selection is not None else None
    assignment = facts.context.parents.get(alternative) if alternative is not None else None
    function = facts.context.parents.get(assignment) if assignment is not None else None
    if not (
        isinstance(selection, ast.Subscript)
        and selection.value is node
        and isinstance(selection.slice, ast.Slice)
        and _integer_constant(selection.slice.lower, 1)
        and selection.slice.upper is None
        and selection.slice.step is None
        and isinstance(alternative, ast.IfExp)
        and alternative.body is selection
        and isinstance(assignment, ast.Assign)
        and assignment.value is alternative
        and len(assignment.targets) == 1
        and isinstance(target := assignment.targets[0], ast.Name)
        and isinstance(function, ast.FunctionDef)
        and isinstance(facts.context.parents.get(function), ast.Module)
        and not function.decorator_list
        and not function.type_params
    ):
        return False
    match function.body:
        case [entry, ast.Expr(value=ast.Call() as guard_call), _, *_] if entry is assignment:
            pass
        case _:
            return False
    argument = _optional_argv_argument(function, facts)
    if not (
        argument is not None
        and isinstance(alternative.test, ast.Compare)
        and _same_binding(alternative.test.left, argument, facts)
        and len(alternative.test.ops) == len(alternative.test.comparators) == 1
        and isinstance(alternative.test.ops[0], ast.Is)
        and isinstance(alternative.test.comparators[0], ast.Constant)
        and alternative.test.comparators[0].value is None
        and _same_binding(alternative.orelse, argument, facts)
        and set(facts.provenance.binding_reads(argument.arg, argument)) == {alternative.test.left, alternative.orelse}
    ):
        return False
    arity = _isolated_arity_read(_guard_condition(guard_call, facts), target, facts)
    if arity is None:
        return False
    permitted = {arity}
    offset = 2
    if isinstance(probe := function.body[offset], ast.If):
        if not (
            isinstance(probe.test, ast.Compare)
            and (read := _fixed_element(probe.test.left, target, facts)) is not None
            and len(probe.test.ops) == len(probe.test.comparators) == 1
            and isinstance(probe.test.ops[0], ast.Eq)
            and isinstance(probe.test.comparators[0], ast.Constant)
            and isinstance(probe.test.comparators[0].value, str)
            and not probe.orelse
            and probe.body
            and isinstance(probe.body[-1], ast.Return)
        ):
            return False
        permitted.add(read)
        offset += 1
    if offset >= len(function.body):
        return False
    transfer = function.body[offset]
    if not (
        isinstance(transfer, ast.Assign)
        and len(transfer.targets) == 1
        and isinstance(transfer.targets[0], ast.Name)
        and isinstance(transfer.value, ast.Call)
        and len(transfer.value.args) == 1
        and not transfer.value.keywords
        and (read := _fixed_element(transfer.value.args[0], target, facts)) is not None
        and _checked_path(transfer.value, facts)
    ):
        return False
    permitted.add(read)
    return set(facts.provenance.binding_reads(target.id, target)) == permitted and not any(
        isinstance(child, ast.Yield | ast.YieldFrom) for child in walk_ast(function)
    )


def _optional_argv_argument(function: ast.FunctionDef, facts: AnnotationOrigins) -> ast.arg | None:
    parameters = (*function.args.posonlyargs, *function.args.args)
    if len(parameters) != 1 or function.args.vararg is not None or function.args.kwarg is not None:
        return None
    if function.args.kwonlyargs or len(function.args.defaults) != 1:
        return None
    if (
        not isinstance(function.args.defaults[0], ast.Constant)
        or function.args.defaults[0].value is not None
        or parameters[0].annotation is None
    ):
        return None
    annotation = facts.resolve_annotation(parameters[0].annotation)
    if (
        annotation is None
        or not isinstance(annotation.expression, ast.BinOp)
        or not isinstance(annotation.expression.op, ast.BitOr)
    ):
        return None
    left, right = annotation.expression.left, annotation.expression.right
    if isinstance(left, ast.Constant) and left.value is None:
        left, right = right, left
    return (
        parameters[0]
        if isinstance(right, ast.Constant)
        and right.value is None
        and isinstance(left, ast.Subscript)
        and facts.builtin(left.value, "list", annotation.at)
        and facts.builtin(left.slice, "str", annotation.at)
        else None
    )


def _isolated_arity_read(condition: ast.expr | None, target: ast.Name, facts: AnnotationOrigins) -> ast.Name | None:
    match condition:
        case ast.BoolOp(
            op=ast.And(),
            values=[
                ast.Compare(left=isolation, ops=[ast.Eq()], comparators=[isolated_value]),
                ast.Compare(left=ast.Call() as arity, ops=[ast.Eq()], comparators=[arity_value]),
            ],
        ):
            pass
        case _:
            return None
    return (
        arity.args[0]
        if _integer_constant(isolated_value, 1)
        and _integer_constant(arity_value, 1)
        and facts.qualified(isolation, isolation) == "sys.flags.isolated"
        and facts.builtin(arity.func, "len", arity)
        and len(arity.args) == 1
        and not arity.keywords
        and isinstance(arity.args[0], ast.Name)
        and _same_binding(arity.args[0], target, facts)
        else None
    )


def _guard_condition(call: ast.Call, facts: AnnotationOrigins) -> ast.expr | None:
    function = _local_function(call, facts)
    if (
        function is None
        or function.args.vararg is not None
        or function.args.kwarg is not None
        or function.args.defaults
        or any(default is not None for default in function.args.kw_defaults)
    ):
        return None
    match function.body:
        case [ast.If(test=ast.UnaryOp(op=ast.Not(), operand=ast.Name() as tested), body=failure, orelse=[])]:
            pass
        case _:
            return None
    if not _raises(failure, facts):
        return None
    positional = (*function.args.posonlyargs, *function.args.args)
    parameters = (*positional, *function.args.kwonlyargs)
    values = call_arguments(call, tuple(parameter.arg for parameter in positional))
    return (
        values.get(tested.id)
        if values is not None
        and set(values) == {parameter.arg for parameter in parameters}
        and any(_same_binding(tested, parameter, facts) for parameter in parameters)
        and all(isinstance(value, ast.Constant) for name, value in values.items() if name != tested.id)
        else None
    )


def _raises(
    body: Sequence[ast.stmt], facts: AnnotationOrigins, *, seen: frozenset[ast.FunctionDef] = frozenset()
) -> bool:
    if len(body) != 1 or any(isinstance(node, ast.Yield | ast.YieldFrom) for node in walk_ast(body[0])):
        return False
    if isinstance(body[0], ast.Raise):
        return True
    return (
        isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Call)
        and (function := _local_function(body[0].value, facts)) is not None
        and function not in seen
        and len(seen) < _MAX_DEPTH
        and _raises(function.body, facts, seen=seen | {function})
    )


def _local_function(call: ast.Call, facts: AnnotationOrigins) -> ast.FunctionDef | None:
    if (
        not isinstance(call.func, ast.Name)
        or call.func.id in facts.provenance.mutated | facts.provenance.external_bindings
    ):
        return None
    function = facts.provenance.binding(call.func.id, call)
    return (
        function
        if isinstance(function, ast.FunctionDef)
        and isinstance(facts.context.parents.get(function), ast.Module)
        and not function.decorator_list
        and not function.type_params
        else None
    )


def _checked_path(call: ast.Call, facts: AnnotationOrigins) -> bool:
    function = _local_function(call, facts)
    if function is None:
        return False
    match function.body:
        case [first, _, *_, last]:
            pass
        case _:
            return False
    parameters = (*function.args.posonlyargs, *function.args.args)
    if not (
        len(parameters) == 1
        and function.args.vararg is None
        and function.args.kwarg is None
        and not function.args.defaults
        and all(
            isinstance(default, ast.Constant) and type(default.value) is bool for default in function.args.kw_defaults
        )
        and isinstance(first, ast.Assign)
        and len(first.targets) == 1
        and isinstance(text := first.targets[0], ast.Name)
        and isinstance(first.value, ast.Call)
        and len(first.value.args) == 1
        and not first.value.keywords
        and _same_binding(first.value.args[0], parameters[0], facts)
        and _checked_text(first.value, facts)
        and isinstance(last, ast.Return)
        and isinstance(last.value, ast.Name)
    ):
        return False
    constructors = [
        statement
        for statement in function.body
        if isinstance(statement, ast.Assign)
        and isinstance(statement.value, ast.Call)
        and facts.qualified(statement.value.func, statement.value) == "pathlib.Path"
    ]
    if len(constructors) != 1:
        return False
    constructor = constructors[0]
    if not (
        len(constructor.targets) == 1
        and isinstance(path := constructor.targets[0], ast.Name)
        and isinstance(constructor.value, ast.Call)
        and len(constructor.value.args) == 1
        and not constructor.value.keywords
        and _same_binding(constructor.value.args[0], text, facts)
        and _same_binding(last.value, path, facts)
        and set(facts.provenance.binding_reads(parameters[0].arg, parameters[0])) == {first.value.args[0]}
        and text.id not in facts.provenance.mutated
        and path.id not in facts.provenance.mutated
    ):
        return False
    return all(
        read is constructor.value.args[0] or _path_validation_read(read, path, facts)
        for read in facts.provenance.binding_reads(text.id, text)
    ) and not any(
        (isinstance(child, ast.Return) and child is not last)
        or isinstance(child, ast.Try | ast.TryStar | ast.With | ast.AsyncWith | ast.Yield | ast.YieldFrom)
        for child in walk_ast(function)
    )


def _path_validation_read(read: ast.Name, path: ast.Name, facts: AnnotationOrigins) -> bool:
    statement: ast.AST | None = read
    while statement is not None and not isinstance(statement, ast.stmt):
        statement = facts.context.parents.get(statement)
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
        return False
    condition = _guard_condition(statement.value, facts)
    if condition is None or read not in walk_ast(condition):
        return False
    parent = facts.context.parents.get(read)
    if isinstance(parent, ast.Call):
        return facts.builtin(parent.func, "bool", parent) and parent.args == [read] and not parent.keywords
    if not (isinstance(parent, ast.Compare) and len(parent.ops) == 1 and parent.comparators == [read]):
        return False
    return (
        isinstance(parent.ops[0], ast.NotIn)
        and isinstance(parent.left, ast.Constant)
        and isinstance(parent.left.value, str)
    ) or (
        isinstance(parent.ops[0], ast.Eq)
        and isinstance(parent.left, ast.Call)
        and facts.builtin(parent.left.func, "str", parent.left)
        and len(parent.left.args) == 1
        and not parent.left.keywords
        and _same_binding(parent.left.args[0], path, facts)
    )


def _checked_text(call: ast.Call, facts: AnnotationOrigins) -> bool:
    function = _local_function(call, facts)
    if function is None:
        return False
    parameters = (*function.args.posonlyargs, *function.args.args)
    if (
        len(parameters) != 1
        or function.args.vararg is not None
        or function.args.kwarg is not None
        or function.args.kwonlyargs
        or function.args.defaults
    ):
        return False
    match function.body:
        case [
            ast.If(
                test=ast.UnaryOp(
                    op=ast.Not(), operand=ast.Call(args=[value, expected_type], keywords=[]) as validation
                ),
                body=failure,
                orelse=[],
            ),
            ast.Return(value=ast.expr() as returned),
        ]:
            pass
        case _:
            return False
    return (
        facts.builtin(validation.func, "isinstance", validation)
        and _same_binding(value, parameters[0], facts)
        and facts.builtin(expected_type, "str", validation)
        and _raises(failure, facts)
        and _same_binding(returned, parameters[0], facts)
    )


def _same_binding(node: ast.expr, binding: ast.Name | ast.arg, facts: AnnotationOrigins) -> bool:
    name = binding.id if isinstance(binding, ast.Name) else binding.arg
    return isinstance(node, ast.Name) and node.id == name and facts.provenance.binding(name, node) is binding


def _fixed_element(node: ast.expr, target: ast.Name, facts: AnnotationOrigins) -> ast.Name | None:
    return (
        node.value
        if isinstance(node, ast.Subscript)
        and isinstance(node.ctx, ast.Load)
        and isinstance(node.value, ast.Name)
        and _same_binding(node.value, target, facts)
        and _integer_constant(node.slice, 0)
        else None
    )


def _integer_constant(node: ast.AST | None, value: int) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is int and node.value == value


def _untyped_parameter(argument: ast.arg, facts: AnnotationOrigins) -> bool:
    if argument.annotation is None:
        return True
    resolved = facts.resolve_annotation(argument.annotation)
    for _ in range(_MAX_DEPTH):
        if resolved is None:
            return False
        node = resolved.expression
        if (
            isinstance(node, ast.Subscript)
            and facts.qualified(node.value, resolved.at) in {"typing.Annotated", "typing_extensions.Annotated"}
            and isinstance(node.slice, ast.Tuple)
        ):
            resolved = facts.resolve_annotation(node.slice.elts[0], at=resolved.at)
            continue
        return facts.builtin(node, "object", resolved.at) or facts.qualified(node, resolved.at) in {
            "typing.Any",
            "typing_extensions.Any",
        }
    return False
