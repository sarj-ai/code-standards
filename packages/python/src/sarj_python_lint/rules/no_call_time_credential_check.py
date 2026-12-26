from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_parts, terminal_name
from sarj_python_lint.rules._declared_contracts import (
    MODEL_BASES,
    SETTINGS_BASES,
    DeclaredClass,
    DeclaredContracts,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
_SECRET_SUFFIXES = ("api_key", "token", "secret", "speech_key")
_VALIDATORS = frozenset(
    f"{module}.{name}"
    for module in ("pydantic", "pydantic.functional_validators", "pydantic.class_validators", "pydantic.v1")
    for name in ("field_validator", "model_validator", "validator", "root_validator")
)
_BAD = (
    "class GroqSpeech:\n"
    "    def __init__(self, settings, http):\n        self._settings = settings\n        self._http = http\n\n"
    "    async def synthesize(self, text):\n"
    "        api_key = self._settings.groq_api_key\n"
    "        if not api_key:\n            raise RuntimeError('Groq API key not configured')\n"
    "        return await self._http.speak(text, api_key.get_secret_value())\n"
)
_GOOD = (
    "from pydantic import SecretStr\nfrom pydantic_settings import BaseSettings\n\n"
    "class Settings(BaseSettings):\n    groq_api_key: SecretStr\n\n"
    "class GroqSpeech:\n"
    "    def __init__(self, settings: Settings, http):\n        self._settings = settings\n        self._http = http\n\n"
    "    async def synthesize(self, text):\n"
    "        return await self._http.speak(text, self._settings.groq_api_key.get_secret_value())\n"
)


@final
class NoCallTimeCredentialCheck(Rule):
    id = "no-call-time-credential-check"
    code = "SARJ595"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Validate a credential on the settings model or accept an authenticated client instead of checking it for absence at call time.",
        rationale="A settings secret checked for absence inside a request path lets a misconfigured deployment start and pass health checks, then fail on the first user request instead of at startup.",
        remediation="Declare the field required (or validate it with a model validator) on the settings model, or build the authenticated client once in a factory and inject it.",
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports an `if` in a function of a non-test, non-generated module whose test is `not X`, `X is None` or `X == None`, or an `or` of such tests, and whose body directly returns or raises. Comparisons accept `None` on either side. A walrus counts. A zero-argument method call on X, such as `X.strip()` or `X.get_secret_value()`, is checked as X. X is an attribute chain with a segment before the last containing `settings` (any case) and a last attribute ending in `api_key`, `token`, `secret` or `speech_key`, or a local bound in the function to such a chain. Names alone decide; field types are not resolved.",
            "Pydantic validators and methods of classes that derive from pydantic BaseModel or pydantic-settings BaseSettings, directly or through a first-party base, are skipped.",
            "Client factories are skipped: the secret, or a local derived from it, is passed to a call whose callee name starts with an uppercase letter (after any leading underscores), is `cls` or ends in `_cls`, and that call's result is returned, assigned to a returned local, or stored on an attribute or subscript.",
            "Optional-feature builders are skipped: the guard returns `None` (without raising) and the function constructs and returns an object whose callee name starts with an uppercase letter (after any leading underscores), is `cls` or ends in `_cls`.",
        ),
        examples={
            "call-time-check": RuleExample(
                title="Do not check a settings secret for absence on every request",
                outcome=ExampleOutcome.MATCH,
                files={"app/speech.py": _BAD},
                focus_path="app/speech.py",
                expected_count=1,
                public=True,
            ),
            "required-setting": RuleExample(
                title="Declare the secret required on the settings model",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/speech.py": _GOOD},
                focus_path="app/speech.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or "settings" not in context.source.casefold()
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        scopes = _Scopes(context)
        findings: list[Diagnostic] = []
        for statement in context.nodes(ast.If):
            function = context.binding_inventory.scope(statement)
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) or not any(
                isinstance(item, ast.Return | ast.Raise) for item in statement.body
            ):
                continue
            checks = _checked_secrets(scopes.assignments(function), statement.test)
            secret = next((item for item in checks if not scopes.factory(function, item)), None)
            if (
                secret is None
                or context.suppressions.is_suppressed(statement.lineno, self.code)
                or scopes.validated(function)
                or scopes.optional_builder(function, statement)
            ):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=statement.test.lineno,
                    col=statement.test.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=f"credential `{ast.unparse(secret.chain)}` is checked for absence at call time; validate it on the settings model or accept an authenticated client",
                )
            )
        return findings


@dataclass(frozen=True, slots=True)
class _Secret:
    chain: ast.expr
    names: frozenset[str]


@dataclass(frozen=True, slots=True)
class _Binding:
    name: str
    value: ast.expr


def _checked_secrets(bindings: Sequence[_Binding], test: ast.expr) -> Iterator[_Secret]:
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            for value in values:
                yield from _checked_secrets(bindings, value)
            return
        case ast.UnaryOp(op=ast.Not(), operand=checked):
            pass
        case (
            ast.Compare(left=checked, ops=[ast.Is() | ast.Eq()], comparators=[ast.Constant(value=None)])
            | ast.Compare(left=ast.Constant(value=None), ops=[ast.Is() | ast.Eq()], comparators=[checked])
        ):
            pass
        case _:
            return
    match _receiver(checked):
        case ast.NamedExpr(target=ast.Name(id=name), value=value) if isinstance(
            chain := _receiver(value), ast.Attribute
        ):
            names = frozenset({name})
        case ast.Name(id=name):
            names = frozenset({name})
            values = (_receiver(item.value) for item in bindings if item.name == name)
            chain = next(filter(_secret, values), None)
        case ast.Attribute() as chain:
            names = frozenset[str]()
        case _:
            return
    if chain is not None and _secret(chain):
        yield _Secret(chain, names)


def _receiver(expression: ast.expr) -> ast.expr:
    match expression:
        case ast.Call(func=ast.Attribute(value=receiver), args=[], keywords=[]):
            return _receiver(receiver)
        case _:
            return expression


def _secret(expression: ast.expr) -> bool:
    match dotted_parts(expression):
        case (*owners, last) if owners:
            return last.casefold().endswith(_SECRET_SUFFIXES) and any("settings" in part.casefold() for part in owners)
        case _:
            return False


class _Scopes:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self._assignments: defaultdict[ast.AST | None, list[_Binding]] = defaultdict(list)
        self._returned: defaultdict[ast.AST | None, set[str]] = defaultdict(set)
        self._calls: defaultdict[ast.AST | None, list[ast.Call]] = defaultdict(list)
        self._contracts: DeclaredContracts | None = None
        scope = context.binding_inventory.scope
        for node in context.nodes(ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.Return, ast.Call):
            match node:
                case (
                    ast.Assign(targets=[ast.Name(id=name)], value=value)
                    | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
                    | ast.NamedExpr(target=ast.Name(id=name), value=value)
                ):
                    self._assignments[scope(node)].append(_Binding(name, value))
                case ast.Return(value=ast.Name(id=name)):
                    self._returned[scope(node)].add(name)
                case ast.Call() if _constructor(node):
                    self._calls[scope(node)].append(node)
                case _:
                    pass

    def assignments(self, function: _Function) -> list[_Binding]:
        return self._assignments[function]

    def validated(self, function: _Function) -> bool:
        context = self.context
        if any(
            context.imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
            in _VALIDATORS
            for decorator in function.decorator_list
        ):
            return True
        owner = context.parents.get(function)
        if not isinstance(owner, ast.ClassDef):
            return False
        contracts = self._contracts = self._contracts or DeclaredContracts(context)
        unit = contracts.unit
        return unit is not None and contracts.inherits(DeclaredClass(unit, owner), MODEL_BASES | SETTINGS_BASES)

    def factory(self, function: _Function, secret: _Secret) -> bool:
        tainted = set(secret.names)
        while (
            derived := {item.name for item in self._assignments[function] if _uses(item.value, secret.chain, tainted)}
            - tainted
        ):
            tainted |= derived
        return any(
            any(
                _uses(argument, secret.chain, tainted)
                for argument in (*call.args, *(item.value for item in call.keywords))
            )
            and _kept(self.context.parents.get(call), call, self._returned[function])
            for call in self._calls[function]
        )

    def optional_builder(self, function: _Function, statement: ast.If) -> bool:
        if any(isinstance(item, ast.Raise) for item in statement.body) or not any(
            isinstance(item, ast.Return)
            and (item.value is None or (isinstance(item.value, ast.Constant) and item.value.value is None))
            for item in statement.body
        ):
            return False
        return any(
            _kept(self.context.parents.get(call), call, self._returned[function]) for call in self._calls[function]
        )


def _constructor(call: ast.Call) -> bool:
    name = terminal_name(call.func)
    return name is not None and (name == "cls" or name.endswith("_cls") or name.lstrip("_")[:1].isupper())


def _uses(expression: ast.expr, chain: ast.expr, names: AbstractSet[str]) -> bool:
    shape = ast.dump(chain)
    return any(
        (isinstance(node, ast.Name) and node.id in names)
        or (isinstance(node, ast.Attribute) and ast.dump(node) == shape)
        for node in walk_ast(expression)
    )


def _kept(parent: ast.AST | None, call: ast.Call, returned: AbstractSet[str]) -> bool:
    match parent:
        case ast.Return():
            return True
        case ast.Assign(targets=targets, value=value) if value is call:
            pass
        case ast.AnnAssign(target=target, value=value) if value is call:
            targets = [target]
        case _:
            return False
    return any(
        isinstance(target, ast.Attribute | ast.Subscript) or (isinstance(target, ast.Name) and target.id in returned)
        for target in targets
    )
