from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING, final

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredContracts
from sarj_python_lint.rules._native_object_contracts import (
    NativeObjectContracts,
    builtin_object,
    builtin_symbol,
    source_position,
)
from sarj_python_lint.rules._suite_flow import (
    control_condition,
    literal_truth,
    previous_statements,
    reachable_branch,
    statement_dominates,
)
from sarj_python_lint.rules._test_composition import call_arguments, direct_nodes
from sarj_python_lint.rules.require_pydantic_for_mapping_shape import MappingShapeFacts


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._local_source import LocalSourceFacts
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
REFINEMENT_TYPES = frozenset(
    {"typing.TypeGuard", "typing.TypeIs", "typing_extensions.TypeGuard", "typing_extensions.TypeIs"}
)
_TYPE_TARGETS = frozenset(
    {"str", "bytes", "int", "float", "bool", "complex", "dict", "list", "set", "frozenset", "tuple"}
)
_CONTAINERS = frozenset({"dict", "list", "set", "frozenset", "tuple"})
_MAPPINGS = frozenset({"collections.abc.Mapping", "typing.Mapping", "typing_extensions.Mapping"})
_ITERABLES = frozenset({"collections.abc.Iterable", "typing.Iterable"})
_PARSERS = frozenset(
    {
        "ast.literal_eval",
        "json.load",
        "json.loads",
        "pickle.load",
        "pickle.loads",
        "tomllib.load",
        "tomllib.loads",
        "yaml.load",
        "yaml.safe_load",
        "yaml.full_load",
    }
)
_OPAQUE_INPUTS = frozenset(
    {
        "copy.copy",
        "copy.deepcopy",
        "json.dump",
        "json.dumps",
        "pickle.dump",
        "pickle.dumps",
        "typing.get_args",
        "typing.get_origin",
        "typing_extensions.get_args",
        "typing_extensions.get_origin",
    }
)
_UNIVERSAL_BUILTINS = frozenset({"bool", "format", "hash", "id", "repr", "str", "type"})
_DECODERS = frozenset({"json.JSONDecoder", "json.decoder.JSONDecoder"})
_PAIR_ARITY = 2
_MAX_DEPTH = 12
_MAX_GUARDS = 64
_ORIGIN_PASSES = 3
_VALIDATION_BASES = MODEL_BASES | SETTINGS_BASES | {"pydantic.RootModel", "pydantic.root_model.RootModel"}
_TYPE_ADAPTERS = frozenset({"pydantic.TypeAdapter", "pydantic.type_adapter.TypeAdapter"})
_TEST_CLIENTS = frozenset({"fastapi.testclient.TestClient", "starlette.testclient.TestClient", "httpx.AsyncClient"})
_VALIDATION_STATUS = 422


class _Origin(Enum):
    CHECKED_INPUT = auto()
    UNKNOWN_VALUE = auto()
    CARRIER = auto()
    CHECKED_VALUE = auto()


@dataclass(frozen=True)
class _NativeResult:
    handled: bool
    origin: _Origin | None


@dataclass(frozen=True)
class _BooleanPaths:
    all_required: bool
    branches: tuple[ast.expr, ...]


@dataclass(frozen=True)
class _Refinement:
    target: ast.expr
    facts: MappingShapeFacts
    annotation: ast.expr


@dataclass
class _ProofBudget:
    depth: int = 0

    def acquire(self) -> bool:
        if self.depth >= _MAX_DEPTH:
            return False
        self.depth += 1
        return True

    def release(self) -> None:
        self.depth -= 1


@final
class OpaqueContractFacts:
    def __init__(
        self,
        context: PythonFileContext,
        facts: MappingShapeFacts,
        *,
        local_source: LocalSourceFacts,
        modules: dict[Path, OpaqueContractFacts] | None = None,
        budget: _ProofBudget | None = None,
    ) -> None:
        self.context = context
        self.facts = facts
        self.local_source = local_source
        self.native = NativeObjectContracts(context, facts)
        self.guards: dict[str, _Refinement | None] = {}
        self.checked: dict[_Function, frozenset[ast.arg]] = {}
        self.raw_checked: dict[_Function, frozenset[ast.arg]] = {}
        self.modules = {} if modules is None else modules
        self.modules[context.path.resolve()] = self
        self.budget = _ProofBudget() if budget is None else budget
        self.parameter_reads: dict[ast.arg, tuple[ast.Name, ...]] = {}
        self.reads_indexed = False
        self.results: dict[_Function, _Origin | None] = {}
        self.independent_results: dict[_Function, _Origin | None] = {}
        self.reachability: dict[tuple[ast.AST, _Function], bool] = {}
        self.asserted_parameters: dict[ast.Assert, frozenset[ast.arg]] = {}

    def owns(self, function: _Function, annotation: ast.expr) -> bool:
        if self.native.property_result(function, annotation):
            return True
        parameters = self.checked_parameters(function)
        if any(parameter.annotation is annotation for parameter in parameters):
            return True
        if annotation is not function.returns:
            return False
        return self.result(function) is not None

    def result(self, function: _Function, *, independent: bool = False) -> _Origin | None:
        cache = self.independent_results if independent else self.results
        if function in cache:
            return cache[function]
        cache[function] = None
        if not self.budget.acquire():
            return None
        try:
            result = self._find_result(function, independent=independent)
        finally:
            self.budget.release()
        cache[function] = result
        return result

    def _find_result(self, function: _Function, *, independent: bool) -> _Origin | None:
        parameters: frozenset[ast.arg] = frozenset() if independent else self.checked_parameters(function)
        origins = _RawOrigins(self, function, parameters)
        returned = [
            node.value
            for node in direct_nodes(function)
            if isinstance(node, ast.Return) and self.reachable(node, function)
        ]
        if not returned:
            return None
        values = [origins.value(value) if value is not None else None for value in returned]
        opaque_result = function.returns is not None and self._bare_object(function.returns)
        proven = any(values) and all(
            (origin is not None and (origin is _Origin.UNKNOWN_VALUE or not opaque_result))
            or _fallback(value, self.context)
            for value, origin in zip(returned, values, strict=True)
        )
        return (_Origin.UNKNOWN_VALUE if opaque_result else _Origin.CARRIER) if proven else None

    def _bare_object(self, annotation: ast.expr) -> bool:
        node = self.context.annotation_semantics.parse(annotation)
        return node is not None and builtin_object(node, self.facts, annotation)

    def checked_parameters(self, function: _Function) -> frozenset[ast.arg]:
        if function in self.checked:
            return self.checked[function]
        self.checked[function] = frozenset()
        if not self.budget.acquire():
            return frozenset()
        try:
            result = self._find_checked(function)
        finally:
            self.budget.release()
        self.checked[function] = result
        return result

    def _find_checked(self, function: _Function) -> frozenset[ast.arg]:
        found = set(self.native.namespace(function).parameters())
        terminal_rejection = self._rejects(function.body)
        for node in direct_nodes(function):
            if not self.reachable(node, function):
                continue
            match node:
                case ast.Return():
                    found.update(self._returned_parameters(node))
                    continue
                case ast.Call():
                    found.update(self._universal_inputs(node))
                    found.update(self._model_inputs(node))
                case _:
                    pass
            if self.context.parents.get(node) is function:
                found.update(self._statement_parameters(node, terminal_rejection=terminal_rejection))
        found.update(self._identity_parameters(function))
        found.update(self._key_parameters(function))
        found.update(self._model_iteration_parameters(function))
        return frozenset(found)

    def _model_iteration_parameters(self, function: _Function) -> set[ast.arg]:
        found: set[ast.arg] = set()
        for parameter in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
            if not self._opaque_iterable(parameter):
                continue
            loops = self._parameter_iterations(parameter, function)
            if loops and all(self._validated_iteration(loop, function) for loop in loops):
                found.add(parameter)
        return found

    def _opaque_iterable(self, parameter: ast.arg) -> bool:
        if parameter.annotation is None:
            return False
        resolved = self.facts.resolve_annotation(parameter.annotation)
        if resolved is None or not isinstance(resolved.expression, ast.Subscript):
            return False
        node = resolved.expression
        return self.facts.qualified(node.value, resolved.at) in _ITERABLES and _unknown_slot(
            node.slice, self.facts, resolved.at
        )

    def accepts_iterable_rows(self, call: ast.Call) -> bool:
        if (source := self._source(call.func)) is None:
            return False
        owner, function = source
        positional = (*function.args.posonlyargs, *function.args.args)
        if (
            not positional
            or (annotation := positional[0].annotation) is None
            or (resolved := owner.facts.resolve_annotation(annotation)) is None
        ):
            return False
        match resolved.expression:
            case ast.Subscript(value=outer, slice=ast.Subscript(value=inner, slice=item)):
                return (
                    owner.facts.qualified(outer, resolved.at) in _ITERABLES
                    and owner.facts.qualified(inner, resolved.at) in _ITERABLES
                    and builtin_object(item, owner.facts, resolved.at)
                    and _iterates_rows(owner, positional[0])
                )
            case _:
                return False

    def _parameter_iterations(self, parameter: ast.arg, function: _Function) -> list[ast.For] | None:
        loops: list[ast.For] = []
        members = set(direct_nodes(function))
        for read in self.facts.provenance.reads.get(parameter.arg, ()):
            runtime = self.facts.provenance.runtime_binding(read.id, read)
            if runtime is not parameter and self.facts.provenance.binding(read.id, read) is not parameter:
                continue
            if not self.reachable(read, function):
                continue
            owner = self.context.parents.get(read)
            if (
                runtime is not parameter
                or not isinstance(owner, ast.For)
                or owner not in members
                or owner.iter is not read
                or not isinstance(owner.target, ast.Name)
            ):
                return None
            loops.append(owner)
        return loops

    def _validated_iteration(self, loop: ast.For, function: _Function) -> bool:
        if not isinstance(loop.target, ast.Name):
            return False
        reads = [
            read
            for read in self.facts.provenance.reads.get(loop.target.id, ())
            if (
                self.facts.provenance.runtime_binding(read.id, read) is loop.target
                or self.facts.provenance.binding(read.id, read) is loop.target
            )
            and self.reachable(read, function)
        ]
        members = set(direct_nodes(loop))
        return bool(reads) and all(
            self.facts.provenance.runtime_binding(read.id, read) is loop.target
            and read in members
            and self._model_element_read(read)
            for read in reads
        )

    def _model_element_read(self, read: ast.Name) -> bool:
        call = self.context.parents.get(read)
        if isinstance(call, ast.keyword):
            call = self.context.parents.get(call)
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            return False
        arguments = call_arguments(call, ("obj",))
        if call.func.attr != "model_validate" or arguments is None or arguments.get("obj") is not read:
            return False
        contracts = DeclaredContracts(self.context)
        model = contracts.class_type(call.func.value)
        return model is not None and contracts.inherits(model, _VALIDATION_BASES)

    def _key_parameters(self, function: _Function) -> set[ast.arg]:
        found: set[ast.arg] = set()
        for parameter in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
            if not self._raw_mapping(parameter):
                continue
            reads = self._reads(parameter)
            if (
                reads
                and all(self._key_read(read) for read in reads)
                and any(self._key_operation(read) for read in reads)
            ):
                found.add(parameter)
        return found

    def _key_read(self, read: ast.Name) -> bool:
        parent = self.context.parents.get(read)
        match parent:
            case ast.Assign() | ast.AnnAssign() if parent.value is read:
                return True
            case ast.Compare():
                return all(isinstance(operator, ast.Is | ast.IsNot) for operator in parent.ops) or (
                    read in parent.comparators
                    and all(isinstance(operator, ast.In | ast.NotIn) for operator in parent.ops)
                )
            case _:
                pass
        return self._key_operation(read)

    def _key_operation(self, read: ast.Name) -> bool:
        parent = self.context.parents.get(read)
        match parent:
            case ast.For() | ast.comprehension() if parent.iter is read:
                return True
            case ast.Attribute() if parent.value is read and parent.attr == "keys":
                return True
            case _:
                pass
        return (
            isinstance(parent, ast.Call)
            and parent.args == [read]
            and not parent.keywords
            and any(self.facts.builtin(parent.func, name, parent) for name in ("set", "frozenset"))
        )

    def _identity_parameters(self, function: _Function) -> set[ast.arg]:
        found: set[ast.arg] = set()
        for parameter in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
            reads = self._reads(parameter)
            if (
                reads
                and all(self._identity_read(read) for read in reads)
                and any(
                    isinstance(parent := self.context.parents.get(read), ast.Compare)
                    and all(isinstance(operator, ast.Is | ast.IsNot) for operator in parent.ops)
                    for read in reads
                )
            ):
                found.add(parameter)
        return found

    def _identity_read(self, read: ast.Name) -> bool:
        parent = self.context.parents.get(read)
        if isinstance(parent, ast.Compare):
            return all(isinstance(operator, ast.Is | ast.IsNot) for operator in parent.ops)
        return self._universal_read(read)

    def _statement_parameters(self, node: ast.AST, *, terminal_rejection: bool) -> set[ast.arg]:
        parameters = (
            set(self._assertion_parameters(node)) if isinstance(node, ast.Assert) else self._rejection_parameters(node)
        )
        if terminal_rejection and isinstance(node, ast.If) and _terminates(node.body):
            parameters.update(self._predicate(node.test))
        return {parameter for parameter in parameters if self._safe_before(parameter, node)}

    def _assertion_parameters(self, node: ast.Assert) -> frozenset[ast.arg]:
        if node not in self.asserted_parameters:
            self.asserted_parameters[node] = frozenset(self._path_parameters(node.test))
        return self.asserted_parameters[node]

    def _path_parameters(self, expression: ast.expr, *, positive: bool = True, depth: int = 0) -> set[ast.arg]:
        if depth >= _MAX_DEPTH or literal_truth(expression) is not None:
            return set()
        match expression:
            case ast.UnaryOp() if isinstance(expression.op, ast.Not):
                return self._path_parameters(expression.operand, positive=not positive, depth=depth + 1)
            case ast.BoolOp():
                paths = _boolean_paths(expression, positive=positive)
                facts = [self._path_parameters(branch, positive=positive, depth=depth + 1) for branch in paths.branches]
                if not facts:
                    return set()
                result = set(facts[0])
                for branch in facts[1:]:
                    if paths.all_required:
                        result.update(branch)
                    else:
                        result.intersection_update(branch)
                return result
            case _:
                pass
        return self._predicate(expression) if positive else set()

    def reachable(self, node: ast.AST, function: _Function) -> bool:
        key = node, function
        if key not in self.reachability:
            self.reachability[key] = self._reachable_path(node, function)
        return self.reachability[key]

    def _reachable_path(self, node: ast.AST, function: _Function) -> bool:
        while (parent := self.context.parents.get(node)) is not None:
            if not reachable_branch(node, parent):
                return False
            if parent is function:
                return True
            node = parent
        return False

    def _returned_parameters(self, node: ast.Return) -> set[ast.arg]:
        if node.value is None:
            return set()
        candidate = node.value.test if isinstance(node.value, ast.IfExp) else node.value
        found = {parameter for parameter in self._predicate(candidate) if self._safe_before(parameter, node)}
        if isinstance(node.value, ast.Call):
            found.update(self._universal_inputs(node.value))
        return found

    def _rejection_parameters(self, node: ast.AST) -> set[ast.arg]:
        match node:
            case ast.If():
                return self._if_parameters(node)
            case ast.Match():
                return self._match_parameters(node)
            case _:
                return set()

    def _if_parameters(self, node: ast.If) -> set[ast.arg]:
        if self._rejects(node.body):
            candidate = node.test
            if isinstance(candidate, ast.BoolOp) and isinstance(candidate.op, ast.Or):
                candidate = candidate.values[0]
            if (parameter := self._type_comparison(candidate, rejected=True)) is not None:
                return {parameter}
            if isinstance(candidate, ast.UnaryOp) and isinstance(candidate.op, ast.Not):
                return self._predicate(candidate.operand)
        return self._predicate(node.test) if self._rejects(node.orelse) else set()

    def _match_parameters(self, node: ast.Match) -> set[ast.arg]:
        parameter = self.parameter(node.subject)
        if parameter is None:
            return set()
        narrowed = tuple(case for case in node.cases if _narrowing_pattern(case.pattern, self.facts))
        if not narrowed:
            return set()
        matched = {member for case in narrowed for member in direct_nodes(case) if isinstance(member, ast.Name)}
        if all(read is node.subject or read in matched for read in self._reads(parameter)):
            return {parameter}
        last = node.cases[-1]
        if not (
            isinstance(last.pattern, ast.MatchAs)
            and last.pattern.name is None
            and last.guard is None
            and self._rejects(last.body)
        ):
            return set()
        return {parameter}

    def _rejects(self, body: Sequence[ast.stmt]) -> bool:
        if _rejects(body):
            return True
        if not body or not isinstance(body[-1], ast.Expr) or not isinstance(body[-1].value, ast.Call):
            return False
        source = self._source(body[-1].value.func)
        if source is None:
            return False
        _owner, function = source
        return (
            bool(function.body)
            and isinstance(function.body[-1], ast.Raise)
            and not any(isinstance(node, ast.Return | ast.Yield | ast.YieldFrom) for node in direct_nodes(function))
        )

    def _predicate(self, expression: ast.expr) -> set[ast.arg]:
        match expression:
            case ast.BoolOp():
                return self._predicate(expression.values[0])
            case ast.UnaryOp() if isinstance(expression.op, ast.Not):
                expression = expression.operand
            case _:
                pass
        if (parameter := self._type_comparison(expression, rejected=False)) is not None:
            return {parameter}
        if not isinstance(expression, ast.Call) or not expression.args:
            return set()
        if self._isinstance(expression) or self._guard(expression.func):
            parameter = self.parameter(expression.args[0])
            return {parameter} if parameter is not None else set()
        return set()

    def _type_comparison(self, node: ast.expr, *, rejected: bool) -> ast.arg | None:
        if not isinstance(node, ast.Compare) or len(node.ops) != 1 or len(node.comparators) != 1:
            return None
        operator = node.ops[0]
        if not isinstance(operator, (ast.IsNot, ast.NotEq) if rejected else (ast.Is, ast.Eq)):
            return None
        for call, kind in ((node.left, node.comparators[0]), (node.comparators[0], node.left)):
            if not isinstance(call, ast.Call) or len(call.args) != 1 or call.keywords:
                continue
            if not (
                self.facts.builtin(call.func, "type", call) or self.facts.qualified(call.func, call) == "builtins.type"
            ):
                continue
            qualified = self.facts.qualified(kind, node)
            if any(self.facts.builtin(kind, name, node) or qualified == f"builtins.{name}" for name in _TYPE_TARGETS):
                return self.parameter(call.args[0])
        return None

    def _isinstance(self, call: ast.Call) -> bool:
        return (
            len(call.args) == _PAIR_ARITY
            and not call.keywords
            and not any(isinstance(value, ast.Starred) for value in call.args)
            and (
                self.facts.builtin(call.func, "isinstance", call)
                or self.facts.qualified(call.func, call) == "builtins.isinstance"
            )
        )

    def _universal_inputs(self, call: ast.Call) -> set[ast.arg]:
        if not any(
            self.parameter(value) is not None for value in (*call.args, *(item.value for item in call.keywords))
        ):
            return set()
        assertion = self._enclosing_assertion(call)
        asserted = (
            self._assertion_parameters(assertion)
            if assertion is not None and (self._isinstance(call) or self._guard(call.func))
            else None
        )
        return {
            parameter
            for value in self._accepted_arguments(call)
            if (parameter := self.parameter(value)) is not None
            and (asserted is None or parameter in asserted)
            and all(self._universal_read(read) for read in self._reads(parameter))
        }

    def _enclosing_assertion(self, node: ast.AST) -> ast.Assert | None:
        while (parent := self.context.parents.get(node)) is not None:
            match parent:
                case ast.Assert():
                    return parent
                case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
                    return None
                case _:
                    pass
            node = parent
        return None

    def _accepted_arguments(self, call: ast.Call) -> tuple[ast.expr, ...]:
        if native := self.native.arguments(call):
            return native
        universal = self.facts.qualified(call.func, call) in _OPAQUE_INPUTS or (
            len(call.args) == 1
            and not call.keywords
            and not isinstance(call.args[0], ast.Starred)
            and any(self.facts.builtin(call.func, name, call) for name in _UNIVERSAL_BUILTINS)
        )
        if universal or self._isinstance(call) or self._guard(call.func):
            return tuple(call.args[:1])
        source = self._source(call.func)
        if source is None:
            return ()
        owner, function = source
        positional = (*function.args.posonlyargs, *function.args.args)
        arguments = call_arguments(call, tuple(parameter.arg for parameter in positional))
        if arguments is None:
            return ()
        eligible = tuple(
            parameter
            for parameter in (*positional, *function.args.kwonlyargs)
            if parameter.arg in arguments
            and (parameter.annotation is None or _raw_output(parameter.annotation, owner.facts, parameter.annotation))
        )
        if not eligible:
            return ()
        checked = owner.checked_parameters(function)
        return tuple(arguments[parameter.arg] for parameter in eligible if parameter in checked)

    def _model_inputs(self, call: ast.Call) -> set[ast.arg]:
        if not isinstance(call.func, ast.Attribute):
            return set()
        if call.func.attr == "validate_python":
            return self._adapter_input(call, call.func.value)
        if call.func.attr != "model_validate":
            return set()
        arguments = call_arguments(call, ("obj",))
        parameter = self.parameter(arguments["obj"]) if arguments is not None and "obj" in arguments else None
        if parameter is None or not self._safe_before(parameter, call):
            return set()
        contracts = DeclaredContracts(self.context)
        model = contracts.class_type(call.func.value)
        return {parameter} if model is not None and contracts.inherits(model, _VALIDATION_BASES) else set()

    def _adapter_input(self, call: ast.Call, receiver: ast.expr) -> set[ast.arg]:
        if not call.args or not isinstance(argument := call.args[0], ast.Name):
            return set()
        parameter = self.parameter(argument)
        if parameter is None or self._reads(parameter) != (argument,):
            return set()
        adapter: ast.expr | None = receiver
        if isinstance(receiver, ast.Name):
            binding = self.facts.provenance.runtime_binding(receiver.id, receiver)
            if not isinstance(binding, ast.Name) or receiver.id in self.facts.provenance.mutated:
                return set()
            adapter = self.assigned(binding, receiver)
        if isinstance(adapter, ast.Call) and self.facts.qualified(adapter.func, adapter) in _TYPE_ADAPTERS:
            return {parameter}
        return set()

    def test_input(self, function: _Function, annotation: ast.expr) -> bool:
        parameter = self.context.parents.get(annotation)
        if not isinstance(parameter, ast.arg):
            return False
        reads = self._reads(parameter)
        if reads:
            return all(self._negative_test_read(read) for read in reads)
        return (
            parameter in {function.args.vararg, function.args.kwarg}
            and any(isinstance(node, ast.Return | ast.Raise) for node in direct_nodes(function))
        ) or self._ignored_test_callback(function, parameter)

    def _ignored_test_callback(self, function: _Function, parameter: ast.arg) -> bool:
        provenance = self.facts.provenance
        reads = tuple(
            read
            for read in provenance.reads.get(function.name, ())
            if provenance.runtime_binding(read.id, read) is function
        )
        if not reads:
            return False
        for read in reads:
            call = self.context.parents.get(read)
            if not isinstance(call, ast.Call) or not call.args or call.args[-1] is not read:
                return False
            if self.facts.qualified(call.func, call) == "sys.setprofile":
                if (
                    call.args != [read]
                    or call.keywords
                    or not isinstance(function, ast.FunctionDef)
                    or function.args.args[2:] != [parameter]
                ):
                    return False
            elif not (
                isinstance(call.func, ast.Attribute)
                and call.func.attr == "setattr"
                and self._declared_receiver(call.func.value) == "pytest.MonkeyPatch"
            ):
                return False
        return True

    def _negative_test_read(self, read: ast.Name) -> bool:
        if self._negative_test_call(read):
            return True
        assignment = self.context.parents.get(read)
        if not (
            isinstance(assignment, ast.Assign)
            and assignment.value is read
            and len(assignment.targets) == 1
            and isinstance(target := assignment.targets[0], ast.Subscript)
            and isinstance(receiver := target.value, ast.Name)
        ):
            return False
        provenance = self.facts.provenance
        binding = provenance.runtime_binding(receiver.id, receiver)
        if (
            not isinstance(binding, ast.Name)
            or provenance.scope(binding) is not provenance.scope(read)
            or not isinstance(self.assigned(binding, receiver), ast.Dict)
        ):
            return False
        uses = tuple(
            use
            for use in provenance.reads.get(receiver.id, ())
            if use is not receiver and provenance.runtime_binding(receiver.id, use) is binding
        )
        return bool(uses) and all(
            statement_dominates(assignment, use, self.context.parents) and self._negative_test_call(use) for use in uses
        )

    def _negative_test_call(self, value: ast.expr) -> bool:
        owner = self.context.parents.get(value)
        if isinstance(owner, ast.Dict) and value in owner.values:
            value, owner = owner, self.context.parents.get(owner)
        json_argument = isinstance(owner, ast.keyword) and owner.arg == "json"
        if isinstance(owner, ast.keyword) and owner.arg is not None:
            owner = self.context.parents.get(owner)
        if not isinstance(owner, ast.Call) or owner.func is value:
            return False
        if json_argument and self._negative_http_json(owner):
            return True
        if self.facts.qualified(owner.func, owner) == "json.dumps":
            owner = self.context.parents.get(owner)
        if not isinstance(owner, ast.Call):
            return False
        statement = self.context.parents.get(owner)
        block = self.context.parents.get(statement) if isinstance(statement, ast.Expr) else None
        if not isinstance(block, ast.With) or block.body != [statement] or len(block.items) != 1:
            return False
        raises = block.items[0].context_expr
        if not isinstance(raises, ast.Call) or not raises.args:
            return False
        error = raises.args[0]
        return self.facts.qualified(raises.func, raises) == "pytest.raises" and (
            self.facts.qualified(error, raises) in {"pydantic.ValidationError", "pydantic_core.ValidationError"}
            or any(builtin_symbol(error, name, self.facts, raises) for name in ("TypeError", "ValueError"))
        )

    def _negative_http_json(self, call: ast.Call) -> bool:
        target = call.func
        if not (
            isinstance(target, ast.Attribute)
            and target.attr in {"post", "put", "patch", "request"}
            and self._declared_receiver(target.value) in _TEST_CLIENTS
        ):
            return False
        provenance = self.facts.provenance
        value: ast.expr = call
        parent = self.context.parents.get(call)
        if isinstance(parent, ast.Await):
            value = parent
        assignment = self.context.parents.get(value)
        if not (
            isinstance(assignment, ast.Assign)
            and assignment.value is value
            and len(assignment.targets) == 1
            and isinstance(response := assignment.targets[0], ast.Name)
        ):
            return False
        function = self.context.parents.get(assignment)
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            return False
        match function.body[function.body.index(assignment) + 1 :]:
            case [
                ast.Assert(
                    test=ast.Compare(
                        left=ast.Attribute(value=ast.Name() as result, attr="status_code"),
                        ops=[ast.Eq()],
                        comparators=[ast.Constant(value=status)],
                    )
                ),
                *_,
            ]:
                return status == _VALIDATION_STATUS and provenance.runtime_binding(result.id, result) is response
            case _:
                return False

    def _declared_receiver(self, expression: ast.expr) -> str | None:
        if not isinstance(expression, ast.Name):
            return None
        binding = self.facts.provenance.runtime_binding(expression.id, expression)
        if not isinstance(binding, ast.arg) or binding.annotation is None:
            return None
        resolved = self.facts.resolve_annotation(binding.annotation)
        return self.facts.qualified(resolved.expression, resolved.at) if resolved is not None else None

    def _reads(self, parameter: ast.arg) -> tuple[ast.Name, ...]:
        if not self.reads_indexed:
            index: dict[ast.arg, list[ast.Name]] = {}
            for reads in self.facts.provenance.reads.values():
                for read in reads:
                    if (owner := self.parameter(read)) is not None:
                        index.setdefault(owner, []).append(read)
            self.parameter_reads = {owner: tuple(reads) for owner, reads in index.items()}
            self.reads_indexed = True
        reads = self.parameter_reads.get(parameter, ())
        scope = self.facts.provenance.scope(parameter)
        if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            return tuple(read for read in reads if self.reachable(read, scope))
        return reads

    def _safe_before(self, parameter: ast.arg, node: ast.AST) -> bool:
        position = source_position(node)
        return all(self._universal_read(read) for read in self._reads(parameter) if source_position(read) < position)

    def _universal_read(self, read: ast.Name) -> bool:
        narrowed = self.narrowed(read)
        if narrowed is _Origin.CHECKED_VALUE:
            return True
        parent = self.context.parents.get(read)
        if isinstance(parent, ast.keyword):
            parent = self.context.parents.get(parent)
        match parent:
            case ast.Assign() | ast.AnnAssign() if parent.value is read:
                return True
            case ast.Subscript(value=receiver) | ast.Attribute(value=receiver, attr="get") if receiver is read:
                return narrowed is _Origin.CHECKED_INPUT or self._raw_annotation(self.parameter(read))
            case ast.Attribute() if parent.value is read and parent.attr == "keys":
                return self._raw_mapping(self.parameter(read))
            case ast.Compare():
                return self._comparison_read(read, parent)
            case ast.Call():
                return (
                    self.native.optional_attribute(parent) is read
                    or read in self._accepted_arguments(parent)
                    or (self._key_operation(read) and self._raw_mapping(self.parameter(read)))
                )
            case _:
                return False

    def _comparison_read(self, read: ast.Name, parent: ast.Compare) -> bool:
        if all(isinstance(operator, ast.Is | ast.IsNot | ast.Eq | ast.NotEq) for operator in parent.ops):
            return True
        return (
            read in parent.comparators
            and all(isinstance(operator, ast.In | ast.NotIn) for operator in parent.ops)
            and self._raw_annotation(self.parameter(read))
        )

    def parameter(self, node: ast.expr, *, depth: int = 0) -> ast.arg | None:
        if depth >= _MAX_DEPTH:
            return None
        if isinstance(node, ast.Name):
            binding = self.facts.provenance.runtime_binding(node.id, node)
            match binding:
                case ast.arg():
                    return binding
                case ast.Name():
                    value = self.assigned(binding, node)
                    return self.parameter(value, depth=depth + 1) if value is not None else None
                case _:
                    pass
        receiver = _projection_receiver(node)
        parameter = self.parameter(receiver, depth=depth + 1) if receiver is not None else None
        return parameter if self._raw_annotation(parameter) else None

    def assigned(self, binding: ast.Name, at: ast.AST) -> ast.expr | None:
        if (value := self.facts.provenance.assignment_value(binding, at)) is not None:
            return value
        statement = self.context.parents.get(binding)
        if (isinstance(statement, ast.Assign) and len(statement.targets) == 1) or isinstance(statement, ast.AnnAssign):
            value = statement.value
        else:
            return None
        return value if value is not None and statement_dominates(statement, at, self.context.parents) else None

    def _raw_annotation(self, parameter: ast.arg | None) -> bool:
        return (
            parameter is not None
            and parameter.annotation is not None
            and _unchecked_input(_Refinement(parameter.annotation, self.facts, parameter.annotation))
        )

    def _guard(self, expression: ast.expr) -> bool:
        return self._refinement(expression) is not None

    def _raw_mapping(self, parameter: ast.arg | None) -> bool:
        if not self._raw_annotation(parameter) or parameter is None or parameter.annotation is None:
            return False
        return _unchecked_input(_Refinement(parameter.annotation, self.facts, parameter.annotation), mapping=True)

    def _refinement(self, expression: ast.expr) -> _Refinement | None:
        if isinstance(expression, ast.Name):
            binding = self.facts.provenance.runtime_binding(expression.id, expression)
            if isinstance(binding, ast.FunctionDef) and self._stable_function(binding):
                annotation = self.context.annotation_semantics.parse(binding.returns)
                if (
                    isinstance(annotation, ast.Subscript)
                    and binding.returns is not None
                    and self.facts.qualified(annotation.value, binding.returns) in REFINEMENT_TYPES
                ):
                    return _Refinement(annotation.slice, self.facts, binding.returns)
                return None
        qualified = self.facts.qualified(expression, expression)
        if qualified is None or len(self.guards) >= _MAX_GUARDS:
            return None
        if qualified not in self.guards:
            self.guards[qualified] = self._imported_guard(qualified)
        return self.guards[qualified]

    def _imported_guard(self, qualified: str) -> _Refinement | None:
        source = self._imported_source(qualified)
        if source is None:
            return None
        owner, function = source
        if function.returns is None:
            return None
        facts = owner.facts
        annotation = owner.context.annotation_semantics.parse(function.returns)
        if (
            isinstance(annotation, ast.Subscript)
            and facts.qualified(annotation.value, function.returns) in REFINEMENT_TYPES
        ):
            return _Refinement(annotation.slice, facts, function.returns)
        return None

    def _source(self, expression: ast.expr) -> tuple[OpaqueContractFacts, ast.FunctionDef] | None:
        if isinstance(expression, ast.Name):
            binding = self.facts.provenance.runtime_binding(expression.id, expression)
            if isinstance(binding, ast.FunctionDef) and self._stable_function(binding):
                return self, binding
        qualified = self.facts.qualified(expression, expression)
        return self._imported_source(qualified) if qualified is not None else None

    def _imported_source(self, qualified: str) -> tuple[OpaqueContractFacts, ast.FunctionDef] | None:
        module, _, name = qualified.rpartition(".")
        owner = self.source_module(module)
        return owner.export(name) if owner is not None else None

    def source_module(self, module: str) -> OpaqueContractFacts | None:
        path = self.local_source.resolve_module(self.context.path, module, 0, facts=self.context.session.first_party)
        if path is not None and (owner := self.modules.get(path.resolve())) is not None:
            return owner
        if len(self.modules) >= _MAX_GUARDS:
            return None
        loaded = self.local_source.read_module(path) if path is not None else None
        if loaded is None:
            return None
        from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- source loading runs after AnalysisSession initialization.

        return OpaqueContractFacts(
            (context := PythonFileContext(loaded.path, loaded.source, self.context.session)),
            MappingShapeFacts(context),
            local_source=self.local_source,
            modules=self.modules,
            budget=self.budget,
        )

    def export(self, name: str) -> tuple[OpaqueContractFacts, ast.FunctionDef] | None:
        bindings = self.facts.provenance.bindings.get(self.context.tree, {}).get(name, ())
        if len(bindings) != 1 or not isinstance(bindings[0], ast.FunctionDef):
            return None
        function = bindings[0]
        return (self, function) if self._stable_function(function) else None

    def _stable_function(self, function: ast.FunctionDef) -> bool:
        provenance = self.facts.provenance
        return (
            not function.decorator_list
            and not provenance.wildcard
            and not provenance.dynamic_namespace
            and function.name not in provenance.mutated
            and function.name not in provenance.external_bindings
        )

    def call_origin(self, call: ast.Call, origins: _RawOrigins) -> _Origin | None:
        source = self._source(call.func)
        if source is None:
            return None
        owner, function = source
        annotation = function.returns
        if annotation is None or not _raw_output(annotation, owner.facts, annotation):
            return None
        positional = (*function.args.posonlyargs, *function.args.args)
        arguments = call_arguments(call, tuple(parameter.arg for parameter in positional))
        raw = owner.raw_parameters(function, owner.checked_parameters(function))
        dependent = (
            arguments is not None
            and bool(raw)
            and all(
                parameter.arg in arguments
                and origins.value(arguments[parameter.arg])
                in {_Origin.CHECKED_INPUT, _Origin.UNKNOWN_VALUE, _Origin.CARRIER}
                for parameter in raw
            )
        )
        return owner.result(function, independent=not dependent)

    def narrowed(self, value: ast.expr) -> _Origin | None:
        return next(
            (
                origin
                for test, positive in self._conditions(value)
                if (origin := self._narrowing(test, value, positive=positive)) is not None
            ),
            None,
        )

    def _conditions(self, value: ast.expr) -> list[tuple[ast.expr, bool]]:
        conditions: list[tuple[ast.expr, bool]] = []
        current: ast.AST = value
        while (parent := self.context.parents.get(current)) is not None:
            if (condition := control_condition(current, parent)) is not None:
                conditions.append(condition)
            if isinstance(current, ast.stmt):
                conditions.extend(_preceding_conditions(current, parent))
            if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
                break
            current = parent
        return conditions

    def refined_key(self, value: ast.Name) -> _Origin | None:
        for test, positive in self._conditions(value):
            if (origin := self._key_narrowing(test, value, positive=positive)) is not None:
                return origin
        return None

    def _key_narrowing(self, test: ast.expr, value: ast.Name, *, positive: bool, depth: int = 0) -> _Origin | None:
        if depth >= _MAX_DEPTH or literal_truth(test) is not None:
            return None
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            return self._key_narrowing(test.operand, value, positive=not positive, depth=depth + 1)
        if isinstance(test, ast.BoolOp):
            paths = _boolean_paths(test, positive=positive)
            return _joined_narrowing(
                [self._key_narrowing(member, value, positive=positive, depth=depth + 1) for member in paths.branches],
                required=paths.all_required,
                unchecked=_Origin.UNKNOWN_VALUE,
            )
        if positive and isinstance(test, ast.Call) and test.args and self._same_binding(test.args[0], value):
            refinement = self._refinement(test.func)
            return _key_contract(refinement) if refinement is not None else None
        return None

    def _narrowing(self, test: ast.expr, value: ast.expr, *, positive: bool, depth: int = 0) -> _Origin | None:
        if depth >= _MAX_DEPTH or literal_truth(test) is not None:
            return None
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            return self._narrowing(test.operand, value, positive=not positive, depth=depth + 1)
        if isinstance(test, ast.BoolOp):
            paths = _boolean_paths(test, positive=positive)
            return _joined_narrowing(
                [self._narrowing(member, value, positive=positive, depth=depth + 1) for member in paths.branches],
                required=paths.all_required,
                unchecked=_Origin.CHECKED_INPUT,
            )
        if (
            not positive
            or not isinstance(test, ast.Call)
            or not test.args
            or not self._same_binding(test.args[0], value)
        ):
            return None
        if self._isinstance(test):
            return (
                _Origin.CHECKED_INPUT if _runtime_container(test.args[1], self.facts, test) else _Origin.CHECKED_VALUE
            )
        if (refinement := self._refinement(test.func)) is not None:
            return _Origin.CHECKED_INPUT if _unchecked_target(refinement) else _Origin.CHECKED_VALUE
        return None

    def _same_binding(self, subject: ast.expr, value: ast.expr) -> bool:
        if isinstance(subject, ast.Name) and isinstance(value, ast.Name):
            provenance = self.facts.provenance
            binding = provenance.runtime_binding(subject.id, subject)
            return binding is not None and binding is provenance.runtime_binding(value.id, value)
        return (
            isinstance(subject, ast.Attribute)
            and isinstance(value, ast.Attribute)
            and subject.attr == value.attr
            and self._same_binding(subject.value, value.value)
        )

    def raw_parameters(self, function: _Function, checked: frozenset[ast.arg]) -> frozenset[ast.arg]:
        if function in self.raw_checked:
            return self.raw_checked[function]
        self.raw_checked[function] = frozenset()
        if not self.budget.acquire():
            return frozenset()
        try:
            result = self._find_raw_parameters(function, checked)
        finally:
            self.budget.release()
        self.raw_checked[function] = result
        return result

    def _find_raw_parameters(self, function: _Function, checked: frozenset[ast.arg]) -> frozenset[ast.arg]:
        raw: set[ast.arg] = set()
        raw.update(parameter for parameter in checked if self._raw_annotation(parameter))
        for node in direct_nodes(function):
            if not isinstance(node, ast.Call) or not self.reachable(node, function):
                continue
            parameter = self.parameter(node.args[0]) if node.args else None
            if parameter is not None and parameter in checked and self._raw_guard(node):
                raw.add(parameter)
            raw.update(self._delegated_raw(node, checked))
        return frozenset(raw)

    def _raw_guard(self, call: ast.Call) -> bool:
        if self._isinstance(call):
            return _runtime_container(call.args[1], self.facts, call)
        refinement = self._refinement(call.func)
        return refinement is not None and _unchecked_target(refinement)

    def _delegated_raw(self, call: ast.Call, checked: frozenset[ast.arg]) -> set[ast.arg]:
        if (
            not any(self.parameter(value) in checked for value in (*call.args, *(item.value for item in call.keywords)))
            or (source := self._source(call.func)) is None
        ):
            return set()
        owner, target = source
        positional = (*target.args.posonlyargs, *target.args.args)
        arguments = call_arguments(call, tuple(argument.arg for argument in positional))
        if arguments is None:
            return set()
        found: set[ast.arg] = set()
        for formal in owner.raw_parameters(target, owner.checked_parameters(target)):
            actual = arguments.get(formal.arg)
            delegated = self.parameter(actual) if actual is not None else None
            if delegated is not None and delegated in checked:
                found.add(delegated)
        return found

    def parser(self, call: ast.Call) -> bool:
        if self.facts.qualified(call.func, call) in _PARSERS:
            return True
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in {"decode", "raw_decode", "json"}:
            return False
        receiver = call.func.value
        if not isinstance(receiver, ast.Name):
            return False
        if call.func.attr == "json":
            return self._declared_receiver(receiver) == "httpx.Response"
        binding = self.facts.provenance.runtime_binding(receiver.id, receiver)
        match binding:
            case ast.arg() if binding.annotation is not None:
                return self.facts.qualified(binding.annotation, binding.annotation) in _DECODERS
            case ast.Name():
                value = self.facts.provenance.assignment_value(binding, receiver)
                return isinstance(value, ast.Call) and self.facts.qualified(value.func, value) in _DECODERS
            case _:
                pass
        return False


@final
class _RawOrigins:
    def __init__(self, facts: OpaqueContractFacts, function: _Function, parameters: frozenset[ast.arg]) -> None:
        self.facts = facts
        self.function = function
        self.origins: dict[ast.AST, _Origin] = dict.fromkeys(
            facts.raw_parameters(function, parameters) if parameters else (), _Origin.CHECKED_INPUT
        )
        self.iteration_slots: dict[ast.AST, tuple[_Origin, ...]] = {}
        self.nodes = tuple(node for node in direct_nodes(function) if facts.reachable(node, function))
        for _ in range(_ORIGIN_PASSES):
            for node in self.nodes:
                self._propagate(node)

    def _propagate(self, node: ast.AST) -> None:
        match node:
            case (
                ast.Assign(targets=[ast.Name() as target], value=value)
                | ast.AnnAssign(target=ast.Name() as target, value=value)
            ) if value is not None:
                if (origin := self.value(value)) is not None:
                    self.origins[target] = origin
            case ast.For(target=target, iter=iterator) | ast.comprehension(target=target, iter=iterator):
                if (origins := self._iterator(iterator)) is not None:
                    self._iteration_targets(target, origins)
            case ast.Assign(targets=[ast.Subscript(value=ast.Name() as receiver)], value=value):
                if self.value(value) is not None and (binding := self._raw_receiver(receiver)) is not None:
                    self.origins[binding] = _Origin.CARRIER
            case _:
                pass

    def _binding(self, node: ast.Name) -> ast.AST | None:
        provenance = self.facts.facts.provenance
        binding = provenance.runtime_binding(node.id, node)
        if binding is None and isinstance(
            provenance.scope(node), ast.DictComp | ast.ListComp | ast.SetComp | ast.GeneratorExp
        ):
            return provenance.binding(node.id, node)
        return binding

    def _raw_receiver(self, receiver: ast.Name) -> ast.AST | None:
        binding = self._binding(receiver)
        if binding is None:
            return None
        if binding in self.origins:
            return binding
        if not isinstance(binding, ast.Name):
            return None
        value = self.facts.assigned(binding, receiver)
        match value:
            case ast.Dict() | ast.List():
                return binding
            case ast.Call() if any(self.facts.facts.builtin(value.func, kind, value) for kind in ("dict", "list")):
                return binding
            case _:
                pass
        return None

    def _iterator(self, node: ast.expr) -> tuple[_Origin, ...] | None:
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"items", "keys", "values"}
            and self.value(node.func.value) in {_Origin.CHECKED_INPUT, _Origin.UNKNOWN_VALUE, _Origin.CARRIER}
        ):
            key = self._mapping_key(node.func.value)
            if node.func.attr == "items":
                return (key or _Origin.UNKNOWN_VALUE, _Origin.UNKNOWN_VALUE)
            return (key or _Origin.UNKNOWN_VALUE,) if node.func.attr == "keys" else (_Origin.UNKNOWN_VALUE,)
        if self.value(node) not in {_Origin.CHECKED_INPUT, _Origin.UNKNOWN_VALUE, _Origin.CARRIER}:
            return None
        return (self._mapping_key(node) or _Origin.UNKNOWN_VALUE,)

    def _mapping_key(self, node: ast.expr, *, depth: int = 0) -> _Origin | None:
        if depth >= _MAX_DEPTH or not isinstance(node, ast.Name):
            return None
        if (origin := self.facts.refined_key(node)) is not None:
            return origin
        binding = self._binding(node)
        if isinstance(binding, ast.Name):
            value = self.facts.assigned(binding, node)
            return self._mapping_key(value, depth=depth + 1) if value is not None else None
        if not isinstance(binding, ast.arg) or binding.annotation is None:
            return None
        return _key_contract(_Refinement(binding.annotation, self.facts.facts, binding.annotation))

    def _iteration_targets(self, target: ast.expr, origins: tuple[_Origin, ...]) -> None:
        if isinstance(target, ast.Name):
            self.origins[target] = origins[0] if len(origins) == 1 else _Origin.CARRIER
            if len(origins) != 1:
                self.iteration_slots[target] = origins
            return
        if isinstance(target, ast.Tuple | ast.List) and len(target.elts) == len(origins):
            for member, origin in zip(target.elts, origins, strict=True):
                self._iteration_targets(member, (origin,))
            return
        if origins == (_Origin.UNKNOWN_VALUE,):
            for member in walk_ast(target):
                if isinstance(member, ast.Name):
                    self.origins[member] = _Origin.UNKNOWN_VALUE

    def value(self, node: ast.expr, *, depth: int = 0) -> _Origin | None:
        if depth >= _MAX_DEPTH:
            return None
        native = self._native_value(node)
        if native.handled:
            return native.origin
        match node:
            case ast.Name():
                binding = self._binding(node)
                origin = self.origins.get(binding) if binding is not None else None
                return (self.facts.narrowed(node) or origin) if origin is not None else None
            case ast.Subscript(value=ast.Name() as receiver) if (
                binding := self._binding(receiver)
            ) is not None and binding in self.iteration_slots:
                return self._iteration_slot(node, self.iteration_slots[binding])
            case ast.Subscript(value=receiver):
                return self._child(receiver, depth)
            case ast.Call() if self.facts.parser(node):
                return _Origin.UNKNOWN_VALUE
            case ast.Call(func=ast.Attribute(value=receiver, attr="get")):
                return self._child(receiver, depth)
            case ast.Call():
                return self.facts.call_origin(node, self)
            case ast.IfExp():
                return self._conditional_value(node, depth)
            case ast.DictComp(value=value) | ast.ListComp(elt=value) | ast.SetComp(elt=value):
                return _Origin.CARRIER if self.value(value, depth=depth + 1) is not None else None
            case _:
                return None

    def _native_value(self, node: ast.expr) -> _NativeResult:
        if self.facts.native.output(node, self.function):
            return _NativeResult(handled=True, origin=self.facts.narrowed(node) or _Origin.UNKNOWN_VALUE)
        namespace = self.facts.native.namespace(self.function)
        if isinstance(node, ast.Name) and namespace.container(node):
            return _NativeResult(handled=True, origin=_Origin.CARRIER)
        receiver = _projection_receiver(node)
        return _NativeResult(handled=receiver is not None and namespace.known(receiver), origin=None)

    def _conditional_value(self, node: ast.IfExp, depth: int) -> _Origin | None:
        first = self.value(node.body, depth=depth + 1)
        second = self.value(node.orelse, depth=depth + 1)
        if first is second:
            return first
        if first is not None and _fallback(node.orelse, self.facts.context):
            return first
        return second if second is not None and _fallback(node.body, self.facts.context) else None

    def _child(self, receiver: ast.expr, depth: int) -> _Origin | None:
        origin = self.value(receiver, depth=depth + 1)
        return _Origin.UNKNOWN_VALUE if origin is not None and origin is not _Origin.CHECKED_VALUE else None

    def _iteration_slot(self, node: ast.Subscript, slots: tuple[_Origin, ...]) -> _Origin | None:
        index = node.slice.value if isinstance(node.slice, ast.Constant) else None
        if isinstance(index, int) and -len(slots) <= index < len(slots):
            return slots[index]
        return _Origin.UNKNOWN_VALUE if all(origin is _Origin.UNKNOWN_VALUE for origin in slots) else None


def _projection_receiver(node: ast.expr) -> ast.expr | None:
    match node:
        case ast.Subscript(value=receiver):
            return receiver
        case ast.Call(func=ast.Attribute(value=receiver, attr="get"), args=[_, *_]):
            return receiver
        case _:
            return None


def _boolean_paths(node: ast.BoolOp, *, positive: bool) -> _BooleanPaths:
    required = isinstance(node.op, ast.And) is positive
    branches = tuple(member for member in node.values if required or literal_truth(member) is not (not positive))
    return _BooleanPaths(all_required=required, branches=branches)


def _joined_narrowing(origins: Sequence[_Origin | None], *, required: bool, unchecked: _Origin) -> _Origin | None:
    if not origins:
        return None
    if required:
        if _Origin.CHECKED_VALUE in origins:
            return _Origin.CHECKED_VALUE
        return unchecked if unchecked in origins else None
    if None in origins:
        return None
    return unchecked if unchecked in origins else _Origin.CHECKED_VALUE


def _key_contract(refinement: _Refinement) -> _Origin | None:
    facts, at = refinement.facts, refinement.annotation
    node = facts.context.annotation_semantics.parse(refinement.target)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        members = [_Refinement(member, facts, at) for member in (node.left, node.right)]
        origins = [
            _key_contract(member)
            or (
                _Origin.UNKNOWN_VALUE
                if _unchecked_input(member) or _unknown_slot(member.target, facts, at)
                else _Origin.CHECKED_VALUE
            )
            for member in members
        ]
        return _Origin.UNKNOWN_VALUE if _Origin.UNKNOWN_VALUE in origins else _Origin.CHECKED_VALUE
    if not isinstance(node, ast.Subscript) or _container_kind(node.value, facts, at) != "mapping":
        return None
    slots = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    if len(slots) != _PAIR_ARITY:
        return None
    return _Origin.UNKNOWN_VALUE if _unknown_slot(slots[0], facts, at) else _Origin.CHECKED_VALUE


def _preceding_conditions(node: ast.stmt, parent: ast.AST) -> Iterator[tuple[ast.expr, bool]]:
    for sibling in reversed(previous_statements(node, parent)):
        match sibling:
            case ast.Assert():
                yield sibling.test, True
            case ast.If() if _rejects(sibling.body):
                yield sibling.test, False
            case _:
                pass


def _terminates(body: Sequence[ast.stmt]) -> bool:
    return bool(body) and isinstance(body[-1], ast.Return | ast.Raise)


def _raw_output(node: ast.expr, facts: MappingShapeFacts, at: ast.expr) -> bool:
    parsed = facts.context.annotation_semantics.parse(node)
    if isinstance(parsed, ast.BinOp) and isinstance(parsed.op, ast.BitOr):
        return _raw_output(parsed.left, facts, at) or _raw_output(parsed.right, facts, at)
    return parsed is not None and (
        _unknown_slot(parsed, facts, at) or _unchecked_target(_Refinement(parsed, facts, at))
    )


def _container_kind(node: ast.expr, facts: MappingShapeFacts, at: ast.AST) -> str | None:
    qualified = facts.qualified(node, at)
    if qualified in _MAPPINGS:
        return "mapping"
    for kind in _CONTAINERS:
        if facts.builtin(node, kind, at) or qualified == f"builtins.{kind}":
            return "mapping" if kind == "dict" else kind
    return None


def _runtime_container(node: ast.expr, facts: MappingShapeFacts, at: ast.AST) -> bool:
    match node:
        case ast.BinOp() if isinstance(node.op, ast.BitOr):
            return _runtime_container(node.left, facts, at) and _runtime_container(node.right, facts, at)
        case ast.Tuple():
            return bool(node.elts) and all(_runtime_container(member, facts, at) for member in node.elts)
        case _:
            pass
    return _container_kind(node, facts, at) is not None


def _unchecked_input(refinement: _Refinement, *, mapping: bool = False, depth: int = 0) -> bool:
    if depth >= _MAX_DEPTH:
        return False
    facts, at = refinement.facts, refinement.annotation
    node = facts.context.annotation_semantics.parse(refinement.target)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        members = [_Refinement(member, facts, at) for member in (node.left, node.right)]
        accepted = [_unchecked_input(member, mapping=mapping, depth=depth + 1) for member in members]
        if not mapping:
            return any(accepted)
        unsafe = any(
            not allowed and (_unchecked_input(member, depth=depth + 1) or _unknown_slot(member.target, facts, at))
            for member, allowed in zip(members, accepted, strict=True)
        )
        return any(accepted) and not unsafe
    if mapping and (not isinstance(node, ast.Subscript) or _container_kind(node.value, facts, at) != "mapping"):
        return False
    return node is not None and _unchecked_target(_Refinement(node, facts, at), depth=depth)


def _unchecked_target(refinement: _Refinement, *, depth: int = 0) -> bool:
    if depth >= _MAX_DEPTH:
        return False
    facts, at = refinement.facts, refinement.annotation
    node = facts.context.annotation_semantics.parse(refinement.target)
    if node is None:
        return False
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return all(
            _unchecked_target(_Refinement(member, facts, at), depth=depth + 1) for member in (node.left, node.right)
        )
    if not isinstance(node, ast.Subscript):
        return _container_kind(node, facts, at) is not None
    kind = _container_kind(node.value, facts, at)
    slots = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
    if kind == "mapping":
        return len(slots) == _PAIR_ARITY and _unknown_slot(slots[1], facts, at)
    if kind == "tuple":
        if len(slots) == _PAIR_ARITY and isinstance(slots[-1], ast.Constant) and slots[-1].value is Ellipsis:
            slots.pop()
        return bool(slots) and all(_unknown_slot(slot, facts, at) for slot in slots)
    return kind is not None and len(slots) == 1 and _unknown_slot(slots[0], facts, at)


def _unknown_slot(node: ast.expr, facts: MappingShapeFacts, at: ast.AST) -> bool:
    parsed = facts.context.annotation_semantics.parse(node)
    if parsed is None:
        return False
    if isinstance(parsed, ast.BinOp) and isinstance(parsed.op, ast.BitOr):
        return _unknown_slot(parsed.left, facts, at) or _unknown_slot(parsed.right, facts, at)
    return builtin_object(parsed, facts, at)


def _rejects(body: Sequence[ast.stmt]) -> bool:
    if not body:
        return False
    match body[-1]:
        case (
            ast.Raise()
            | ast.Return(value=None | ast.Constant(value=None | False))
            | ast.Return(value=ast.Dict(keys=[]) | ast.List(elts=[]) | ast.Tuple(elts=[]) | ast.Set(elts=[]))
        ):
            return True
        case _:
            return False


def _narrowing_pattern(pattern: ast.pattern, facts: MappingShapeFacts, *, depth: int = 0) -> bool:
    if depth >= _MAX_DEPTH:
        return False
    match pattern:
        case ast.MatchClass(cls=kind):
            return not builtin_object(kind, facts, pattern)
        case ast.MatchSingleton():
            return True
        case ast.MatchAs(pattern=wrapped) if wrapped is not None:
            return _narrowing_pattern(wrapped, facts, depth=depth + 1)
        case ast.MatchOr(patterns=members):
            return all(_narrowing_pattern(member, facts, depth=depth + 1) for member in members)
        case _:
            return False


def _fallback(node: ast.expr | None, context: PythonFileContext) -> bool:
    if node is None or isinstance(node, ast.Constant):
        return True
    match node:
        case ast.Dict() | ast.List() | ast.Set() | ast.Tuple():
            return not (node.keys if isinstance(node, ast.Dict) else node.elts)
        case ast.Name():
            provenance = context.static_resource_provenance
            binding = provenance.runtime_binding(node.id, node)
            if isinstance(binding, ast.Name):
                value = provenance.assignment_value(binding, node)
                return (
                    isinstance(value, ast.Call)
                    and not value.args
                    and not value.keywords
                    and context.imports.builtin_is_unshadowed("object")
                    and isinstance(value.func, ast.Name)
                    and value.func.id == "object"
                )
        case _:
            pass
    return False


def all_binding_reads(name: str, binding: ast.AST, provenance: ResourceProvenance) -> list[ast.Name]:
    seen: set[int] = set()
    reads: list[ast.Name] = []
    for read in provenance.binding_reads(name, binding):
        if id(read) not in seen:
            seen.add(id(read))
            reads.append(read)
    for read in provenance.reads.get(name, ()):
        if id(read) not in seen and _may_read_binding(read, binding, provenance):
            seen.add(id(read))
            reads.append(read)
    return reads


def _may_read_binding(read: ast.Name, binding: ast.AST, provenance: ResourceProvenance) -> bool:
    name = read.id
    if provenance.runtime_binding(name, read) is binding:
        return True
    scope = provenance.scope(read)
    while isinstance(scope, ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp | ast.Lambda):
        if not (
            isinstance(scope, ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp)
            and _in_first_iter(read, scope, provenance)
        ) and name in provenance.bindings.get(scope, {}):
            return False
        scope = provenance.scope(scope)
    while scope is not None:
        if not isinstance(scope, ast.ClassDef) and (nodes := provenance.bindings.get(scope, {}).get(name)):
            return binding in nodes
        scope = provenance.scope(scope)
    return False


def _in_first_iter(
    node: ast.AST,
    comprehension: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
    provenance: ResourceProvenance,
) -> bool:
    if not comprehension.generators:
        return False
    first_iter = comprehension.generators[0].iter
    current: ast.AST | None = node
    while current is not None and current is not comprehension:
        if current is first_iter:
            return True
        current = provenance.parents.get(current)
    return False


def _iterates_rows(owner: OpaqueContractFacts, parameter: ast.arg) -> bool:
    provenance = owner.facts.provenance
    if parameter.arg in provenance.external_bindings or _has_aug_assign(parameter.arg, parameter, provenance):
        return False
    reads = all_binding_reads(parameter.arg, parameter, provenance)
    for read in reads:
        loop = owner.context.parents.get(read)
        if (
            not (
                isinstance(loop, ast.For | ast.comprehension)
                and loop.iter is read
                and isinstance(loop.target, ast.Name)
            )
            or loop.target.id in provenance.external_bindings
            or _has_aug_assign(loop.target.id, loop.target, provenance)
        ):
            return False
        rows = all_binding_reads(loop.target.id, loop.target, provenance)
        if not rows:
            return False
        for row in rows:
            inner = owner.context.parents.get(row)
            if not isinstance(inner, ast.For | ast.comprehension) or inner.iter is not row:
                return False
    return bool(reads)


def _has_aug_assign(name: str, binding: ast.AST, provenance: ResourceProvenance) -> bool:
    scope = provenance.scope(binding)
    return any(
        isinstance(provenance.parents.get(node), ast.AugAssign)
        for node in provenance.bindings.get(scope, {}).get(name, ())
    )
