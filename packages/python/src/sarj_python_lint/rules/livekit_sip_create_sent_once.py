import ast
import contextlib
from dataclasses import dataclass
from enum import StrEnum, auto
import re
from typing import TYPE_CHECKING, final, override
from urllib.parse import urlsplit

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
from sarj_python_lint.rules._ast_index import own_scope, walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name, unqualified_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Value = _Client | ast.ClassDef | None

_DIAL = "create_sip_participant"
_TRANSFER = "transfer_sip_participant"
_DIALS_OF_A_JOB = frozenset({"add_sip_participant", _TRANSFER})
_CREATES = frozenset(
    {
        "create_dispatch_rule",
        "create_inbound_trunk",
        "create_outbound_trunk",
        "create_sip_dispatch_rule",
        "create_sip_inbound_trunk",
        "create_sip_outbound_trunk",
        _DIAL,
        _TRANSFER,
    }
)
_CLIENT_NAMES = frozenset({"livekit.api.LiveKitAPI", "livekit.api.livekit_api.LiveKitAPI"})
_TOKEN_CLIENT_NAMES = frozenset(f"{name}.with_token" for name in _CLIENT_NAMES)
_SIP_SERVICE_NAMES = frozenset({"livekit.api.sip_service.SipService"})
_JOB_CONTEXT_NAMES = frozenset({"livekit.agents.JobContext", "livekit.agents.job.JobContext"})
_CURRENT_JOB_NAMES = frozenset({"livekit.agents.get_job_context", "livekit.agents.job.get_job_context"})
_WRAPPERS = frozenset({"contextlib.closing", "contextlib.aclosing"})
_STACK_METHODS = frozenset({"enter_async_context", "enter_context"})
_CONTEXT_MANAGERS = frozenset({"asynccontextmanager", "contextmanager"})
_PROPERTIES = frozenset({"cached_property", "property"})
_DECORATORS_KEEPING_THE_RESULT = (
    _CONTEXT_MANAGERS | _PROPERTIES | {"cache", "classmethod", "final", "lru_cache", "override", "staticmethod"}
)
_TRANSPARENT_TYPES = frozenset(
    {"Annotated", "ClassVar", "Final", "InitVar", "NotRequired", "Optional", "ReadOnly", "Required", "SkipValidation"}
)
_SIP_SERVICE_FAILOVER_POSITION = 4
_SHORTEST_REPEATED_TIMEOUT_SECONDS = 5
_MOST_STEPS_TO_A_CLIENT = 40
_MOST_LONG_SEARCHES = 20
_HIGHEST_PORT = 65_535
_MOST_STEPS_TO_A_LITERAL = 8
_START_OF_URL = re.compile(r"\w+://[^/:]+[/:]")
_MESSAGE = (
    "On LiveKit Cloud this client sends a request again after a lost reply or a 5xx, so it can dial or create twice. "
    "Use the `sip` service of a client made with `LiveKitAPI(..., failover=False)` here. The client of a `JobContext` "
    "has no such option, so make a second one."
)
_BAD = (
    "from livekit import api\n\n\n"
    "async def ring(url: str, key: str, secret: str, request: api.CreateSIPParticipantRequest) -> None:\n"
    "    async with api.LiveKitAPI(url, key, secret) as client:\n"
    "        await client.sip.create_sip_participant(request)\n"
)
_GOOD = _BAD.replace("key, secret) as", "key, secret, failover=False) as")
_JOB_BAD = (
    "from livekit import api\n"
    "from livekit.agents import JobContext\n\n\n"
    "async def ring(ctx: JobContext, request: api.CreateSIPParticipantRequest) -> None:\n"
    "    await ctx.api.sip.create_sip_participant(request)\n"
)
_JOB_GOOD = (
    "from livekit import api\n"
    "from livekit.api.sip_service import SipService\n\n\n"
    "async def ring(sip_sending_once: SipService, request: api.CreateSIPParticipantRequest) -> None:\n"
    "    await sip_sending_once.create_sip_participant(request)\n"
)


class _Client(StrEnum):
    REPEATING = auto()
    REPEATING_SIP = auto()
    SHORT = auto()
    SHORT_SIP = auto()
    JOB = auto()
    NOTHING = auto()


@final
class LivekitSipCreateSentOnce(Rule):
    id = "livekit-sip-create-sent-once"
    code = "SARJ855"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Create LiveKit SIP calls, trunks and dispatch rules through a client that sends each request once.",
        rationale=(
            "On LiveKit Cloud, `LiveKitAPI` sends a request up to three times when the reply is lost or the server "
            "answers with a 5xx. The first request may have worked, so one dial can ring a phone again and one setup can "
            "leave several trunks. The repeats carry one request id, which is meant to let the server drop them, but "
            "LiveKit does not document that it does."
        ),
        remediation=(
            "Keep a second client made with `LiveKitAPI(..., failover=False)` for dialling, transferring and creating, and "
            "pass its `sip` service to the code that needs it. Reads, updates and deletes can stay on the repeating "
            "client. After a lost reply, look up what exists before you send the request again yourself. `failover` needs "
            "livekit-api 1.2 or later; older versions send each request once."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a client only when the same file shows that it repeats: the file makes it, or takes it from a "
                "`JobContext`. It follows local names, fields, properties and helpers of that file. A client that arrives "
                "as a parameter, from another file or through a Protocol of your own is not reported. Neither is a name "
                "that also holds a client made with `failover=False`, nor one that a cast, an unpacking or a dataclass "
                "factory fills, nor a default in a class body that an instance can replace."
            ),
            (
                "Self-hosted servers get each request once. The URL of such a server is recognised when the file writes it "
                "as a string, an f-string, a sum or a constant; one from settings or a parameter is not, and there "
                "`failover=False` changes nothing."
            ),
            (
                "A timeout under 5 seconds also stops the repeats and is accepted when the file spells it out. Before "
                "livekit-api 2.1 a client that gets a session uses the timeout of the session, which is not checked. The "
                "library raises it for a transfer and for a dial that waits for the answer, so both are reported; "
                "`wait_until_answered` is seen only in a request written inside the call."
            ),
            "Agent dispatches, rooms, egress and ingress are repeated in the same way and are not checked.",
        ),
        examples={
            "repeating-client": RuleExample(
                title="The client may dial again when the reply is lost",
                outcome=ExampleOutcome.MATCH,
                files={"app/ring.py": _BAD},
                focus_path="app/ring.py",
                expected_count=1,
                public=True,
            ),
            "client-sending-once": RuleExample(
                title="The client sends each request once",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/ring.py": _GOOD},
                focus_path="app/ring.py",
                expected_count=0,
                public=True,
            ),
            "job-context-client": RuleExample(
                scenario="job-context",
                title="The client of a job context repeats",
                outcome=ExampleOutcome.MATCH,
                files={"app/ring.py": _JOB_BAD},
                focus_path="app/ring.py",
                expected_count=1,
                public=True,
            ),
            "service-of-a-second-client": RuleExample(
                scenario="job-context",
                title="The caller passes the SIP service of a client that sends once",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/ring.py": _JOB_GOOD},
                focus_path="app/ring.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        is_checked = not (is_test_path(context.path) or is_test_support_path(context.path) or context.generated)
        if not is_checked or context.tree is None or "livekit" not in context.source:
            return []
        clients = _FileClients(context)
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, Severity.WARNING)
            for node in context.nodes(ast.Attribute)
            if isinstance(node.ctx, ast.Load) and clients.repeats(node)
        ]


@final
@dataclass(frozen=True, slots=True)
class _Text:
    start: str
    is_whole: bool


@final
class _FileClients:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._provenance = context.static_resource_provenance
        self._known: dict[ast.expr, _Value] = {}
        self._found_in_this_search: list[ast.expr] = []
        self._steps = 0
        self._gave_up = False
        self._long_searches = 0
        self._fields_set: dict[ast.ClassDef, tuple[ast.Attribute, ...]] = {}
        self._rebound_elsewhere = frozenset(
            name for node in (*context.nodes(ast.Global), *context.nodes(ast.Nonlocal)) for name in node.names
        )

    def repeats(self, method: ast.Attribute) -> bool:
        if method.attr not in _CREATES | _DIALS_OF_A_JOB:
            return False
        match self.resolve(method.value):
            case _Client.JOB:
                return method.attr in _DIALS_OF_A_JOB
            case ast.ClassDef() as owner if method.attr in _DIALS_OF_A_JOB:
                return self._inherits_from_a_job(owner, method.attr)
            case _Client.REPEATING_SIP:
                return self._sends_again(method, is_short=False)
            case _Client.SHORT_SIP:
                return self._sends_again(method, is_short=True)
            case _:
                return False

    def _inherits_from_a_job(self, owner: ast.ClassDef, method: str) -> bool:
        for ancestor in self._lineage(owner):
            if not isinstance(ancestor, ast.ClassDef):
                return ancestor is _Client.JOB
            if _method(ancestor, method) is not None:
                return False
        return False

    def _sends_again(self, method: ast.Attribute, *, is_short: bool) -> bool:
        if method.attr == _TRANSFER:
            return True
        call = self._context.parents.get(method)
        if method.attr != _DIAL or not isinstance(call, ast.Call) or call.func is not method:
            return not is_short
        if _waits_for_the_answer(call):
            return True
        seconds = self._seconds(_options(call).get("timeout"))
        return not (_is_too_short_to_repeat(seconds) if seconds else is_short)

    def resolve(self, expression: ast.expr) -> _Value:
        if expression in self._known:
            return self._known[expression]
        if self._steps == _MOST_STEPS_TO_A_CLIENT:
            self._gave_up = True
            return None
        self._known[expression] = None
        self._found_in_this_search.append(expression)
        self._steps += 1
        value = self._known[expression] = self._resolve(expression)
        self._steps -= 1
        if self._steps == 0:
            self._forget_what_was_cut_short()
        return value

    def _forget_what_was_cut_short(self) -> None:
        if self._gave_up and self._long_searches < _MOST_LONG_SEARCHES:
            self._long_searches += 1
            for expression in self._found_in_this_search:
                self._known.pop(expression)
        self._found_in_this_search.clear()
        self._gave_up = False

    def _resolve(self, expression: ast.expr) -> _Value:
        match expression:
            case ast.Await(value=value) | ast.NamedExpr(value=value):
                return self.resolve(value)
            case ast.IfExp(body=body, orelse=orelse):
                return _shared([self.resolve(body), self.resolve(orelse)])
            case ast.BoolOp(op=ast.Or(), values=values):
                return _shared(_Client.NOTHING if (found := self.resolve(value)) is None else found for value in values)
            case ast.Call():
                return self._called(expression)
            case ast.Attribute(value=owner, attr=name):
                return self._attribute(self.resolve(owner), name)
            case ast.Name():
                return _shared(self._bound(binding) for binding in self._bindings(expression))
            case ast.Constant(value=None):
                return _Client.NOTHING
            case _:
                return None

    def _attribute(self, owner: _Value, name: str) -> _Value:
        match owner:
            case ast.ClassDef():
                return self._field(owner, name)
            case _Client.JOB if name == "api":
                return _Client.REPEATING
            case _Client.REPEATING if name == "sip":
                return _Client.REPEATING_SIP
            case _Client.SHORT if name == "sip":
                return _Client.SHORT_SIP
            case _:
                return None

    def _called(self, call: ast.Call) -> _Value:
        name = self._qualified(call.func, call.func)
        if name in _CLIENT_NAMES:
            return self._made(call, url_position=0)
        if name in _TOKEN_CLIENT_NAMES:
            return self._made(call, url_position=1)
        if name in _SIP_SERVICE_NAMES:
            return _Client.REPEATING_SIP if self._may_send_again(call, url_position=1) else None
        if name in _CURRENT_JOB_NAMES:
            return _Client.JOB
        if len(call.args) == 1 and (name in _WRAPPERS or unqualified_name(call.func) in _STACK_METHODS):
            return self.resolve(call.args[0])
        return self._called_here(call.func)

    def _called_here(self, function: ast.expr) -> _Value:
        match function:
            case ast.Name(id=name):
                found = self._provenance.binding(name, function)
            case ast.Attribute(value=receiver, attr=name):
                owner = self.resolve(receiver)
                found = _method(owner, name) if isinstance(owner, ast.ClassDef) else None
            case _:
                return None
        match found:
            case ast.ClassDef():
                return found
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return self._result(found)
            case _:
                return None

    def _made(self, call: ast.Call, *, url_position: int) -> _Client | None:
        if not self._may_send_again(call, url_position=url_position):
            return None
        options = _options(call)
        limit = options.get("timeout")
        session = self._written(options.get("session"))
        if limit is None and isinstance(session, ast.Call) and unqualified_name(session.func) == "ClientSession":
            limit = _options(session).get("timeout")
        return _Client.SHORT if _is_too_short_to_repeat(self._total(limit)) else _Client.REPEATING

    def _may_send_again(self, call: ast.Call, *, url_position: int) -> bool:
        if any(item.arg is None for item in call.keywords) or any(isinstance(item, ast.Starred) for item in call.args):
            return False
        options = _options(call)
        choice = options.get("failover") or next(iter(call.args[_SIP_SERVICE_FAILOVER_POSITION:]), None)
        if choice is not None and not _is_constant(self._written(choice), value=True):
            return False
        url = options.get("url") or next(iter(call.args[url_position : url_position + 1]), None)
        return not all(self._is_own_server(choice) for choice in self._choices(url))

    def _choices(self, url: ast.expr | None) -> Sequence[ast.expr | None]:
        match self._written(url):
            case ast.IfExp(body=body, orelse=orelse):
                return [body, orelse]
            case ast.Name() as name:
                written = [self._context.parents.get(binding) for binding in self._bindings(name)]
                values = [node.value for node in written if isinstance(node, ast.Assign)]
                return values if len(written) > 1 and len(values) == len(written) else [url]
            case _:
                return [url]

    def _is_own_server(self, url: ast.expr | None) -> bool:
        text = self._start_of_text(url)
        is_known = bool(text.start) and (text.is_whole or _START_OF_URL.match(text.start) is not None)
        return is_known and not _is_livekit_cloud(text.start)

    def _total(self, timeout: ast.expr | None) -> float | None:
        match self._written(timeout):
            case ast.Call(func=function) as call if unqualified_name(function) == "ClientTimeout":
                return self._seconds(_options(call).get("total") or next(iter(call.args), None))
            case _:
                return None

    def _seconds(self, expression: ast.expr | None) -> float | None:
        match self._written(expression):
            case ast.Constant(value=int() | float() as seconds):
                return seconds
            case _:
                return None

    def _start_of_text(self, expression: ast.expr | None, steps: int = 0) -> _Text:
        if steps == _MOST_STEPS_TO_A_LITERAL:
            return _Text("", is_whole=False)
        match self._written(expression):
            case ast.Constant(value=str() as value):
                return _Text(value, is_whole=True)
            case ast.Constant(value=int() as number) if 0 <= number <= _HIGHEST_PORT:
                return _Text(str(number), is_whole=True)
            case ast.JoinedStr(values=parts):
                pass
            case ast.BinOp(left=left, op=ast.Add(), right=right):
                parts = [left, right]
            case _:
                return _Text("", is_whole=False)
        text = ""
        for part in parts:
            value = part.value if isinstance(part, ast.FormattedValue) else part
            known = self._start_of_text(value, steps + 1)
            text += known.start
            if not known.is_whole:
                return _Text(text, is_whole=False)
        return _Text(text, is_whole=True)

    def _written(self, expression: ast.expr | None) -> ast.expr | None:
        for _ in range(_MOST_STEPS_TO_A_LITERAL):
            match expression:
                case ast.Name():
                    places = self._bindings(expression)
                case ast.Attribute(value=ast.Name() as receiver, attr=name):
                    owner = self.resolve(receiver)
                    places = self._places_of_a_field(owner, name) if isinstance(owner, ast.ClassDef) else ()
                case _:
                    return expression
            if (value := self._only_value([self._context.parents.get(place) for place in places])) is None:
                return expression
            expression = value
        return expression

    def _only_value(self, places: Sequence[ast.AST | None]) -> ast.expr | None:
        match places:
            case [ast.AnnAssign() as default] if self._can_be_replaced(default):
                return None
            case [ast.Assign(targets=[ast.Name() | ast.Attribute()], value=value)]:
                return value
            case [ast.AnnAssign(value=value)]:
                return value
            case [ast.withitem(context_expr=ast.Call(func=function) as call)] if (
                unqualified_name(function) == "ClientSession"
            ):
                return call
            case _:
                return None

    def _can_be_replaced(self, default: ast.AnnAssign) -> bool:
        owner = self._context.parents.get(default)
        if not isinstance(owner, ast.ClassDef):
            return False
        annotation = default.annotation
        kind = unqualified_name(annotation.value if isinstance(annotation, ast.Subscript) else annotation)
        return not (kind == "ClassVar" or (kind == "Final" and not owner.decorator_list))

    def _result(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> _Value:
        decorators = {
            unqualified_name(node.func if isinstance(node, ast.Call) else node) for node in function.decorator_list
        }
        if not decorators <= _DECORATORS_KEEPING_THE_RESULT:
            return None
        is_manager = not decorators.isdisjoint(_CONTEXT_MANAGERS)
        return _shared(
            self.resolve(node.value)
            for node in own_scope(function)
            if isinstance(node, ast.Yield if is_manager else ast.Return) and node.value is not None
        )

    def _visible(self, name: str, scope: ast.AST | None) -> Sequence[ast.AST]:
        while scope is not None:
            if found := self._provenance.bindings.get(scope, {}).get(name):
                return found
            scope = self._provenance.scope(scope)
        return ()

    def _bindings(self, name: ast.Name) -> Sequence[ast.AST]:
        found = self._visible(name.id, self._provenance.scope(name))
        if name.id not in self._rebound_elsewhere or any(isinstance(node, ast.arg) for node in found):
            return found
        return [
            node for node in self._context.nodes(ast.Name) if node.id == name.id and isinstance(node.ctx, ast.Store)
        ]

    def _bound(self, binding: ast.AST) -> _Value:
        match binding:
            case ast.arg(annotation=annotation) as parameter:
                function = self._provenance.scope(parameter)
                value = self._owner_of(parameter) if annotation is None else self._annotated(annotation, at=function)
                return _Client.NOTHING if value is None and _is_none_by_default(function, parameter) else value
            case ast.Name() as target:
                return self._assigned(target)
            case ast.ClassDef():
                return binding
            case _:
                return None

    def _owner_of(self, parameter: ast.arg) -> ast.ClassDef | None:
        function = self._provenance.scope(parameter)
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            return None
        owner = self._context.parents.get(function)
        positional = [*function.args.posonlyargs, *function.args.args]
        if not isinstance(owner, ast.ClassDef) or not positional or positional[0] is not parameter:
            return None
        is_static = any(unqualified_name(decorator) == "staticmethod" for decorator in function.decorator_list)
        return None if is_static else owner

    def _assigned(self, target: ast.expr) -> _Value:
        match self._context.parents.get(target):
            case ast.AnnAssign(value=value, annotation=annotation) as statement:
                found = None if value is None or self._can_be_replaced(statement) else self.resolve(value)
                stated = self._annotated(annotation) if found in {None, _Client.NOTHING} else None
                return found if stated is None else stated
            case ast.Assign(targets=targets, value=value) if target in targets:
                return self.resolve(value)
            case ast.NamedExpr(value=value):
                return self.resolve(value)
            case ast.withitem(context_expr=value):
                return self._entered(self.resolve(value))
            case _:
                return None

    def _entered(self, manager: _Value) -> _Value:
        if not isinstance(manager, ast.ClassDef):
            return manager
        for ancestor in self._lineage(manager):
            if not isinstance(ancestor, ast.ClassDef):
                return None
            if (enter := _method(ancestor, "__aenter__") or _method(ancestor, "__enter__")) is not None:
                entered = self._result(enter)
                return manager if entered is ancestor else entered
        return None

    def _field(self, owner: ast.ClassDef, name: str) -> _Value:
        for ancestor in self._lineage(owner):
            if not isinstance(ancestor, ast.ClassDef):
                return self._attribute(ancestor, name)
            if places := self._places_of_a_field(ancestor, name):
                return _shared(self._assigned(place) for place in places)
            if (method := _method(ancestor, name)) is not None:
                is_property = any(unqualified_name(decorator) in _PROPERTIES for decorator in method.decorator_list)
                return self._result(method) if is_property else None
        return None

    def _lineage(self, owner: ast.ClassDef) -> Iterator[ast.ClassDef | _Client | None]:
        pending: list[ast.ClassDef | _Client | None] = [owner]
        for _ in range(_MOST_STEPS_TO_A_CLIENT):
            if not pending:
                return
            ancestor = pending.pop(0)
            yield ancestor
            if isinstance(ancestor, ast.ClassDef):
                pending[:0] = [
                    _Client.JOB if self._qualified(base, base) in _JOB_CONTEXT_NAMES else self._local_class(base)
                    for base in ancestor.bases
                ]

    def _places_of_a_field(self, owner: ast.ClassDef, name: str) -> list[ast.expr]:
        in_methods = [node for node in self._stores(owner) if node.attr == name]
        in_the_class = [
            target
            for statement in owner.body
            if isinstance(statement, ast.Assign | ast.AnnAssign)
            for target in (statement.targets if isinstance(statement, ast.Assign) else [statement.target])
            if isinstance(target, ast.Name) and target.id == name
        ]
        return [*in_methods] or [*in_the_class]

    def _stores(self, owner: ast.ClassDef) -> tuple[ast.Attribute, ...]:
        if owner not in self._fields_set:
            self._fields_set[owner] = tuple(
                node
                for method in _methods(owner)
                for node in walk_ast(method)
                if isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Store)
                and self._is_field_of(node, owner)
            )
        return self._fields_set[owner]

    def _is_field_of(self, node: ast.Attribute, owner: ast.ClassDef) -> bool:
        return isinstance(node.value, ast.Name) and any(
            isinstance(binding, ast.arg) and self._owner_of(binding) is owner for binding in self._bindings(node.value)
        )

    def _annotated(self, annotation: ast.expr, *, at: ast.AST | None = None) -> _Value:
        classes: list[ast.ClassDef] = []
        place = annotation if at is None else at
        for member in _type_members(annotation):
            if self._qualified(member, place) in _JOB_CONTEXT_NAMES:
                return _Client.JOB
            if (owner := self._local_class(member, place)) is not None:
                classes.append(owner)
        return classes[0] if len(classes) == 1 else None

    def _local_class(self, expression: ast.expr, at: ast.AST | None = None) -> ast.ClassDef | None:
        if not isinstance(expression, ast.Name):
            return None
        binding = self._provenance.binding(expression.id, expression if at is None else at)
        return binding if isinstance(binding, ast.ClassDef) else None

    def _qualified(self, expression: ast.expr, at: ast.AST) -> str | None:
        if (root := root_name(expression)) is None:
            return None
        names: set[str | None] = set()
        for binding in self._visible(root, self._provenance.scope(at)):
            parent = self._context.parents.get(binding)
            if isinstance(binding, ast.alias):
                names.add(import_name_for_binding(expression, binding, parent))
            elif not (isinstance(parent, ast.Assign) and _is_constant(parent.value, None)):
                return None
        return names.pop() if len(names) == 1 else None


def _shared(values: Iterable[_Value]) -> _Value:
    found = [value for value in values if value is not _Client.NOTHING]
    return found[0] if found and all(value is found[0] for value in found) else None


def _options(call: ast.Call) -> dict[str | None, ast.expr]:
    return {item.arg: item.value for item in call.keywords}


def _is_constant(node: ast.expr | None, value: object) -> bool:
    return isinstance(node, ast.Constant) and node.value is value


def _waits_for_the_answer(dial: ast.Call) -> bool:
    return any(
        isinstance(request, ast.Call) and _is_constant(_options(request).get("wait_until_answered"), value=True)
        for request in (*dial.args, *(item.value for item in dial.keywords))
    )


def _is_too_short_to_repeat(seconds: float | None) -> bool:
    return seconds is not None and 0 < seconds < _SHORTEST_REPEATED_TIMEOUT_SECONDS


def _is_none_by_default(function: ast.AST | None, parameter: ast.arg) -> bool:
    if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    arguments = function.args
    defaults = [
        *zip(reversed([*arguments.posonlyargs, *arguments.args]), reversed(arguments.defaults), strict=False),
        *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
    ]
    return any(owner is parameter and _is_constant(default, None) for owner, default in defaults)


def _methods(owner: ast.ClassDef) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [statement for statement in owner.body if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef)]


def _method(owner: ast.ClassDef, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    return next((method for method in _methods(owner) if method.name == name), None)


def _is_livekit_cloud(url: str) -> bool:
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return False
    return host.endswith(".livekit.cloud") or (host.startswith("cloud-api.") and host.endswith(".livekit.io"))


def _type_members(annotation: ast.expr) -> Iterator[ast.expr]:
    pending = [annotation]
    while pending:
        match pending.pop():
            case ast.Constant(value=str() as text):
                with contextlib.suppress(SyntaxError, ValueError, MemoryError, RecursionError):
                    pending.append(ast.parse(text, mode="eval").body)
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                pending.extend((right, left))
            case ast.Subscript(value=wrapper, slice=ast.Tuple(elts=members)) if unqualified_name(wrapper) == "Union":
                pending.extend(reversed(members))
            case ast.Subscript(value=wrapper, slice=inner) if unqualified_name(wrapper) in _TRANSPARENT_TYPES:
                pending.append(inner.elts[0] if isinstance(inner, ast.Tuple) and inner.elts else inner)
            case ast.Name() | ast.Attribute() as member:
                yield member
            case _:
                pass
