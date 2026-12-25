import ast
import builtins
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from io import StringIO
from itertools import accumulate
import keyword
from pathlib import Path
import re
import tokenize

from sarj_rule_contracts.files import fix_file

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint._source import python_source_encoding
from sarj_python_lint._store_receivers import Bindings, Imports, Modules, ReceiverTypes, Scope, StoreClass, lineage
from sarj_python_lint.rules._ast_names import expression_root, terminal_name
from sarj_python_lint.rules.store_method_repeats_entity import StoreMethodRepeatsEntity, renamed_method


_PLAIN_BASES = frozenset({"ABC", "Generic", "object"})
_PLAIN_CLASS_DECORATORS = frozenset({"dataclass", "final", "runtime_checkable"})
_PLAIN_DECORATORS = frozenset({"abstractmethod", "classmethod", "final", "override", "staticmethod"})
_RESERVED_NAMES = frozenset(dir(builtins)) | {"mro", "register"}
_ESCAPE = re.compile(r"\\[A-Za-z\\]")
_WORD = re.compile(r"\w+")
_HYPHENATED = re.compile(r"\w+(?:-\w+)+")


@dataclass(frozen=True, slots=True)
class MethodRename:
    old: str
    new: str
    owners: tuple[str, ...]
    places: int
    files: int


@dataclass(frozen=True, slots=True)
class SkippedRename:
    old: str
    reason: str


@dataclass(frozen=True, slots=True)
class RenamePlan:
    renames: tuple[MethodRename, ...]
    skipped: tuple[SkippedRename, ...]
    sources: Mapping[Path, str]


@dataclass(frozen=True, slots=True)
class _Read:
    path: Path
    value: ast.expr
    scope: Scope


@dataclass(slots=True)
class _Project:
    sources: Mapping[Path, str]
    modules: Modules
    bindings: Bindings
    words: Counter[str]
    hyphenated: frozenset[str]
    classes: list[StoreClass] = field(default_factory=list)
    reported: defaultdict[str, dict[str, str]] = field(default_factory=lambda: defaultdict(dict))
    places: Counter[str] = field(default_factory=Counter)
    own_reads: defaultdict[str, list[StoreClass | None]] = field(default_factory=lambda: defaultdict(list))
    reads: defaultdict[str, list[_Read]] = field(default_factory=lambda: defaultdict(list))
    suppressed: set[str] = field(default_factory=set)


def plan_renames(
    sources: Mapping[Path, str], *, methods: Collection[str] = (), chosen: Mapping[str, str] | None = None
) -> RenamePlan:
    chosen = chosen or {}
    methods = {*methods, *chosen}
    if invalid := sorted(name for name in chosen.values() if not _is_public_name(name)):
        msg = f"not a public method name: {', '.join(invalid)}"
        raise ValueError(msg)
    if not sources:
        msg = "no Python files to read"
        raise ValueError(msg)
    project = _read_project(sources)
    if unknown := sorted(set(methods) - project.reported.keys()):
        msg = f"no reported store method is named {', '.join(unknown)}"
        raise ValueError(msg)
    renames: list[MethodRename] = []
    skipped: list[SkippedRename] = []
    updated: dict[Path, str] = {}
    for old, owners in sorted(project.reported.items()):
        if methods and old not in methods:
            continue
        if (reason := _blocker(project, old, owners, chosen)) is not None:
            skipped.append(SkippedRename(old, reason))
            continue
        new, *_ = [chosen[old]] if old in chosen else owners.values()
        touched = _files_naming(sources, old)
        kept = sum(len(_Text(sources[path]).local_functions(old)) for path in touched)
        updated |= {path: _renamed(updated.get(path, sources[path]), old=old, new=new) for path in touched}
        renames.append(MethodRename(old, new, tuple(sorted(owners)), project.words[old] - kept, len(touched)))
    for path, source in updated.items():
        ast.parse(source, filename=str(path))
    return RenamePlan(tuple(renames), tuple(skipped), updated)


def read_tree(paths: Iterable[Path]) -> dict[Path, str]:
    return {path: (raw := path.read_bytes()).decode(python_source_encoding(raw)) for path in paths}


def apply_renames(sources: Mapping[Path, str], plan: RenamePlan) -> None:
    attempted: list[Path] = []
    try:
        for path, updated in plan.sources.items():
            attempted.append(path)
            _replace(path, expected=sources[path], updated=updated)
    except BaseException:
        for path in attempted:
            if read_tree([path])[path] == plan.sources[path]:
                _replace(path, expected=plan.sources[path], updated=sources[path])
        raise


def _replace(path: Path, *, expected: str, updated: str) -> None:
    def transform(current: str) -> str:
        if current != expected:
            msg = f"{path} changed while renames were applied"
            raise ValueError(msg)
        return updated

    fix_file(path, transform, source_encoding=python_source_encoding)


def _files_naming(sources: Mapping[Path, str], name: str) -> list[Path]:
    word = _exactly(name)
    return [path for path, source in sources.items() if word.search(source)]


def _renamed(source: str, *, old: str, new: str) -> str:
    kept = _Text(source).local_functions(old)
    return _exactly(old).sub(lambda match: old if match.start() in kept else new, source)


def _exactly(name: str) -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(name)}\b")


class _Text:
    def __init__(self, source: str) -> None:
        self.source = source
        self._lines = StringIO(source, newline="").readlines()
        self._starts = (0, *accumulate(map(len, self._lines)))

    def prose_naming(self, name: str) -> set[int]:
        found = set[int]() if self.local_functions(name) else self._comments_naming(name)
        for owner in ast.walk(ast.parse(self.source)):
            if isinstance(owner, ast.ClassDef) and name in (methods := _functions(owner.body)):
                for text in filter(None, map(_docstring, methods.values())):
                    found |= self._matches(name, text)
        return found

    def local_functions(self, name: str) -> set[int]:
        found: set[int] = set()
        for owner in ast.walk(ast.parse(self.source)):
            if isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef):
                for item in owner.body:
                    if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef) and item.name == name:
                        found.update(sorted(self._matches(name, item))[:1])
        return found

    def _comments_naming(self, name: str) -> set[int]:
        comments = (
            token
            for token in tokenize.generate_tokens(StringIO(self.source, newline="").readline)
            if token.type == tokenize.COMMENT
        )
        return {
            self._starts[token.start[0] - 1] + token.start[1] + match.start()
            for token in comments
            for match in _exactly(name).finditer(token.string)
        }

    def _matches(self, name: str, node: ast.stmt | ast.expr) -> set[int]:
        start = self._offset(node.lineno, node.col_offset)
        end = self._offset(node.end_lineno or node.lineno, node.end_col_offset or node.col_offset)
        return {match.start() for match in _exactly(name).finditer(self.source, start, end)}

    def _offset(self, line: int, column: int) -> int:
        return self._starts[line - 1] + len(self._lines[line - 1].encode()[:column].decode())


def _functions(body: Iterable[ast.stmt]) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {item.name: item for item in body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)}


def _docstring(method: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.Constant | None:
    match method.body[0]:
        case ast.Expr(value=ast.Constant(value=str()) as text):
            return text
        case _:
            return None


def _read_project(sources: Mapping[Path, str]) -> _Project:
    project = _Project(
        sources=sources,
        modules=Modules(sources),
        bindings=Bindings(),
        words=_count_words(sources.values()) | _count_words(_ESCAPE.sub("  ", source) for source in sources.values()),
        hyphenated=frozenset(match.group() for source in sources.values() for match in _HYPHENATED.finditer(source)),
    )
    for path, source in sources.items():
        _FileFacts(path, source, project).collect()
    by_name: defaultdict[str, list[StoreClass]] = defaultdict(list)
    for owner in project.classes:
        by_name[owner.name].append(owner)
    for owner in project.classes:
        for base in owner.bases:
            owner.parents.extend(by_name[base])
            owner.opaque |= len(by_name[base]) != 1
    return project


def _count_words(sources: Iterable[str]) -> Counter[str]:
    return Counter(match.group() for source in sources for match in _WORD.finditer(source))


class _FileFacts:
    def __init__(self, path: Path, source: str, project: _Project) -> None:
        self._path = path
        self._context = PythonFileContext(path, source)
        self._tree = ast.parse(source, filename=str(path))
        self._project = project
        self._imports = Imports(path, self._tree, project.modules)
        self._reported = frozenset(finding.line for finding in StoreMethodRepeatsEntity().check(path, source))

    def collect(self) -> None:
        scope = Scope(self._imports)
        for name in self._imports.library:
            self._project.bindings.add_import(name, scope)
        self._visit(self._tree, scope, None)

    def _visit(self, node: ast.AST, scope: Scope, class_body: StoreClass | None) -> None:
        for child in ast.iter_child_nodes(node):
            self._project.bindings.collect(child, scope, class_body)
            match child:
                case ast.ClassDef():
                    self._visit(child, scope, self._collect_class(child))
                case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
                    self._visit(child, self._project.bindings.enter_function(child, scope, class_body), None)
                case ast.Attribute(attr=name, value=value):
                    self._collect_read(name, value, scope)
                    self._visit(child, scope, class_body)
                case _:
                    self._visit(child, scope, class_body)

    def _collect_read(self, name: str, value: ast.expr, scope: Scope) -> None:
        self._project.places[name] += 1
        match value:
            case ast.Name(id="self" | "cls") | ast.Call(func=ast.Name(id="super")):
                self._project.own_reads[name].append(scope.owner)
            case _:
                self._project.reads[name].append(_Read(self._path, value, scope))

    def _collect_class(self, node: ast.ClassDef) -> StoreClass:
        methods = [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]
        bases = [base.value if isinstance(base, ast.Subscript) else base for base in node.bases]
        decorators_by_method: defaultdict[str, list[ast.expr]] = defaultdict(list)
        for method in methods:
            decorators_by_method[method.name].extend(method.decorator_list)
        decorators = [item.func if isinstance(item, ast.Call) else item for item in node.decorator_list]
        owner = StoreClass(
            node.name,
            tuple(self._base_names(bases)),
            opaque=bool(node.keywords)
            or any(method.name == "__getattr__" for method in methods)
            or any(terminal_name(item) not in _PLAIN_CLASS_DECORATORS for item in decorators)
            or any(self._is_external(base) for base in bases),
            decorators=decorators_by_method,
        )
        self._project.classes.append(owner)
        for method in methods:
            self._project.places[method.name] += 1
            if self._context.suppressions.is_suppressed(method.lineno, StoreMethodRepeatsEntity.code):
                self._project.suppressed.add(method.name)
            if method.lineno in self._reported and (new := renamed_method(node.name, method.name)) is not None:
                self._project.reported[method.name][f"{node.name}.{method.name}"] = new
        return owner

    def _base_names(self, bases: Iterable[ast.expr]) -> Iterator[str]:
        for base in bases:
            name = terminal_name(base)
            resolved = "" if name is None else self._imports.original(name)
            if resolved not in _PLAIN_BASES:
                yield resolved

    def _is_external(self, base: ast.expr) -> bool:
        name = terminal_name(base) or ""
        return expression_root(base) in self._imports.library and self._imports.original(name) not in _PLAIN_BASES


def _blocker(project: _Project, old: str, owners: Mapping[str, str], chosen: Mapping[str, str]) -> str | None:
    picked = chosen.get(old)
    new, *others = {picked} if picked is not None else set(owners.values())
    if others:
        return "its owners need different names"
    if any(renamed_method(owner.split(".")[0], new) is not None for owner in owners):
        return f"`{new}` would still repeat the entity"
    if old in project.suppressed:
        return "a suppression keeps this name"
    if old in chosen.values():
        return "another method would take this name"
    if picked is None and (reason := _proposal_blocker(project, old, new=new, chosen=chosen)) is not None:
        return reason
    if _is_used_otherwise(project, old):
        return "it is also used as something other than a method, or named in a string"
    if not (project.reads[old] or project.own_reads[old]):
        return "nothing in the tree calls it"
    taken = {new, *(other for other, name in chosen.items() if other != old and name == new)}
    if holder := _holder(project, old, taken):
        return f"`{holder}` already has or would get the new name"
    return _family_blocker(project, old)


def _proposal_blocker(project: _Project, old: str, *, new: str, chosen: Mapping[str, str]) -> str | None:
    if new in _RESERVED_NAMES or keyword.iskeyword(new) or keyword.issoftkeyword(new):
        return f"`{new}` is a Python name; choose another by hand"
    if any(old in names.values() for names in project.reported.values()):
        return "another method would take this name"
    if project.words[new] or new in chosen.values():
        return f"`{new}` already appears in the tree"
    if rivals := sorted(other for other, names in project.reported.items() if other != old and new in names.values()):
        return f"`{rivals[0]}` would also become `{new}`"
    return None


def _is_used_otherwise(project: _Project, old: str) -> bool:
    pascal = "".join(word.capitalize() for word in old.split("_"))
    spellings = {old.upper(), pascal, pascal[:1].lower() + pascal[1:]}
    if old.replace("_", "-") in project.hyphenated or any(spelling in project.words for spelling in spellings):
        return True
    texts = [_Text(project.sources[path]) for path in _files_naming(project.sources, old)]
    explained = sum(len(text.prose_naming(old)) + len(text.local_functions(old)) for text in texts)
    return project.words[old] != project.places[old] + explained


def _family_blocker(project: _Project, old: str) -> str | None:
    definers = [owner for owner in project.classes if old in owner.decorators]
    roots = [owner for owner in definers if len(lineage(owner).intersection(definers)) == 1]
    if len(roots) != 1:
        return f"unrelated classes also define it: {', '.join(sorted(root.name for root in roots))}"
    family = _family(project, roots[0])
    if any(owner is None or owner not in family for owner in project.own_reads[old]):
        return "a class outside the family reads it from itself"
    if shared := _shared_name(project, family):
        return f"more than one class is named `{shared}`"
    if stranger := _stranger(project, old, frozenset(owner.name for owner in family)):
        return f"nothing shows that {stranger} is one of its owners"
    if opaque := _first_opaque(family):
        return f"`{opaque}` has a base class or class option this tree does not settle"
    decorators = [item for owner in definers for item in owner.decorators[old]]
    return "a decorator could depend on its name" if any(map(_is_active, decorators)) else None


def _holder(project: _Project, old: str, names: Collection[str]) -> str | None:
    definers = {owner for owner in project.classes if old in owner.decorators}
    lineages = map(lineage, project.classes)
    relatives = set[StoreClass]().union(*(line for line in lineages if line & definers))
    readers = {owner for name in names for owner in project.own_reads[name]}
    holders = (each.name for each in relatives if each in readers or not each.attributes.keys().isdisjoint(names))
    return min(holders, default=None)


def _is_public_name(name: str) -> bool:
    return name.isidentifier() and not keyword.iskeyword(name) and not name.startswith("_")


def _stranger(project: _Project, old: str, owners: frozenset[str]) -> str | None:
    types = ReceiverTypes(project.classes, project.bindings)
    for read in project.reads["register"]:
        if types.is_one_of(owners, read.value, read.scope):
            return f"a class registered in {read.path}"
    for read in project.reads[old]:
        if not types.is_one_of(owners, read.value, read.scope):
            return f"`{ast.unparse(read.value)}` in {read.path}"
    return None


def _is_active(decorator: ast.expr) -> bool:
    return terminal_name(decorator) not in _PLAIN_DECORATORS


def _shared_name(project: _Project, family: Iterable[StoreClass]) -> str | None:
    names = Counter(owner.name for owner in project.classes)
    return min((owner.name for owner in family if names[owner.name] > 1), default=None)


def _family(project: _Project, root: StoreClass) -> set[StoreClass]:
    return {owner for owner in project.classes if root in lineage(owner)}


def _first_opaque(family: Iterable[StoreClass]) -> str | None:
    return min((each.name for owner in family for each in lineage(owner) if each.opaque), default=None)
