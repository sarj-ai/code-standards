import ast
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from functools import cached_property
import sys
from typing import TYPE_CHECKING, ClassVar, final, override
from weakref import WeakKeyDictionary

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
from sarj_python_lint.rules._ast_names import enclosing_scope, terminal_name
from sarj_python_lint.rules._pathlib_receivers import PathReceivers
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._resource_provenance import import_location
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_VERBS = ("delete", "get", "head", "options", "patch", "post", "put", "request")
_WAITING = ("call", "check_call", "check_output", "getoutput", "getstatusoutput", "run")
_FILE_OPERATIONS = ("copy", "copy2", "copyfile", "copytree", "make_archive", "move", "rmtree")
_UNREPORTED_BY_RUFF = frozenset({"urllib.request.urlretrieve", *(f"shutil.{name}" for name in _FILE_OPERATIONS)})
_BLOCKING = _UNREPORTED_BY_RUFF | {
    "httpx.stream",
    "os.system",
    "time.sleep",
    "urllib.request.urlopen",
    *(f"subprocess.{name}" for name in _WAITING),
    *(f"{module}.{verb}" for module in ("httpx", "requests") for verb in _VERBS),
}
_PATH_METHODS = frozenset({"mkdir", "open", "read_bytes", "read_text", "write_bytes", "write_text"})
_PATH_MKDIR = "Path.mkdir"
_OVERRIDE = frozenset({"typing.override", "typing_extensions.override"})
_LOOP_OWNERS = frozenset(
    {"anyio.run", "asyncclick.command", "asyncclick.group", "asyncio.Runner", "asyncio.run", "trio.run", "uvloop.run"}
)
_READS_ON_LOOP = """from pathlib import Path

def load_prompt(name: str) -> str:
    return (Path("prompts") / name).read_text()

async def show_prompt(name: str) -> str:
    return load_prompt(name)
"""
_READS_IN_THREAD = _READS_ON_LOOP.replace("from", "import asyncio\nfrom", 1).replace(
    "return load_prompt(name)", "return await asyncio.to_thread(load_prompt, name)"
)
_LIFECYCLE_DECORATORS = frozenset({"asynccontextmanager", "before_serving", "lifespan", "on_event"})
_LIFECYCLE_LISTS = frozenset({"on_cleanup", "on_shutdown", "on_startup"})
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


@dataclass(frozen=True, slots=True)
class _Blocker:
    path: Path
    helpers: tuple[str, ...]
    primitive: str


_MODULE_BLOCKERS: WeakKeyDictionary[ast.Module, Mapping[str, _Blocker]] = WeakKeyDictionary()


@dataclass(frozen=True, slots=True)
class _Imported:
    binding: ast.alias
    attributes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Entry:
    call: ast.Call
    helpers: tuple[str, ...]


@final
class NoHiddenBlockingCallInAsync(Rule):
    id = "no-hidden-blocking-call-in-async"
    code = "SARJ818"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Keep blocking calls off the event loop when a helper or an inferred path hides them.",
        rationale=(
            "Synchronous filesystem operations, subprocesses, HTTP requests and sleeps stall other tasks on the "
            "same event loop. Ruff covers direct calls it can resolve. This rule follows synchronous helpers and "
            "inferred paths."
        ),
        remediation=(
            "Await `asyncio.to_thread(helper, ...)`, use an async client, or read the file once at startup and keep "
            "the value. Check that a helper that writes shared state may run in a thread."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Blocking calls: `time.sleep`, the waiting `subprocess` functions, `os.system`, module-level `requests` and `httpx` functions, `urllib.request.urlopen` and `urlretrieve`, the copying, moving and deleting functions of `shutil`, the builtin `open`, and reading, writing, opening or calling `mkdir()` on a pathlib path. A path counts only when the file shows it: annotated `Path` or `Path | None`, constructed, or derived from such a path. A path declared `Final` without its type, or a collection annotated `list[Path]`, does not count.",
            "Follows calls to functions and `self` or `cls` methods of the same file, and to functions imported from a local module that block directly or through functions of their own file. It reports one call for each function that blocks; other calls appear once that one is fixed.",
            "A blocking call written directly in `async def` belongs to Ruff's ASYNC rules. This rule adds forms that Ruff 0.17 does not report: paths it cannot infer, such as `(self._root / name).read_text()`, `open()` on an annotated path, `shutil` functions and `urlretrieve`. `httpx.stream` counts only inside a helper. A direct read of an `Annotated[Path, ...]` parameter is not reported. An awaited call never counts.",
            "Directory creation requires evidence of a concrete `pathlib.Path`. For `mkdir()`, the rule skips deferred generator expressions because iteration can happen later or on another thread.",
            "Abstains for generators, functions with any decorator other than staticmethod, classmethod or override (a cache reads once), methods that a class in the same file overrides or that are assigned, names bound more than once, and functions passed by reference. An override in another file is not seen.",
            "Skips tests, generated files, lifespans and startup or shutdown hooks (by decorator, `add_event_handler`, `on_startup.append`, or an `on_startup=[...]` or `lifespan=` argument), functions that only those await directly, and files that run their own loop through asyncio.run, asyncio.Runner, run_until_complete, anyio.run, trio.run, uvloop.run or an asyncclick command.",
            "Does not see an entry point in another file, a loop in its own thread, or a guard that reads once. A blocking call counts even in a branch that never runs on the loop, such as a debug flag or a check for a running loop, and so do reads of `/proc` and `os.devnull`. Methods called on another object or on a class, inherited methods, constructors and calls through a second module are not followed.",
        ),
        examples={
            "helper-reads-a-file": RuleExample(
                title="An endpoint reads a file through a helper",
                outcome=ExampleOutcome.MATCH,
                files={"app/prompts.py": _READS_ON_LOOP},
                focus_path="app/prompts.py",
                expected_count=1,
                public=True,
            ),
            "helper-in-a-thread": RuleExample(
                title="The helper runs in a thread",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/prompts.py": _READS_IN_THREAD},
                focus_path="app/prompts.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "async def" not in context.symbol_source
            or is_test_path(context.path)
            or is_test_support_path(context.path)
            or context.generated
            or context.tree is None
        ):
            return []
        module = _Module(context)
        if module.owns_loop:
            return []
        return [
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                message=message,
                severity=Severity.WARNING,
            )
            for call, message in (*module.direct_calls().items(), *module.hidden_calls().items())
        ]


def _helper_message(entry: _Entry, blocker: _Blocker, path: Path) -> str:
    called = ast.unparse(entry.call.func)
    chain = "".join(f" calls `{helper}`, which" for helper in (*entry.helpers, *blocker.helpers)[1:])
    module = "" if blocker.path == path else f" in `{blocker.path.name}`"
    return (
        f"`{called}` blocks the event loop: it{chain} calls `{blocker.primitive}`{module}. "
        f"Await `asyncio.to_thread({called}, ...)` instead."
    )


@final
class _Module:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.names = RuntimeNames(context)
        self.paths = PathReceivers(context, self.names)
        self._calls_by_target: dict[str, Mapping[ast.AST | None, Sequence[ast.Call]]] = {}

    @cached_property
    def calls(self) -> list[ast.Call]:
        return sorted(self.context.nodes(ast.Call), key=lambda call: (call.lineno, call.col_offset))

    @cached_property
    def calls_by_name(self) -> Mapping[str, list[ast.Call]]:
        calls: dict[str, list[ast.Call]] = defaultdict(list)
        for call in self.calls:
            if (name := terminal_name(call.func)) is not None:
                calls[name].append(call)
        return calls

    @property
    def owns_loop(self) -> bool:
        return "run_until_complete" in self.calls_by_name or not _LOOP_OWNERS.isdisjoint(self.qualified.values())

    @cached_property
    def qualified(self) -> Mapping[ast.Call, str | None]:
        return {call: self.names.imported_qualified(call.func) for call in self.calls}

    def direct_calls(self) -> Mapping[ast.Call, str]:
        return {
            call: f"`{primitive}` blocks the event loop here; await it through `asyncio.to_thread`."
            for call in self.calls
            if (primitive := self._primitive(call)) is not None
            and self._runs_on_loop(self.owner(call))
            and (primitive in _UNREPORTED_BY_RUFF or primitive.startswith("Path."))
            and not self.paths.ruff_reports(call.func)
        }

    def hidden_calls(self) -> Mapping[ast.Call, str]:
        messages: dict[ast.Call, str] = {}
        imported_calls = [
            (blocker, calls)
            for imported, calls in self._imported_calls().items()
            if self.first_async_call(calls) is not None and (blocker := self._imported_blocker(imported)) is not None
        ]
        reported: set[_Blocker] = set()
        for mkdir, roots in zip((False, True), self.roots, strict=True):
            for function, blocker in roots.items():
                if (entry := self.first_async_call(self._calls_to(function), eager_only=mkdir)) is not None:
                    messages.setdefault(entry.call, _helper_message(entry, blocker, self.context.path))
            for blocker, calls in imported_calls:
                if (blocker.primitive == _PATH_MKDIR) is not mkdir or (
                    entry := self.first_async_call(calls, eager_only=mkdir)
                ) is None:
                    continue
                if (root := replace(blocker, helpers=blocker.helpers[-1:])) not in reported:
                    reported.add(root)
                    messages.setdefault(entry.call, _helper_message(entry, blocker, self.context.path))
        return messages

    def first_async_call(self, calls: Sequence[ast.Call], *, eager_only: bool = False) -> _Entry | None:
        pending = deque(_Entry(call, ()) for call in calls)
        seen: set[ast.AST] = set()
        while pending:
            entry = pending.popleft()
            if eager_only and self._inside_deferred_generator(entry.call):
                continue
            owner = self.owner(entry.call)
            if self._runs_on_loop(owner):
                return entry
            if owner in seen or not isinstance(owner, ast.FunctionDef) or not _runs_when_called(owner, self.names):
                continue
            seen.add(owner)
            pending.extend(_Entry(call, (owner.name, *entry.helpers)) for call in self._calls_to(owner))
        return None

    @cached_property
    def roots(self) -> tuple[Mapping[ast.FunctionDef, _Blocker], ...]:
        roots: dict[ast.FunctionDef, _Blocker] = {}
        mkdir_roots: dict[ast.FunctionDef, _Blocker] = {}
        for call in self.calls:
            if (primitive := self._primitive(call)) is None:
                continue
            if isinstance(owner := self.owner(call), ast.FunctionDef) and _runs_when_called(owner, self.names):
                group = mkdir_roots if primitive == _PATH_MKDIR else roots
                group.setdefault(owner, _Blocker(self.context.path, (owner.name,), primitive))
        return roots, {owner: blocker for owner, blocker in mkdir_roots.items() if owner not in roots}

    def module_blockers(self) -> Mapping[str, _Blocker]:
        released, mkdir = self.roots
        blockers = {**self._spread(mkdir), **self._spread(released)}
        return {
            name: blockers[function]
            for name, declarations in self.names.inventory.bindings.get(self.context.tree, {}).items()
            for function in declarations
            if len(declarations) == 1 and isinstance(function, ast.FunctionDef) and function in blockers
        }

    def _spread(self, roots: Mapping[ast.FunctionDef, _Blocker]) -> Mapping[ast.FunctionDef, _Blocker]:
        blockers = dict(roots)
        pending = deque(blockers)
        while pending:
            blocker = blockers[function := pending.popleft()]
            for call in self._calls_to(function):
                owner = self.owner(call)
                if (
                    owner in blockers
                    or not isinstance(owner, ast.FunctionDef)
                    or (blocker.primitive == _PATH_MKDIR and self._inside_deferred_generator(call))
                ):
                    continue
                if _runs_when_called(owner, self.names):
                    blockers[owner] = replace(blocker, helpers=(owner.name, *blocker.helpers))
                    pending.append(owner)
        return blockers

    def owner(self, call: ast.AST) -> ast.AST | None:
        scope = self.names.inventory.scope(call)
        while isinstance(scope, _COMPREHENSIONS):
            scope = self.names.inventory.scope(scope)
        return scope

    def _runs_on_loop(self, owner: ast.AST | None) -> bool:
        return isinstance(owner, ast.AsyncFunctionDef) and owner not in self._lifecycle

    @cached_property
    def _lifecycle(self) -> set[ast.AST | None]:
        functions = self.context.nodes(ast.AsyncFunctionDef)
        users: dict[str, list[ast.AST | None]] = {function.name: [] for function in functions}
        for node in self.context.nodes(ast.Name, ast.Attribute):
            if (name := terminal_name(node)) in users and not self._is_hook_list(node):
                users[name].append(self._user(node))
        found: set[ast.AST | None] = {
            function
            for function in functions
            for decorator in function.decorator_list
            if terminal_name(decorator.func if isinstance(decorator, ast.Call) else decorator) in _LIFECYCLE_DECORATORS
        }
        found.add(self.context.tree)
        while steps := {
            function
            for function in functions
            if function not in found and (used := users[function.name]) and found.issuperset(used)
        }:
            found |= steps
        return found

    def _is_hook_list(self, node: ast.expr) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and node.attr in _LIFECYCLE_LISTS
            and isinstance(self.context.parents.get(node), ast.Attribute)
        )

    def _user(self, reference: ast.expr) -> ast.AST | None:
        parent = self.context.parents.get(reference)
        match parent, self.context.parents.get(parent) if parent else None:
            case ast.Call(func=called) as call, ast.Await() if called is reference:
                return self.owner(call)
            case ((ast.Call(func=ast.Attribute(attr="add_event_handler")) | ast.keyword(arg="lifespan")), _):
                return self.context.tree
            case (ast.Call(func=ast.Attribute(value=ast.Attribute(attr=name), attr="append")), _) | (
                ast.List() | ast.Tuple(),
                ast.keyword(arg=str(name)),
            ) if name in _LIFECYCLE_LISTS:
                return self.context.tree
            case _:
                return None

    def _primitive(self, call: ast.Call) -> str | None:
        if isinstance(self.context.parents.get(call), ast.Await):
            return None
        match call.func:
            case ast.Name(id="open") as function if self.names.builtin(function):
                return "open"
            case ast.Attribute(value=receiver, attr=name) if name in _PATH_METHODS:
                if name == "mkdir" and self._inside_deferred_generator(call):
                    return None
                return f"Path.{name}" if self.paths.path_sources(receiver, pathlib_only=name == "mkdir") else None
            case _:
                return qualified if (qualified := self.qualified[call]) in _BLOCKING else None

    def _inside_deferred_generator(self, node: ast.AST) -> bool:
        eager_iterable = None
        while (parent := self.context.parents.get(node)) is not None:
            if isinstance(parent, ast.GeneratorExp) and parent.generators[0] is not eager_iterable:
                return True
            eager_iterable = parent if isinstance(parent, ast.comprehension) and parent.iter is node else None
            node = parent
        return False

    def _calls_to(self, function: ast.FunctionDef) -> Sequence[ast.Call]:
        if (name := function.name) not in self._calls_by_target:
            targets: dict[ast.AST | None, list[ast.Call]] = defaultdict(list)
            for call in self.calls_by_name.get(name, ()):
                targets[self._target(call.func)].append(call)
            self._calls_by_target[name] = targets
        return self._calls_by_target[name].get(function, ())

    def _target(self, called: ast.expr) -> ast.AST | None:
        match called:
            case ast.Name():
                declarations = self.names.declarations(called)
            case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name):
                owner = enclosing_scope(self.context.parents, called, (ast.ClassDef,))
                if not isinstance(owner, ast.ClassDef) or self._replaced(owner, name):
                    return None
                declarations = self.names.inventory.bindings.get(owner, {}).get(name, ())
            case _:
                return None
        return declarations[0] if len(declarations) == 1 else None

    def _replaced(self, owner: ast.ClassDef, name: str) -> bool:
        if name in self._assigned_attributes:
            return True
        pending = [owner]
        seen: set[ast.ClassDef] = set()
        while pending:
            base = pending.pop()
            seen.add(base)
            for child in self._subclasses.get(base.name, ()):
                if child not in seen:
                    if name in self.names.inventory.bindings.get(child, {}):
                        return True
                    pending.append(child)
        return False

    @cached_property
    def _subclasses(self) -> Mapping[str | None, Sequence[ast.ClassDef]]:
        subclasses: dict[str | None, list[ast.ClassDef]] = defaultdict(list)
        for child in self.context.nodes(ast.ClassDef):
            for base in child.bases:
                subclasses[terminal_name(base)].append(child)
        return subclasses

    @cached_property
    def _assigned_attributes(self) -> frozenset[str]:
        return frozenset(node.attr for node in self.context.nodes(ast.Attribute) if isinstance(node.ctx, ast.Store))

    def _imported_calls(self) -> Mapping[_Imported, list[ast.Call]]:
        calls: dict[_Imported, list[ast.Call]] = defaultdict(list)
        for call in self.calls:
            match call.func:
                case ast.Name() as root:
                    attributes = ()
                case ast.Attribute(value=ast.Name() as root, attr=name):
                    attributes = (name,)
                case _:
                    continue
            match self.names.declarations(root):
                case [ast.alias() as binding] if not self._skips_import(imported := _Imported(binding, attributes)):
                    calls[imported].append(call)
                case _:
                    pass
        return calls

    def _skips_import(self, imported: _Imported) -> bool:
        match self.context.parents.get(imported.binding):
            case ast.ImportFrom(module=str(module), level=0):
                pass
            case ast.ImportFrom():
                module = ""
            case _:
                module = imported.binding.name
        names_class = (imported.binding.name, *imported.attributes)[-1][:1].isupper()
        return names_class or module.partition(".")[0] in sys.stdlib_module_names

    def _imported_blocker(self, imported: _Imported) -> _Blocker | None:
        from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- avoid the registry and analysis-session import cycle.

        if (location := import_location(self.context, imported.binding, imported.attributes)) is None:
            return None
        path, name = location
        if (source := self.context.session.local_source.read_module(path)) is None:
            return None
        if source.tree not in _MODULE_BLOCKERS:
            owner = PythonFileContext(path, source.source, self.context.session)
            owner.tree = source.tree
            _MODULE_BLOCKERS[source.tree] = _Module(owner).module_blockers()
        return _MODULE_BLOCKERS[source.tree].get(name)


def _runs_when_called(function: ast.FunctionDef, names: RuntimeNames) -> bool:
    return not has_own_yield(function) and all(
        (isinstance(decorator, ast.Name) and decorator.id in {"classmethod", "staticmethod"})
        or names.imported_qualified(decorator) in _OVERRIDE
        for decorator in function.decorator_list
    )
