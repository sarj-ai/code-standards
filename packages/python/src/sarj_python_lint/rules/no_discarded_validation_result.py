from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from functools import cached_property
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._constant_results import constant_results
from sarj_python_lint.rules._resource_provenance import ResourceProvenance, import_location, import_name_for_binding
from sarj_python_lint.rules._unread_public_results import unread_public_results
from sarj_python_lint.rules._unread_results import unread_results


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
_MAX_REEXPORTS = 8
_SHOWN_CONSTANT = 40
_MAX_ALIASES = 8
_MAX_ANNOTATION_DEPTH = 32
_VALUE_BUILTINS = frozenset(
    {
        "bool",
        "bytes",
        "bytearray",
        "complex",
        "dict",
        "float",
        "frozenset",
        "int",
        "list",
        "memoryview",
        "range",
        "set",
        "str",
        "tuple",
        "type",
    }
)
_VALUE_TYPING = frozenset(
    {
        "AbstractSet",
        "AsyncContextManager",
        "AsyncGenerator",
        "AsyncIterable",
        "AsyncIterator",
        "Awaitable",
        "Callable",
        "Collection",
        "Container",
        "ContextManager",
        "Coroutine",
        "Counter",
        "DefaultDict",
        "Deque",
        "Dict",
        "FrozenSet",
        "Generator",
        "Iterable",
        "Iterator",
        "List",
        "Mapping",
        "Match",
        "MutableMapping",
        "MutableSequence",
        "MutableSet",
        "Pattern",
        "Sequence",
        "Set",
        "Sized",
        "Tuple",
        "Type",
        "TypeGuard",
        "TypeIs",
    }
)
_NOMINAL_BASES = frozenset(
    {
        "abc.ABC",
        "enum.Enum",
        "enum.Flag",
        "enum.IntEnum",
        "enum.IntFlag",
        "enum.StrEnum",
        "pydantic.BaseModel",
        "pydantic.main.BaseModel",
        "typing.Generic",
        "typing.NamedTuple",
        "typing.TypedDict",
        "typing_extensions.Generic",
        "typing_extensions.NamedTuple",
        "typing_extensions.TypedDict",
    }
)
_TEST_CASES = frozenset(
    {
        "unittest.TestCase",
        "unittest.case.TestCase",
        "unittest.IsolatedAsyncioTestCase",
        "unittest.async_case.IsolatedAsyncioTestCase",
    }
)
_EXCEPTION_ASSERTIONS = frozenset({"assertRaises", "assertRaisesRegex"})
_FLAG_GUARDS = frozenset(
    {"typing.TypeGuard", "typing.TypeIs", "typing_extensions.TypeGuard", "typing_extensions.TypeIs"}
)
_RECEIVER_DECORATORS = frozenset({"classmethod", "staticmethod"})
_CALLED_DECORATORS = frozenset({"functools.lru_cache"})
_CONTRACT_DECORATORS = frozenset(
    {
        "functools.cache",
        "functools.lru_cache",
        "typing.final",
        "typing.override",
        "typing_extensions.final",
        "typing_extensions.override",
    }
)
_PURE_BUILTINS = frozenset(
    {
        "abs",
        "all",
        "any",
        "bool",
        "bytes",
        "float",
        "frozenset",
        "int",
        "isinstance",
        "issubclass",
        "len",
        "max",
        "min",
        "str",
        "tuple",
    }
)
_PURE_MODULES: Final[Mapping[str, frozenset[str]]] = {
    "hashlib": frozenset({"blake2b", "md5", "new", "sha1", "sha256", "sha384", "sha512"}),
    "hmac": frozenset({"compare_digest", "digest", "new"}),
    "math": frozenset({"isclose", "isfinite", "isinf", "isnan"}),
    "re": frozenset({"fullmatch", "match", "search"}),
    "secrets": frozenset({"compare_digest"}),
}
_PURE_METHODS = frozenset(
    {
        "casefold",
        "count",
        "digest",
        "encode",
        "endswith",
        "find",
        "fullmatch",
        "hexdigest",
        "isalnum",
        "isalpha",
        "isascii",
        "isdecimal",
        "isdigit",
        "isdisjoint",
        "isidentifier",
        "isnumeric",
        "isspace",
        "issubset",
        "issuperset",
        "lower",
        "match",
        "removeprefix",
        "removesuffix",
        "search",
        "startswith",
        "strip",
        "upper",
    }
)
_FINAL_DECORATORS = frozenset({"typing.final", "typing_extensions.final"})
_VALIDATOR_MESSAGE = "This value-producing validator's result is discarded; consume the checked value or use a validation command returning None."
_FLAG_MESSAGE = "This predicate's bool result is discarded, so the call checks nothing; act on the returned flag or delete the call."


class _UnboundTypeName(Enum):
    NAME = auto()


@dataclass(frozen=True, slots=True)
class _AssertionWrites:
    bindings: frozenset[tuple[ast.AST, str]]
    instances: frozenset[tuple[ast.ClassDef, str]]


@dataclass(frozen=True, slots=True)
class _ResolvedValidation:
    owner: PythonFileContext
    function: _Function
    namespaces: tuple[ResourceProvenance, ...]


@final
class NoDiscardedValidationResult(Rule):
    id = "no-discarded-validation-result"
    code = "SARJ519"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Consume a value-producing validator's result instead of relying on its exceptions.",
        rationale="Discarding a conversion's returned value makes validation an implicit exception side effect. The caller can continue with unvalidated or unnormalized inputs even after constructing a checked replacement.",
        remediation="Use the checked result in the following operation, or expose a separate validation command returning None. Preserve exception behavior; do not delete the call or add a dummy assignment.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports standalone calls to source-resolved, undecorated Python functions with a non-None return annotation, value returns, and an explicit raise.",
            "Local and imported functions, import aliases, bounded re-exports, and directly awaited async functions are supported; unknown receivers, decorated callables, and dynamic namespaces are excluded.",
            "Compiler scopes select runtime bindings; observed global/nonlocal reassignment and ambiguous scopes are excluded. Import identity is established without executing provider modules.",
            "Observed first-party namespace writes and opaque module escapes invalidate affected providers across aliases, self imports and re-exports; package namespace hazards conservatively cover descendants.",
            "Source-proven unittest.mock.patch APIs invalidate static contracts in the caller and provider/re-export modules, including string-target patches. Ordinary locally named patch functions do not disable checks.",
            "Stable local callable aliases with prior direct assignments are followed through bounded chains. Conditional assignments and unresolved callable escapes are excluded.",
            "Direct execution in class bodies is excluded because sequential lookup and metaclass-prepared namespaces can supply different callees. Method bodies remain checked.",
            "Functions with explicit mutation, standalone command calls, generators, nested definitions, or context-manager/try/loop orchestration are excluded. This is not a general purity proof.",
            "Calls inside returned values must resolve to supported builtin or source-resolved nominal value construction. Opaque command functions, receiver calls, and direct returned attribute/subscript reads are excluded; a conversion around an unknown command does not prove validation.",
            "Import-resolved pytest.raises and source-proven unittest exception assertion blocks observe the exception contract and are excluded. Generated and vendored sources are excluded; maintained tests are checked.",
            "Top-level return contracts follow stable lexical aliases, first-party type imports, unions, and Annotated type content through a bounded source-only analysis. Nullable collection elements and annotation metadata do not make the returned collection nullable.",
            "Nullable, object, Any, Never, NoReturn, generic type-parameter, structural protocol, and unresolved return contracts are excluded. No automatic assignment, deletion, or validation rewrite is offered.",
            "A warning also covers a standalone call, bare or directly awaited, whose callee returns exactly bool, TypeGuard or TypeIs and is a predicate: only returns, effect-free if tests and local name assignments, with no await and no call other than a short list of builtins, string and digest methods and hmac, hashlib, re, math and secrets checks. The callee is a source-resolved function, or a method called on the self or cls receiver of a method of a class marked final, defined once in that class or in its single same-file base-class chain. It may carry functools.cache or lru_cache, override or final, and a method staticmethod or classmethod. It need not raise.",
            "The bool warning excludes classes that are not final, other decorators, abstract methods, methods inherited through several bases or from another file, other receivers, bool aliases, Annotated and optional flags, and method names assigned as attributes anywhere in the file. Assigned results, also to an unused name, belong to other rules. The call of a command that returns a success flag, or of a predicate that calls anything outside that list, is not reported, because the call may act and some callers rightly ignore its flag.",
            "Two more warnings are placed at the definition of an undecorated function that is private or nested in another function, or of a private method, also a static or class one. One says that every call drops the value it returns, and needs a return annotation. The other says that two or more returns, and no other way out except raising, all give the same literal, and that some call reads it. A single return of a literal is not reported.",
            "Both stay silent in tests, when the file looks names up dynamically, when the function is passed on instead of called, when another function in the file has its name, and for a method when a base class cannot be read. They also stay silent for a module-level function or a method when another file of the Git checkout uses the name or declares it in a class. A name built at run time is not seen. In a module-level function or a method, both need a Git checkout that can be searched.",
            "The warning about a result that every call drops also covers a public, undecorated module-level function, when nothing in the Git checkout reads the result, tests included, and production code calls it. It stays silent for a published package, a re-exported function or module, a name that appears in a string or in a file that is not Python, and calls the search cannot follow. Names built at run time are not seen, such as getattr with a computed name, a module found by a computed path, or a function named on a command line. It also stays silent when the function only passes on another call's result, when it returns one fixed literal, and when it returns what a call in its body gave, such as a record it saved.",
        ),
        examples={
            "discarded-checked-value": RuleExample(
                title="A checked replacement is constructed and discarded",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/counts.py": "def checked_count(raw: str) -> int:\n    if not raw:\n        raise ValueError('empty count')\n    return int(raw)\ndef save(raw: str) -> None:\n    checked_count(raw)\n"
                },
                focus_path="app/counts.py",
                expected_count=1,
                public=True,
            ),
            "discarded-flag": RuleExample(
                scenario="flag",
                title="A returned validity flag is ignored",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/webhook.py": "def signature_matches(body: bytes, signature: bytes) -> bool:\n    return body == signature\ndef accept(body: bytes, signature: bytes) -> bytes:\n    signature_matches(body, signature)\n    return body\n"
                },
                focus_path="app/webhook.py",
                expected_count=1,
                public=True,
            ),
            "checked-flag": RuleExample(
                scenario="flag",
                title="Act on the returned validity flag",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/webhook.py": "def signature_matches(body: bytes, signature: bytes) -> bool:\n    return body == signature\ndef accept(body: bytes, signature: bytes) -> bytes:\n    if not signature_matches(body, signature):\n        raise PermissionError('bad signature')\n    return body\n"
                },
                focus_path="app/webhook.py",
                expected_count=0,
                public=True,
            ),
            "result-nobody-reads": RuleExample(
                scenario="unread-result",
                title="No call reads what a nested function returns",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/imports.py": "def import_rows(rows: list[str], seen: set[str]) -> None:\n    def add_row(row: str) -> bool:\n        if row in seen:\n            return False\n        seen.add(row)\n        return True\n\n    for row in rows:\n        add_row(row)\n"
                },
                focus_path="app/imports.py",
                expected_count=1,
                public=True,
            ),
            "result-is-read": RuleExample(
                scenario="unread-result",
                title="The caller counts the rows that were added",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/imports.py": "def import_rows(rows: list[str], seen: set[str]) -> int:\n    def add_row(row: str) -> bool:\n        if row in seen:\n            return False\n        seen.add(row)\n        return True\n\n    return sum(add_row(row) for row in rows)\n"
                },
                focus_path="app/imports.py",
                expected_count=0,
                public=True,
            ),
            "same-result-on-every-path": RuleExample(
                scenario="constant-result",
                title="Every path returns the same text",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/jobs.py": "def run(items: list[str]) -> str:\n    def send() -> str:\n        if not items:\n            return 'ok'\n        print(*items)\n        return 'ok'\n\n    return send()\n"
                },
                focus_path="app/jobs.py",
                expected_count=1,
                public=True,
            ),
            "caller-writes-the-result": RuleExample(
                scenario="constant-result",
                title="The caller writes the text once",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/jobs.py": "def run(items: list[str]) -> str:\n    def send() -> None:\n        if items:\n            print(*items)\n\n    send()\n    return 'ok'\n"
                },
                focus_path="app/jobs.py",
                expected_count=0,
                public=True,
            ),
            "consume-checked-value": RuleExample(
                title="Pass the validated replacement to the next operation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/counts.py": "def checked_count(raw: str) -> int:\n    if not raw:\n        raise ValueError('empty count')\n    return int(raw)\ndef save(raw: str) -> int:\n    return checked_count(raw)\n"
                },
                focus_path="app/counts.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None:
            return []
        calls = [
            (node, node.value.value if isinstance(node.value, ast.Await) else node.value)
            for node in context.nodes(ast.Expr)
            if isinstance(node.value, ast.Call)
            or (isinstance(node.value, ast.Await) and isinstance(node.value.value, ast.Call))
        ]
        if not calls:
            return [*self._unread_public_results(context), *self._constant_results(context)]
        analysis = _ValidationResults(context)
        findings: list[Diagnostic] = []
        for statement, call in calls:
            if not isinstance(call, ast.Call) or context.suppressions.is_suppressed(statement.lineno, self.code):
                continue
            if analysis.discarded(statement, call):
                message, severity = _VALIDATOR_MESSAGE, Severity.ERROR
            elif analysis.discarded_flag(statement, call):
                message, severity = _FLAG_MESSAGE, Severity.WARNING
            else:
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=statement.lineno,
                    col=statement.col_offset + 1,
                    code=self.code,
                    message=message,
                    severity=severity,
                )
            )
        findings.extend(self._unread_results(context, analysis, frozenset(finding.line for finding in findings)))
        findings.extend(self._unread_public_results(context))
        findings.extend(self._constant_results(context))
        return findings

    def _unread_public_results(self, context: PythonFileContext) -> Iterator[Diagnostic]:
        for function in unread_public_results(context):
            if _value_validator(function):
                continue
            yield Diagnostic(
                path=context.path,
                line=function.lineno,
                col=function.col_offset + 1,
                code=self.code,
                message=f"No caller in the repository reads the value `{function.name}` returns; act on it, or return None",
                severity=Severity.WARNING,
            )

    def _constant_results(self, context: PythonFileContext) -> Iterator[Diagnostic]:
        for function, constant in constant_results(context).items():
            yield Diagnostic(
                path=context.path,
                line=function.lineno,
                col=function.col_offset + 1,
                code=self.code,
                message=f"`{function.name}` returns {constant if len(constant) <= _SHOWN_CONSTANT else f'{constant[:_SHOWN_CONSTANT]}...'} on every path, so callers learn nothing; return None, and let a caller that needs the value write it",
                severity=Severity.WARNING,
            )

    def _unread_results(
        self, context: PythonFileContext, analysis: _ValidationResults, reported: frozenset[int]
    ) -> Iterator[Diagnostic]:
        def is_explained(statement: ast.Expr) -> bool:
            return (
                statement.lineno in reported
                or context.suppressions.is_suppressed(statement.lineno, self.code)
                or analysis.expected_exception(statement)
            )

        for function in unread_results(context, is_explained):
            yield Diagnostic(
                path=context.path,
                line=function.lineno,
                col=function.col_offset + 1,
                code=self.code,
                message=f"No call of `{function.name}` reads the value it returns; act on it, or return None",
                severity=Severity.WARNING,
            )


@final
class _ValidationResults:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.provenance = context.static_resource_provenance
        self.owners: dict[Path, tuple[PythonFileContext, ResourceProvenance]] = {}
        self.contracts: dict[_Function, bool] = {}

    def discarded(self, statement: ast.Expr, call: ast.Call) -> bool:
        if self.provenance.dynamic_namespace or self.provenance.wildcard or self.expected_exception(statement):
            return False
        resolved = self._resolve(call.func)
        if resolved is None:
            return False
        if isinstance(resolved.function, ast.AsyncFunctionDef) != isinstance(statement.value, ast.Await):
            return False
        if resolved.function not in self.contracts:
            provenance = self._source_provenance(resolved.owner.path)
            self.contracts[resolved.function] = (
                not resolved.owner.generated
                and _value_validator(resolved.function)
                and provenance is not None
                and self._value_annotation(
                    provenance, resolved.function.returns, resolved.function, _MAX_ANNOTATION_DEPTH, frozenset()
                )
                and self._returned_constructions(provenance, resolved.function)
            )
        return self.contracts[resolved.function] and not any(
            _namespace_uncertain(provenance, resolved.owner.path)
            or _namespace_uncertain(provenance, provenance.context.path)
            for provenance in resolved.namespaces
        )

    def discarded_flag(self, statement: ast.Expr, call: ast.Call) -> bool:
        if self.provenance.dynamic_namespace or self.provenance.wildcard or self.expected_exception(statement):
            return False
        resolved = self._resolve(call.func)
        if resolved is None:
            resolved = self._receiver_method(call.func)
        if (
            resolved is None
            or resolved.owner.generated
            or isinstance(resolved.function, ast.AsyncFunctionDef) != isinstance(statement.value, ast.Await)
        ):
            return False
        provenance = self._source_provenance(resolved.owner.path)
        return (
            provenance is not None
            and _flag_predicate(resolved.function)
            and self._flag_annotation(provenance, resolved.function)
            and all(
                self._flag_decorator(provenance, resolved.function, item) for item in resolved.function.decorator_list
            )
            and not any(
                _namespace_uncertain(namespace, resolved.owner.path)
                or _namespace_uncertain(namespace, namespace.context.path)
                for namespace in resolved.namespaces
            )
        )

    def _flag_annotation(self, provenance: ResourceProvenance, function: _Function) -> bool:
        match AnnotationSemantics.parse(function.returns):
            case ast.Name(id="bool"):
                return (
                    _annotation_binding(provenance, "bool", function) is _UnboundTypeName.NAME
                    and provenance.builtin_namespace_untouched
                )
            case ast.Subscript(value=guard):
                return self._annotation_import(provenance, guard, function) in _FLAG_GUARDS
            case _:
                return False

    def _flag_decorator(self, provenance: ResourceProvenance, function: _Function, decorator: ast.expr) -> bool:
        match decorator:
            case ast.Name(id=name) if name in _RECEIVER_DECORATORS:
                return (
                    isinstance(provenance.scope(function), ast.ClassDef)
                    and _annotation_binding(provenance, name, function) is _UnboundTypeName.NAME
                    and provenance.builtin_namespace_untouched
                )
            case ast.Call(func=factory):
                return self._annotation_import(provenance, factory, function) in _CALLED_DECORATORS
            case _:
                return self._annotation_import(provenance, decorator, function) in _CONTRACT_DECORATORS

    def _receiver_method(self, expression: ast.expr) -> _ResolvedValidation | None:
        match expression:
            case ast.Attribute(value=ast.Name(id=receiver) as read, attr=name):
                binding = self.provenance.runtime_binding(receiver, read)
            case _:
                return None
        owner = self._receiver_class(binding) if binding is not None else None
        if (
            owner is None
            or owner.keywords
            or not self._final_class(owner)
            or name in self._written_attributes
            or self._static_parameter(binding)
        ):
            return None
        method = self._class_method(owner, name)
        return _ResolvedValidation(self.context, method, (self.provenance,)) if method is not None else None

    def _final_class(self, owner: ast.ClassDef) -> bool:
        return bool(owner.decorator_list) and all(
            self._annotation_import(self.provenance, item, owner) in _FINAL_DECORATORS for item in owner.decorator_list
        )

    def _static_parameter(self, binding: ast.AST | None) -> bool:
        arguments = self.context.parents.get(binding) if binding is not None else None
        caller = self.context.parents.get(arguments) if arguments is not None else None
        return not isinstance(caller, ast.FunctionDef | ast.AsyncFunctionDef) or any(
            isinstance(item, ast.Name) and item.id == "staticmethod" for item in caller.decorator_list
        )

    def _class_method(self, owner: ast.ClassDef, name: str) -> _Function | None:
        seen: set[ast.ClassDef] = set()
        while owner not in seen and len(seen) < _MAX_ALIASES:
            seen.add(owner)
            members = self.provenance.bindings.get(owner, {})
            match members.get(name, ()):
                case [ast.FunctionDef() | ast.AsyncFunctionDef() as method] if "__getattribute__" not in members:
                    return method
                case [] if "__getattribute__" not in members:
                    pass
                case _:
                    return None
            match owner:
                case ast.ClassDef(bases=[ast.Name(id=base)], keywords=[]):
                    inherited = _annotation_binding(self.provenance, base, owner)
                case _:
                    return None
            if not isinstance(inherited, ast.ClassDef):
                return None
            owner = inherited
        return None

    @cached_property
    def _written_attributes(self) -> frozenset[str]:
        return frozenset(
            node.attr for node in self.context.nodes(ast.Attribute) if isinstance(node.ctx, ast.Store | ast.Del)
        )

    def _returned_constructions(self, provenance: ResourceProvenance, function: _Function) -> bool:
        for statement in walk_ast(function):
            if not isinstance(statement, ast.Return) or statement.value is None:
                continue
            if _opaque_return_selection(statement.value):
                return False
            for node in walk_ast(statement.value):
                if isinstance(node, ast.Call) and not self._value_annotation(
                    provenance, node.func, node, _MAX_ANNOTATION_DEPTH, frozenset()
                ):
                    return False
        return True

    def _resolve(self, expression: ast.expr) -> _ResolvedValidation | None:
        if isinstance(self.provenance.scope(expression), ast.ClassDef):
            return None
        followed = self._follow_aliases(expression)
        if followed is None:
            return None
        expression = followed
        if isinstance(expression, ast.Name):
            binding = self.provenance.runtime_binding(expression.id, expression)
            if isinstance(binding, ast.FunctionDef | ast.AsyncFunctionDef):
                owner = self.context.parents.get(binding)
                return (
                    _ResolvedValidation(self.context, binding, (self.provenance,))
                    if isinstance(owner, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef)
                    else None
                )
        attributes: list[str] = []
        root = expression
        while isinstance(root, ast.Attribute):
            attributes.append(root.attr)
            root = root.value
        if not isinstance(root, ast.Name):
            return None
        binding = self.provenance.runtime_binding(root.id, expression)
        if not isinstance(binding, ast.alias):
            return None
        qualified = self.provenance.runtime_import_name(expression)
        if qualified is None:
            parent = self.context.parents.get(binding)
            if not (
                isinstance(parent, ast.ImportFrom)
                and parent.level > 0
                and parent.module is None
                and self.provenance.scope(binding) is self.context.tree
                and root.id not in self.provenance.mutated
            ):
                return None
        location = import_location(self.context, binding, tuple(reversed(attributes)))
        return self._imported_function(location) if location is not None else None

    def _follow_aliases(self, expression: ast.expr) -> ast.expr | None:
        seen: set[ast.AST] = set()
        for _ in range(_MAX_ALIASES):
            if not isinstance(expression, ast.Name):
                return expression
            binding = self.provenance.runtime_binding(expression.id, expression)
            if not isinstance(binding, ast.Name):
                return expression
            if binding in seen:
                return None
            seen.add(binding)
            value = self.provenance.assignment_value(binding, expression)
            if not isinstance(value, ast.Name | ast.Attribute):
                return None
            expression = value
        return None

    def _imported_function(self, location: tuple[Path, str]) -> _ResolvedValidation | None:
        seen: set[tuple[Path, str]] = set()
        namespaces = [self.provenance]
        for _ in range(_MAX_REEXPORTS):
            if location in seen:
                return None
            seen.add(location)
            path, name = location
            provenance = self._source_provenance(path)
            if provenance is None:
                return None
            owner = provenance.context
            if provenance.dynamic_namespace or provenance.wildcard or name in provenance.mutated:
                return None
            namespaces.append(provenance)
            bindings = provenance.bindings.get(owner.tree, {}).get(name, ())
            if len(bindings) != 1:
                return None
            [binding] = bindings
            if provenance.runtime_binding(name, binding) is not binding:
                return None
            if isinstance(binding, ast.FunctionDef | ast.AsyncFunctionDef):
                return _ResolvedValidation(owner, binding, tuple(namespaces))
            if not isinstance(binding, ast.alias) or (next_location := import_location(owner, binding)) is None:
                return None
            location = next_location
        return None

    def _source_provenance(self, path: Path) -> ResourceProvenance | None:
        from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- avoid the registry and analysis-session import cycle.

        if path == self.context.path:
            return self.provenance
        if path not in self.owners:
            module = self.context.session.local_source.read_module(path)
            if module is None:
                return None
            owner = PythonFileContext(path, module.source, self.context.session)
            self.owners[path] = owner, owner.static_resource_provenance
        return self.owners[path][1]

    def _value_annotation(
        self,
        provenance: ResourceProvenance,
        annotation: ast.expr | None,
        at: ast.AST,
        remaining: int,
        seen: frozenset[ast.AST],
    ) -> bool:
        if remaining <= 0 or provenance.context.tree is None or provenance.wildcard:
            return False
        annotation = AnnotationSemantics.parse(annotation)
        match annotation:
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                return self._value_annotation(provenance, left, at, remaining - 1, seen) and self._value_annotation(
                    provenance, right, at, remaining - 1, seen
                )
            case ast.Subscript():
                return self._subscript_annotation(provenance, annotation, at, remaining - 1, seen)
            case ast.Name() | ast.Attribute():
                return self._annotation_atom(provenance, annotation, at, remaining - 1, seen)
            case _:
                return False

    def _subscript_annotation(
        self,
        provenance: ResourceProvenance,
        annotation: ast.Subscript,
        at: ast.AST,
        remaining: int,
        seen: frozenset[ast.AST],
    ) -> bool:
        qualified = self._annotation_import(provenance, annotation.value, at)
        content = annotation.slice
        arguments = content.elts if isinstance(content, ast.Tuple) else [content]
        match qualified:
            case "typing.Annotated" | "typing_extensions.Annotated":
                return bool(arguments) and self._value_annotation(provenance, arguments[0], at, remaining, seen)
            case "typing.Union" | "typing_extensions.Union":
                return bool(arguments) and all(
                    self._value_annotation(provenance, item, at, remaining, seen) for item in arguments
                )
            case "typing.Literal" | "typing_extensions.Literal":
                return bool(arguments) and all(
                    isinstance(item, ast.Constant) and item.value is not None for item in arguments
                )
            case _:
                return self._value_annotation(provenance, annotation.value, at, remaining, seen)

    def _annotation_atom(
        self,
        provenance: ResourceProvenance,
        annotation: ast.Name | ast.Attribute,
        at: ast.AST,
        remaining: int,
        seen: frozenset[ast.AST],
    ) -> bool:
        root = annotation
        attributes: list[str] = []
        while isinstance(root, ast.Attribute):
            attributes.append(root.attr)
            root = root.value
        if not isinstance(root, ast.Name):
            return False
        binding = _annotation_binding(provenance, root.id, at)
        if binding is _UnboundTypeName.NAME:
            return not attributes and root.id in _VALUE_BUILTINS and provenance.builtin_namespace_untouched
        if binding is None or binding in seen:
            return False
        seen |= {binding}
        if isinstance(binding, ast.alias):
            return self._imported_annotation(
                provenance, annotation, binding, attributes, remaining=remaining, seen=seen
            )
        if attributes:
            return False
        if isinstance(binding, ast.ClassDef):
            return all(self._nominal_base(provenance, base, binding, remaining, seen) for base in binding.bases)
        parent = provenance.context.parents.get(binding)
        match parent:
            case ast.TypeAlias(value=value):
                return self._value_annotation(provenance, value, parent, remaining - 1, seen)
            case ast.Assign(targets=[target], value=value) if target is binding:
                return self._value_annotation(provenance, value, parent, remaining - 1, seen)
            case ast.AnnAssign(annotation=declaration, value=value) if self._annotation_import(
                provenance, declaration, parent
            ) in {"typing.TypeAlias", "typing_extensions.TypeAlias"}:
                return self._value_annotation(provenance, value, parent, remaining - 1, seen)
            case _:
                return False

    def _imported_annotation(
        self,
        provenance: ResourceProvenance,
        annotation: ast.expr,
        binding: ast.alias,
        attributes: Sequence[str],
        *,
        remaining: int,
        seen: frozenset[ast.AST],
    ) -> bool:
        qualified = import_name_for_binding(annotation, binding, provenance.context.parents.get(binding))
        if qualified is not None and qualified.partition(".")[0] in {"typing", "typing_extensions"}:
            return qualified.rpartition(".")[2] in _VALUE_TYPING
        if qualified is not None and qualified.startswith("builtins."):
            return qualified.rpartition(".")[2] in _VALUE_BUILTINS and provenance.builtin_namespace_untouched
        location = import_location(provenance.context, binding, tuple(reversed(attributes)))
        if location is None or remaining <= 0:
            return False
        path, name = location
        provider = self._source_provenance(path)
        return (
            provider is not None
            and provider.context.tree is not None
            and self._value_annotation(
                provider, ast.Name(id=name, ctx=ast.Load()), provider.context.tree, remaining - 1, seen
            )
        )

    def _annotation_import(self, provenance: ResourceProvenance, annotation: ast.expr, at: ast.AST) -> str | None:
        root = annotation
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return None
        binding = _annotation_binding(provenance, root.id, at)
        return (
            import_name_for_binding(annotation, binding, provenance.context.parents.get(binding))
            if isinstance(binding, ast.alias)
            else None
        )

    def _nominal_base(
        self, provenance: ResourceProvenance, base: ast.expr, at: ast.AST, remaining: int, seen: frozenset[ast.AST]
    ) -> bool:
        if remaining <= 0:
            return False
        if isinstance(base, ast.Subscript):
            base = base.value
        qualified = self._annotation_import(provenance, base, at)
        if qualified in _NOMINAL_BASES:
            return True
        if isinstance(base, ast.Name):
            binding = _annotation_binding(provenance, base.id, at)
            if isinstance(binding, ast.ClassDef):
                return True
            if binding is _UnboundTypeName.NAME:
                return base.id in (_VALUE_BUILTINS | {"object"}) and provenance.builtin_namespace_untouched
            if (
                isinstance(binding, ast.alias)
                and binding not in seen
                and (location := import_location(provenance.context, binding)) is not None
            ):
                path, name = location
                provider = self._source_provenance(path)
                return (
                    provider is not None
                    and provider.context.tree is not None
                    and self._nominal_base(
                        provider,
                        ast.Name(id=name, ctx=ast.Load()),
                        provider.context.tree,
                        remaining - 1,
                        seen | {binding},
                    )
                )
        return False

    def expected_exception(self, node: ast.AST) -> bool:
        parent = self.context.parents.get(node)
        while parent is not None and not isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
            if isinstance(parent, ast.With) and any(
                isinstance(item.context_expr, ast.Call)
                and (
                    self.provenance.runtime_import_name(item.context_expr.func) == "pytest.raises"
                    or self._unittest_assertion(item.context_expr)
                )
                for item in parent.items
            ):
                return True
            parent = self.context.parents.get(parent)
        return False

    def _unittest_assertion(self, call: ast.Call) -> bool:
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in _EXCEPTION_ASSERTIONS:
            return False
        receiver = call.func.value
        seen: set[ast.AST] = set()
        for _ in range(_MAX_ALIASES):
            if isinstance(receiver, ast.Call):
                return self.provenance.runtime_import_name(receiver.func) in _TEST_CASES
            if not isinstance(receiver, ast.Name):
                return False
            binding = self.provenance.runtime_binding(receiver.id, receiver)
            if binding is None or binding in seen or self._assertion_modified(binding, call.func.attr):
                return False
            if isinstance(binding, ast.arg):
                return self._unittest_method(binding, call.func.attr)
            if not isinstance(binding, ast.Name):
                return False
            seen.add(binding)
            value = self.provenance.assignment_value(binding, receiver)
            if value is None:
                return False
            receiver = value
        return False

    def _unittest_method(self, binding: ast.arg, assertion: str) -> bool:
        arguments = self.context.parents.get(binding)
        function = self.context.parents.get(arguments) if arguments is not None else None
        owner = self._receiver_class(binding)
        if not (
            isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
            and not function.decorator_list
            and owner is not None
            and not owner.decorator_list
            and not owner.keywords
            and len(owner.bases) == 1
            and self.provenance.runtime_import_name(owner.bases[0]) in _TEST_CASES
        ):
            return False
        members = self.provenance.bindings.get(owner, {})
        if any(name in members for name in (assertion, "__getattribute__", "__getattr__")):
            return False
        return (owner, assertion) not in self._assertion_writes.instances and not self._assertion_modified(
            owner, assertion
        )

    def _receiver_class(self, binding: ast.AST) -> ast.ClassDef | None:
        arguments = self.context.parents.get(binding) if isinstance(binding, ast.arg) else None
        function = self.context.parents.get(arguments) if arguments is not None else None
        owner = self.context.parents.get(function) if function is not None else None
        if (
            isinstance(arguments, ast.arguments)
            and (*arguments.posonlyargs, *arguments.args)[:1] == (binding,)
            and isinstance(owner, ast.ClassDef)
        ):
            return owner
        return None

    def _assertion_modified(self, binding: ast.AST, assertion: str) -> bool:
        return (binding, assertion) in self._assertion_writes.bindings

    @cached_property
    def _assertion_writes(self) -> _AssertionWrites:
        writes: set[tuple[ast.AST, str]] = set()
        instances: set[tuple[ast.ClassDef, str]] = set()
        for node in self.context.nodes(ast.Attribute):
            if not (
                node.attr in _EXCEPTION_ASSERTIONS | {"__class__", "__getattribute__", "__getattr__"}
                and isinstance(node.ctx, ast.Store | ast.Del)
                and isinstance(node.value, ast.Name)
            ):
                continue
            binding = self.provenance.runtime_binding(node.value.id, node.value)
            if binding is None:
                continue
            names = {node.attr} if node.attr in _EXCEPTION_ASSERTIONS else _EXCEPTION_ASSERTIONS
            writes.update((binding, name) for name in names)
            owner = self._receiver_class(binding)
            if owner is not None:
                instances.update((owner, name) for name in names)
        return _AssertionWrites(frozenset(writes), frozenset(instances))


def _namespace_uncertain(provenance: ResourceProvenance, path: Path) -> bool:
    if provenance.mock_namespace_patching:
        return True
    sources = provenance.imported_namespace_hazards
    if not sources:
        return False
    target = path.resolve()
    return any(
        target == source or (source.name == "__init__.py" and target.is_relative_to(source.parent))
        for source in sources
    )


def _value_validator(function: _Function) -> bool:
    if function.decorator_list or function.returns is None:
        return False
    statements = list(function.body)
    raised = returned = False
    while statements:
        statement = statements.pop()
        match statement:
            case ast.Raise(exc=exception) if exception is not None:
                raised = True
            case ast.Return(value=value):
                if not _returned_value(value):
                    return False
                returned = True
            case ast.If(test=test, body=body, orelse=otherwise):
                if _expression_effect(test):
                    return False
                statements.extend((*body, *otherwise))
            case _:
                if not _passive_statement(statement):
                    return False
    return raised and returned


def _flag_predicate(function: _Function) -> bool:
    if not all(
        _pure_call(node) for statement in function.body for node in walk_ast(statement) if isinstance(node, ast.Call)
    ):
        return False
    statements = list(function.body)
    while statements:
        statement = statements.pop()
        match statement:
            case ast.Return(value=value):
                if not _returned_value(value):
                    return False
            case ast.If(test=test, body=body, orelse=otherwise):
                if _expression_effect(test):
                    return False
                statements.extend((*body, *otherwise))
            case _:
                if not _passive_statement(statement):
                    return False
    return True


def _pure_call(call: ast.Call) -> bool:
    match call.func:
        case ast.Name(id=name):
            return name in _PURE_BUILTINS
        case ast.Attribute(value=ast.Name(id=module), attr=name) if module in _PURE_MODULES:
            return name in _PURE_MODULES[module]
        case ast.Attribute(attr=name):
            return name in _PURE_METHODS
        case _:
            return False


def _annotation_binding(provenance: ResourceProvenance, name: str, at: ast.AST) -> ast.AST | _UnboundTypeName | None:
    if name in provenance.external_bindings:
        return None
    parameter = _annotation_parameter(at, name)
    if parameter is not None:
        return parameter
    scope = at if isinstance(at, ast.Module) else provenance.scope(at)
    first = True
    while scope is not None:
        if isinstance(scope, ast.ClassDef) and not first:
            scope = provenance.scope(scope)
            continue
        parameter = _annotation_parameter(scope, name)
        if parameter is not None:
            return parameter
        bindings = provenance.bindings.get(scope, {}).get(name, ())
        if bindings:
            return bindings[0] if len(bindings) == 1 else None
        first = False
        scope = provenance.scope(scope)
    return _UnboundTypeName.NAME


def _annotation_parameter(at: ast.AST, name: str) -> ast.AST | None:
    if isinstance(at, ast.FunctionDef | ast.AsyncFunctionDef | ast.TypeAlias | ast.ClassDef):
        for parameter in at.type_params:
            if isinstance(parameter, ast.TypeVar | ast.ParamSpec | ast.TypeVarTuple) and parameter.name == name:
                return parameter
    return None


def _expression_effect(value: ast.expr, *, allow_calls: bool = False) -> bool:
    effects = (
        (ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr)
        if allow_calls
        else (ast.Call, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr)
    )
    return any(isinstance(node, effects) for node in walk_ast(value))


def _opaque_return_selection(value: ast.expr) -> bool:
    pending = [value]
    while pending:
        match pending.pop():
            case ast.Attribute() | ast.Subscript():
                return True
            case ast.IfExp(body=body, orelse=otherwise):
                pending.extend((body, otherwise))
            case ast.BoolOp(values=values):
                pending.extend(values)
            case _:
                pass
    return False


def _returned_value(value: ast.expr | None) -> bool:
    return (
        value is not None
        and not (isinstance(value, ast.Constant) and value.value is None)
        and not _expression_effect(value, allow_calls=True)
    )


def _passive_statement(statement: ast.stmt) -> bool:
    match statement:
        case ast.Assign(targets=targets, value=value):
            return all(isinstance(target, ast.Name) for target in targets) and not _expression_effect(value)
        case ast.AnnAssign(target=ast.Name(), value=value):
            return value is None or isinstance(value, ast.Constant)
        case ast.Expr(value=ast.Constant(value=str())):
            return True
        case _:
            return False
