import ast
from dataclasses import dataclass
from http import HTTPMethod
import textwrap
from typing import TYPE_CHECKING, ClassVar, Literal, NamedTuple, NewType, final, override
from weakref import WeakKeyDictionary

from sarj_python_lint.rule_base import (
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_semantics import module_rebindings, union_members
from sarj_python_lint.rules._ast_index import has_own_yield, parent_map, walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_values, root_name as _root_name
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredContracts
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._namespace_access import dynamic_file_namespace
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit, SymbolRef
from sarj_python_lint.rules._resource_provenance import in_annotation_slot


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from pydantic import NonNegativeInt

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


_PARAMETRIZE = "parametrize"
_PARAM = "param"


class _UnnameableTable(NamedTuple):
    decorator: ast.Call
    missing_ids: int


@dataclass(frozen=True, slots=True)
class _ResolvedSymbol:
    symbol: SymbolRef
    provider: SourceUnit | None


@dataclass(frozen=True, slots=True)
class _SymbolChain:
    resolved: _ResolvedSymbol
    intermediates: tuple[SourceUnit, ...]


_NonNegativeReplaceLimit = NewType("_NonNegativeReplaceLimit", int)


@dataclass(frozen=True, slots=True)
class _ReplaceArgs:
    old: ast.expr
    new: ast.expr
    limit: _NonNegativeReplaceLimit | None


@dataclass(frozen=True, slots=True)
class _ClassDeclaration:
    declaration: ast.ClassDef
    provider: SourceUnit | None


@dataclass(frozen=True, slots=True)
class _StaticStrLength:
    kind: Literal["str", "bytes"]
    length: NonNegativeInt
    has_repeat: bool


_ANNOTATION_ATTRS = frozenset({"__annotations__", "__annotate__", "__annotate_func__"})
_ANNOTATION_INSPECTORS = frozenset({"get_type_hints", "get_annotations", "signature"})
_SHORT_LONG_STR_STRATEGIES = frozenset({None, "short", "disallow"})
_INIT_HOOK_TOKENS = ("__getattr__", "__getattribute__", "__name__", "setattr")
_MAX_STATIC_ARITH_BITS = 64
_SAFE_ANNOTATION_BUILTINS = frozenset({"list", "tuple", "set", "frozenset", "dict", "type"})
_SAFE_ANNOTATION_SUBSCRIPT_QUALIFIED = (
    frozenset(f"builtins.{name}" for name in _SAFE_ANNOTATION_BUILTINS)
    | frozenset(
        f"{module}.{name}"
        for module in TYPING_SOURCES
        for name in (
            "Annotated",
            "Collection",
            "Dict",
            "FrozenSet",
            "Iterable",
            "List",
            "Mapping",
            "Optional",
            "Sequence",
            "Set",
            "Tuple",
            "Type",
            "Union",
        )
    )
    | frozenset(f"collections.abc.{name}" for name in ("Collection", "Iterable", "Mapping", "Sequence"))
)
_SAFE_DEFAULT_FACTORY_BUILTINS = frozenset({"list", "dict", "set", "tuple", "frozenset"})
_SAFE_DEFAULT_FACTORY_CALLS = frozenset(
    {
        "datetime.datetime.now",
        "datetime.datetime.utcnow",
        "uuid.uuid4",
        "uuid.uuid7",
    }
)
_NON_SHRINKING_CASE_METHODS = frozenset({"upper", "lower", "casefold", "title", "capitalize", "swapcase"})
_UNSAFE_PROVIDER_CLASS_ATTRS = frozenset({"mro", "register"})
_PROVIDER_HOOK_ATTRS = frozenset({"__getattr__", "__getattribute__", "__name__"})


@final
class _CacheMiss:
    pass


_CACHE_MISS = _CacheMiss()

_OPAQUE_NODES = (ast.Dict, ast.Set, ast.DictComp, ast.SetComp, ast.ListComp, ast.GeneratorExp)
_CONTAINER_LITERALS = (ast.Dict, ast.Set, ast.List, ast.Tuple)

_SCALAR_TYPES = frozenset({"str", "bytes", "int", "float", "bool", "complex"})
_SAFE_ANNOTATION_SCALAR_BUILTINS = _SCALAR_TYPES | _SAFE_ANNOTATION_BUILTINS | {"object"}
_BUILTIN_SCALAR_QUALIFIED = frozenset(f"builtins.{name}" for name in _SCALAR_TYPES)
_NAMEABLE_CONSTRUCTORS = _SCALAR_TYPES | {"type"}
_PURE_STR_BYTES_TRANSFORMS = frozenset(
    {
        "upper",
        "lower",
        "casefold",
        "title",
        "capitalize",
        "swapcase",
        "strip",
        "lstrip",
        "rstrip",
        "removeprefix",
        "removesuffix",
        "join",
        "hex",
        "encode",
        "decode",
        "format",
    }
)
_BOUNDED_WIDTH_STR_BYTES_TRANSFORMS = frozenset({"zfill", "ljust", "rjust", "center", "expandtabs"})
_OPAQUE_MAPPING_CONSTRUCTORS = frozenset({"builtins.dict", "collections.OrderedDict", "collections.Counter"})
_STATIC_STR_METHODS = frozenset(
    {"upper", "lower", "casefold", "title", "capitalize", "swapcase", "strip", "lstrip", "rstrip"}
)
_PYTEST_LONG_STR_CUTOFF = 100
_MAX_STATIC_STRING_LEN = 10_000
_MAX_STATIC_INT_BITS = 350
_MAX_RESOLVE_DEPTH = 8
_MIN_COLLIDING_LAMBDAS = 2
_REPLACE_MIN_ARGS = 2
_REPLACE_MAX_ARGS = 3
_NEWTYPE_MIN_ARGS = 2
_SETATTR_NAME_INDEX = 1
_MODULE_SUFFIX_CACHE: WeakKeyDictionary[ProjectIndexSet, dict[str, SourceUnit | None]] = WeakKeyDictionary()

_PYTEST_MARK_SOURCES = frozenset({"pytest.mark"})
_PYTEST_SOURCES = frozenset({"pytest"})
_RE_SOURCES = frozenset({"re"})
_TYPES_SOURCES = frozenset({"types"})
_ENUM_SOURCES = frozenset({"enum"})
_TEXTWRAP_SOURCES = frozenset({"textwrap"})
_BASE64_SOURCES = frozenset({"base64"})
_BASE64_BYTES_FUNCS = frozenset(
    {
        "b64encode",
        "standard_b64encode",
        "urlsafe_b64encode",
        "b32encode",
        "b32hexencode",
        "b16encode",
        "a85encode",
        "b85encode",
        "b64decode",
        "standard_b64decode",
        "urlsafe_b64decode",
        "b32decode",
        "b32hexdecode",
        "b16decode",
        "a85decode",
        "b85decode",
        "encodebytes",
    }
)
_STDLIB_ENUMS = frozenset({"http.HTTPStatus", "http.HTTPMethod"})
_STR_ENUM_BASES = frozenset({"enum.StrEnum", "http.HTTPMethod"})
_ENUM_BASES = (
    frozenset(
        {
            "enum.Enum",
            "enum.IntEnum",
            "enum.StrEnum",
            "enum.Flag",
            "enum.IntFlag",
            "enum.ReprEnum",
        }
    )
    | _STDLIB_ENUMS
)
_NAMEDTUPLE_BASES = frozenset(f"{module}.NamedTuple" for module in TYPING_SOURCES)
_OPAQUE_MODEL_BASES = (
    MODEL_BASES
    | SETTINGS_BASES
    | frozenset(
        {
            "pydantic.RootModel",
            "pydantic.main.RootModel",
            "pydantic.v1.BaseModel",
            "pydantic.v1.main.BaseModel",
        }
    )
)
_DATACLASS_DECORATORS = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})
_SAFE_PROVIDER_CLASS_BASES = _OPAQUE_MODEL_BASES | _ENUM_BASES | _NAMEDTUPLE_BASES | frozenset({"builtins.object"})
_SAFE_PROVIDER_CLASS_DECORATORS = _DATACLASS_DECORATORS | frozenset({"typing.final", "typing_extensions.final"})
_SAFE_PROVIDER_FUNC_BUILTIN_DECORATORS = frozenset({"staticmethod", "classmethod", "property"})
_SAFE_PROVIDER_FUNC_QUALIFIED_DECORATORS = frozenset(
    {
        "builtins.staticmethod",
        "builtins.classmethod",
        "builtins.property",
        "functools.cache",
        "functools.lru_cache",
        "pydantic.model_validator",
        "pydantic.field_validator",
        "pydantic.functional_validators.model_validator",
        "pydantic.functional_validators.field_validator",
    }
    | {f"{module}.overload" for module in TYPING_SOURCES}
)
_SAFE_PROVIDER_CALLS = frozenset(
    {
        "re.compile",
        "builtins.frozenset",
        "builtins.set",
        "builtins.tuple",
        "builtins.list",
        "builtins.dict",
        "pydantic.Field",
        "pydantic.fields.Field",
        "pydantic.ConfigDict",
        "pydantic.config.ConfigDict",
        "pydantic.AfterValidator",
        "pydantic.BeforeValidator",
        "pydantic.PlainValidator",
        "pydantic.WrapValidator",
        "pydantic.functional_validators.AfterValidator",
        "pydantic.functional_validators.BeforeValidator",
        "pydantic.functional_validators.PlainValidator",
        "pydantic.functional_validators.WrapValidator",
    }
    | {f"{module}.{name}" for module in TYPING_SOURCES for name in ("TypeVar", "NewType", "ParamSpec", "TypeVarTuple")}
)
_TRANSPARENT_HELPER_DECORATORS = frozenset({"functools.cache", "functools.lru_cache"})
_BUILTIN_EXCEPTIONS = frozenset(
    {
        "ArithmeticError",
        "AssertionError",
        "AttributeError",
        "BaseException",
        "BaseExceptionGroup",
        "BlockingIOError",
        "BrokenPipeError",
        "BufferError",
        "BytesWarning",
        "ChildProcessError",
        "ConnectionAbortedError",
        "ConnectionError",
        "ConnectionRefusedError",
        "ConnectionResetError",
        "DeprecationWarning",
        "EOFError",
        "EncodingWarning",
        "EnvironmentError",
        "Exception",
        "ExceptionGroup",
        "FileExistsError",
        "FileNotFoundError",
        "FloatingPointError",
        "FutureWarning",
        "GeneratorExit",
        "IOError",
        "ImportCycleError",
        "ImportError",
        "ImportWarning",
        "IndentationError",
        "IndexError",
        "InterruptedError",
        "IsADirectoryError",
        "KeyError",
        "KeyboardInterrupt",
        "LookupError",
        "MemoryError",
        "ModuleNotFoundError",
        "NameError",
        "NotADirectoryError",
        "NotImplementedError",
        "OSError",
        "OverflowError",
        "PendingDeprecationWarning",
        "PermissionError",
        "ProcessLookupError",
        "PythonFinalizationError",
        "RecursionError",
        "ReferenceError",
        "ResourceWarning",
        "RuntimeError",
        "RuntimeWarning",
        "StopAsyncIteration",
        "StopIteration",
        "SyntaxError",
        "SyntaxWarning",
        "SystemError",
        "SystemExit",
        "TabError",
        "TimeoutError",
        "TypeError",
        "UnboundLocalError",
        "UnicodeDecodeError",
        "UnicodeEncodeError",
        "UnicodeError",
        "UnicodeTranslateError",
        "UnicodeWarning",
        "UserWarning",
        "ValueError",
        "Warning",
        "ZeroDivisionError",
    }
)
_BUILTIN_EXCEPTION_QUALIFIED = frozenset(f"builtins.{name}" for name in _BUILTIN_EXCEPTIONS)

_VALUES_ARG_INDEX = 1

_DECORATED_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


class OpaqueParametrizeCaseNeedsId(ProjectRule):
    id: str = "opaque-parametrize-case-needs-id"
    code: str = "SARJ042"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Opaque static pytest parameter cases lack table-local semantic IDs.",
        rationale="Without a semantic naming owner, fallback IDs such as `payload0` are hard to diagnose and silently change when the table is reordered.",
        remediation=(
            "Check the owning pytest_make_parametrize_id hook before adding IDs; reuse an existing semantic naming owner. Otherwise give each opaque row a semantic `pytest.param(..., id=...)`, or use a semantic callable `ids=` when one "
            "mapping applies to the entire table."
        ),
        category=RuleCategory.TESTING,
        aliases=("parametrize-case-needs-id",),
        limitations=(
            "Only import-proven pytest parametrization over static list or tuple tables in maintained test files is analyzed.",
            "Inline single-argument tables can also contain module constants constructed from plain dataclasses or Pydantic models called by name or via a module-qualified import. Requires a unique earlier assignment, simple fields and methods, a hook-free provider module and ancestor package `__init__.py` files, and no visible escape of the class, sibling instances, value, or decorated test before collection. External side-effect hooks from unrelated imported modules outside the test module and its resolved provider or re-export chain are not tracked.",
            "For tables passed by name, only module-level decorators with one string argument name and a single prior module assignment are checked. Literal dict, set, list and tuple rows, plus provably opaque constructor calls (`BaseModel`, `@dataclass`, and `Exception` subclasses without a `__name__` attribute), count. Lists must be used exclusively as pytest parameter tables. Starred or keyword-unpacked decorator arguments, starred ID sequences, inherited test classes and visible pytest_generate_tests hooks exclude tables.",
            "Cases with a pytest-readable scalar column (including provably-bound `str`/`bytes` constants and pure transforms, `.replace()` calls statically proven <= 100 characters/bytes, `base64` bytes encodings, scalar `NewType` wrappers, `Enum`/`HTTPStatus` constructors, and same-file helpers with explicit scalar return annotations) or a statically non-None explicit ID are allowed. Static repeated `str`/`bytes` expressions (and concatenations, f-strings, pure transforms, or width-padding calls exceeding 100 characters/bytes) are flagged as opaque unless the nearest pytest config sets `parametrize_long_str_id_strategy` to `legacy` or `sha256` or a local ID owner or outer decorator is visible. Plain string literals over 100 characters are not flagged. Tables with two or more unnamed `lambda` cases lacking a readable column are flagged because pytest collapses them to numbered `<lambda>0` IDs.",
            "Dynamic and callable IDs and repository-level pytest_make_parametrize_id hooks are not evaluated.",
        ),
        examples={
            "opaque-cases-without-ids": RuleExample(
                title="Dictionary cases receive generated names",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_handler.py": 'import pytest\n\n@pytest.mark.parametrize("payload", [{}, {"status": "invalid"}])\ndef test_handler(payload):\n    assert handle(payload)\n'
                },
                focus_path="tests/test_handler.py",
                expected_count=1,
                public=True,
            ),
            "opaque-cases-with-ids": RuleExample(
                title="Dictionary cases have stable names",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_handler.py": 'import pytest\n\n@pytest.mark.parametrize(\n    "payload",\n    [\n        pytest.param({}, id="empty-payload"),\n        pytest.param({"status": "invalid"}, id="invalid-status"),\n    ],\n)\ndef test_handler(payload):\n    assert handle(payload)\n'
                },
                focus_path="tests/test_handler.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_test_path(path) or _PARAMETRIZE not in context.symbol_source or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []

        imports = _module_import_index(tree)
        decorators = [node for node in _decorator_calls(context) if _is_parametrize(node.func, imports)]
        if not decorators:
            return []

        analysis = _ParametrizeAnalysis(context, imports)
        diags = [
            Diagnostic(
                path=path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                message=_message(missing),
                severity=Severity.WARNING,
            )
            for node, missing in analysis.tables_with_unnameable_cases(decorators)
        ]
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


def _message(missing: int) -> str:
    subject = "case lacks" if missing == 1 else "cases lack"
    return (
        f"{missing} {subject} a table-local semantic ID. Check the owning `pytest_make_parametrize_id` hook before "
        'adding IDs; reuse an existing semantic naming owner, or add semantic `pytest.param(..., id="...")` values '
        "or a semantic callable `ids=`. Without a semantic ID, pytest may use an argument-name-and-index fallback "
        "(for example, `payload0`), which renumbers when rows are reordered."
    )


@final
class _ParametrizeAnalysis:
    def __init__(self, context: PythonFileContext, imports: ImportIndex) -> None:
        self.context = context
        self.imports = imports
        self._provenance: ResourceProvenance | None = None
        self._contracts: DeclaredContracts | None = None
        self._newtype_cache: dict[SymbolRef, str | None] = {}
        self._enum_cache: dict[SymbolRef, bool] = {}
        self._str_bytes_enum_cache: dict[SymbolRef, str | None] = {}
        self._scalar_subclass_cache: dict[SymbolRef, str | None] = {}
        self._opaque_class_cache: dict[SymbolRef, bool] = {}
        self._plain_model_cache: dict[SymbolRef, bool] = {}
        self._model_row_cache: dict[ast.Name, bool] = {}
        self._static_str_bytes_expr_cache: dict[ast.Name, bool] = {}
        self._static_str_bytes_val_cache: dict[ast.Name, str | bytes | None] = {}
        self._static_str_len_cache: dict[ast.Name, _StaticStrLength | None] = {}
        self._static_int_cache: dict[ast.Name, int | None] = {}
        self._unit_int_cache: dict[SymbolRef, int | None] = {}
        self._static_enum_member_val_cache: dict[tuple[ast.ClassDef, str], str | bytes | None] = {}
        self._deferred_fn_cache: dict[ast.AST, bool] = {}
        self._provider_clean_cache: dict[ast.ClassDef, bool] = {}
        self._reexport_clean_cache: dict[SourceUnit, bool] = {}
        self._init_clean_cache: dict[SourceUnit, bool] = {}
        self._short_long_str_strategy: bool | None = None
        self._table_flags_long_repeats: bool = True
        self._accesses_annotations_cache: bool | None = None

    @property
    def provenance(self) -> ResourceProvenance:
        if self._provenance is None:
            self._provenance = self.context.static_resource_provenance
        return self._provenance

    @property
    def contracts(self) -> DeclaredContracts:
        if self._contracts is None:
            self._contracts = DeclaredContracts(self.context)
        return self._contracts

    def tables_with_unnameable_cases(self, decorators: Sequence[ast.Call]) -> list[_UnnameableTable]:
        return [_UnnameableTable(node, missing) for node in decorators if (missing := self._unnameable_cases(node))]

    def _unnameable_cases(self, node: ast.Call) -> int:
        if any(isinstance(arg, ast.Starred) for arg in node.args) or any(
            keyword.arg is None for keyword in node.keywords
        ):
            return 0
        argnames = _argument(node, 0, "argnames")
        values = _argument(node, _VALUES_ARG_INDEX, "argvalues")
        if argnames is None or values is None:
            return 0
        named = isinstance(values, ast.Name)
        table = _named_table(self.context, node, argnames, values) if named else values
        if not isinstance(table, (ast.List, ast.Tuple)) or (width := _parametrize_width(argnames)) is None:
            return 0
        unnamed = _unnamed_rows(node, table)
        self._table_flags_long_repeats = self._can_flag_long_repeat(node)
        if named:
            opaque = sum(self._is_named_opaque_case(case) for case in unnamed)
        else:
            opaque = self._inline_opaque_count(node, argnames, width, unnamed)
        lambdas = sum(self._is_unnamed_lambda_case(case, width) for case in unnamed)
        return opaque + (lambdas if lambdas >= _MIN_COLLIDING_LAMBDAS else 0)

    def _can_flag_long_repeat(self, node: ast.Call) -> bool:
        if not self._uses_short_long_str_strategy() or _has_id_owner(self.context, node):
            return False
        owner = self.context.parents.get(node)
        if not isinstance(owner, _DECORATED_NODES) or node not in owner.decorator_list:
            return False
        index = owner.decorator_list.index(node)
        if self.provenance.reads.get(owner.name) or not all(
            isinstance(dec, ast.Call) and _is_parametrize(dec.func, self.imports)
            for dec in owner.decorator_list[:index]
        ):
            return False
        enclosing = self.context.parents.get(owner)
        if isinstance(enclosing, ast.ClassDef):
            return self._safe_owner(enclosing)
        return True

    def _inline_opaque_count(
        self, node: ast.Call, argnames: ast.expr, width: int, unnamed: Sequence[ast.expr]
    ) -> NonNegativeInt:
        opaque = sum(self._is_unnameable(case, width) for case in unnamed)
        if _single_argument_name(argnames):
            models = sum(self._is_model_row(case) for case in unnamed if isinstance(case, ast.Name | ast.Call))
            if models and not _has_id_owner(self.context, node):
                opaque += models
        return opaque

    def _is_model_row(self, case: ast.expr) -> bool:
        columns = self._case_columns(case, 1)
        if not columns or len(columns) != 1 or not isinstance(row := columns[0], ast.Name):
            return False
        provenance = self.provenance
        if (
            not isinstance(provenance.scope(row), ast.Module)
            or row.id in provenance.mutated
            or row.id in provenance.external_bindings
        ):
            return False
        binding = provenance.binding(row.id, row)
        if not isinstance(binding, ast.Name):
            return False
        call = provenance.assignment_value(binding, row)
        if not isinstance(call, ast.Call):
            return False
        if binding not in self._model_row_cache:
            self._model_row_cache[binding] = self._opaque_model_binding(binding, call)
        return self._model_row_cache[binding]

    def _opaque_model_binding(self, binding: ast.Name, call: ast.Call) -> bool:
        if (
            not isinstance(call.func, ast.Name | ast.Attribute)
            or (isinstance(call.func, ast.Name) and call.func.id in _BUILTIN_EXCEPTIONS)
            or self.imports.resolved_qualified_name(call.func) in _BUILTIN_EXCEPTION_QUALIFIED
            or any(kw.arg is None or kw.arg == "__name__" for kw in call.keywords)
        ):
            return False
        resolved = self._constructor_symbol(call.func)
        if resolved is None or resolved.provider is None or resolved.provider.tree is None:
            return False
        if resolved.symbol not in self._plain_model_cache:
            self._plain_model_cache[resolved.symbol] = self._is_plain_model_constructor(resolved)
        return self._plain_model_cache[resolved.symbol] and all(
            self._safe_row_read(read) for read in self.provenance.reads[binding.id]
        )

    def _is_plain_model_constructor(self, resolved: _ResolvedSymbol) -> bool:
        provider = resolved.provider
        if (
            self.provenance.dynamic_namespace
            or self.provenance.wildcard
            or self._accesses_annotations()
            or provider is None
            or provider.tree is None
        ):
            return False
        declaration = _unique_class_definition(provider.tree, resolved.symbol.name)
        if (
            declaration is None
            or not _plain_model(declaration, self.contracts.imports_for(provider))
            or _has_reassigned_decorator_or_base(provider.tree, declaration)
            or not self._external_provider_is_clean(provider, declaration)
        ):
            return False
        return self._all_class_references_safe(resolved.symbol, provider, declaration)

    def _external_provider_is_clean(self, provider: SourceUnit, declaration: ast.ClassDef) -> bool:
        if provider is self.contracts.unit:
            return True
        return self._provider_is_clean(provider, declaration) and self._ancestor_inits_clean(provider)

    def _ancestor_inits_clean(self, provider: SourceUnit) -> bool:
        if provider not in self._init_clean_cache:
            self._init_clean_cache[provider] = _ancestor_package_inits_clean(provider, self.contracts.project)
        return self._init_clean_cache[provider]

    def _provider_is_clean(self, provider: SourceUnit, declaration: ast.ClassDef) -> bool:
        if declaration not in self._provider_clean_cache:
            self._provider_clean_cache[declaration] = _is_clean_provider_unit(
                provider, declaration, self.contracts.imports_for(provider)
            )
        return self._provider_clean_cache[declaration]

    def _reexport_is_clean(self, unit: SourceUnit) -> bool:
        if unit not in self._reexport_clean_cache:
            self._reexport_clean_cache[unit] = _is_clean_reexport_unit(
                unit, self.contracts.imports_for(unit)
            ) and self._ancestor_inits_clean(unit)
        return self._reexport_clean_cache[unit]

    def _all_class_references_safe(self, target: SymbolRef, provider: SourceUnit, declaration: ast.ClassDef) -> bool:
        if provider is self.contracts.unit and not self._binding_reads_safe(
            declaration.name, declaration, self._safe_class_read
        ):
            return False
        return all(
            self._import_stmt_safe_for_model(stmt, target, provider)
            for stmt in self.context.nodes(ast.Import, ast.ImportFrom)
        )

    def _import_stmt_safe_for_model(
        self, stmt: ast.Import | ast.ImportFrom, target: SymbolRef, provider: SourceUnit
    ) -> bool:
        if isinstance(stmt, ast.ImportFrom):
            return self._import_from_safe_for_model(stmt, target, provider)
        return all(self._import_alias_safe_for_model(alias, target, provider) for alias in stmt.names)

    def _import_alias_safe_for_model(self, alias: ast.alias, target: SymbolRef, provider: SourceUnit) -> bool:
        local_name = alias.asname or alias.name.partition(".")[0]
        imported_mod = alias.name if alias.asname else alias.name.partition(".")[0]
        if not self._module_can_reach_target(imported_mod, target, provider):
            return True
        return self._binding_reads_safe(
            local_name, alias, lambda read: self._safe_module_read(read, imported_mod, target, provider)
        )

    def _import_from_safe_for_model(self, stmt: ast.ImportFrom, target: SymbolRef, provider: SourceUnit) -> bool:
        from_unit = self._resolve_import_from_unit(stmt)
        base_module = (
            from_unit.module
            if from_unit is not None and from_unit.module is not None
            else self._relative_base_module(stmt)
        )
        return all(
            alias.name != "*"
            and self._import_from_alias_safe(alias, base_module, target, provider)
            and (
                from_unit is None
                or from_unit.module is None
                or self._import_from_unit_alias_safe(alias, from_unit, target, provider)
            )
            for alias in stmt.names
        )

    def _relative_base_module(self, stmt: ast.ImportFrom) -> str | None:
        if stmt.level == 0:
            return stmt.module
        owner = self.contracts.unit
        if owner is None or owner.module is None:
            return stmt.module
        parts = owner.module.split(".")
        pkg_parts = parts if owner.path.name == "__init__.py" else parts[:-1]
        up = stmt.level - 1
        if up > len(pkg_parts):
            return stmt.module
        prefix = pkg_parts[: len(pkg_parts) - up]
        if stmt.module:
            prefix = [*prefix, *stmt.module.split(".")]
        return ".".join(prefix) if prefix else None

    def _import_from_unit_alias_safe(
        self, alias: ast.alias, from_unit: SourceUnit, target: SymbolRef, provider: SourceUnit
    ) -> bool:
        if from_unit.module is None:
            return True
        chain = self._follow_symbol_chain(SymbolRef(from_unit.module, alias.name))
        if chain.resolved.symbol != target or chain.resolved.provider is not provider:
            return True
        local_name = alias.asname or alias.name
        return all(self._reexport_is_clean(unit) for unit in chain.intermediates) and self._binding_reads_safe(
            local_name, alias, self._safe_class_read
        )

    def _import_from_alias_safe(
        self, alias: ast.alias, base_module: str | None, target: SymbolRef, provider: SourceUnit
    ) -> bool:
        local_name = alias.asname or alias.name
        if base_module in {target.module, provider.module} and alias.name == target.name:
            return self._binding_reads_safe(local_name, alias, self._safe_class_read)
        sub_mod = f"{base_module}.{alias.name}" if base_module else alias.name
        if self._module_can_reach_target(sub_mod, target, provider):
            return self._binding_reads_safe(
                local_name, alias, lambda read: self._safe_module_read(read, sub_mod, target, provider)
            )
        return True

    def _resolve_import_from_unit(self, stmt: ast.ImportFrom) -> SourceUnit | None:
        if (
            stmt.level == 0
            and stmt.module is not None
            and (direct := self._source_unit_for_module(stmt.module)) is not None
        ):
            return direct
        resolved_path = self.context.session.local_source.resolve_module(
            self.context.path, stmt.module or "", stmt.level, facts=self.context.session.first_party
        )
        return self.contracts.project.unit(resolved_path) if resolved_path is not None else None

    def _module_can_reach_target(self, mod_name: str, target: SymbolRef, provider: SourceUnit) -> bool:
        provider_mods = _provider_modules(target, provider)
        if _module_reaches_any(mod_name, provider_mods):
            return True
        if (unit := self._source_unit_for_module(mod_name)) is None:
            return False
        return any(
            imported.module in provider_mods
            or (
                (chain := self._follow_symbol_chain(imported)).resolved.symbol == target
                and chain.resolved.provider is provider
            )
            for imported in unit.imports.values()
        )

    def _binding_reads_safe(self, name: str, binding: ast.AST, check: Callable[[ast.expr], bool]) -> bool:
        scope = self.provenance.scope(binding)
        canonical = self.provenance.binding(name, binding)
        if canonical is None or (scope is self.context.tree and name in self.provenance.external_bindings):
            return False
        return all(check(read) for read in self.provenance.binding_reads(name, canonical))

    def _safe_module_read(self, expr: ast.expr, current_module: str, target: SymbolRef, provider: SourceUnit) -> bool:
        parent = self.context.parents.get(expr)
        if (
            not isinstance(parent, ast.Attribute)
            or parent.value is not expr
            or not isinstance(parent.ctx, ast.Load)
            or parent.attr.startswith("_")
        ):
            return False
        next_module = f"{current_module}.{parent.attr}"
        provider_mods = _provider_modules(target, provider)
        if _module_reaches_any(next_module, provider_mods):
            return self._safe_module_read(parent, next_module, target, provider)
        if (current_unit := self._source_unit_for_module(current_module)) is not None:
            return self._safe_unit_attribute_read(parent, current_unit, next_module, target, provider)
        return current_module in provider_mods and parent.attr == target.name and self._safe_class_read(parent)

    def _safe_unit_attribute_read(
        self,
        parent: ast.Attribute,
        current_unit: SourceUnit,
        next_module: str,
        target: SymbolRef,
        provider: SourceUnit,
    ) -> bool:
        if current_unit.module is None:
            return False
        chain = self._follow_symbol_chain(SymbolRef(current_unit.module, parent.attr))
        if chain.resolved.symbol == target and chain.resolved.provider is provider:
            return all(self._reexport_is_clean(unit) for unit in chain.intermediates) and self._safe_class_read(parent)
        if self._module_can_reach_target(next_module, target, provider):
            return self._safe_module_read(parent, next_module, target, provider)
        return current_unit.tree is not None and _is_distinct_module_member(current_unit.tree, parent.attr)

    def _safe_class_read(self, read: ast.expr) -> bool:
        if self._in_deferred_function_body(read):
            return True
        if (current := self._climb_safe_annotation_wrappers(read)) is None:
            return False
        parent = self.context.parents.get(current)
        match parent:
            case ast.Call() if current is read and parent.func is read:
                return self._safe_module_model_call(parent)
            case ast.arg(annotation=annotation) if annotation is current:
                args_node = self.context.parents.get(parent)
                owner = self.context.parents.get(args_node) if args_node is not None else None
                return isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef) and self._runs_only_after_collection(
                    owner
                )
            case ast.FunctionDef(returns=annotation) | ast.AsyncFunctionDef(returns=annotation) if (
                annotation is current
            ):
                return self._runs_only_after_collection(parent)
            case ast.AnnAssign(annotation=annotation) if annotation is current:
                return self._safe_ann_assign(parent)
            case _:
                return False

    def _climb_safe_annotation_wrappers(self, read: ast.expr) -> ast.AST | None:
        current: ast.AST = read
        while (parent := self.context.parents.get(current)) is not None:
            if not isinstance(parent, ast.BinOp | ast.Tuple | ast.Subscript):
                return current
            if not self._is_safe_annotation_parent(current, parent):
                return None
            current = parent
        return current

    def _is_safe_annotation_parent(self, current: ast.AST, parent: ast.BinOp | ast.Tuple | ast.Subscript) -> bool:
        match parent:
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                return self._is_safe_annotation_sibling(right if left is current else left)
            case ast.Tuple(elts=elts) if current in elts:
                return isinstance(self.context.parents.get(parent), ast.Subscript)
            case ast.Subscript(value=container, slice=slice_node) if slice_node is current:
                return self._is_safe_annotation_container(container)
            case _:
                return False

    def _is_safe_annotation_container(self, container: ast.expr) -> bool:
        if isinstance(container, ast.Name) and container.id in _SAFE_ANNOTATION_BUILTINS:
            return self.imports.builtin_is_unshadowed(container.id)
        return self.imports.resolved_qualified_name(container) in _SAFE_ANNOTATION_SUBSCRIPT_QUALIFIED

    def _is_safe_annotation_sibling(self, node: ast.expr) -> bool:
        match node:
            case ast.Constant(value=None):
                return True
            case ast.Name(id=name) if name in _SAFE_ANNOTATION_SCALAR_BUILTINS:
                return self.imports.builtin_is_unshadowed(name)
            case ast.Subscript(value=container):
                return self._is_safe_annotation_container(container)
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                return self._is_safe_annotation_sibling(left) and self._is_safe_annotation_sibling(right)
            case _:
                return self.imports.resolved_qualified_name(node) in (
                    _SAFE_ANNOTATION_SUBSCRIPT_QUALIFIED | _BUILTIN_SCALAR_QUALIFIED | {"builtins.object"}
                )

    def _safe_ann_assign(self, stmt: ast.AnnAssign) -> bool:
        if self._accesses_annotations():
            return False
        owner = self.context.parents.get(stmt)
        if owner is self.context.tree:
            return True
        return isinstance(owner, ast.ClassDef) and self._safe_owner(owner)

    def _accesses_annotations(self) -> bool:
        if self._accesses_annotations_cache is None:
            names = _ANNOTATION_ATTRS | _ANNOTATION_INSPECTORS
            self._accesses_annotations_cache = any(name in self.provenance.reads for name in names) or any(
                attr.attr in names for attr in self.context.nodes(ast.Attribute)
            )
        return self._accesses_annotations_cache

    def _safe_module_model_call(self, call: ast.Call) -> bool:
        stmt = self.context.parents.get(call)
        match stmt:
            case ast.Assign(targets=[ast.Name() as target], value=value) if value is call:
                pass
            case ast.AnnAssign(target=ast.Name() as target, value=value) if value is call:
                pass
            case _:
                return False
        if (
            self.context.parents.get(stmt) is not self.context.tree
            or target.id in self.provenance.mutated
            or target.id in self.provenance.external_bindings
            or self.provenance.binding(target.id, target) is not target
        ):
            return False
        return all(self._safe_sibling_instance_read(read) for read in self.provenance.reads[target.id])

    def _safe_sibling_instance_read(self, read: ast.Name) -> bool:
        if self._in_deferred_function_body(read) or self._is_deferred_default_arg(read):
            return True
        return _is_parametrize_argvalues_element(self.context, read)

    def _is_deferred_default_arg(self, node: ast.AST) -> bool:
        parent = self.context.parents.get(node)
        if not isinstance(parent, ast.arguments) or (node not in parent.defaults and node not in parent.kw_defaults):
            return False
        owner = self.context.parents.get(parent)
        return isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef) and self._runs_only_after_collection(owner)

    def _in_deferred_function_body(self, node: ast.AST) -> bool:
        current = node
        while (parent := self.context.parents.get(current)) is not None:
            if (
                isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef)
                and current in parent.body
                and self._runs_only_after_collection(parent)
            ):
                return True
            current = parent
        return False

    def _runs_only_after_collection(
        self, fn: ast.FunctionDef | ast.AsyncFunctionDef, seen: frozenset[ast.AST] = frozenset()
    ) -> bool:
        if fn in seen:
            return True
        if (cached := self._deferred_fn_cache.get(fn)) is not None:
            return cached
        result = self._compute_runs_only_after_collection(fn, seen)
        if not seen:
            self._deferred_fn_cache[fn] = result
        return result

    def _compute_runs_only_after_collection(
        self, fn: ast.FunctionDef | ast.AsyncFunctionDef, seen: frozenset[ast.AST]
    ) -> bool:
        owner = self.context.parents.get(fn)
        if isinstance(owner, ast.ClassDef):
            return self._safe_owner(owner) and all(self._is_deferred_decorator(dec) for dec in fn.decorator_list)
        if (
            owner is not self.context.tree
            or fn.name in self.provenance.mutated
            or fn.name in self.provenance.external_bindings
            or not all(self._is_deferred_decorator(dec) for dec in fn.decorator_list)
        ):
            return False
        next_seen = seen | {fn}
        return all(self._read_is_in_deferred_caller(read, next_seen) for read in self.provenance.reads.get(fn.name, ()))

    def _read_is_in_deferred_caller(self, read: ast.Name, seen: frozenset[ast.AST]) -> bool:
        current: ast.AST = read
        while (parent := self.context.parents.get(current)) is not None:
            if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
                return current in parent.body and self._runs_only_after_collection(parent, seen)
            current = parent
        return False

    def _is_deferred_decorator(self, dec: ast.expr) -> bool:
        if isinstance(dec, ast.Call):
            return self.provenance.runtime_import_name(dec.func) in {"pytest.mark.parametrize", "pytest.fixture"}
        return self.provenance.runtime_import_name(dec) == "pytest.fixture"

    def _safe_row_read(self, read: ast.Name) -> bool:
        scope = self.provenance.scope(read)
        if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            return self._safe_owner(scope)
        parent = self.context.parents.get(read)
        if isinstance(parent, ast.Call) and self.provenance.runtime_import_name(parent.func) == "pytest.param":
            parent = self.context.parents.get(parent)
        if not isinstance(parent, ast.List | ast.Tuple):
            return False
        decorator = _argvalues_decorator(self.context, parent)
        return (
            decorator is not None
            and _has_static_literal_ids(decorator)
            and self._safe_owner(self.context.parents.get(decorator))
        )

    def _safe_owner(self, owner: ast.AST | None) -> bool:
        return (
            isinstance(owner, _DECORATED_NODES)
            and self.context.parents.get(owner) is self.context.tree
            and not self.provenance.reads.get(owner.name)
            and (
                not isinstance(owner, ast.ClassDef)
                or (
                    not owner.bases
                    and not owner.keywords
                    and all(_is_safe_owner_class_stmt(stmt, self.imports) for stmt in owner.body)
                )
            )
            and all(
                isinstance(dec, ast.Call) and _is_parametrize(dec.func, self.imports) for dec in owner.decorator_list
            )
        )

    def _is_named_opaque_case(self, case: ast.expr) -> bool:
        if isinstance(case, _CONTAINER_LITERALS):
            return True
        return isinstance(case, ast.Call) and self._is_provably_opaque_constructor_call(case)

    def _is_unnameable(self, case: ast.expr, width: int) -> bool:
        if isinstance(case, ast.Call) and _is_param_wrapper(case.func, self.imports):
            return self._is_unnameable_param(case, width)
        if width == 1:
            return self._is_opaque_value(case)
        if not isinstance(case, (ast.Tuple, ast.List)):
            return False
        return bool(case.elts) and all(self._is_opaque_value(elt) for elt in case.elts)

    def _is_unnameable_param(self, case: ast.Call, width: int) -> bool:
        if (elements := _unnamed_param_args(case)) is None:
            return False
        if width == 1:
            return len(elements) == 1 and self._is_opaque_value(elements[0])
        return all(self._is_opaque_value(arg) for arg in elements)

    def _is_unnamed_lambda_case(self, case: ast.expr, width: int) -> bool:
        elements = self._case_columns(case, width)
        if not elements:
            return False
        if width == 1:
            return len(elements) == 1 and isinstance(elements[0], ast.Lambda)
        return any(isinstance(elt, ast.Lambda) for elt in elements) and all(
            isinstance(elt, ast.Lambda) or self._is_opaque_value(elt) for elt in elements
        )

    def _case_columns(self, case: ast.expr, width: int) -> Sequence[ast.expr] | None:
        if isinstance(case, ast.Call) and _is_param_wrapper(case.func, self.imports):
            return _unnamed_param_args(case)
        if width == 1:
            return (case,)
        return case.elts if isinstance(case, (ast.Tuple, ast.List)) else None

    def _is_opaque_value(self, value: ast.expr) -> bool:
        match value:
            case ast.Tuple() | ast.List():
                return True
            case ast.Constant() if value.value is Ellipsis:
                return True
            case ast.Call():
                return not self._is_nameable_call(value)
            case ast.BinOp() | ast.JoinedStr() | ast.Name():
                return self._is_long_repeated_str_or_bytes(value)
            case _:
                return isinstance(value, _OPAQUE_NODES)

    def _uses_short_long_str_strategy(self) -> bool:
        if self._short_long_str_strategy is None:
            config = self.context.session.pytest_config.nearest(self.context.path)
            strategy = None if config is None else config.parametrize_long_str_id_strategy
            self._short_long_str_strategy = strategy in _SHORT_LONG_STR_STRATEGIES
        return self._short_long_str_strategy

    def _is_long_repeated_str_or_bytes(self, value: ast.expr) -> bool:
        if not self._table_flags_long_repeats:
            return False
        info = self._static_str_bytes_length(value)
        return info is not None and info.has_repeat and info.length > _PYTEST_LONG_STR_CUTOFF

    def _static_str_bytes_length(
        self, node: ast.expr, *, seen: frozenset[ast.AST] = frozenset()
    ) -> _StaticStrLength | None:
        match node:
            case ast.Constant(value=str() as text):
                return _StaticStrLength("str", len(text), has_repeat=False)
            case ast.Constant(value=bytes() as raw):
                return _StaticStrLength("bytes", len(raw), has_repeat=False)
            case ast.BinOp(op=ast.Mult(), left=left, right=right):
                return self._static_repeat_length(left, right, seen=seen)
            case ast.BinOp(op=ast.Add(), left=left, right=right):
                return self._static_concat_length(left, right, seen=seen)
            case ast.JoinedStr():
                return self._static_joined_str_length(node, seen=seen)
            case ast.Name():
                return self._static_name_length(node, seen=seen)
            case _:
                return None

    def _static_repeat_length(
        self, left: ast.expr, right: ast.expr, *, seen: frozenset[ast.AST]
    ) -> _StaticStrLength | None:
        if (count := self._static_int_expr(right)) is not None:
            inner = self._static_str_bytes_length(left, seen=seen)
        elif (count := self._static_int_expr(left)) is not None:
            inner = self._static_str_bytes_length(right, seen=seen)
        else:
            return None
        if inner is None:
            return None
        total = 0 if count <= 0 else inner.length * count
        return _StaticStrLength(inner.kind, total, has_repeat=True)

    def _static_concat_length(
        self, left: ast.expr, right: ast.expr, *, seen: frozenset[ast.AST]
    ) -> _StaticStrLength | None:
        left_info = self._static_str_bytes_length(left, seen=seen)
        right_info = self._static_str_bytes_length(right, seen=seen)
        if left_info is None or right_info is None or left_info.kind != right_info.kind:
            return None
        return _StaticStrLength(
            left_info.kind,
            left_info.length + right_info.length,
            has_repeat=left_info.has_repeat or right_info.has_repeat,
        )

    def _static_joined_str_length(self, node: ast.JoinedStr, *, seen: frozenset[ast.AST]) -> _StaticStrLength:
        min_len = 0
        has_repeat = False
        for part in node.values:
            match part:
                case ast.Constant(value=str() as text):
                    min_len += len(text)
                case ast.FormattedValue(value=expr, conversion=conv, format_spec=None) if conv in {-1, ord("s")}:
                    info = self._static_str_bytes_length(expr, seen=seen)
                    if info is not None and info.kind == "str":
                        min_len += info.length
                        has_repeat = has_repeat or info.has_repeat
                case _:
                    pass
        return _StaticStrLength("str", min_len, has_repeat=has_repeat)

    def _static_name_length(self, node: ast.Name, *, seen: frozenset[ast.AST]) -> _StaticStrLength | None:
        if (
            self.provenance.dynamic_namespace
            or self.provenance.wildcard
            or node.id in self.provenance.mutated
            or node.id in self.provenance.external_bindings
        ):
            return None
        binding = self.provenance.binding(node.id, node)
        if (
            not isinstance(binding, ast.Name)
            or binding in seen
            or self._is_skipped_enclosing_class_binding(binding, node)
            or (value := self._assigned_prior_value(binding, node)) is None
        ):
            return None
        if not isinstance((cached := self._static_str_len_cache.get(binding, _CACHE_MISS)), _CacheMiss):
            return cached
        result = self._static_str_bytes_length(value, seen=seen | {binding})
        self._static_str_len_cache[binding] = result
        return result

    def _is_skipped_enclosing_class_binding(self, binding: ast.AST, at: ast.AST) -> bool:
        binding_scope = self.provenance.scope(binding)
        return isinstance(binding_scope, ast.ClassDef) and binding_scope is not self.provenance.scope(at)

    def _static_int_expr(self, node: ast.expr, *, seen: frozenset[ast.AST] = frozenset(), depth: int = 0) -> int | None:
        if depth >= _MAX_RESOLVE_DEPTH:
            return None
        if (literal := _static_int(node)) is not None:
            return literal
        match node:
            case ast.UnaryOp(op=ast.USub() | ast.UAdd() as op, operand=operand):
                if (inner := self._static_int_expr(operand, seen=seen, depth=depth + 1)) is None:
                    return None
                return -inner if isinstance(op, ast.USub) else inner
            case ast.BinOp(op=ast.Add() | ast.Sub() | ast.Mult() as op, left=left, right=right):
                return self._eval_static_int_binop(op, left, right, seen=seen, depth=depth + 1)
            case ast.Name():
                return self._static_int_name(node, seen=seen, depth=depth + 1)
            case ast.Attribute():
                return self._static_int_imported(node)
            case _:
                return None

    def _eval_static_int_binop(
        self,
        op: ast.Add | ast.Sub | ast.Mult,
        left: ast.expr,
        right: ast.expr,
        *,
        seen: frozenset[ast.AST],
        depth: int,
    ) -> int | None:
        left_val = self._static_int_expr(left, seen=seen, depth=depth)
        right_val = self._static_int_expr(right, seen=seen, depth=depth)
        if (
            left_val is None
            or right_val is None
            or left_val.bit_length() > _MAX_STATIC_ARITH_BITS
            or right_val.bit_length() > _MAX_STATIC_ARITH_BITS
        ):
            return None
        return _apply_int_binop(op, left_val, right_val)

    def _static_int_name(self, node: ast.Name, *, seen: frozenset[ast.AST], depth: int) -> int | None:
        if (
            self.provenance.dynamic_namespace
            or self.provenance.wildcard
            or node.id in self.provenance.mutated
            or node.id in self.provenance.external_bindings
        ):
            return None
        binding = self.provenance.binding(node.id, node)
        if isinstance(binding, ast.alias):
            return self._static_int_imported(node)
        if (
            not isinstance(binding, ast.Name)
            or binding in seen
            or self._is_skipped_enclosing_class_binding(binding, node)
            or (value := self._assigned_prior_value(binding, node)) is None
        ):
            return None
        if not isinstance((cached := self._static_int_cache.get(binding, _CACHE_MISS)), _CacheMiss):
            return cached
        result = self._static_int_expr(value, seen=seen | {binding}, depth=depth)
        self._static_int_cache[binding] = result
        return result

    def _static_int_imported(self, expr: ast.Name | ast.Attribute) -> int | None:
        if self.provenance.dynamic_namespace or self.provenance.wildcard:
            return None
        root = _root_name(expr)
        if (
            root is None
            or root in self.provenance.mutated
            or not isinstance(self.provenance.binding(root, expr), ast.alias)
            or (resolved := self._resolve_symbol(expr)) is None
        ):
            return None
        attr_name = expr.attr if isinstance(expr, ast.Attribute) else resolved.symbol.name
        if any(
            attr.attr == attr_name and isinstance(attr.ctx, ast.Store | ast.Del)
            for attr in self.context.nodes(ast.Attribute)
        ):
            return None
        return self._resolve_unit_int_constant(resolved)

    def _resolve_unit_int_constant(self, resolved: _ResolvedSymbol) -> int | None:
        symbol = resolved.symbol
        if not isinstance((cached := self._unit_int_cache.get(symbol, _CACHE_MISS)), _CacheMiss):
            return cached
        provider = resolved.provider
        if (
            provider is None
            or provider.tree is None
            or not _is_static_int_provider(provider, self.contracts.imports_for(provider))
        ):
            return None
        rhs = _unique_module_assignment_value(provider.tree, symbol.name)
        result = (
            _eval_unit_int_expr(rhs, provider.tree, seen_names=frozenset({symbol.name})) if rhs is not None else None
        )
        self._unit_int_cache[symbol] = result
        return result

    def _is_nameable_call(self, call: ast.Call) -> bool:
        if isinstance(call.func, ast.Name) and call.func.id in _NAMEABLE_CONSTRUCTORS:
            return self.imports.builtin_is_unshadowed(call.func.id)
        if (
            self.imports.resolved_qualified_name(call.func) in _BUILTIN_SCALAR_QUALIFIED | {"builtins.type"}
            or self.imports.resolves(call.func, sources=_RE_SOURCES, symbol="compile")
            or self.imports.resolves(call.func, sources=_TEXTWRAP_SOURCES, symbol="dedent")
            or self._is_base64_bytes_call(call)
            or _is_bytes_fromhex_call(call.func, self.imports)
        ):
            return True
        if isinstance(call.func, ast.Attribute):
            if call.func.attr in _PURE_STR_BYTES_TRANSFORMS:
                return self._is_nameable_pure_str_bytes_call(call)
            if call.func.attr in _BOUNDED_WIDTH_STR_BYTES_TRANSFORMS:
                return self._is_bounded_width_str_or_bytes_call(call)
            if call.func.attr == "replace":
                return self._is_short_replace_call(call)
        if any(kw.arg is None or kw.arg == "__name__" for kw in call.keywords) and not _is_opaque_mapping_constructor(
            call.func, self.imports
        ):
            return True
        return (
            self._newtype_scalar_kind(call.func) is not None
            or self._is_enum_type(call.func)
            or self._scalar_subclass_kind(call.func) is not None
            or self._local_helper_scalar_kind(call) is not None
            or self._call_target_has_dunder_name(call.func)
        )

    def _is_nameable_pure_str_bytes_call(self, call: ast.Call) -> bool:
        if not isinstance(call.func, ast.Attribute) or not self._is_static_str_or_bytes_expr(call.func.value):
            return False
        if not self._table_flags_long_repeats:
            return True
        receiver_info = self._static_str_bytes_length(call.func.value)
        if receiver_info is not None and receiver_info.has_repeat:
            return self._is_short_repeated_transform_call(call, call.func.attr, receiver_info)
        if (
            call.func.attr == "join"
            and len(call.args) == 1
            and isinstance(call.args[0], ast.List | ast.Tuple)
            and any(
                (item_info := self._static_str_bytes_length(elt)) is not None and item_info.has_repeat
                for elt in call.args[0].elts
            )
            and (evaluated := self._static_str_bytes_value(call)) is not None
        ):
            return len(evaluated) <= _PYTEST_LONG_STR_CUTOFF
        return True

    def _is_short_repeated_transform_call(self, call: ast.Call, attr: str, receiver_info: _StaticStrLength) -> bool:
        if (evaluated := self._static_str_bytes_value(call)) is not None:
            return len(evaluated) <= _PYTEST_LONG_STR_CUTOFF
        if attr == "hex" and receiver_info.kind == "bytes":
            return self._is_short_hex_call(call, receiver_info.length)
        if attr in _NON_SHRINKING_CASE_METHODS or (attr == "encode" and len(call.args) <= 1 and not call.keywords):
            return receiver_info.length <= _PYTEST_LONG_STR_CUTOFF
        return True

    def _is_short_hex_call(self, call: ast.Call, byte_len: int) -> bool:
        if byte_len <= 0:
            return True
        if (
            any(isinstance(arg, ast.Starred) for arg in call.args)
            or any(kw.arg is None for kw in call.keywords)
            or _argument(call, 0, "sep") is None
        ):
            return 2 * byte_len <= _PYTEST_LONG_STR_CUTOFF
        bps_expr = _argument(call, 1, "bytes_per_sep")
        bps = 1 if bps_expr is None else self._static_int_expr(bps_expr)
        if bps is None or bps == 0:
            return 2 * byte_len <= _PYTEST_LONG_STR_CUTOFF
        return 2 * byte_len + (byte_len - 1) // abs(bps) <= _PYTEST_LONG_STR_CUTOFF

    def _is_bounded_width_str_or_bytes_call(self, call: ast.Call) -> bool:
        if (
            not isinstance(call.func, ast.Attribute)
            or not self._is_static_str_or_bytes_expr(call.func.value)
            or any(isinstance(arg, ast.Starred) for arg in call.args)
            or any(kw.arg is None for kw in call.keywords)
        ):
            return False
        width_expr = (
            call.args[0] if call.args else next((kw.value for kw in call.keywords if kw.arg == "tabsize"), None)
        )
        if width_expr is None and call.func.attr != "expandtabs":
            return False
        if not self._table_flags_long_repeats:
            return True
        width = 8 if width_expr is None else self._static_int_expr(width_expr)
        if width is None:
            return False
        if call.func.attr == "expandtabs":
            return self._is_short_expandtabs_call(call.func.value, width)
        receiver_info = self._static_str_bytes_length(call.func.value)
        if receiver_info is not None and receiver_info.has_repeat and receiver_info.length > _PYTEST_LONG_STR_CUTOFF:
            return False
        return width <= _PYTEST_LONG_STR_CUTOFF

    def _is_short_expandtabs_call(self, receiver_node: ast.expr, width: int) -> bool:
        if (receiver := self._static_str_bytes_value(receiver_node)) is None:
            if width >= 1 and (receiver_info := self._static_str_bytes_length(receiver_node)) is not None:
                return not receiver_info.has_repeat or receiver_info.length <= _PYTEST_LONG_STR_CUTOFF
            return True
        return not _expandtabs_exceeds_cutoff(receiver, width)

    def _is_base64_bytes_call(self, call: ast.Call) -> bool:
        return self.imports.resolved_symbol(call.func, sources=_BASE64_SOURCES) in _BASE64_BYTES_FUNCS

    def _is_short_replace_call(self, call: ast.Call) -> bool:
        if not isinstance(call.func, ast.Attribute):
            return False
        if not self._table_flags_long_repeats and self._is_static_str_or_bytes_expr(call.func.value):
            return True
        if (result := self._static_str_bytes_value(call)) is not None:
            return len(result) <= _PYTEST_LONG_STR_CUTOFF
        if (parsed := _parse_replace_args(call, self._static_int_expr)) is None:
            return False
        rec_info = self._static_str_bytes_length(call.func.value)
        if rec_info is None or not rec_info.has_repeat or rec_info.length <= _MAX_STATIC_STRING_LEN:
            return False
        old_info = self._static_str_bytes_length(parsed.old)
        new_info = self._static_str_bytes_length(parsed.new)
        if old_info is None or new_info is None or len({rec_info.kind, old_info.kind, new_info.kind}) != 1:
            return False
        return new_info.length < old_info.length

    def _is_static_str_or_bytes_expr(self, node: ast.expr, *, seen: frozenset[ast.AST] = frozenset()) -> bool:
        match node:
            case ast.Constant(value=value):
                return isinstance(value, (str, bytes))
            case ast.JoinedStr():
                return True
            case ast.BinOp(op=ast.Add(), left=left, right=right):
                return self._is_static_str_or_bytes_expr(left, seen=seen) and self._is_static_str_or_bytes_expr(
                    right, seen=seen
                )
            case ast.BinOp(op=ast.Mult(), left=left, right=right):
                return self._is_static_str_or_bytes_repeat(left, right, seen=seen)
            case ast.Name():
                return self._is_bound_str_or_bytes_name(node, seen=seen)
            case ast.Attribute():
                return self._is_str_or_bytes_enum_member(node)
            case ast.Call():
                return self._is_str_or_bytes_call(node, seen=seen)
            case _:
                return False

    def _is_static_str_or_bytes_repeat(self, left: ast.expr, right: ast.expr, *, seen: frozenset[ast.AST]) -> bool:
        if self._static_int_expr(right) is not None:
            return self._is_static_str_or_bytes_expr(left, seen=seen)
        if self._static_int_expr(left) is not None:
            return self._is_static_str_or_bytes_expr(right, seen=seen)
        return False

    def _is_str_or_bytes_enum_member(self, node: ast.Attribute) -> bool:
        if node.attr.startswith("__") and node.attr.endswith("__"):
            return False
        if self._str_or_bytes_enum_kind(node.value) is not None or (
            node.attr == "name" and isinstance(node.value, ast.Attribute) and self._is_enum_type(node.value.value)
        ):
            return True
        return (
            node.attr == "value"
            and isinstance(node.value, ast.Attribute)
            and self._str_or_bytes_enum_kind(node.value.value) is not None
        )

    def _is_bound_str_or_bytes_name(self, node: ast.Name, *, seen: frozenset[ast.AST]) -> bool:
        if node.id in self.provenance.mutated or node.id in self.provenance.external_bindings:
            return False
        binding = self.provenance.binding(node.id, node)
        if not isinstance(binding, ast.Name) or binding in seen:
            return False
        statement = self.context.parents.get(binding)
        if not isinstance(statement, ast.Assign | ast.AnnAssign) or statement.lineno >= node.lineno:
            return False
        if (cached := self._static_str_bytes_expr_cache.get(binding)) is not None:
            return cached
        value = self._assigned_prior_value(binding, node)
        result = (value is not None and self._is_static_str_or_bytes_expr(value, seen=seen | {binding})) or (
            isinstance(statement, ast.AnnAssign) and self._annotation_is_str_or_bytes(statement.annotation)
        )
        self._static_str_bytes_expr_cache[binding] = result
        return result

    def _is_str_or_bytes_call(self, call: ast.Call, *, seen: frozenset[ast.AST]) -> bool:
        if isinstance(call.func, ast.Name) and call.func.id in {"str", "bytes"}:
            return self.imports.builtin_is_unshadowed(call.func.id)
        if (
            self.imports.resolved_qualified_name(call.func) in {"builtins.str", "builtins.bytes"}
            or self.imports.resolves(call.func, sources=_TEXTWRAP_SOURCES, symbol="dedent")
            or self._is_base64_bytes_call(call)
            or _is_bytes_fromhex_call(call.func, self.imports)
        ):
            return True
        if isinstance(call.func, ast.Attribute) and call.func.attr in (
            _PURE_STR_BYTES_TRANSFORMS | _BOUNDED_WIDTH_STR_BYTES_TRANSFORMS | {"replace"}
        ):
            return self._is_static_str_or_bytes_expr(call.func.value, seen=seen)
        return (
            self._newtype_scalar_kind(call.func) in {"str", "bytes"}
            or self._scalar_subclass_kind(call.func) in {"str", "bytes"}
            or self._str_or_bytes_enum_kind(call.func) in {"str", "bytes"}
            or self._local_helper_scalar_kind(call) in {"str", "bytes"}
        )

    def _static_str_bytes_value(self, node: ast.expr, *, seen: frozenset[ast.AST] = frozenset()) -> str | bytes | None:
        match node:
            case ast.Constant(value=str() | bytes() as value):
                return value if len(value) <= _MAX_STATIC_STRING_LEN else None
            case ast.JoinedStr():
                return self._static_joined_str_value(node, seen=seen)
            case ast.Name():
                return self._static_name_value(node, seen=seen)
            case ast.Attribute():
                return self._static_str_bytes_enum_member_value(node, seen=seen)
            case ast.BinOp(op=ast.Add(), left=left, right=right):
                return self._static_concat_value(left, right, seen=seen)
            case ast.BinOp(op=ast.Mult(), left=left, right=right):
                return self._static_repeat_value(left, right, seen=seen)
            case ast.Call():
                return self._static_str_bytes_call_value(node, seen=seen)
            case _:
                return None

    def _static_str_bytes_enum_member_value(
        self, node: ast.Attribute, *, seen: frozenset[ast.AST]
    ) -> str | bytes | None:
        if node.attr.startswith("__") and node.attr.endswith("__"):
            return None
        if node.attr == "name" and isinstance(node.value, ast.Attribute) and self._is_enum_type(node.value.value):
            return node.value.attr if len(node.value.attr) <= _MAX_STATIC_STRING_LEN else None
        if node.attr == "value" and isinstance(node.value, ast.Attribute):
            return self._static_str_bytes_enum_member_value(node.value, seen=seen)
        if self.imports.resolved_qualified_name(node.value) == "http.HTTPMethod":
            member = HTTPMethod.__members__.get(node.attr)
            return member.value if member is not None else None
        if (enum_kind := self._str_or_bytes_enum_kind(node.value)) is None or (
            target := self._resolve_class_declaration(node.value)
        ) is None:
            return None
        declaration = target.declaration
        rhs = _unique_class_attribute_value(declaration, node.attr)
        if rhs is None or rhs in seen:
            return None
        cache_key = (declaration, node.attr)
        if not isinstance((cached := self._static_enum_member_val_cache.get(cache_key, _CACHE_MISS)), _CacheMiss):
            return cached
        result = self._eval_enum_member_rhs(target, node.attr, rhs, enum_kind=enum_kind, seen=seen | {rhs})
        self._static_enum_member_val_cache[cache_key] = result
        return result

    def _eval_enum_member_rhs(
        self,
        target: _ClassDeclaration,
        attr: str,
        rhs: ast.expr,
        *,
        enum_kind: str,
        seen: frozenset[ast.AST],
    ) -> str | bytes | None:
        declaration = target.declaration
        provider = target.provider
        if provider is None or provider is self.contracts.unit:
            if (evaluated := self._static_str_bytes_value(rhs, seen=seen)) is not None:
                return evaluated
            provider_imports = self.imports
        else:
            if isinstance(rhs, ast.Constant) and isinstance(rhs.value, (str, bytes)):
                return rhs.value if len(rhs.value) <= _MAX_STATIC_STRING_LEN else None
            provider_imports = self.contracts.imports_for(provider)
        if (
            enum_kind == "str"
            and len(attr) <= _MAX_STATIC_STRING_LEN
            and _is_plain_enum_auto_call(rhs, provider_imports)
            and not _class_defines_method(declaration, "_generate_next_value_")
        ):
            return attr.lower()
        return None

    def _static_joined_str_value(self, node: ast.JoinedStr, *, seen: frozenset[ast.AST]) -> str | None:
        parts: list[str] = []
        total = 0
        for value in node.values:
            match value:
                case ast.Constant(value=str() as text):
                    piece = text
                case ast.FormattedValue(value=expr, conversion=conversion, format_spec=None) if conversion in {
                    -1,
                    ord("s"),
                }:
                    evaluated = self._static_str_bytes_value(expr, seen=seen)
                    if isinstance(evaluated, str):
                        piece = evaluated
                    elif isinstance(expr, ast.Constant) and isinstance(expr.value, bool):
                        piece = str(expr.value)
                    elif (int_val := _static_int(expr)) is not None and int_val.bit_length() <= _MAX_STATIC_INT_BITS:
                        piece = str(int_val)
                    else:
                        return None
                case _:
                    return None
            total += len(piece)
            if total > _MAX_STATIC_STRING_LEN:
                return None
            parts.append(piece)
        return "".join(parts)

    def _static_repeat_value(
        self, left_node: ast.expr, right_node: ast.expr, *, seen: frozenset[ast.AST]
    ) -> str | bytes | None:
        if (count := self._static_int_expr(right_node)) is not None:
            seq = self._static_str_bytes_value(left_node, seen=seen)
        elif (count := self._static_int_expr(left_node)) is not None:
            seq = self._static_str_bytes_value(right_node, seen=seen)
        else:
            return None
        if seq is None:
            return None
        if count <= 0:
            return "" if isinstance(seq, str) else b""
        if count > _MAX_STATIC_STRING_LEN or len(seq) * count > _MAX_STATIC_STRING_LEN:
            return None
        return seq * count

    def _static_name_value(self, node: ast.Name, *, seen: frozenset[ast.AST]) -> str | bytes | None:
        if (
            self.provenance.dynamic_namespace
            or self.provenance.wildcard
            or node.id in self.provenance.mutated
            or node.id in self.provenance.external_bindings
        ):
            return None
        binding = self.provenance.binding(node.id, node)
        if (
            not isinstance(binding, ast.Name)
            or binding in seen
            or self._is_skipped_enclosing_class_binding(binding, node)
            or (value := self._assigned_prior_value(binding, node)) is None
        ):
            return None
        if not isinstance((cached := self._static_str_bytes_val_cache.get(binding, _CACHE_MISS)), _CacheMiss):
            return cached
        result = self._static_str_bytes_value(value, seen=seen | {binding})
        self._static_str_bytes_val_cache[binding] = result
        return result

    def _static_concat_value(
        self, left_node: ast.expr, right_node: ast.expr, *, seen: frozenset[ast.AST]
    ) -> str | bytes | None:
        left = self._static_str_bytes_value(left_node, seen=seen)
        right = self._static_str_bytes_value(right_node, seen=seen)
        match left, right:
            case str(), str() if len(left) + len(right) <= _MAX_STATIC_STRING_LEN:
                return left + right
            case bytes(), bytes() if len(left) + len(right) <= _MAX_STATIC_STRING_LEN:
                return left + right
            case _:
                return None

    def _static_str_bytes_call_value(self, call: ast.Call, *, seen: frozenset[ast.AST]) -> str | bytes | None:
        if any(isinstance(arg, ast.Starred) for arg in call.args) or any(kw.arg is None for kw in call.keywords):
            return None
        if len(call.args) == 1 and not call.keywords:
            if self.imports.resolves(call.func, sources=_TEXTWRAP_SOURCES, symbol="dedent"):
                inner = self._static_str_bytes_value(call.args[0], seen=seen)
                return textwrap.dedent(inner) if isinstance(inner, str) else None
            if self._is_str_or_bytes_wrapper(call.func):
                return self._static_str_bytes_value(call.args[0], seen=seen)
        if isinstance(call.func, ast.Attribute):
            return self._static_str_bytes_attr_call_value(call, call.func, seen=seen)
        return None

    def _static_str_bytes_attr_call_value(
        self, call: ast.Call, func: ast.Attribute, *, seen: frozenset[ast.AST]
    ) -> str | bytes | None:
        match func.attr:
            case "replace":
                return self._eval_replace(call, seen=seen)
            case "removeprefix" | "removesuffix":
                return self._eval_affix_method(call, seen=seen)
            case "encode" | "decode":
                return self._eval_codec_method(call, seen=seen)
            case "join":
                return self._eval_join_method(call, seen=seen)
            case "fromhex" if _is_bytes_fromhex_call(func, self.imports):
                return self._eval_fromhex(call, seen=seen)
            case attr if attr in _STATIC_STR_METHODS:
                return self._eval_simple_str_method(call, seen=seen)
            case _:
                return None

    def _is_str_or_bytes_wrapper(self, expr: ast.expr) -> bool:
        return (
            self._newtype_scalar_kind(expr) in {"str", "bytes"}
            or _builtin_scalar_kind(expr, self.imports) in {"str", "bytes"}
            or self._str_or_bytes_enum_kind(expr) in {"str", "bytes"}
            or self._scalar_subclass_kind(expr) in {"str", "bytes"}
        )

    def _eval_codec_method(self, call: ast.Call, *, seen: frozenset[ast.AST]) -> str | bytes | None:
        if not isinstance(call.func, ast.Attribute) or len(call.args) > 1 or call.keywords:
            return None
        receiver = self._static_str_bytes_value(call.func.value, seen=seen)
        encoding = "utf-8"
        if call.args:
            enc = self._static_str_bytes_value(call.args[0], seen=seen)
            if not isinstance(enc, str):
                return None
            encoding = enc
        try:
            if call.func.attr == "encode" and isinstance(receiver, str):
                result: str | bytes = receiver.encode(encoding)
            elif call.func.attr == "decode" and isinstance(receiver, bytes):
                result = receiver.decode(encoding)
            else:
                return None
        except LookupError, UnicodeError, ValueError:
            return None
        return result if len(result) <= _MAX_STATIC_STRING_LEN else None

    def _eval_join_method(self, call: ast.Call, *, seen: frozenset[ast.AST]) -> str | bytes | None:
        if (
            not isinstance(call.func, ast.Attribute)
            or len(call.args) != 1
            or call.keywords
            or not isinstance(call.args[0], ast.List | ast.Tuple)
            or (sep := self._static_str_bytes_value(call.func.value, seen=seen)) is None
        ):
            return None
        elts = call.args[0].elts
        return (
            self._join_str_elts(sep, elts, seen=seen)
            if isinstance(sep, str)
            else self._join_bytes_elts(sep, elts, seen=seen)
        )

    def _join_str_elts(self, sep: str, elts: Sequence[ast.expr], *, seen: frozenset[ast.AST]) -> str | None:
        parts: list[str] = []
        total = 0
        for elt in elts:
            item = self._static_str_bytes_value(elt, seen=seen)
            if not isinstance(item, str):
                return None
            total += len(item) + (len(sep) if parts else 0)
            if total > _MAX_STATIC_STRING_LEN:
                return None
            parts.append(item)
        return sep.join(parts)

    def _join_bytes_elts(self, sep: bytes, elts: Sequence[ast.expr], *, seen: frozenset[ast.AST]) -> bytes | None:
        parts: list[bytes] = []
        total = 0
        for elt in elts:
            item = self._static_str_bytes_value(elt, seen=seen)
            if not isinstance(item, bytes):
                return None
            total += len(item) + (len(sep) if parts else 0)
            if total > _MAX_STATIC_STRING_LEN:
                return None
            parts.append(item)
        return sep.join(parts)

    def _eval_fromhex(self, call: ast.Call, *, seen: frozenset[ast.AST]) -> bytes | None:
        if len(call.args) != 1 or call.keywords:
            return None
        raw = self._static_str_bytes_value(call.args[0], seen=seen)
        if not isinstance(raw, str):
            return None
        try:
            decoded = bytes.fromhex(raw)
        except ValueError:
            return None
        return decoded if len(decoded) <= _MAX_STATIC_STRING_LEN else None

    def _eval_affix_method(self, call: ast.Call, *, seen: frozenset[ast.AST]) -> str | bytes | None:
        if not isinstance(call.func, ast.Attribute) or len(call.args) != 1 or call.keywords:
            return None
        receiver = self._static_str_bytes_value(call.func.value, seen=seen)
        affix = self._static_str_bytes_value(call.args[0], seen=seen)
        match receiver, affix:
            case str(), str():
                return (
                    receiver.removeprefix(affix) if call.func.attr == "removeprefix" else receiver.removesuffix(affix)
                )
            case bytes(), bytes():
                return (
                    receiver.removeprefix(affix) if call.func.attr == "removeprefix" else receiver.removesuffix(affix)
                )
            case _:
                return None

    def _eval_replace(self, call: ast.Call, *, seen: frozenset[ast.AST]) -> str | bytes | None:
        if (
            not isinstance(call.func, ast.Attribute)
            or (parsed := _parse_replace_args(call, self._static_int_expr)) is None
        ):
            return None
        receiver = self._static_str_bytes_value(call.func.value, seen=seen)
        old_val = self._static_str_bytes_value(parsed.old, seen=seen)
        new_val = self._static_str_bytes_value(parsed.new, seen=seen)
        match receiver, old_val, new_val:
            case str(), str(), str():
                return _safe_replace_str(receiver, old=old_val, new=new_val, limit=parsed.limit)
            case bytes(), bytes(), bytes():
                return _safe_replace_bytes(receiver, old=old_val, new=new_val, limit=parsed.limit)
            case _:
                return None

    def _eval_simple_str_method(self, call: ast.Call, *, seen: frozenset[ast.AST]) -> str | bytes | None:
        if (
            not isinstance(call.func, ast.Attribute)
            or call.keywords
            or (receiver := self._static_str_bytes_value(call.func.value, seen=seen)) is None
        ):
            return None
        method = call.func.attr
        if method in {"strip", "lstrip", "rstrip"}:
            return self._eval_strip_method(receiver, method, call.args, seen=seen)
        if call.args:
            return None
        match receiver:
            case str():
                return _apply_str_case(receiver, method)
            case bytes() if method != "casefold":
                return _apply_bytes_case(receiver, method)
            case _:
                return None

    def _eval_strip_method(
        self, receiver: str | bytes, method: str, args: Sequence[ast.expr], *, seen: frozenset[ast.AST]
    ) -> str | bytes | None:
        if len(args) > 1:
            return None
        chars = self._static_str_bytes_value(args[0], seen=seen) if args else None
        if args and chars is None:
            return None
        match receiver, chars:
            case str(), str() | None:
                return _apply_str_strip(receiver, method, chars)
            case bytes(), bytes() | None:
                return _apply_bytes_strip(receiver, method, chars)
            case _:
                return None

    def _assigned_prior_value(self, binding: ast.Name, at: ast.expr) -> ast.expr | None:
        statement = self.context.parents.get(binding)
        if (
            not isinstance(statement, ast.Assign | ast.AnnAssign)
            or (isinstance(statement, ast.Assign) and len(statement.targets) != 1)
            or not isinstance(
                self.context.parents.get(statement),
                ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
            )
            or statement.value is None
        ):
            return None
        return statement.value if statement.lineno < at.lineno else None

    def _annotation_is_str_or_bytes(self, annotation: ast.expr) -> bool:
        resolved = self._resolve_local_type_alias(annotation)
        if isinstance(resolved, ast.Subscript) and self.imports.resolves(
            resolved.value, sources=TYPING_SOURCES, symbol="Final"
        ):
            resolved = self._resolve_local_type_alias(resolved.slice)
        return resolved is not None and self._local_scalar_type_expr_kind(resolved) in {"str", "bytes"}

    def _resolve_local_type_alias(self, expr: ast.expr, *, seen: frozenset[str] = frozenset()) -> ast.expr | None:
        resolved = self.context.annotation_semantics.resolve_alias(expr)
        tree = self.context.tree
        visited = set(seen)
        while (
            resolved is not None
            and isinstance(resolved, ast.Name)
            and resolved.id not in visited
            and len(visited) < _MAX_RESOLVE_DEPTH
            and tree is not None
        ):
            if resolved.id in self.provenance.mutated or resolved.id in self.provenance.external_bindings:
                break
            rhs = _unique_module_assignment_value(tree, resolved.id)
            if rhs is None or not _is_plain_type_alias_rhs(rhs):
                break
            visited.add(resolved.id)
            resolved = self.context.annotation_semantics.resolve_alias(rhs)
        return resolved

    def _local_helper_scalar_kind(self, call: ast.Call) -> str | None:
        if not isinstance(call.func, ast.Name) or call.func.id in self.provenance.mutated:
            return None
        binding = self.provenance.binding(call.func.id, call)
        if (
            not isinstance(binding, ast.FunctionDef)
            or binding.returns is None
            or has_own_yield(binding)
            or not all(
                self.imports.resolved_qualified_name(dec.func if isinstance(dec, ast.Call) else dec)
                in _TRANSPARENT_HELPER_DECORATORS
                for dec in binding.decorator_list
            )
            or (ret := self._resolve_local_type_alias(binding.returns)) is None
        ):
            return None
        return self._local_scalar_type_expr_kind(ret)

    def _local_scalar_type_expr_kind(
        self,
        expr: ast.expr,
        *,
        seen: frozenset[SymbolRef] = frozenset(),
        depth: int = 0,
    ) -> str | None:
        if depth >= _MAX_RESOLVE_DEPTH or (resolved := self._resolve_local_type_alias(expr)) is None:
            return None
        if (compound := self._compound_scalar_type_kind(resolved, seen=seen, depth=depth)) is not None:
            return compound
        if (
            _is_none_type(resolved, self.imports)
            or _is_pattern_type(resolved, self.imports)
            or _is_type_annotation(resolved, self.imports)
        ):
            return "scalar"
        if (builtin_kind := _builtin_scalar_kind(resolved, self.imports)) is not None:
            return builtin_kind
        if (kind := self._newtype_scalar_kind(resolved, seen=seen)) is not None:
            return kind
        if (subclass_kind := self._scalar_subclass_kind(resolved)) is not None:
            return subclass_kind
        if (enum_kind := self._str_or_bytes_enum_kind(resolved)) is not None:
            return enum_kind
        return "scalar" if self._is_enum_type(resolved) else None

    def _compound_scalar_type_kind(self, resolved: ast.expr, *, seen: frozenset[SymbolRef], depth: int) -> str | None:
        if isinstance(resolved, ast.Subscript) and self.imports.resolves(
            resolved.value, sources=TYPING_SOURCES, symbol="Annotated"
        ):
            inner = resolved.slice.elts[0] if isinstance(resolved.slice, ast.Tuple) and resolved.slice.elts else None
            return self._local_scalar_type_expr_kind(inner, seen=seen, depth=depth + 1) if inner is not None else None
        if (members := union_members(resolved, self.imports)) is not None:
            return _combine_scalar_kinds(
                [self._local_scalar_type_expr_kind(member, seen=seen, depth=depth + 1) for member in members]
            )
        if isinstance(resolved, ast.Subscript) and self.imports.resolves(
            resolved.value, sources=TYPING_SOURCES, symbol="Literal"
        ):
            args = list(resolved.slice.elts) if isinstance(resolved.slice, ast.Tuple) else [resolved.slice]
            return _combine_scalar_kinds([self._literal_arg_scalar_kind(arg, depth=depth + 1) for arg in args])
        return None

    def _literal_arg_scalar_kind(self, arg: ast.expr, *, depth: int) -> str | None:
        if depth >= _MAX_RESOLVE_DEPTH:
            return None
        match arg:
            case ast.Constant(value=None):
                return "scalar"
            case ast.Constant(value=str()):
                return "str"
            case ast.Constant(value=bytes()):
                return "bytes"
            case ast.Constant(value=int() | bool()):
                return "scalar"
            case ast.UnaryOp() if _static_int(arg) is not None:
                return "scalar"
            case ast.Attribute() if not (arg.attr.startswith("__") and arg.attr.endswith("__")):
                if (enum_kind := self._str_or_bytes_enum_kind(arg.value)) is not None:
                    return enum_kind
                return "scalar" if self._is_enum_type(arg.value) else None
            case ast.Subscript() if self.imports.resolves(arg.value, sources=TYPING_SOURCES, symbol="Literal"):
                nested = list(arg.slice.elts) if isinstance(arg.slice, ast.Tuple) else [arg.slice]
                return _combine_scalar_kinds([self._literal_arg_scalar_kind(item, depth=depth + 1) for item in nested])
            case _:
                return None

    def _unit_scalar_type_expr_kind(
        self,
        expr: ast.expr,
        imports: ImportIndex,
        unit: SourceUnit,
        *,
        seen: frozenset[SymbolRef] = frozenset(),
    ) -> str | None:
        if _is_pattern_type(expr, imports):
            return "scalar"
        if (builtin_kind := _builtin_scalar_kind(expr, imports)) is not None:
            return builtin_kind
        if (resolved := self._resolve_symbol_in_unit(expr, unit)) is None:
            return None
        if (kind := self._resolve_unit_newtype_kind(resolved, seen=seen)) is not None:
            return kind
        if (subclass_kind := self._symbol_scalar_subclass_kind(resolved)) is not None:
            return subclass_kind
        if (enum_kind := self._symbol_str_or_bytes_enum_kind(resolved)) is not None:
            return enum_kind
        return "scalar" if self._symbol_is_enum(resolved) else None

    def _newtype_scalar_kind(
        self,
        expr: ast.expr,
        *,
        seen: frozenset[SymbolRef] = frozenset(),
        local_seen: frozenset[ast.AST] = frozenset(),
    ) -> str | None:
        root = _root_name(expr)
        if root is None or root in self.provenance.mutated:
            return None
        binding = self.provenance.binding(root, expr)
        if isinstance(expr, ast.Name) and isinstance(binding, ast.Name):
            return self._local_newtype_scalar_kind(expr, binding, seen=seen, local_seen=local_seen)
        if not isinstance(binding, ast.alias):
            return None
        resolved = self._resolve_symbol(expr)
        return self._resolve_unit_newtype_kind(resolved, seen=seen) if resolved is not None else None

    def _local_newtype_scalar_kind(
        self,
        expr: ast.Name,
        binding: ast.Name,
        *,
        seen: frozenset[SymbolRef],
        local_seen: frozenset[ast.AST],
    ) -> str | None:
        if binding in local_seen:
            return None
        value = self._assigned_prior_value(binding, expr)
        if isinstance(value, ast.Name | ast.Attribute):
            return self._newtype_scalar_kind(value, seen=seen, local_seen=local_seen | {binding})
        if (
            not (
                isinstance(value, ast.Call)
                and self.imports.resolves(value.func, sources=TYPING_SOURCES, symbol="NewType")
            )
            or (carrier := _newtype_carrier_arg(value)) is None
        ):
            return None
        if _is_pattern_type(carrier, self.imports):
            return "scalar"
        if (builtin_kind := _builtin_scalar_kind(carrier, self.imports)) is not None:
            return builtin_kind
        if (subclass_kind := self._scalar_subclass_kind(carrier)) is not None:
            return subclass_kind
        if (enum_kind := self._str_or_bytes_enum_kind(carrier)) is not None:
            return enum_kind
        if self._is_enum_type(carrier):
            return "scalar"
        return self._newtype_scalar_kind(carrier, seen=seen, local_seen=local_seen | {binding})

    def _resolve_unit_newtype_kind(self, resolved: _ResolvedSymbol, *, seen: frozenset[SymbolRef]) -> str | None:
        symbol = resolved.symbol
        if not isinstance((cached := self._newtype_cache.get(symbol, _CACHE_MISS)), _CacheMiss):
            return cached
        provider = resolved.provider
        if symbol in seen or len(seen) >= _MAX_RESOLVE_DEPTH or provider is None or provider.tree is None:
            return None
        rhs = _unique_module_assignment_value(provider.tree, symbol.name)
        if isinstance(rhs, ast.Name | ast.Attribute):
            target = self._resolve_symbol_in_unit(rhs, provider)
            result = self._resolve_unit_newtype_kind(target, seen=seen | {symbol}) if target is not None else None
            self._newtype_cache[symbol] = result
            return result
        if not isinstance(rhs, ast.Call):
            self._newtype_cache[symbol] = None
            return None
        provider_imports = self.contracts.imports_for(provider)
        if not provider_imports.resolves(rhs.func, sources=TYPING_SOURCES, symbol="NewType"):
            self._newtype_cache[symbol] = None
            return None
        carrier = _newtype_carrier_arg(rhs)
        result = (
            self._unit_scalar_type_expr_kind(carrier, provider_imports, provider, seen=seen | {symbol})
            if carrier is not None
            else None
        )
        self._newtype_cache[symbol] = result
        return result

    def _str_or_bytes_enum_kind(self, expr: ast.expr, *, local_seen: frozenset[ast.AST] = frozenset()) -> str | None:
        if self.imports.resolved_qualified_name(expr) in _STR_ENUM_BASES:
            return "str"
        root = _root_name(expr)
        if root is None or root in self.provenance.mutated:
            return None
        binding = self.provenance.binding(root, expr)
        if isinstance(expr, ast.Name) and isinstance(binding, ast.Name):
            if binding in local_seen:
                return None
            value = self._assigned_prior_value(binding, expr)
            if isinstance(value, ast.Name | ast.Attribute):
                return self._str_or_bytes_enum_kind(value, local_seen=local_seen | {binding})
            return None
        if not isinstance(binding, ast.alias | ast.ClassDef):
            return None
        if (
            isinstance(expr, ast.Name)
            and isinstance(binding, ast.ClassDef)
            and self.context.parents.get(binding) is not self.context.tree
        ):
            return self._local_class_str_or_bytes_enum_kind(binding, seen=local_seen)
        if (resolved := self._resolve_symbol(expr)) is not None:
            return self._symbol_str_or_bytes_enum_kind(resolved)
        if isinstance(expr, ast.Name) and isinstance(binding, ast.ClassDef):
            return self._local_class_str_or_bytes_enum_kind(binding, seen=local_seen)
        return None

    def _symbol_str_or_bytes_enum_kind(self, resolved: _ResolvedSymbol) -> str | None:
        symbol = resolved.symbol
        if f"{symbol.module}.{symbol.name}" in _STR_ENUM_BASES:
            return "str"
        if not isinstance((cached := self._str_bytes_enum_cache.get(symbol, _CACHE_MISS)), _CacheMiss):
            return cached
        provider = resolved.provider
        result: str | None = None
        if provider is not None and provider.tree is not None:
            if self.contracts.project.class_inherits_from(provider, symbol.name, _STR_ENUM_BASES):
                result = "str"
            elif self._symbol_is_enum(resolved):
                subclass_kind = self._symbol_scalar_subclass_kind(resolved)
                if subclass_kind in {"str", "bytes"}:
                    result = subclass_kind
        self._str_bytes_enum_cache[symbol] = result
        return result

    def _local_class_str_or_bytes_enum_kind(
        self, declaration: ast.ClassDef, *, seen: frozenset[ast.AST] = frozenset()
    ) -> str | None:
        if declaration in seen or len(seen) >= _MAX_RESOLVE_DEPTH:
            return None
        next_seen = seen | {declaration}
        is_enum = False
        scalar_kind: str | None = None
        for base in declaration.bases:
            if self.imports.resolved_qualified_name(base) in _STR_ENUM_BASES:
                return "str"
            if self.imports.resolved_qualified_name(base) in _ENUM_BASES:
                is_enum = True
            if (builtin_kind := _builtin_scalar_kind(base, self.imports)) in {"str", "bytes"}:
                scalar_kind = builtin_kind
            elif (base_enum_kind := self._str_or_bytes_enum_kind(base, local_seen=next_seen)) is not None:
                return base_enum_kind
            elif (
                isinstance(base, ast.Name)
                and isinstance((base_binding := self.provenance.binding(base.id, base)), ast.ClassDef)
                and (nested := self._local_class_str_or_bytes_enum_kind(base_binding, seen=next_seen)) is not None
            ):
                return nested
            elif (subclass_kind := self._scalar_subclass_kind(base, local_seen=next_seen)) in {"str", "bytes"}:
                scalar_kind = subclass_kind
        return scalar_kind if is_enum else None

    def _scalar_subclass_kind(self, expr: ast.expr, *, local_seen: frozenset[ast.AST] = frozenset()) -> str | None:
        root = _root_name(expr)
        if root is None or root in self.provenance.mutated:
            return None
        binding = self.provenance.binding(root, expr)
        if isinstance(expr, ast.Name) and isinstance(binding, ast.Name):
            if binding in local_seen:
                return None
            value = self._assigned_prior_value(binding, expr)
            if isinstance(value, ast.Name | ast.Attribute):
                if (builtin_kind := _builtin_scalar_kind(value, self.imports)) is not None:
                    return builtin_kind
                return self._scalar_subclass_kind(value, local_seen=local_seen | {binding})
            return None
        if not isinstance(binding, ast.alias | ast.ClassDef):
            return None
        if (
            isinstance(expr, ast.Name)
            and isinstance(binding, ast.ClassDef)
            and self.context.parents.get(binding) is not self.context.tree
        ):
            return self._local_class_scalar_kind(binding, seen=local_seen)
        if (resolved := self._resolve_symbol(expr)) is not None:
            return self._symbol_scalar_subclass_kind(resolved)
        if isinstance(expr, ast.Name) and isinstance(binding, ast.ClassDef):
            return self._local_class_scalar_kind(binding, seen=local_seen)
        return None

    def _symbol_scalar_subclass_kind(self, resolved: _ResolvedSymbol) -> str | None:
        symbol = resolved.symbol
        if not isinstance((cached := self._scalar_subclass_cache.get(symbol, _CACHE_MISS)), _CacheMiss):
            return cached
        provider = resolved.provider
        project = self.contracts.project
        result: str | None = None
        if project.symbol_inherits_builtin(symbol, frozenset({"str"})) or (
            provider is not None
            and provider.tree is not None
            and project.class_inherits_from(provider, symbol.name, frozenset({"builtins.str"}))
        ):
            result = "str"
        elif project.symbol_inherits_builtin(symbol, frozenset({"bytes"})) or (
            provider is not None
            and provider.tree is not None
            and project.class_inherits_from(provider, symbol.name, frozenset({"builtins.bytes"}))
        ):
            result = "bytes"
        elif project.symbol_inherits_builtin(symbol, _SCALAR_TYPES) or (
            provider is not None
            and provider.tree is not None
            and project.class_inherits_from(provider, symbol.name, _BUILTIN_SCALAR_QUALIFIED)
        ):
            result = "scalar"
        self._scalar_subclass_cache[symbol] = result
        return result

    def _local_class_scalar_kind(
        self, declaration: ast.ClassDef, *, seen: frozenset[ast.AST] = frozenset()
    ) -> str | None:
        if declaration in seen or len(seen) >= _MAX_RESOLVE_DEPTH:
            return None
        next_seen = seen | {declaration}
        found: str | None = None
        for base in declaration.bases:
            kind = _builtin_scalar_kind(base, self.imports)
            if (
                kind is None
                and (base_root := _root_name(base)) is not None
                and base_root not in self.provenance.mutated
            ):
                base_binding = self.provenance.binding(base_root, base)
                if (
                    isinstance(base, ast.Name)
                    and isinstance(base_binding, ast.ClassDef)
                    and self.context.parents.get(base_binding) is not self.context.tree
                ):
                    kind = self._local_class_scalar_kind(base_binding, seen=next_seen)
                elif isinstance(base_binding, ast.alias | ast.ClassDef):
                    resolved = self._resolve_symbol(base)
                    kind = self._symbol_scalar_subclass_kind(resolved) if resolved is not None else None
            if kind in {"str", "bytes"}:
                return kind
            if kind is not None:
                found = kind
        return found

    def _is_enum_type(self, expr: ast.expr, *, local_seen: frozenset[ast.AST] = frozenset()) -> bool:
        if self.imports.resolved_qualified_name(expr) in _STDLIB_ENUMS:
            return True
        root = _root_name(expr)
        if root is None or root in self.provenance.mutated:
            return False
        binding = self.provenance.binding(root, expr)
        if isinstance(expr, ast.Name) and isinstance(binding, ast.Name):
            if binding in local_seen:
                return False
            value = self._assigned_prior_value(binding, expr)
            if isinstance(value, ast.Name | ast.Attribute):
                return self._is_enum_type(value, local_seen=local_seen | {binding})
            return False
        if not isinstance(binding, ast.alias | ast.ClassDef):
            return False
        if (
            isinstance(expr, ast.Name)
            and isinstance(binding, ast.ClassDef)
            and self.context.parents.get(binding) is not self.context.tree
        ):
            return self._local_class_is_enum(binding, seen=local_seen)
        resolved = self._resolve_symbol(expr)
        if resolved is not None and self._symbol_is_enum(resolved):
            return True
        if isinstance(expr, ast.Name) and isinstance(binding, ast.ClassDef):
            return self._local_class_is_enum(binding, seen=local_seen)
        return False

    def _local_class_is_enum(self, declaration: ast.ClassDef, *, seen: frozenset[ast.AST] = frozenset()) -> bool:
        if declaration in seen or len(seen) >= _MAX_RESOLVE_DEPTH:
            return False
        next_seen = seen | {declaration}
        for base in declaration.bases:
            if self.imports.resolved_qualified_name(base) in _ENUM_BASES:
                return True
            base_root = _root_name(base)
            if base_root is None or base_root in self.provenance.mutated:
                continue
            base_binding = self.provenance.binding(base_root, base)
            if isinstance(base, ast.Name) and isinstance(base_binding, ast.ClassDef):
                if self._local_class_is_enum(base_binding, seen=next_seen):
                    return True
            elif isinstance(base_binding, ast.alias | ast.ClassDef):
                resolved = self._resolve_symbol(base)
                if resolved is not None and self._symbol_is_enum(resolved):
                    return True
        return False

    def _call_target_has_dunder_name(self, expr: ast.expr, *, local_seen: frozenset[ast.AST] = frozenset()) -> bool:
        root = _root_name(expr)
        if root is None or root in self.provenance.mutated:
            return False
        binding = self.provenance.binding(root, expr)
        if isinstance(expr, ast.Name) and isinstance(binding, ast.Name):
            if binding in local_seen:
                return False
            value = self._assigned_prior_value(binding, expr)
            if isinstance(value, ast.Name | ast.Attribute):
                return self._call_target_has_dunder_name(value, local_seen=local_seen | {binding})
            return False
        if not isinstance(binding, ast.alias | ast.ClassDef):
            return False
        if (
            isinstance(expr, ast.Name)
            and isinstance(binding, ast.ClassDef)
            and self.context.parents.get(binding) is not self.context.tree
        ):
            return self._local_class_has_dunder_name(binding, seen=local_seen)
        resolved = self._resolve_symbol(expr)
        if resolved is None or resolved.provider is None or resolved.provider.tree is None:
            return (
                isinstance(expr, ast.Name)
                and isinstance(binding, ast.ClassDef)
                and self._local_class_has_dunder_name(binding, seen=local_seen)
            )
        declaration = _unique_class_definition(resolved.provider.tree, resolved.symbol.name)
        return declaration is not None and self._class_hierarchy_has_dunder_name(resolved.symbol, declaration)

    def _local_class_has_dunder_name(
        self, declaration: ast.ClassDef, *, seen: frozenset[ast.AST] = frozenset()
    ) -> bool:
        if declaration in seen or len(seen) >= _MAX_RESOLVE_DEPTH:
            return False
        if _class_body_defines_dunder_name(declaration):
            return True
        next_seen = seen | {declaration}
        for base in declaration.bases:
            base_root = _root_name(base)
            if base_root is None or base_root in self.provenance.mutated:
                continue
            base_binding = self.provenance.binding(base_root, base)
            if isinstance(base, ast.Name) and isinstance(base_binding, ast.ClassDef):
                if self._local_class_has_dunder_name(base_binding, seen=next_seen):
                    return True
            elif isinstance(base_binding, ast.alias | ast.ClassDef):
                resolved = self._resolve_symbol(base)
                if (
                    resolved is not None
                    and resolved.provider is not None
                    and resolved.provider.tree is not None
                    and (base_decl := _unique_class_definition(resolved.provider.tree, resolved.symbol.name))
                    is not None
                    and self._class_hierarchy_has_dunder_name(resolved.symbol, base_decl)
                ):
                    return True
        return False

    def _resolve_class_declaration(
        self, expr: ast.expr, *, local_seen: frozenset[ast.AST] = frozenset()
    ) -> _ClassDeclaration | None:
        root = _root_name(expr)
        if root is None or root in self.provenance.mutated:
            return None
        binding = self.provenance.binding(root, expr)
        if isinstance(expr, ast.Name) and isinstance(binding, ast.Name):
            if binding in local_seen:
                return None
            value = self._assigned_prior_value(binding, expr)
            if isinstance(value, ast.Name | ast.Attribute):
                return self._resolve_class_declaration(value, local_seen=local_seen | {binding})
            return None
        if not isinstance(binding, ast.alias | ast.ClassDef):
            return None
        if (
            isinstance(expr, ast.Name)
            and isinstance(binding, ast.ClassDef)
            and self.context.parents.get(binding) is not self.context.tree
        ):
            return _ClassDeclaration(binding, self.contracts.unit)
        resolved = self._resolve_symbol(expr)
        if (
            resolved is not None
            and resolved.provider is not None
            and resolved.provider.tree is not None
            and (declaration := _unique_class_definition(resolved.provider.tree, resolved.symbol.name)) is not None
        ):
            return _ClassDeclaration(declaration, resolved.provider)
        if isinstance(expr, ast.Name) and isinstance(binding, ast.ClassDef):
            return _ClassDeclaration(binding, self.contracts.unit)
        return None

    def _symbol_is_enum(self, resolved: _ResolvedSymbol) -> bool:
        symbol = resolved.symbol
        if f"{symbol.module}.{symbol.name}" in _STDLIB_ENUMS:
            return True
        if (cached := self._enum_cache.get(symbol)) is not None:
            return cached
        provider = resolved.provider
        result = (
            provider is not None
            and provider.tree is not None
            and self.contracts.project.class_inherits_from(provider, symbol.name, _ENUM_BASES)
        )
        self._enum_cache[symbol] = result
        return result

    def _is_provably_opaque_constructor_call(self, call: ast.Call) -> bool:
        if any(kw.arg is None or kw.arg == "__name__" for kw in call.keywords):
            return False
        if isinstance(call.func, ast.Name) and call.func.id in _BUILTIN_EXCEPTIONS:
            return self.imports.builtin_is_unshadowed(call.func.id)
        if self.imports.resolved_qualified_name(call.func) in _BUILTIN_EXCEPTION_QUALIFIED:
            return True
        resolved = self._constructor_symbol(call.func)
        if resolved is None or resolved.provider is None or resolved.provider.tree is None:
            return False
        return self._symbol_is_opaque_class(resolved.symbol, resolved.provider)

    def _constructor_symbol(self, func: ast.expr) -> _ResolvedSymbol | None:
        root = _root_name(func)
        if (
            root is None
            or root in self.provenance.mutated
            or not isinstance(self.provenance.binding(root, func), ast.alias | ast.ClassDef)
        ):
            return None
        return self._resolve_symbol(func)

    def _symbol_is_opaque_class(self, symbol: SymbolRef, provider: SourceUnit) -> bool:
        if (cached := self._opaque_class_cache.get(symbol)) is not None:
            return cached
        result = self._compute_symbol_is_opaque_class(symbol, provider)
        self._opaque_class_cache[symbol] = result
        return result

    def _compute_symbol_is_opaque_class(self, symbol: SymbolRef, provider: SourceUnit) -> bool:
        if provider.tree is None or (declaration := _unique_class_definition(provider.tree, symbol.name)) is None:
            return False
        project = self.contracts.project
        if project.class_inherits_from(
            provider, symbol.name, _ENUM_BASES | _NAMEDTUPLE_BASES
        ) or project.symbol_inherits_builtin(symbol, _SCALAR_TYPES):
            return False
        is_model = project.class_inherits_from(provider, symbol.name, _OPAQUE_MODEL_BASES)
        is_exception = project.symbol_inherits_builtin(symbol, _BUILTIN_EXCEPTIONS) or project.class_inherits_from(
            provider, symbol.name, _BUILTIN_EXCEPTION_QUALIFIED
        )
        is_dataclass = self._class_is_dataclass(symbol, provider, declaration)
        if not (is_model or is_exception or is_dataclass):
            return False
        return not self._class_hierarchy_has_dunder_name(symbol, declaration)

    def _class_is_dataclass(self, symbol: SymbolRef, provider: SourceUnit, declaration: ast.ClassDef) -> bool:
        if _has_dataclass_decorator(declaration, self.contracts.imports_for(provider)):
            return True
        for ancestor in self.contracts.project.ancestors(symbol):
            ancestor_unit = self._source_unit_for_module(ancestor.module)
            if ancestor_unit is None or ancestor_unit.tree is None:
                continue
            ancestor_decl = _unique_class_definition(ancestor_unit.tree, ancestor.name)
            if ancestor_decl is not None and _has_dataclass_decorator(
                ancestor_decl, self.contracts.imports_for(ancestor_unit)
            ):
                return True
        return False

    def _class_hierarchy_has_dunder_name(self, symbol: SymbolRef, declaration: ast.ClassDef) -> bool:
        if _class_body_defines_dunder_name(declaration):
            return True
        for ancestor in self.contracts.project.ancestors(symbol):
            ancestor_unit = self._source_unit_for_module(ancestor.module)
            if ancestor_unit is None or ancestor_unit.tree is None:
                continue
            ancestor_decl = _unique_class_definition(ancestor_unit.tree, ancestor.name)
            if ancestor_decl is not None and _class_body_defines_dunder_name(ancestor_decl):
                return True
        return False

    def _source_unit_for_module(self, module: str) -> SourceUnit | None:
        project = self.contracts.project
        if (direct := project.source_unit(module)) is not None:
            return direct
        if "." not in module:
            return None
        cache = _MODULE_SUFFIX_CACHE.get(project)
        if cache is None:
            cache = {}
            _MODULE_SUFFIX_CACHE[project] = cache
        if not isinstance((cached := cache.get(module, _CACHE_MISS)), _CacheMiss):
            return cached
        suffix = f".{module}"
        matches = [unit for unit in project.source_units if unit.module is not None and unit.module.endswith(suffix)]
        found = matches[0] if len(matches) == 1 else None
        cache[module] = found
        return found

    def _resolve_symbol(self, expression: ast.expr) -> _ResolvedSymbol | None:
        owner = self.contracts.unit
        return self._resolve_symbol_in_unit(expression, owner) if owner is not None else None

    def _resolve_symbol_in_unit(self, expression: ast.expr, owner: SourceUnit) -> _ResolvedSymbol | None:
        if (symbol := self.contracts.project.resolve(owner, expression)) is None:
            return None
        return self._follow_symbol_chain(symbol).resolved

    def _follow_symbol_chain(self, symbol: SymbolRef) -> _SymbolChain:
        seen: set[SymbolRef] = set()
        intermediates: list[SourceUnit] = []
        current = symbol
        while current not in seen and len(seen) < _MAX_RESOLVE_DEPTH:
            seen.add(current)
            provider = self._source_unit_for_module(current.module)
            if provider is None or provider.tree is None:
                return _SymbolChain(_ResolvedSymbol(current, None), tuple(intermediates))
            canonical = SymbolRef(provider.module, current.name) if provider.module is not None else current
            if _module_defines_symbol(provider.tree, canonical.name):
                return _SymbolChain(_ResolvedSymbol(canonical, provider), tuple(intermediates))
            reexport = provider.imports.get(canonical.name)
            if reexport is None or reexport == canonical:
                return _SymbolChain(_ResolvedSymbol(canonical, provider), tuple(intermediates))
            intermediates.append(provider)
            current = reexport
        return _SymbolChain(_ResolvedSymbol(current, None), tuple(intermediates))


def _unnamed_param_args(case: ast.Call) -> Sequence[ast.expr] | None:
    if any(keyword.arg is None for keyword in case.keywords):
        return None
    case_id = next((keyword.value for keyword in case.keywords if keyword.arg == "id"), None)
    if not case.args or (case_id is not None and not _is_none(case_id)):
        return None
    return case.args


def _combine_scalar_kinds(kinds: Sequence[str | None]) -> Literal["str", "bytes", "scalar"] | None:
    if not kinds or any(kind is None for kind in kinds):
        return None
    unique = set(kinds)
    if unique == {"str"}:
        return "str"
    if unique == {"bytes"}:
        return "bytes"
    return "scalar"


def _is_none_type(expr: ast.expr, imports: ImportIndex) -> bool:
    return _is_none(expr) or imports.resolves(expr, sources=_TYPES_SOURCES, symbol="NoneType")


def _is_pattern_type(expr: ast.expr, imports: ImportIndex) -> bool:
    target = expr.value if isinstance(expr, ast.Subscript) else expr
    return imports.resolves(target, sources=_RE_SOURCES | TYPING_SOURCES, symbol="Pattern")


def _is_type_annotation(expr: ast.expr, imports: ImportIndex) -> bool:
    target = expr.value if isinstance(expr, ast.Subscript) else expr
    if isinstance(target, ast.Name) and target.id == "type":
        return imports.builtin_is_unshadowed("type")
    return imports.resolved_qualified_name(target) == "builtins.type" or imports.resolves(
        target, sources=TYPING_SOURCES, symbol="Type"
    )


def _is_bytes_fromhex_call(func: ast.expr, imports: ImportIndex) -> bool:
    if not isinstance(func, ast.Attribute) or func.attr != "fromhex":
        return False
    if isinstance(func.value, ast.Name) and func.value.id == "bytes":
        return imports.builtin_is_unshadowed("bytes")
    return imports.resolved_qualified_name(func.value) == "builtins.bytes"


def _is_opaque_mapping_constructor(func: ast.expr, imports: ImportIndex) -> bool:
    if isinstance(func, ast.Name) and func.id == "dict":
        return imports.builtin_is_unshadowed("dict")
    return imports.resolved_qualified_name(func) in _OPAQUE_MAPPING_CONSTRUCTORS


def _is_plain_type_alias_rhs(node: ast.expr) -> bool:
    if _is_none(node):
        return True
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, ast.BitOr)
    return isinstance(node, (ast.Subscript, ast.Name, ast.Attribute))


def _unique_class_attribute_value(declaration: ast.ClassDef, name: str) -> ast.expr | None:
    values: list[ast.expr] = []
    for statement in declaration.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=bound)], value=value) if bound == name:
                values.append(value)
            case ast.AnnAssign(target=ast.Name(id=bound), value=value) if bound == name and value is not None:
                values.append(value)
            case _:
                pass
    return values[0] if len(values) == 1 else None


def _is_plain_enum_auto_call(node: ast.expr, imports: ImportIndex) -> bool:
    return (
        isinstance(node, ast.Call)
        and not node.args
        and not node.keywords
        and imports.resolves(node.func, sources=_ENUM_SOURCES, symbol="auto")
    )


def _class_defines_method(declaration: ast.ClassDef, name: str) -> bool:
    return any(
        isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) and statement.name == name
        for statement in declaration.body
    )


def _builtin_scalar_kind(expr: ast.expr, imports: ImportIndex) -> str | None:
    if isinstance(expr, ast.Name) and expr.id in _SCALAR_TYPES and imports.builtin_is_unshadowed(expr.id):
        return expr.id if expr.id in {"str", "bytes"} else "scalar"
    qualified = imports.resolved_qualified_name(expr)
    if qualified in _BUILTIN_SCALAR_QUALIFIED:
        tail = qualified.rpartition(".")[2]
        return tail if tail in {"str", "bytes"} else "scalar"
    return None


def _parse_replace_args(call: ast.Call, eval_int: Callable[[ast.expr], int | None]) -> _ReplaceArgs | None:
    if len(call.args) == _REPLACE_MIN_ARGS and not call.keywords:
        return _ReplaceArgs(call.args[0], call.args[1], None)
    if len(call.args) == _REPLACE_MAX_ARGS and not call.keywords:
        limit = eval_int(call.args[2])
        return (
            _ReplaceArgs(call.args[0], call.args[1], None if limit < 0 else _NonNegativeReplaceLimit(limit))
            if limit is not None
            else None
        )
    if len(call.args) == _REPLACE_MIN_ARGS and len(call.keywords) == 1 and call.keywords[0].arg == "count":
        limit = eval_int(call.keywords[0].value)
        return (
            _ReplaceArgs(call.args[0], call.args[1], None if limit < 0 else _NonNegativeReplaceLimit(limit))
            if limit is not None
            else None
        )
    return None


def _module_defines_symbol(tree: ast.Module, name: str) -> bool:
    for statement in tree.body:
        match statement:
            case ast.ClassDef(name=decl) | ast.FunctionDef(name=decl) | ast.AsyncFunctionDef(name=decl) if decl == name:
                return True
            case ast.Assign(targets=targets) if any(
                isinstance(target, ast.Name) and target.id == name for target in targets
            ):
                return True
            case ast.AnnAssign(target=ast.Name(id=target_name)) if target_name == name:
                return True
            case _:
                pass
    return False


def _unique_module_assignment_value(tree: ast.Module, name: str) -> ast.expr | None:
    if name in module_rebindings(tree):
        return None
    values: list[ast.expr] = []
    for statement in tree.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=bound)], value=value) if bound == name:
                values.append(value)
            case ast.AnnAssign(target=ast.Name(id=bound), value=value) if bound == name and value is not None:
                values.append(value)
            case _:
                pass
    return values[0] if len(values) == 1 else None


def _unique_class_definition(tree: ast.Module, name: str) -> ast.ClassDef | None:
    if name in module_rebindings(tree):
        return None
    classes = [stmt for stmt in tree.body if isinstance(stmt, ast.ClassDef) and stmt.name == name]
    if len(classes) != 1 or any(
        isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef) and stmt.name == name for stmt in tree.body
    ):
        return None
    return classes[0]


def _has_dataclass_decorator(declaration: ast.ClassDef, imports: ImportIndex) -> bool:
    for decorator in declaration.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if imports.resolved_qualified_name(target) in _DATACLASS_DECORATORS:
            return True
    return False


def _class_body_defines_dunder_name(declaration: ast.ClassDef) -> bool:
    for statement in declaration.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id="__name__")):
                return True
            case ast.Assign(targets=targets) if any(
                isinstance(target, ast.Name) and target.id == "__name__" for target in targets
            ):
                return True
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if name in {
                "__name__",
                "__getattr__",
                "__getattribute__",
            }:
                return True
            case _:
                pass
    return any(_sets_dunder_name(node) for node in walk_ast(declaration))


def _sets_dunder_name(node: ast.AST) -> bool:
    match node:
        case ast.Attribute(attr="__name__", ctx=ast.Store()):
            return True
        case ast.Subscript(value=value, slice=slice_node, ctx=ast.Store()):
            return _is_str_constant(slice_node, "__name__") and _is_object_dict_expr(value)
        case ast.Call():
            return _call_sets_dunder_name(node)
        case _:
            return False


def _call_sets_dunder_name(node: ast.Call) -> bool:
    match node.func:
        case ast.Name(id="setattr") | ast.Attribute(attr="setattr"):
            return len(node.args) > _SETATTR_NAME_INDEX and _is_str_constant(node.args[_SETATTR_NAME_INDEX], "__name__")
        case ast.Attribute(attr="__setattr__"):
            return (bool(node.args) and _is_str_constant(node.args[0], "__name__")) or (
                len(node.args) > _SETATTR_NAME_INDEX and _is_str_constant(node.args[_SETATTR_NAME_INDEX], "__name__")
            )
        case ast.Name(id="update_wrapper") | ast.Attribute(attr="update_wrapper"):
            return bool(node.args) or bool(node.keywords)
        case ast.Attribute(value=target, attr="update") if _is_object_dict_expr(target):
            return _dict_update_sets_dunder_name(node)
        case _:
            return False


def _dict_update_sets_dunder_name(node: ast.Call) -> bool:
    if any(kw.arg in {None, "__name__"} for kw in node.keywords):
        return True
    return any(
        isinstance(arg, ast.Dict) and any(k is not None and _is_str_constant(k, "__name__") for k in arg.keys)
        for arg in node.args
    )


def _is_object_dict_expr(expr: ast.expr) -> bool:
    return (isinstance(expr, ast.Attribute) and expr.attr == "__dict__") or (
        isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "vars"
    )


def _is_str_constant(node: ast.expr, expected: str) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value == expected


def _newtype_carrier_arg(call: ast.Call) -> ast.expr | None:
    if any(isinstance(arg, ast.Starred) for arg in call.args) or any(kw.arg is None for kw in call.keywords):
        return None
    if len(call.args) >= _NEWTYPE_MIN_ARGS:
        return call.args[1]
    return next((kw.value for kw in call.keywords if kw.arg == "tp"), None)


def _static_int(node: ast.expr) -> int | None:
    match node:
        case ast.Constant(value=int() as value) if not isinstance(value, bool):
            return value
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as value)) if not isinstance(value, bool):
            return -value
        case ast.UnaryOp(op=ast.UAdd(), operand=ast.Constant(value=int() as value)) if not isinstance(value, bool):
            return value
        case _:
            return None


def _safe_replace_str(receiver: str, *, old: str, new: str, limit: _NonNegativeReplaceLimit | None) -> str | None:
    max_occ = len(receiver) + 1 if not old else receiver.count(old)
    clamped = None if limit is None else min(limit, max_occ)
    occ = max_occ if clamped is None else clamped
    if len(receiver) + occ * (len(new) - len(old)) > _MAX_STATIC_STRING_LEN:
        return None
    return receiver.replace(old, new) if clamped is None else receiver.replace(old, new, clamped)


def _safe_replace_bytes(
    receiver: bytes, *, old: bytes, new: bytes, limit: _NonNegativeReplaceLimit | None
) -> bytes | None:
    max_occ = len(receiver) + 1 if not old else receiver.count(old)
    clamped = None if limit is None else min(limit, max_occ)
    occ = max_occ if clamped is None else clamped
    if len(receiver) + occ * (len(new) - len(old)) > _MAX_STATIC_STRING_LEN:
        return None
    return receiver.replace(old, new) if clamped is None else receiver.replace(old, new, clamped)


def _expandtabs_exceeds_cutoff(receiver: str | bytes, tabsize: int) -> bool:
    effective = max(0, tabsize)
    tab: str | int = "\t" if isinstance(receiver, str) else ord("\t")
    newlines: frozenset[str] | frozenset[int] = (
        frozenset({"\n", "\r"}) if isinstance(receiver, str) else frozenset({ord("\n"), ord("\r")})
    )
    total = 0
    column = 0
    for ch in receiver:
        if ch == tab:
            if effective > 0:
                advance = effective - (column % effective)
                total += advance
                column += advance
        else:
            total += 1
            column = 0 if ch in newlines else column + 1
        if total > _PYTEST_LONG_STR_CUTOFF:
            return True
    return False


def _apply_str_strip(value: str, method: str, chars: str | None) -> str:
    if method == "strip":
        return value.strip(chars)
    if method == "lstrip":
        return value.lstrip(chars)
    return value.rstrip(chars)


def _apply_bytes_strip(value: bytes, method: str, chars: bytes | None) -> bytes:
    if method == "strip":
        return value.strip(chars)
    if method == "lstrip":
        return value.lstrip(chars)
    return value.rstrip(chars)


def _apply_str_case(value: str, method: str) -> str | None:
    match method:
        case "upper":
            return value.upper()
        case "lower":
            return value.lower()
        case "casefold":
            return value.casefold()
        case "title":
            return value.title()
        case "capitalize":
            return value.capitalize()
        case "swapcase":
            return value.swapcase()
        case _:
            return None


def _apply_bytes_case(value: bytes, method: str) -> bytes | None:
    match method:
        case "upper":
            return value.upper()
        case "lower":
            return value.lower()
        case "title":
            return value.title()
        case "capitalize":
            return value.capitalize()
        case "swapcase":
            return value.swapcase()
        case _:
            return None


def _single_argument_name(argnames: ast.expr) -> bool:
    return (
        isinstance(argnames, ast.Constant) and isinstance(argnames.value, str) and argnames.value.strip().isidentifier()
    )


def _has_id_owner(context: PythonFileContext, decorator: ast.Call) -> bool:
    owner = context.parents[decorator]
    bindings = context.static_resource_provenance.bindings
    if isinstance(owner, ast.ClassDef) and (owner.bases or "pytest_generate_tests" in bindings.get(owner, {})):
        return True
    enclosing = context.parents.get(owner)
    if isinstance(enclosing, ast.ClassDef) and (
        enclosing.bases or "pytest_generate_tests" in bindings.get(enclosing, {})
    ):
        return True
    return (
        context.tree is None
        or "pytest_generate_tests" in bindings.get(context.tree, {})
        or any(attr.attr == "pytestmark" for attr in context.nodes(ast.Attribute))
    )


def _named_table(
    context: PythonFileContext, decorator: ast.Call, argnames: ast.expr, reference: ast.Name
) -> ast.List | ast.Tuple | None:
    if (
        not _single_argument_name(argnames)
        or any(isinstance(arg, ast.Starred) for arg in decorator.args)
        or any(keyword.arg is None for keyword in decorator.keywords)
        or context.tree is None
        or not _has_candidate_named_rows(context.tree, reference.id)
    ):
        return None
    provenance = context.static_resource_provenance
    binding = provenance.binding(reference.id, reference)
    if (
        not isinstance(binding, ast.Name)
        or not isinstance(provenance.scope(reference), ast.Module)
        or reference.id in provenance.external_bindings
        or _has_id_owner(context, decorator)
    ):
        return None
    table = provenance.assignment_value(binding, reference)
    if (
        not isinstance(table, ast.List | ast.Tuple)
        or any(isinstance(row, ast.Starred) for row in table.elts)
        or provenance.runtime_import_name(decorator.func) != "pytest.mark.parametrize"
        or (
            isinstance(table, ast.List)
            and any(_argvalues_owner(context, read) is None for read in provenance.reads[reference.id])
        )
    ):
        return None
    return table


def _has_candidate_named_rows(tree: ast.Module, name: str) -> bool:
    return any(
        isinstance(target, ast.Name)
        and target.id == name
        and isinstance(value, ast.List | ast.Tuple)
        and any(isinstance(row, (*_CONTAINER_LITERALS, ast.Call, ast.Lambda)) for row in value.elts)
        for target, value in assigned_values(tree.body)
    )


def _plain_model(declaration: ast.ClassDef, imports: ImportIndex) -> bool:
    if declaration.keywords:
        return False
    if declaration.bases:
        if (
            declaration.decorator_list
            or len(declaration.bases) != 1
            or imports.resolved_qualified_name(declaration.bases[0]) not in _OPAQUE_MODEL_BASES
        ):
            return False
    elif len(declaration.decorator_list) != 1 or not _has_dataclass_decorator(declaration, imports):
        return False
    return all(_plain_member(stmt, imports) for stmt in declaration.body)


def _plain_member(stmt: ast.stmt, imports: ImportIndex) -> bool:
    match stmt:
        case ast.Pass() | ast.Expr(value=ast.Constant()):
            return True
        case ast.AnnAssign(target=ast.Name(id=name), value=value):
            if name.startswith("__") or name == "model_post_init":
                return False
            return (
                value is None
                or isinstance(value, ast.Constant)
                or (isinstance(value, ast.Call) and _is_safe_field_or_config_call(value, imports))
            )
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return (
                not stmt.name.startswith("__")
                and stmt.name != "model_post_init"
                and all(
                    isinstance(dec, ast.Name) and dec.id == "property" and imports.builtin_is_unshadowed("property")
                    for dec in stmt.decorator_list
                )
            )
        case _:
            return False


def _is_safe_field_or_config_call(call: ast.Call, imports: ImportIndex) -> bool:
    if (
        imports.resolved_qualified_name(call.func) not in {"pydantic.Field", "pydantic.ConfigDict"}
        or any(isinstance(arg, ast.Starred) for arg in call.args)
        or any(kw.arg is None for kw in call.keywords)
        or not all(_is_pure_literal_expr(arg) for arg in call.args)
    ):
        return False
    return all(
        _is_safe_default_factory(kw.value, imports) if kw.arg == "default_factory" else _is_pure_literal_expr(kw.value)
        for kw in call.keywords
    )


def _is_pure_literal_expr(expr: ast.expr) -> bool:
    match expr:
        case ast.Constant() | ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=ast.Constant(value=int() | float())):
            return True
        case ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts):
            return all(_is_pure_literal_expr(elt) for elt in elts)
        case ast.Dict(keys=keys, values=values):
            return all(key is not None and _is_pure_literal_expr(key) for key in keys) and all(
                _is_pure_literal_expr(val) for val in values
            )
        case _:
            return False


def _is_safe_default_factory(expr: ast.expr, imports: ImportIndex) -> bool:
    match expr:
        case ast.Name(id=name) | ast.Subscript(value=ast.Name(id=name)) if name in _SAFE_DEFAULT_FACTORY_BUILTINS:
            return imports.builtin_is_unshadowed(name)
        case ast.Lambda(args=args, body=ast.Call() as body) if (
            not args.posonlyargs
            and not args.args
            and not args.kwonlyargs
            and args.vararg is None
            and args.kwarg is None
        ):
            return _is_safe_factory_call_target(body.func, imports) and all(
                _is_safe_factory_arg(arg, imports) for arg in (*body.args, *(kw.value for kw in body.keywords))
            )
        case _:
            return False


def _is_safe_factory_call_target(func: ast.expr, imports: ImportIndex) -> bool:
    if imports.resolved_qualified_name(func) in _SAFE_DEFAULT_FACTORY_CALLS:
        return True
    return (
        isinstance(func, ast.Attribute)
        and func.attr in {"now", "utcnow"}
        and imports.resolved_qualified_name(func.value) == "datetime.datetime"
    )


def _is_safe_factory_arg(expr: ast.expr, imports: ImportIndex) -> bool:
    return _is_pure_literal_expr(expr) or imports.resolved_qualified_name(expr) in {
        "datetime.UTC",
        "datetime.timezone.utc",
    }


def _argvalues_decorator(context: PythonFileContext, read: ast.expr) -> ast.Call | None:
    parent = context.parents.get(read)
    if isinstance(parent, ast.keyword):
        parent = context.parents.get(parent)
    if not isinstance(parent, ast.Call) or _argument(parent, _VALUES_ARG_INDEX, "argvalues") is not read:
        return None
    owner = context.parents.get(parent)
    if (
        isinstance(owner, _DECORATED_NODES)
        and parent in owner.decorator_list
        and context.static_resource_provenance.runtime_import_name(parent.func) == "pytest.mark.parametrize"
    ):
        return parent
    return None


def _argvalues_owner(context: PythonFileContext, read: ast.expr) -> ast.AST | None:
    if (decorator := _argvalues_decorator(context, read)) is None:
        return None
    return context.parents.get(decorator)


def _has_static_literal_ids(decorator: ast.Call) -> bool:
    ids = _argument(decorator, 3, "ids")
    if ids is None or _is_none(ids):
        return True
    return isinstance(ids, ast.List | ast.Tuple) and all(isinstance(item, ast.Constant) for item in ids.elts)


def _provider_modules(target: SymbolRef, provider: SourceUnit) -> frozenset[str]:
    return frozenset(mod for mod in (target.module, provider.module) if mod is not None)


def _module_reaches_any(module: str, targets: frozenset[str]) -> bool:
    return module in targets or any(target.startswith(f"{module}.") for target in targets)


def _is_parametrize_argvalues_element(context: PythonFileContext, read: ast.Name) -> bool:
    parent = context.parents.get(read)
    match parent:
        case ast.Call() if context.static_resource_provenance.runtime_import_name(parent.func) == "pytest.param":
            parent = context.parents.get(parent)
        case ast.List() | ast.Tuple():
            grandparent = context.parents.get(parent)
            if (
                isinstance(grandparent, ast.List | ast.Tuple)
                and (decorator := _argvalues_decorator(context, grandparent)) is not None
                and _has_static_literal_ids(decorator)
            ):
                return True
        case _:
            pass
    return (
        isinstance(parent, ast.List | ast.Tuple)
        and (decorator := _argvalues_decorator(context, parent)) is not None
        and _has_static_literal_ids(decorator)
    )


def _is_safe_owner_class_stmt(stmt: ast.stmt, imports: ImportIndex) -> bool:
    match stmt:
        case ast.Pass() | ast.Expr(value=ast.Constant(value=str())):
            return True
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            defaults = (*stmt.args.defaults, *(d for d in stmt.args.kw_defaults if d is not None))
            return all(
                isinstance(dec, ast.Call) and _is_parametrize(dec.func, imports) for dec in stmt.decorator_list
            ) and all(_is_pure_literal_expr(default) for default in defaults)
        case _:
            return False


def _has_reassigned_decorator_or_base(tree: ast.Module, declaration: ast.ClassDef) -> bool:
    targets = [
        expr.func if isinstance(expr, ast.Call) else expr for expr in (*declaration.decorator_list, *declaration.bases)
    ]
    roots = frozenset(root for target in targets if (root := _root_name(target)) is not None)
    if not roots:
        return False
    attrs = frozenset(
        target.attr if isinstance(target, ast.Attribute) else target.id
        for target in targets
        if isinstance(target, ast.Name | ast.Attribute)
    )
    return any(_node_mutates_decorator_or_base(node, roots, attrs) for node in walk_ast(tree))


def _node_mutates_decorator_or_base(node: ast.AST, roots: frozenset[str], attrs: frozenset[str]) -> bool:
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            return name in roots
        case ast.Attribute(value=owner, attr=attr, ctx=ast.Store() | ast.Del()):
            return _root_name(owner) in roots or attr in attrs
        case ast.Call(func=ast.Name(id="setattr") | ast.Attribute(attr="setattr")):
            return True
        case _:
            return False


def _is_static_int_provider(provider: SourceUnit, imports: ImportIndex) -> bool:
    tree = provider.tree
    if tree is None:
        return False
    nodes = tuple(walk_ast(tree))
    if dynamic_file_namespace(nodes, imports, parent_map(tree)):
        return False
    return not any(
        isinstance(node, ast.Global)
        or (isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names))
        for node in nodes
    )


def _ancestor_package_inits_clean(provider: SourceUnit, project: ProjectIndexSet) -> bool:
    if provider.module is None or "." not in provider.module:
        return True
    depth = len(provider.module.split(".")) - 1
    directory = provider.path.parent.parent if provider.path.name == "__init__.py" else provider.path.parent
    for _ in range(depth):
        init_path = directory / "__init__.py"
        if init_path.is_file() and _init_file_has_hook_tokens(init_path, project):
            return False
        directory = directory.parent
    return True


def _init_file_has_hook_tokens(init_path: Path, project: ProjectIndexSet) -> bool:
    unit = project.unit(init_path)
    if unit is not None:
        source = unit.source
    else:
        try:
            source = init_path.read_text(encoding="utf-8")
        except OSError, UnicodeError:
            return True
    return any(token in source for token in _INIT_HOOK_TOKENS)


def _is_clean_provider_unit(provider: SourceUnit, declaration: ast.ClassDef, imports: ImportIndex) -> bool:
    tree = provider.tree
    if tree is None:
        return False
    nodes = tuple(walk_ast(tree))
    parents = parent_map(tree)
    if (
        dynamic_file_namespace(nodes, imports, parents)
        or _has_provider_hook_assignment(nodes)
        or not all(
            (stmt.lineno < declaration.lineno and isinstance(stmt, ast.Import | ast.ImportFrom))
            or _is_safe_provider_top_level_stmt(stmt, declaration.name, imports)
            for stmt in tree.body
            if stmt is not declaration
        )
    ):
        return False
    return all(
        _is_safe_provider_class_read(node, parents)
        for node in nodes
        if isinstance(node, ast.Name) and node.id == declaration.name and isinstance(node.ctx, ast.Load)
    )


def _has_provider_hook_assignment(nodes: Sequence[ast.AST]) -> bool:
    return any(
        isinstance(node, ast.Attribute)
        and node.attr in _PROVIDER_HOOK_ATTRS
        and isinstance(node.ctx, ast.Store | ast.Del)
        for node in nodes
    )


def _is_clean_reexport_unit(unit: SourceUnit, imports: ImportIndex) -> bool:
    tree = unit.tree
    if tree is None or dynamic_file_namespace(tuple(walk_ast(tree)), imports, parent_map(tree)):
        return False
    return all(_is_safe_reexport_stmt(stmt, imports) for stmt in tree.body)


def _is_safe_reexport_stmt(stmt: ast.stmt, imports: ImportIndex) -> bool:
    match stmt:
        case ast.Import() | ast.ImportFrom() | ast.Pass() | ast.Expr(value=ast.Constant()):
            return True
        case ast.If(test=test):
            return _is_type_checking_guard(test, imports)
        case ast.Assign(targets=[ast.Name(id="__all__")], value=value):
            return isinstance(value, ast.List | ast.Tuple) and all(
                isinstance(elt, ast.Constant) and isinstance(elt.value, str) for elt in value.elts
            )
        case ast.AnnAssign(target=ast.Name(id="__all__"), value=value):
            return value is None or (
                isinstance(value, ast.List | ast.Tuple)
                and all(isinstance(elt, ast.Constant) and isinstance(elt.value, str) for elt in value.elts)
            )
        case _:
            return False


def _is_safe_provider_top_level_stmt(stmt: ast.stmt, class_name: str, imports: ImportIndex) -> bool:
    match stmt:
        case ast.TypeAlias() | ast.Pass() | ast.Expr(value=ast.Constant()):
            return True
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return _is_safe_provider_function(stmt, imports)
        case ast.ClassDef(bases=bases, decorator_list=decorators, keywords=keywords, body=body):
            return (
                not keywords
                and all(imports.resolved_qualified_name(base) in _SAFE_PROVIDER_CLASS_BASES for base in bases)
                and all(_is_safe_provider_class_decorator(dec, imports) for dec in decorators)
                and all(_is_safe_provider_class_body_stmt(member, class_name, imports) for member in body)
            )
        case ast.If(test=test):
            return _is_type_checking_guard(test, imports)
        case ast.Assign(targets=targets, value=value):
            return all(
                isinstance(target, ast.Name) and target.id != class_name for target in targets
            ) and _is_pure_provider_rhs(value, class_name, imports)
        case ast.AnnAssign(target=ast.Name(id=name), value=value):
            return name != class_name and (value is None or _is_pure_provider_rhs(value, class_name, imports))
        case _:
            return False


def _is_safe_provider_function(stmt: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    defaults = (*stmt.args.defaults, *(d for d in stmt.args.kw_defaults if d is not None))
    return all(_is_safe_provider_func_decorator(dec, imports) for dec in stmt.decorator_list) and all(
        not any(isinstance(node, ast.Call) for node in walk_ast(default)) for default in defaults
    )


def _is_safe_provider_func_decorator(decorator: ast.expr, imports: ImportIndex) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if isinstance(target, ast.Name) and target.id in _SAFE_PROVIDER_FUNC_BUILTIN_DECORATORS:
        return imports.builtin_is_unshadowed(target.id)
    return imports.resolved_qualified_name(target) in _SAFE_PROVIDER_FUNC_QUALIFIED_DECORATORS


def _is_safe_provider_class_body_stmt(stmt: ast.stmt, class_name: str, imports: ImportIndex) -> bool:
    match stmt:
        case ast.Pass() | ast.Expr(value=ast.Constant()):
            return True
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return _is_safe_provider_function(stmt, imports)
        case ast.Assign(targets=targets, value=value):
            return all(isinstance(target, ast.Name) for target in targets) and _is_pure_provider_rhs(
                value, class_name, imports
            )
        case ast.AnnAssign(target=ast.Name(), value=value):
            return value is None or _is_pure_provider_rhs(value, class_name, imports)
        case _:
            return False


def _is_safe_provider_class_decorator(decorator: ast.expr, imports: ImportIndex) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return imports.resolved_qualified_name(target) in _SAFE_PROVIDER_CLASS_DECORATORS


def _is_type_checking_guard(test: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(test, sources=TYPING_SOURCES, symbol="TYPE_CHECKING")


def _is_pure_provider_rhs(value: ast.expr, class_name: str, imports: ImportIndex) -> bool:
    for node in walk_ast(value):
        match node:
            case ast.Name(id=name) if name == class_name:
                return False
            case ast.Call(func=func) if not _is_safe_provider_call(func, imports):
                return False
            case _:
                pass
    return True


def _is_safe_provider_call(func: ast.expr, imports: ImportIndex) -> bool:
    if isinstance(func, ast.Name) and func.id in {"frozenset", "set", "tuple", "list", "dict"}:
        return imports.builtin_is_unshadowed(func.id)
    return imports.resolved_qualified_name(func) in _SAFE_PROVIDER_CALLS


def _is_safe_provider_class_read(node: ast.Name, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if in_annotation_slot(node, parents):
        return True
    if not _is_inside_function_body(node, parents):
        return False
    match parents.get(node):
        case ast.Call(func=func) if func is node:
            return True
        case ast.Attribute(value=owner, attr=attr, ctx=ast.Load()) if owner is node:
            return not attr.startswith("_") and attr not in _UNSAFE_PROVIDER_CLASS_ATTRS
        case ast.Call(func=ast.Name(id="isinstance" | "issubclass"), args=[_, second, *_]) if second is node:
            return True
        case _:
            return False


def _apply_int_binop(op: ast.Add | ast.Sub | ast.Mult, left: int, right: int) -> int:
    match op:
        case ast.Add():
            return left + right
        case ast.Sub():
            return left - right
        case ast.Mult():
            return left * right


def _eval_unit_int_expr(node: ast.expr, tree: ast.Module, *, seen_names: frozenset[str], depth: int = 0) -> int | None:
    if depth >= _MAX_RESOLVE_DEPTH:
        return None
    if (literal := _static_int(node)) is not None:
        return literal
    match node:
        case ast.UnaryOp(op=ast.USub() | ast.UAdd() as op, operand=operand):
            inner = _eval_unit_int_expr(operand, tree, seen_names=seen_names, depth=depth + 1)
            if inner is None:
                return None
            return -inner if isinstance(op, ast.USub) else inner
        case ast.BinOp(op=ast.Add() | ast.Sub() | ast.Mult() as op, left=left, right=right):
            left_val = _eval_unit_int_expr(left, tree, seen_names=seen_names, depth=depth + 1)
            right_val = _eval_unit_int_expr(right, tree, seen_names=seen_names, depth=depth + 1)
            if (
                left_val is None
                or right_val is None
                or left_val.bit_length() > _MAX_STATIC_ARITH_BITS
                or right_val.bit_length() > _MAX_STATIC_ARITH_BITS
            ):
                return None
            return _apply_int_binop(op, left_val, right_val)
        case ast.Name(id=name) if name not in seen_names:
            rhs = _unique_module_assignment_value(tree, name)
            return (
                _eval_unit_int_expr(rhs, tree, seen_names=seen_names | {name}, depth=depth + 1)
                if rhs is not None
                else None
            )
        case _:
            return None


def _is_inside_function_body(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current = node
    while (parent := parents.get(current)) is not None:
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef) and current in parent.body:
            return True
        current = parent
    return False


def _is_distinct_module_member(tree: ast.Module, name: str) -> bool:
    for statement in tree.body:
        match statement:
            case ast.ClassDef(name=decl) | ast.FunctionDef(name=decl) | ast.AsyncFunctionDef(name=decl) if decl == name:
                return True
            case _:
                pass
    return False


def _decorator_calls(context: PythonFileContext) -> list[ast.Call]:
    return [
        dec for node in context.nodes(*_DECORATED_NODES) for dec in node.decorator_list if isinstance(dec, ast.Call)
    ]


def _is_parametrize(func: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(func, sources=_PYTEST_MARK_SOURCES, symbol=_PARAMETRIZE)


def _argument(node: ast.Call, position: int, name: str) -> ast.expr | None:
    if len(node.args) > position:
        return None if _has_keyword(node, name) else node.args[position]
    return next((keyword.value for keyword in node.keywords if keyword.arg == name), None)


def _has_keyword(node: ast.Call, name: str) -> bool:
    return any(kw.arg == name for kw in node.keywords)


def _unnamed_rows(node: ast.Call, table: ast.Tuple | ast.List) -> list[ast.expr]:
    table_has_starred = any(isinstance(elt, ast.Starred) for elt in table.elts)
    explicit_ids = _explicit_decorator_ids(node, len(table.elts), table_has_starred=table_has_starred)
    if explicit_ids is None:
        return []
    return [case for case, has_id in zip(table.elts, explicit_ids, strict=True) if not has_id]


def _explicit_decorator_ids(node: ast.Call, total_cases: int, *, table_has_starred: bool) -> tuple[bool, ...] | None:
    ids = _argument(node, 3, "ids")
    if ids is None or _is_none(ids):
        return (False,) * total_cases
    if (
        table_has_starred
        or not isinstance(ids, ast.List | ast.Tuple)
        or len(ids.elts) != total_cases
        or any(isinstance(item, ast.Starred) for item in ids.elts)
    ):
        return None
    return tuple(not _is_none(item) for item in ids.elts)


def _parametrize_width(argnames: ast.expr) -> int | None:
    match argnames:
        case ast.Constant() if isinstance(argnames.value, str):
            names = [stripped_name for name in argnames.value.split(",") if (stripped_name := name.strip())]
            return len(names) or None
        case ast.List() | ast.Tuple():
            if not argnames.elts or not all(
                isinstance(elt, ast.Constant) and isinstance(elt.value, str) for elt in argnames.elts
            ):
                return None
            return len(argnames.elts)
        case _:
            pass
    return None


def _is_param_wrapper(func: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(func, sources=_PYTEST_SOURCES, symbol=_PARAM)


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _module_import_index(tree: ast.Module) -> ImportIndex:
    body: list[ast.stmt] = []
    for statement in tree.body:
        match statement:
            case ast.ImportFrom() if statement.module == "pytest":
                _expand_pytest_mark_import(statement, body)
                continue
            case ast.Import() | ast.ImportFrom():
                body.append(statement)
                continue
            case _:
                pass
        body.extend(
            ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=ast.Constant(None))
            for name in _statement_bound_names(statement)
        )
    return ImportIndex.from_tree(ast.Module(body=body, type_ignores=[]))


def _statement_bound_names(statement: ast.stmt) -> frozenset[str]:
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return frozenset({statement.name})
    return frozenset(
        node.id
        for node in walk_ast(statement)
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))
    )


def _expand_pytest_mark_import(statement: ast.ImportFrom, body: list[ast.stmt]) -> None:
    regular_names = [alias for alias in statement.names if alias.name != "mark"]
    if regular_names:
        body.append(ast.ImportFrom(module=statement.module, names=regular_names, level=statement.level))
    body.extend(
        ast.Import(names=[ast.alias(name="pytest.mark", asname=alias.asname or alias.name)])
        for alias in statement.names
        if alias.name == "mark"
    )
