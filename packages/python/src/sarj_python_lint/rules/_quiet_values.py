import ast
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_names import terminal_name, unqualified_name
from sarj_python_lint.rules._declared_types import own_writes
from sarj_python_lint.rules._inline_proofs import builtin_instance
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Iterable

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._declared_types import ClassSite
    from sarj_python_lint.rules._plain_records import PlainRecords


_FUNCTIONS: Final = frozenset(
    {
        "datetime.date.today",
        "datetime.datetime.now",
        "time.monotonic",
        "time.monotonic_ns",
        "time.perf_counter",
        "time.perf_counter_ns",
        "time.time",
        "time.time_ns",
        "uuid.uuid1",
        "uuid.uuid4",
        "uuid.uuid6",
        "uuid.uuid7",
        "base64.b64decode",
        "base64.b64encode",
        "base64.urlsafe_b64decode",
        "base64.urlsafe_b64encode",
        "datetime.date",
        "datetime.date.fromisoformat",
        "datetime.datetime",
        "datetime.datetime.combine",
        "datetime.datetime.fromisoformat",
        "datetime.datetime.fromtimestamp",
        "datetime.datetime.strptime",
        "datetime.time",
        "datetime.timedelta",
        "decimal.Decimal",
        "fractions.Fraction",
        "html.escape",
        "html.unescape",
        "json.dumps",
        "json.loads",
        "math.ceil",
        "math.floor",
        "math.sqrt",
        "os.fspath",
        "os.getenv",
        "pathlib.Path",
        "pathlib.PurePath",
        "pathlib.PurePosixPath",
        "re.escape",
        "re.findall",
        "re.split",
        "re.sub",
        "shlex.join",
        "shlex.quote",
        "shlex.split",
        "textwrap.dedent",
        "textwrap.indent",
        "unicodedata.normalize",
        "urllib.parse.quote",
        "urllib.parse.quote_plus",
        "urllib.parse.unquote",
        "urllib.parse.urlencode",
        "urllib.parse.urljoin",
        "uuid.UUID",
        "uuid.uuid3",
        "uuid.uuid5",
    }
)
_CERTAIN_CALLS: Final = frozenset({"uuid.uuid4"})
_HOLDERS: Final = frozenset({"builtins.dict.fromkeys"})
_CERTAIN_BUILTINS: Final = frozenset({"bool", "len", "repr", "str"})
_BUILTINS: Final = _CERTAIN_BUILTINS | {
    "abs",
    "ascii",
    "bytes",
    "chr",
    "dict",
    "divmod",
    "float",
    "frozenset",
    "hex",
    "int",
    "list",
    "max",
    "min",
    "ord",
    "range",
    "reversed",
    "round",
    "set",
    "sorted",
    "sum",
    "tuple",
}
_CERTAIN_METHODS: Final[Mapping[str, frozenset[str]]] = {
    "datetime.date": frozenset({"isoformat"}),
    "datetime.datetime": frozenset({"isoformat"}),
    "datetime.timedelta": frozenset({"total_seconds"}),
    "str": frozenset({"casefold", "lower", "lstrip", "removeprefix", "removesuffix", "rstrip", "strip", "upper"}),
}
_SCALARS: Final = frozenset(
    {
        "bool",
        "datetime.date",
        "datetime.datetime",
        "datetime.timedelta",
        "decimal.Decimal",
        "float",
        "int",
        "str",
        "uuid.UUID",
    }
)
_PATHS: Final = frozenset({"pathlib.Path", "pathlib.PurePath", "pathlib.PurePosixPath"})
_PLAIN_BASES: Final = frozenset({"abc.ABC", "pydantic.BaseModel", "typing.NamedTuple", "typing.Protocol"})
_CLASS_KINDS: Final = frozenset({"dataclasses.dataclass", "typing.final", "typing.runtime_checkable"})
_MAX_BASES: Final = 4
_METHOD_KINDS: Final = frozenset({"abstractmethod", "classmethod", "final", "override", "staticmethod"})
_NATIVE: Final = frozenset(
    {
        "bytes",
        "datetime.date",
        "datetime.datetime",
        "datetime.time",
        "datetime.timedelta",
        "decimal.Decimal",
        "dict",
        "float",
        "fractions.Fraction",
        "frozenset",
        "int",
        "list",
        "pathlib.Path",
        "pathlib.PurePath",
        "pathlib.PurePosixPath",
        "range",
        "set",
        "str",
        "tuple",
        "uuid.UUID",
    }
)


@final
class QuietValues:
    def __init__(self, context: PythonFileContext, records: PlainRecords) -> None:
        self._context = context
        self._records = records
        self._types = records.types
        self._names = RuntimeNames(context)

    def is_data_call(self, call: ast.Call) -> bool:
        return self._qualified(call.func) in _FUNCTIONS

    def is_holder_call(self, call: ast.Call) -> bool:
        return self._qualified(call.func) in _HOLDERS

    def runs_no_own_code(self, node: ast.expr) -> bool:
        match node:
            case ast.Constant() | ast.Name():
                return True
            case ast.JoinedStr(values=values):
                return self._all_quiet(values)
            case ast.FormattedValue(value=value, format_spec=form):
                return (isinstance(value, ast.Name) or self._is_quiet_data(value)) and (
                    form is None or self.runs_no_own_code(form)
                )
            case ast.BinOp(left=left, right=right):
                return self._is_quiet_data(left) and self._is_quiet_data(right)
            case ast.UnaryOp(operand=operand):
                return self._is_quiet_data(operand)
            case ast.Dict(keys=keys, values=values):
                return all(
                    self._is_quiet_data(value)
                    if key is None
                    else self._is_quiet_data(key) and self.runs_no_own_code(value)
                    for key, value in zip(keys, values, strict=True)
                )
            case ast.List(elts=elements) | ast.Tuple(elts=elements):
                return self._all_quiet(elements)
            case ast.Set(elts=elements):
                return all(map(self._is_quiet_data, elements))
            case ast.Starred(value=value):
                return self._is_quiet_data(value)
            case ast.Slice(lower=lower, upper=upper, step=step):
                return all(part is None or self._is_quiet_data(part) for part in (lower, upper, step))
            case ast.Attribute(value=owner):
                return self._reads_a_field(node) and self.runs_no_own_code(owner)
            case ast.Subscript(value=owner, slice=index):
                return self._head(owner) in _NATIVE and self.runs_no_own_code(owner) and self._is_quiet_index(index)
            case ast.Call():
                return self._is_quiet_call(node)
            case _:
                return False

    def is_certain(self, node: ast.expr) -> bool:
        match node:
            case ast.Constant():
                return True
            case ast.Name(id=name):
                return self._keeps_its_value(name)
            case ast.JoinedStr(values=values) | ast.List(elts=values) | ast.Tuple(elts=values):
                return all(map(self.is_certain, values))
            case ast.FormattedValue(value=value, format_spec=None):
                return self._is_certain_scalar(value)
            case ast.Dict(keys=keys, values=values):
                return all(key is not None and self._is_certain_scalar(key) for key in keys) and all(
                    map(self.is_certain, values)
                )
            case ast.Set(elts=elements):
                return all(map(self._is_certain_scalar, elements))
            case ast.Call(func=callee):
                return self._is_certain_call(node, callee)
            case _:
                return False

    def _is_certain_call(self, call: ast.Call, callee: ast.expr) -> bool:
        arguments = _arguments(call)
        if self._qualified(callee) in _CERTAIN_CALLS:
            return not arguments
        if isinstance(callee, ast.Name) and self._names.builtin(callee):
            return callee.id in _CERTAIN_BUILTINS and all(map(self._is_certain_scalar, arguments))
        if self._names_a_new_type(call):
            return all(map(self.is_certain, arguments))
        return (
            isinstance(callee, ast.Attribute)
            and callee.attr in _CERTAIN_METHODS.get(self._head(callee.value) or "", ())
            and self._is_certain_scalar(callee.value)
            and all(map(self._is_certain_scalar, arguments))
        )

    def _is_certain_scalar(self, node: ast.expr) -> bool:
        return self._is_scalar(node) and self.is_certain(node) and not self._may_default_to_none(node)

    def _keeps_its_value(self, name: str) -> bool:
        inventory = self._context.binding_inventory
        tree = self._context.tree
        return name not in inventory.external_bindings and (
            tree is None or name not in inventory.bindings.get(tree, {}) or name.isupper()
        )

    def _may_default_to_none(self, node: ast.expr) -> bool:
        return isinstance(node, ast.Name) and any(
            argument.arg == node.id and isinstance(default, ast.Constant) and default.value is None
            for arguments in self._context.nodes(ast.arguments)
            for argument, default in _defaults(arguments)
        )

    def _is_quiet_index(self, index: ast.expr) -> bool:
        return self.runs_no_own_code(index) if isinstance(index, ast.Slice) else self._is_quiet_data(index)

    def _all_quiet(self, nodes: Iterable[ast.expr]) -> bool:
        return all(map(self.runs_no_own_code, nodes))

    def _is_quiet_data(self, node: ast.expr) -> bool:
        return self.runs_no_own_code(node) and (self._records.is_data(node) or _is_display(node))

    def _is_quiet_call(self, call: ast.Call) -> bool:
        callee = call.func
        if self._names_a_new_type(call):
            return self._all_quiet(_arguments(call))
        if not all(self._is_quiet_data(argument) or self._is_time_zone(argument) for argument in _arguments(call)):
            return False
        if self.is_data_call(call) or self.is_holder_call(call):
            return True
        match callee:
            case ast.Name() if self._names.builtin(callee):
                return callee.id in _BUILTINS
            case ast.Attribute(attr="pop" | "popitem", value=owner) if not self._holds_scalars(owner):
                return False
            case ast.Attribute(value=owner):
                return self._is_native(owner) and self.runs_no_own_code(owner)
            case _:
                return False

    def _is_time_zone(self, node: ast.expr) -> bool:
        return self._qualified(node) in {"datetime.UTC", "datetime.timezone.utc"}

    def is_plain_lookup(self, node: ast.expr) -> bool:
        match node:
            case ast.Name() | ast.Attribute(value=ast.Constant()):
                return True
            case ast.Attribute(value=owner, attr=name):
                return self._is_native(owner) or self._reads_a_field(node) or self._names_a_method(owner, name)
            case _:
                return False

    def reads_only_fixed_values(self, node: ast.expr) -> bool:
        match node:
            case ast.JoinedStr(values=values):
                return all(map(self.reads_only_fixed_values, values))
            case ast.Constant():
                return True
            case ast.FormattedValue(value=ast.Name() as value, format_spec=None):
                return self._is_scalar(value)
            case ast.BinOp(op=ast.Div(), left=left, right=right):
                return self._head(left) in _PATHS and all(
                    self._head(side) in _PATHS | {"str"} and self.runs_no_own_code(side) for side in (left, right)
                )
            case _:
                return False

    def _names_a_method(self, owner: ast.expr, name: str) -> bool:
        return (site := self._site(owner)) is not None and self._is_member(site, name, _is_method)

    def _reads_a_field(self, node: ast.Attribute) -> bool:
        if self._is_native(node.value):
            return True
        return (site := self._site(node.value)) is not None and self._is_member(site, node.attr, _is_field)

    def _is_member(self, site: ClassSite, name: str, accepts: Callable[[ast.AST, PythonFileContext], bool]) -> bool:
        family = self._family(site)
        if (
            family is None
            or self._is_set_on_a_class(name)
            or any(self._computes_attributes(member) for member in family)
            or any(
                _may_be_computed(member, context)
                for context in (*(parent.context for parent in family), self._context)
                for node in context.nodes(ast.ClassDef)
                for member in context.binding_inventory.bindings.get(node, {}).get(name, ())
            )
        ):
            return False
        declared = [
            (member, parent.context)
            for parent in family
            for member in parent.context.binding_inventory.bindings.get(parent.node, {}).get(name, ())
        ]
        if not declared:
            return accepts is _is_field and any(own_writes(name, parent) for parent in family)
        return all(accepts(member, context) for member, context in declared)

    def _is_set_on_a_class(self, name: str) -> bool:
        return any(
            node.attr == name
            and isinstance(node.ctx, ast.Store)
            and (owner := (terminal_name(node.value) or "").lstrip("_"))
            and (owner == "cls" or owner[:1].isupper())
            for node in self._context.nodes(ast.Attribute)
        )

    def _computes_attributes(self, site: ClassSite) -> bool:
        return (
            "__getattr" in site.context.source
            or bool(site.node.keywords)
            or not all(
                self._types.origin(item.func if isinstance(item, ast.Call) else item, site.context) in _CLASS_KINDS
                for item in site.node.decorator_list
            )
        )

    def _family(self, site: ClassSite) -> list[ClassSite] | None:
        family: list[ClassSite] = []
        pending = [site]
        while pending:
            member = pending.pop()
            family.append(member)
            for base in member.node.bases:
                if self._types.origin(base, member.context) in _PLAIN_BASES:
                    continue
                parent = self._types.bare_class(base, member.context)
                if parent is None or len(family) >= _MAX_BASES:
                    return None
                pending.append(parent)
        return family

    def _holds_scalars(self, owner: ast.expr) -> bool:
        known = self._types.of(owner)
        return known is not None and all(part.head in _SCALARS for part in known.args)

    def _is_native(self, owner: ast.expr) -> bool:
        return self._head(owner) in _NATIVE or (isinstance(owner, ast.Name) and builtin_instance(owner, self._context))

    def _site(self, owner: ast.expr) -> ClassSite | None:
        known = self._types.of(owner)
        return None if known is None else self._types.class_of(known)

    def _head(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            head = self._head(node.left)
            return head if head in _PATHS else None
        known = self._types.of(node)
        while known is not None and (base := self._types.base_of(known)) is not None:
            known = base
        return None if known is None else known.head

    def _is_scalar(self, node: ast.expr) -> bool:
        return self._head(node) in _SCALARS

    def _names_a_new_type(self, call: ast.Call) -> bool:
        if not isinstance(call.func, ast.Name) or not self._records.is_data(call):
            return False
        alias = self._types.alias_value(call.func, self._context)
        return alias is not None and isinstance(alias.value, ast.Call)

    def _qualified(self, node: ast.expr) -> str | None:
        return self._names.imported_qualified(node)


def _is_method(member: ast.AST, _context: PythonFileContext) -> bool:
    return isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and all(
        unqualified_name(item) in _METHOD_KINDS for item in member.decorator_list
    )


def _may_be_computed(member: ast.AST, context: PythonFileContext) -> bool:
    match member, context.parents.get(member):
        case ast.FunctionDef(), _:
            return not _is_method(member, context)
        case ast.Name(), ast.Assign(value=ast.Call(func=callee)) | ast.AnnAssign(value=ast.Call(func=callee)):
            return unqualified_name(callee) not in {"Field", "field"}
        case _:
            return False


def _defaults(arguments: ast.arguments) -> Iterable[tuple[ast.arg, ast.expr | None]]:
    positional = [*arguments.posonlyargs, *arguments.args]
    return (
        *zip(positional[len(positional) - len(arguments.defaults) :], arguments.defaults, strict=True),
        *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
    )


def _is_field(member: ast.AST, context: PythonFileContext) -> bool:
    declaration = context.parents.get(member)
    return (
        isinstance(member, ast.Name)
        and isinstance(declaration, ast.AnnAssign)
        and (
            not isinstance(declaration.value, ast.Call)
            or unqualified_name(declaration.value.func) in {"Field", "field"}
        )
    )


def _is_display(node: ast.expr) -> bool:
    return isinstance(node, ast.Dict | ast.List | ast.Tuple | ast.Set)


def _arguments(call: ast.Call) -> list[ast.expr]:
    return [*call.args, *(keyword.value for keyword in call.keywords)]
