import ast
from functools import cached_property
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import has_own_yield
from sarj_python_lint.rules._ast_names import dotted_name, enclosing_scope, is_main_guard, root_node, terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules._store_writes import own_nodes


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_PATH: Final = "app/prompts.py"
_CLASS: Final = """\
import asyncio
from pathlib import Path


class Prompts:
    def __init__(self, root: Path) -> None:
        self._root = root

    async def text(self, name: str) -> str:
        return {call}

    def _read(self, name: str) -> str:
        return (self._root / f"{{name}}.md").read_text(encoding="utf-8")
"""
_HIDDEN: Final = _CLASS.format(call="self._read(name)")
_THREAD: Final = _CLASS.format(call="await asyncio.to_thread(self._read, name)")
_JOINED: Final = """\
from pathlib import Path


async def save(folder: Path, name: str, text: str) -> None:
    (folder / name).write_text(text, encoding="utf-8")
"""
_PACKAGED: Final = """\
from functools import cache
from importlib.resources import files


async def is_known(word: str) -> bool:
    return word in _words()


@cache
def _words() -> frozenset[str]:
    return frozenset(files("app").joinpath("words.txt").read_text(encoding="utf-8").splitlines())
"""

_MAX_DEPTH: Final = 3
_HTTP_VERBS: Final = frozenset({"delete", "get", "head", "options", "patch", "post", "put", "request"})
_SUBPROCESS_CALLS: Final = frozenset(
    {"Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput", "run"}
)
_BLOCKING_CALLS: Final = frozenset(
    {"builtins.open", "io.open", "os.system", "time.sleep", "urllib.request.urlopen"}
    | {f"subprocess.{name}" for name in _SUBPROCESS_CALLS}
    | {"shutil.copyfile", "shutil.copytree", "shutil.move", "shutil.rmtree", "torch.load", "torch.save"}
    | {f"{module}.{verb}" for module in ("httpx", "requests") for verb in _HTTP_VERBS}
)
_HTTP_CLIENTS: Final = frozenset({"httpx.Client", "requests.Session", "requests.session"})
_PATH_CALLS: Final = frozenset({"open", "read_bytes", "read_text", "write_bytes", "write_text"})
_RESOLVING: Final = frozenset({"absolute", "expanduser", "resolve"})
_PATH_SOURCES: Final = frozenset({"importlib.resources.files", "pathlib.Path", "pathlib.Path.cwd", "pathlib.Path.home"})
_PATH_DERIVATIONS: Final = frozenset(
    {"absolute", "expanduser", "joinpath", "relative_to", "resolve", "with_name", "with_stem", "with_suffix"}
)
_PATH_LISTINGS: Final = frozenset({"glob", "iterdir", "rglob"})
_ANNOTATION_WRAPPERS: Final = frozenset(
    {f"{module}.{name}" for module in ("typing", "typing_extensions") for name in ("Annotated", "Final", "Optional")}
)
_TRANSPARENT_DECORATORS: Final = frozenset({"classmethod", "final", "override", "staticmethod"})
_LOOP_RUNNERS: Final = frozenset({"anyio.run", "asyncio.Runner", "asyncio.run", "uvloop.run"})
_SERVED_APPS: Final = frozenset({"fastapi.FastAPI", "starlette.applications.Starlette"})
_ONCE_HOOKS: Final = frozenset({"lifespan", "on_shutdown", "on_startup"})
_ONCE_NAMES: Final = frozenset({"main", "on_shutdown", "on_startup", "shutdown", "startup"})
_SCRIPT_DIRECTORIES: Final = frozenset({"bin", "scripts"})
_COMPREHENSIONS: Final = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class _Search(NamedTuple):
    helper: ast.FunctionDef
    depth: int


class _Field(NamedTuple):
    owner: ast.ClassDef
    name: str


class _Finding(NamedTuple):
    call: ast.Call
    message: str


class _Blocking(NamedTuple):
    line: int
    name: str


class _HelperCall(NamedTuple):
    helper: ast.FunctionDef
    blocking: _Blocking


@final
class NoBlockingCallInAsync(Rule):
    id = "no-blocking-call-in-async"
    code = "SARJ825"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Move a helper that reads files, runs a process or waits off the event loop.",
        rationale=(
            "An `async def` that calls a plain function which reads a file, runs a process or sleeps stops every "
            "other request on the event loop until that function returns. Ruff's ASYNC rules report a blocking call "
            "that is written in the async function itself, but not one inside a helper or on a joined path."
        ),
        remediation=(
            "Move the blocking part into `await asyncio.to_thread(...)` and keep changes to shared state on the event "
            "loop. When a module-level helper only reads a packaged file that never changes, `@cache` on the helper "
            "also works: it reads the file once."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Follows calls to functions of the same file and to methods through `self`, `cls` or the class name, "
                "also inherited from a class of the same file, up to three calls deep. Imported helpers, properties, "
                "generators, aliases such as `read = self._read` and helpers with a decorator other than "
                "`staticmethod`, `classmethod`, `override` and `final` are not read. A method that a subclass "
                "overrides is read as written in the class that calls it."
            ),
            (
                "Blocking calls are `open`, `read_text`, `read_bytes`, `write_text`, `write_bytes` and `open` on a "
                "path, `subprocess` functions, `os.system`, `time.sleep`, `urlopen`, `shutil` copies, moves and "
                "`rmtree`, `torch.load`, `torch.save` and the request functions of `httpx`, `requests` and their "
                "synchronous clients. Directory listings, `stat`, database drivers and slow computations are not "
                "reported."
            ),
            (
                "A value is a path when the file shows it: an annotation, `Path(...)`, `importlib.resources.files`, a "
                "join with `/` or a field set from one of these. In the async function itself only path calls that "
                "Ruff's ASYNC230 and ASYNC240 do not see are reported."
            ),
            (
                "Stays silent in tests, generated files and `scripts` and `bin` folders, and in files with a "
                "`__main__` guard or a call to `asyncio.run` unless they build a `FastAPI` or `Starlette` app. Also "
                "for functions named `main`, `startup`, `shutdown` or with `lifespan` in the name, startup and "
                "shutdown hooks of the app, private functions awaited only from those, and a call whose result fills "
                "the field or module-level cache that an earlier condition looked at."
            ),
            (
                "Still reports a read that runs once behind another shape: a separate flag, `try` with "
                "`except KeyError`, `while`, `match` or a generator expression inside `any(...)`."
            ),
            (
                "A helper in a thread no longer runs in one piece with the rest of the loop: another task can run "
                "between its steps. Keep changes to shared state on the loop and move only the file work."
            ),
            "Does not know whether a read is small or a function runs only once; a suppression can say so.",
        ),
        examples={
            "helper-reads-file": RuleExample(
                title="A helper reads a file on the event loop",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _HIDDEN},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "helper-in-thread": RuleExample(
                title="The helper runs in a thread",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _THREAD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "joined-path": RuleExample(
                title="A joined path is written on the event loop",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _JOINED},
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
            "cached-packaged-file": RuleExample(
                title="A packaged file is read once",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _PACKAGED},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "async" not in context.symbol_source
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        calls = _BlockingCalls(context)
        if calls.is_script:
            return []
        diagnostics: list[Diagnostic] = []
        for function in context.nodes(ast.AsyncFunctionDef):
            found = [
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=message,
                )
                for call, message in calls.findings(function)
                if not context.suppressions.is_suppressed(call.lineno, self.code)
            ]
            if found and not calls.runs_once(function):
                diagnostics.extend(found)
        return diagnostics


@final
class _BlockingCalls:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._inventory = context.binding_inventory
        self._blocking: dict[_Search, _Blocking | None] = {}
        self._fields: dict[_Field, bool] = {}

    @cached_property
    def is_script(self) -> bool:
        path = self._context.path
        tree = self._context.tree
        called = {self._qualified(call.func) for call in self._context.nodes(ast.Call)}
        return (
            path.name == "__main__.py"
            or not _SCRIPT_DIRECTORIES.isdisjoint(path.parts)
            or (
                called.isdisjoint(_SERVED_APPS)
                and (
                    not called.isdisjoint(_LOOP_RUNNERS)
                    or (
                        tree is not None
                        and any(isinstance(node, ast.If) and is_main_guard(node.test) for node in tree.body)
                    )
                )
            )
        )

    def runs_once(self, function: ast.AsyncFunctionDef, seen: frozenset[ast.AsyncFunctionDef] = frozenset()) -> bool:
        name = function.name.strip("_")
        if name in _ONCE_NAMES or "lifespan" in name or function.name in self._hooks or _is_event_hook(function):
            return True
        if function in seen or not function.name.startswith("_") or function.name.endswith("__"):
            return False
        callers = [self._awaiting_function(reference) for reference in self._references(function.name)]
        return bool(callers) and all(
            caller is not None and self.runs_once(caller, seen | {function}) for caller in callers
        )

    def findings(self, function: ast.AsyncFunctionDef) -> Iterator[_Finding]:
        reported: set[ast.FunctionDef] = set()
        for call in self._loop_calls(function):
            if (name := self._unseen_path_call(call)) is not None:
                if not self._fills_cache(function, call):
                    yield _Finding(call, _path_message(function, call, name))
            elif (
                (hidden := self._helper_call(call, _MAX_DEPTH)) is not None
                and hidden.helper not in reported
                and not self._fills_cache(function, call)
            ):
                reported.add(hidden.helper)
                yield _Finding(call, _helper_message(function, call, hidden.blocking))

    def _loop_calls(self, function: _Function) -> Iterator[ast.Call]:
        for node in _body_nodes(function):
            if isinstance(node, ast.Call) and not self._is_awaited(node):
                yield node

    def _is_awaited(self, call: ast.Call) -> bool:
        parents = self._context.parents
        match parents.get(call):
            case ast.Await():
                return True
            case ast.withitem() as item:
                return isinstance(parents.get(item), ast.AsyncWith)
            case _:
                return False

    def _fills_cache(self, function: _Function, call: ast.Call) -> bool:
        nodes = list(_body_nodes(function))
        if not (conditions := list(_earlier_conditions(nodes, call))):
            return False
        filled = self._names_filled_by(self._called_function(call))
        if any(_checked_for_none(condition) in filled for condition in conditions):
            return True
        kept = self._kept_names(nodes, call)
        return bool(kept) and any(
            isinstance(part, ast.Name | ast.Attribute) and dotted_name(part) in kept
            for condition in conditions
            for source in (condition, *self._sources_before(condition, call))
            for part in own_nodes(source)
        )

    def _names_filled_by(self, helper: _Function | None) -> set[str]:
        if not isinstance(helper, ast.FunctionDef):
            return set()
        nodes = list(_body_nodes(helper))
        return {
            name
            for call in self._loop_calls(helper)
            if self._blocking_name(call) is not None or self._helper_call(call, _MAX_DEPTH - 1) is not None
            for name in self._kept_names(nodes, call)
        }

    def _kept_names(self, nodes: Sequence[ast.AST], call: ast.Call) -> set[str]:
        kept: set[str] = set()
        followed: set[str] = set()
        pending: list[ast.expr] = [call]
        while pending:
            for target in _targets_of(nodes, pending.pop()):
                if (name := self._kept_name(target)) is not None:
                    kept.add(name)
                elif isinstance(target, ast.Name) and target.id not in followed:
                    followed.add(target.id)
                    pending.extend(self._inventory.reads.get(target.id, ()))
        return kept

    def _kept_name(self, target: ast.expr) -> str | None:
        match target:
            case (ast.Attribute() as field) | ast.Subscript(value=ast.Attribute() as field):
                return dotted_name(field)
            case ast.Name(id=name) if name in self._inventory.external_bindings:
                return name
            case ast.Subscript(value=ast.Name() as holder) if any(
                isinstance(self._inventory.scope(binding), ast.Module) for binding in self._bindings(holder)
            ):
                return holder.id
            case _:
                return None

    def _sources_before(self, condition: ast.expr, call: ast.Call) -> Iterator[ast.expr]:
        names = (part for part in own_nodes(condition) if isinstance(part, ast.Name))
        for binding in (binding for name in names for binding in self._bindings(name)):
            match self._context.parents.get(binding):
                case ast.Assign(value=value) if _is_before(value, call):
                    yield value
                case _:
                    pass

    def _helper_call(self, call: ast.Call, depth: int) -> _HelperCall | None:
        helper = self._called_function(call)
        if (
            not isinstance(helper, ast.FunctionDef)
            or not all(dotted_name(decorator) in _TRANSPARENT_DECORATORS for decorator in helper.decorator_list)
            or has_own_yield(helper)
            or (blocking := self._first_blocking(helper, depth)) is None
        ):
            return None
        return _HelperCall(helper, blocking)

    def _first_blocking(self, helper: ast.FunctionDef, depth: int) -> _Blocking | None:
        if depth == 0:
            return None
        key = _Search(helper, depth)
        if key not in self._blocking:
            self._blocking[key] = None
            self._blocking[key] = next(self._blocking_calls(helper, depth), None)
        return self._blocking[key]

    def _blocking_calls(self, helper: ast.FunctionDef, depth: int) -> Iterator[_Blocking]:
        for call in self._loop_calls(helper):
            name = self._blocking_name(call)
            hidden = self._helper_call(call, depth - 1) if name is None else None
            if (name is None and hidden is None) or self._fills_cache(helper, call):
                continue
            if name is not None:
                yield _Blocking(call.lineno, name)
            elif hidden is not None:
                yield hidden.blocking

    def _blocking_name(self, call: ast.Call) -> str | None:
        if (qualified := self._qualified(call.func)) in _BLOCKING_CALLS:
            return qualified.removeprefix("builtins.")
        match call.func:
            case ast.Attribute(value=value, attr=name) if name in _PATH_CALLS and self._is_path(value):
                return name
            case ast.Attribute(value=value, attr=name) if name in _HTTP_VERBS and self._is_http_client(value):
                return name
            case _:
                return None

    def _unseen_path_call(self, call: ast.Call) -> str | None:
        match call.func:
            case ast.Attribute(value=value, attr=name) if (
                name in _PATH_CALLS and not self._ruff_sees(value, name) and self._is_path(value)
            ):
                return name
            case _:
                return None

    def _ruff_sees(self, value: ast.expr, method: str) -> bool:
        match value:
            case ast.Call(func=ast.Attribute(value=inner, attr=name)) if name in _RESOLVING:
                return self._ruff_sees(inner, name)
            case ast.Name():
                bindings = self._bindings(value)
                return (method == "open" or len(bindings) == 1) and any(
                    self._ruff_follows(binding, method) for binding in bindings
                )
            case _:
                return self._is_path_constructor(value)

    def _ruff_follows(self, binding: ast.AST, method: str) -> bool:
        match self._context.parents.get(binding):
            case ast.arguments() if isinstance(binding, ast.arg):
                return method != "open" and self._is_path_annotation(binding.annotation)
            case ast.AnnAssign(annotation=annotation) if method != "open":
                return self._is_path_annotation(annotation)
            case ast.Assign(value=value) | ast.AnnAssign(value=ast.expr() as value) | ast.NamedExpr(value=value):
                return self._is_path_constructor(value)
            case _:
                return False

    def _is_path_constructor(self, value: ast.expr) -> bool:
        return isinstance(value, ast.Call) and self._qualified(value.func) == "pathlib.Path"

    def _is_path(self, value: ast.expr, seen: frozenset[str] = frozenset()) -> bool:
        match value:
            case ast.Call(func=callee):
                return self._returns_path(value, callee, seen)
            case ast.BinOp(op=ast.Div(), left=left, right=right):
                return self._is_path(left, seen) or (_is_text(left) and self._is_path(right, seen))
            case (
                ast.Attribute(value=owner, attr="parent")
                | ast.Subscript(value=ast.Attribute(value=owner, attr="parents"))
            ):
                return self._is_path(owner, seen)
            case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name):
                owner_class = self._enclosing_class(value)
                return owner_class is not None and self._is_path_field(owner_class, name)
            case ast.IfExp(body=body, orelse=orelse):
                return self._is_path(body, seen) and self._is_path(orelse, seen)
            case ast.BoolOp(op=ast.Or(), values=[*_, last]):
                return self._is_path(last, seen)
            case ast.NamedExpr(value=assigned):
                return self._is_path(assigned, seen)
            case ast.Name(id=name):
                return name in seen or self._binds_paths(self._bindings(value), seen | {name})
            case _:
                return False

    def _returns_path(self, call: ast.Call, callee: ast.expr, seen: frozenset[str]) -> bool:
        function = self._called_function(call)
        return (
            self._qualified(callee) in _PATH_SOURCES
            or (
                isinstance(callee, ast.Attribute)
                and callee.attr in _PATH_DERIVATIONS
                and self._is_path(callee.value, seen)
            )
            or (isinstance(function, ast.FunctionDef) and self._is_path_annotation(function.returns))
        )

    def _binds_paths(self, bindings: Sequence[ast.AST], seen: frozenset[str]) -> bool:
        return bool(bindings) and all(self._binds_path(binding, seen) for binding in bindings)

    def _binds_path(self, binding: ast.AST, seen: frozenset[str]) -> bool:
        match self._context.parents.get(binding):
            case ast.arguments() if isinstance(binding, ast.arg):
                return self._is_path_annotation(binding.annotation)
            case ast.AnnAssign(annotation=annotation, value=value):
                return self._is_path_annotation(annotation) or (value is not None and self._is_path(value, seen))
            case ast.Assign(value=value, targets=targets) if binding in targets:
                return self._is_path(value, seen)
            case ast.NamedExpr(value=value):
                return self._is_path(value, seen)
            case ast.For(target=target, iter=items) | ast.comprehension(target=target, iter=items) if target is binding:
                return self._lists_paths(items, seen)
            case _:
                return False

    def _lists_paths(self, items: ast.expr, seen: frozenset[str]) -> bool:
        match items:
            case ast.Call(func=ast.Name(id="sorted" | "list"), args=[inner, *_]):
                return self._lists_paths(inner, seen)
            case ast.Call(func=ast.Attribute(value=folder, attr=name)) if name in _PATH_LISTINGS:
                return self._is_path(folder, seen)
            case _:
                return False

    def _is_path_field(self, owner: ast.ClassDef, name: str) -> bool:
        key = _Field(owner, name)
        if key not in self._fields:
            self._fields[key] = False
            self._fields[key] = self._declares_path(owner, name) or self._assigns_paths(owner, name)
        return self._fields[key]

    def _declares_path(self, owner: ast.ClassDef, name: str) -> bool:
        for node in owner.body:
            match node:
                case ast.AnnAssign(target=ast.Name(id=target)) if target == name:
                    return self._is_path_annotation(node.annotation)
                case ast.FunctionDef() if node.name == name and node.decorator_list:
                    return self._is_path_annotation(node.returns)
                case _:
                    pass
        return False

    def _assigns_paths(self, owner: ast.ClassDef, name: str) -> bool:
        return self._binds_paths(
            [
                node
                for node in self._context.nodes(ast.Attribute)
                if node.attr == name
                and isinstance(node.ctx, ast.Store)
                and dotted_name(node) == f"self.{name}"
                and self._enclosing_class(node) is owner
            ],
            frozenset(),
        )

    def _is_path_annotation(self, annotation: ast.expr | None) -> bool:
        match annotation:
            case ast.Name() | ast.Attribute():
                return self._qualified(annotation) == "pathlib.Path"
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                return self._is_path_annotation(left) or self._is_path_annotation(right)
            case ast.Subscript(value=wrapper, slice=ast.Tuple(elts=[inner, *_]) | inner) if (
                self._qualified(wrapper) in _ANNOTATION_WRAPPERS
            ):
                return self._is_path_annotation(inner)
            case _:
                return False

    def _is_http_client(self, value: ast.expr) -> bool:
        match value:
            case ast.Call(func=callee):
                return self._qualified(callee) in _HTTP_CLIENTS
            case ast.Name():
                bindings = self._bindings(value)
                return bool(bindings) and all(self._binds_http_client(binding) for binding in bindings)
            case _:
                return False

    def _binds_http_client(self, binding: ast.AST) -> bool:
        match self._context.parents.get(binding):
            case ast.Assign(value=value) | ast.withitem(context_expr=value):
                return isinstance(value, ast.Call) and self._is_http_client(value)
            case ast.arguments() if isinstance(binding, ast.arg) and binding.annotation is not None:
                return self._qualified(binding.annotation) in _HTTP_CLIENTS
            case _:
                return False

    def _called_function(self, call: ast.Call) -> _Function | None:
        match call.func:
            case ast.Name():
                bindings = self._bindings(call.func)
                return (
                    bindings[0]
                    if len(bindings) == 1 and isinstance(bindings[0], ast.FunctionDef | ast.AsyncFunctionDef)
                    else None
                )
            case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name):
                owner = self._enclosing_class(call)
            case ast.Attribute(value=ast.Name() as receiver, attr=name):
                owner = self._class_named(receiver)
            case _:
                return None
        return self._method(owner, name, frozenset()) if owner is not None else None

    def _method(self, owner: ast.ClassDef, name: str, seen: frozenset[ast.ClassDef]) -> _Function | None:
        for node in reversed(owner.body):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
                return node
        for base in owner.bases:
            parent = self._class_named(base) if isinstance(base, ast.Name) else None
            if parent is None or parent in seen:
                continue
            if (method := self._method(parent, name, seen | {owner})) is not None:
                return method
        return None

    def _class_named(self, name: ast.Name) -> ast.ClassDef | None:
        match self._bindings(name):
            case [ast.ClassDef() as declaration]:
                return declaration
            case _:
                return None

    def _enclosing_class(self, node: ast.AST) -> ast.ClassDef | None:
        owner = enclosing_scope(self._context.parents, node, (ast.ClassDef,))
        return owner if isinstance(owner, ast.ClassDef) else None

    def _qualified(self, expression: ast.expr) -> str | None:
        if (root := root_node(expression)) is None:
            return None
        bindings = self._bindings(root)
        if not bindings:
            return f"builtins.{root.id}" if root is expression and not self._inventory.wildcard else None
        [first, *_] = bindings
        if not isinstance(first, ast.alias):
            return None
        return import_name_for_binding(expression, first, self._context.parents.get(first))

    def _bindings(self, name: ast.Name) -> Sequence[ast.AST]:
        scope = self._inventory.scope(name)
        is_own = True
        while scope is not None:
            found = self._inventory.bindings.get(scope, {}).get(name.id)
            if found and (is_own or not isinstance(scope, ast.ClassDef)):
                return found
            is_own = is_own and isinstance(scope, _COMPREHENSIONS)
            scope = self._inventory.scope(scope)
        return ()

    @cached_property
    def _hooks(self) -> frozenset[str]:
        return frozenset(
            name.id
            for keyword in self._context.nodes(ast.keyword)
            if keyword.arg in _ONCE_HOOKS
            for name in own_nodes(keyword.value)
            if isinstance(name, ast.Name)
        )

    def _references(self, name: str) -> list[ast.expr]:
        return [
            node
            for node in self._context.nodes(ast.Name, ast.Attribute)
            if isinstance(node.ctx, ast.Load) and terminal_name(node) == name
        ]

    def _awaiting_function(self, reference: ast.expr) -> ast.AsyncFunctionDef | None:
        call = self._context.parents.get(reference)
        if not isinstance(call, ast.Call) or call.func is not reference or not self._is_awaited(call):
            return None
        caller = self._inventory.scope(call)
        return caller if isinstance(caller, ast.AsyncFunctionDef) else None


def _body_nodes(function: _Function) -> Iterator[ast.AST]:
    for statement in function.body:
        if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield from own_nodes(statement)


def _targets_of(nodes: Sequence[ast.AST], value: ast.expr) -> Iterator[ast.expr]:
    for node in nodes:
        match node:
            case ast.Assign(targets=targets, value=source):
                pass
            case ast.AnnAssign(target=target, value=ast.expr() as source) | ast.NamedExpr(target=target, value=source):
                targets = [target]
            case ast.withitem(context_expr=source, optional_vars=ast.expr() as target):
                targets = [target]
            case _:
                continue
        if any(part is value for part in own_nodes(source)):
            yield from targets


def _earlier_conditions(nodes: Sequence[ast.AST], call: ast.Call) -> Iterator[ast.expr]:
    for node in nodes:
        match node:
            case ast.If(test=test) if _is_before(test, call):
                yield test
            case ast.IfExp(test=test) if _is_before(node, call):
                yield test
            case ast.BoolOp(values=[*earlier, _]) if _is_before(node, call):
                yield from earlier
            case _:
                pass


def _checked_for_none(condition: ast.expr) -> str | None:
    match condition:
        case (
            ast.Compare(left=checked, ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)])
            | ast.UnaryOp(op=ast.Not(), operand=checked)
            | checked
        ):
            return dotted_name(checked)


def _is_before(node: ast.expr, call: ast.Call) -> bool:
    return (node.lineno, node.col_offset) <= (call.lineno, call.col_offset)


def _is_text(value: ast.expr) -> bool:
    match value:
        case ast.JoinedStr() | ast.Constant(value=str()):
            return True
        case _:
            return False


def _is_event_hook(function: ast.AsyncFunctionDef) -> bool:
    for decorator in function.decorator_list:
        match decorator:
            case ast.Call(func=ast.Attribute(attr="on_event"), args=[ast.Constant(value="startup" | "shutdown"), *_]):
                return True
            case _:
                pass
    return False


def _helper_message(function: ast.AsyncFunctionDef, call: ast.Call, blocking: _Blocking) -> str:
    return (
        f"`{ast.unparse(call.func)}(...)` blocks the event loop in async `{function.name}`: it reaches "
        f"`{blocking.name}` on line {blocking.line}. Move the blocking part into `await asyncio.to_thread(...)`; "
        "keep changes to shared state on the event loop."
    )


def _path_message(function: ast.AsyncFunctionDef, call: ast.Call, name: str) -> str:
    remedy = (
        "Move the file work into `await asyncio.to_thread(...)`"
        if name == "open"
        else f"Write `await asyncio.to_thread({ast.unparse(call.func)}, ...)`"
    )
    return f"`{name}` blocks the event loop in async `{function.name}`. {remedy}."
