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
_UNREPORTED_BY_RUFF = frozenset(
    {
        "httpx.stream",
        "shutil.copy",
        "shutil.copy2",
        "shutil.copyfile",
        "shutil.copytree",
        "shutil.make_archive",
        "shutil.move",
        "shutil.rmtree",
        "urllib.request.urlretrieve",
    }
)
_BLOCKING = _UNREPORTED_BY_RUFF | {
    "os.system",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.getoutput",
    "subprocess.getstatusoutput",
    "subprocess.run",
    "time.sleep",
    "urllib.request.urlopen",
    *(f"{module}.{verb}" for module in ("httpx", "requests") for verb in _VERBS),
}
_PATH_METHODS = frozenset({"open", "read_bytes", "read_text", "write_bytes", "write_text"})
_OVERRIDE = frozenset({"typing.override", "typing_extensions.override"})
_LOOP_OWNERS = frozenset(
    {"anyio.run", "asyncclick.command", "asyncclick.group", "asyncio.Runner", "asyncio.run", "uvloop.run"}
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
_LIFECYCLE_DECORATORS = frozenset({"asynccontextmanager", "lifespan", "on_event"})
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
            "While a file read, subprocess, HTTP request or sleep runs on the event loop, every other request of the "
            "process waits. Ruff reports a blocking call written directly in `async def`, but not the same call one "
            "function away."
        ),
        remediation=(
            "Await `asyncio.to_thread(helper, ...)`, use an async client, or read the file once at startup and keep "
            "the value. Check that a helper that writes shared state may run in a thread."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Blocking calls: `time.sleep`, the waiting `subprocess` functions, `os.system`, module-level `requests` and `httpx` functions, `urllib.request.urlopen` and `urlretrieve`, the copying, moving and deleting functions of `shutil`, the builtin `open`, and reading, writing or opening a pathlib path. A path counts only when its annotation, constructor or derivation from another path is visible in the file.",
            "Follows calls to functions and `self` or `cls` methods of the same file, and to functions imported from a local module that block directly or through functions of their own file. It reports one call for each function that blocks; other calls appear once that one is fixed.",
            "A blocking call written directly in `async def` belongs to Ruff's ASYNC rules. This rule adds the forms they miss: derived paths such as `(self._root / name).read_text()`, `shutil` functions, `urlretrieve` and `httpx.stream`.",
            "Abstains for generators, functions with any decorator other than staticmethod, classmethod or override (a cache reads once), methods that a class in the same file overrides or that are assigned, names bound more than once, and functions passed by reference. An override in another file is not seen.",
            "Skips tests, generated files, lifespans and startup or shutdown hooks (by decorator, `add_event_handler` or `on_startup.append`), functions that only those await, and files that run their own loop through asyncio.run, asyncio.Runner, run_until_complete, anyio.run, uvloop.run or an asyncclick command.",
            "Does not see an entry point in another file, a loop in its own thread, or a guard that reads once. Reads of `/proc` and `os.devnull` count. Methods called on another object or on a class, inherited methods, constructors and calls through a second module are not followed.",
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
        return "run_until_complete" in self.calls_by_name or any(
            self.names.imported_qualified(call.func) in _LOOP_OWNERS
            for name in {owner.rpartition(".")[-1] for owner in _LOOP_OWNERS}
            for call in self.calls_by_name.get(name, ())
        )

    def direct_calls(self) -> Mapping[ast.Call, str]:
        return {
            call: f"`{primitive}` blocks the event loop here; await it through `asyncio.to_thread`."
            for call in self.calls
            if self._runs_on_loop(self.owner(call))
            and (primitive := self._primitive(call)) is not None
            and (
                primitive in _UNREPORTED_BY_RUFF
                or (
                    primitive.startswith("Path.")
                    and isinstance(call.func, ast.Attribute)
                    and not self.paths.ruff_reports(call.func.value)
                )
            )
        }

    def hidden_calls(self) -> Mapping[ast.Call, str]:
        messages: dict[ast.Call, str] = {}
        for function, blocker in self.roots.items():
            if (entry := self.first_async_call(self._calls_to(function))) is not None:
                messages.setdefault(entry.call, _helper_message(entry, blocker, self.context.path))
        reported: set[_Blocker] = set()
        for imported, calls in self._imported_calls().items():
            entry = self.first_async_call(calls)
            if entry is None or (blocker := self._imported_blocker(imported)) is None:
                continue
            if (root := replace(blocker, helpers=blocker.helpers[-1:])) not in reported:
                reported.add(root)
                messages.setdefault(entry.call, _helper_message(entry, blocker, self.context.path))
        return messages

    def first_async_call(self, calls: Sequence[ast.Call]) -> _Entry | None:
        pending = deque(_Entry(call, ()) for call in calls)
        seen: set[ast.AST] = set()
        while pending:
            entry = pending.popleft()
            owner = self.owner(entry.call)
            if self._runs_on_loop(owner):
                return entry
            if owner in seen or not isinstance(owner, ast.FunctionDef) or not _runs_when_called(owner, self.names):
                continue
            seen.add(owner)
            pending.extend(_Entry(call, (owner.name, *entry.helpers)) for call in self._calls_to(owner))
        return None

    @cached_property
    def roots(self) -> Mapping[ast.FunctionDef, _Blocker]:
        roots: dict[ast.FunctionDef, _Blocker] = {}
        for call in self.calls:
            owner = self.owner(call)
            if not isinstance(owner, ast.FunctionDef) or owner in roots:
                continue
            if (primitive := self._primitive(call)) is not None and _runs_when_called(owner, self.names):
                roots[owner] = _Blocker(self.context.path, (owner.name,), primitive)
        return roots

    def module_blockers(self) -> Mapping[str, _Blocker]:
        blockers = dict(self.roots)
        pending = deque(blockers)
        while pending:
            function = pending.popleft()
            for call in self._calls_to(function):
                owner = self.owner(call)
                if (
                    isinstance(owner, ast.FunctionDef)
                    and owner not in blockers
                    and _runs_when_called(owner, self.names)
                ):
                    blockers[owner] = replace(blocker := blockers[function], helpers=(owner.name, *blocker.helpers))
                    pending.append(owner)
        return {
            name: blockers[function]
            for name, declarations in self.names.inventory.bindings.get(self.context.tree, {}).items()
            for function in declarations
            if len(declarations) == 1 and isinstance(function, ast.FunctionDef) and function in blockers
        }

    def owner(self, call: ast.AST) -> ast.AST | None:
        scope = self.names.inventory.scope(call)
        while isinstance(scope, _COMPREHENSIONS):
            scope = self.names.inventory.scope(scope)
        return scope

    def _runs_on_loop(self, owner: ast.AST | None) -> bool:
        return isinstance(owner, ast.AsyncFunctionDef) and not self._starts_or_stops(owner, frozenset())

    def _starts_or_stops(self, function: ast.AST | None, seen: frozenset[ast.AST]) -> bool:
        if not isinstance(function, ast.AsyncFunctionDef) or function in seen:
            return False
        if any(
            terminal_name(decorator.func if isinstance(decorator, ast.Call) else decorator) in _LIFECYCLE_DECORATORS
            for decorator in function.decorator_list
        ):
            return True
        references = [
            node for node in self.context.nodes(ast.Name, ast.Attribute) if terminal_name(node) == function.name
        ]
        return bool(references) and all(
            self._starts_or_stops_through(reference, seen | {function}) for reference in references
        )

    def _starts_or_stops_through(self, reference: ast.expr, seen: frozenset[ast.AST]) -> bool:
        match self.context.parents.get(reference):
            case ast.Call(func=called) as call if called is reference:
                starts_background_task = not isinstance(self.context.parents.get(call), ast.Await)
                return not starts_background_task and self._starts_or_stops(self.owner(call), seen)
            case (
                ast.Call(func=ast.Attribute(attr="add_event_handler"))
                | ast.Call(
                    func=ast.Attribute(
                        value=ast.Attribute(attr="on_startup" | "on_shutdown" | "on_cleanup"), attr="append"
                    )
                )
            ):
                return True
            case _:
                return False

    def _primitive(self, call: ast.Call) -> str | None:
        match call.func:
            case ast.Name(id="open") as function if self.names.builtin(function):
                return "open"
            case ast.Attribute(value=receiver, attr=name) if name in _PATH_METHODS and self.paths.is_path(receiver):
                return f"Path.{name}"
            case function:
                qualified = self.names.imported_qualified(function)
                return qualified if qualified in _BLOCKING else None

    def _calls_to(self, function: ast.FunctionDef) -> list[ast.Call]:
        return [call for call in self.calls_by_name.get(function.name, ()) if self._target(call.func) is function]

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
        if any(node.attr == name and isinstance(node.ctx, ast.Store) for node in self.context.nodes(ast.Attribute)):
            return True
        pending = [owner]
        seen: set[ast.ClassDef] = set()
        while pending:
            base = pending.pop()
            seen.add(base)
            for child in self.context.nodes(ast.ClassDef):
                if child not in seen and any(terminal_name(item) == base.name for item in child.bases):
                    if name in self.names.inventory.bindings.get(child, {}):
                        return True
                    pending.append(child)
        return False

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
