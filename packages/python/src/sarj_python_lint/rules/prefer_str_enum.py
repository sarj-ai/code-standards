from __future__ import annotations

import ast
from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, NamedTuple, final, override
from weakref import WeakKeyDictionary

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import (
    AnnotationSemantics,
    bit_or_members as _flatten_annotation_union,
)
from sarj_python_lint.rules._ast_index import (
    ChildNodes,
    NodeIndex,
    children,
    has_own_yield,
    statement_blocks,
    walk,
    walk as walk_ast,
)
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._runtime_names import RuntimeNames
from sarj_python_lint.rules._sql import splices_sql
from sarj_python_lint.rules._suite_flow import control_condition, previous_statements


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity
    from sarj_python_lint.rules._first_party import FirstPartyFacts
    from sarj_python_lint.rules._project_index import SourceUnit


type _ClusterEntry = tuple[int, int, set[str], set[str], set[str], set[str], bool]

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_DISPATCH_DECORATORS = frozenset({"functools.singledispatch", "functools.singledispatchmethod"})
_SQL_IDENTIFIERS = frozenset(
    {"psycopg.sql.Identifier", "psycopg2.sql.Identifier", "sqlalchemy.column", "sqlalchemy.literal_column"}
)
_PROPERTY_DECORATORS = frozenset({"cached_property", "property"})
_MIN_CAST_ARGS = 2
_MIN_TYPE_ALIAS_ARGS = 2
_CHOICE_PAIR_ARITY = 2
_CAST_FUNCTION = "cast"
_STR_CONSTRUCTOR = "str"
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_NAMESPACE_ACCESS_MEMBERS = frozenset({"__dict__", "__getattribute__", "__setattr__", "__delattr__"})


class _LiteralAliases(NamedTuple):
    names: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ReturnDomain:
    tokens: frozenset[str]
    has_conditional: bool

    def diagnostic_severity(self) -> DiagnosticSeverity | None:
        if len(self.tokens) < _MIN_CLUSTER_SIZE or self.tokens <= EXTERNAL_VOCAB:
            return None
        if all(_RETURN_TOKEN_RE.fullmatch(token) for token in self.tokens) and any(
            character.isalpha() for token in self.tokens for character in token
        ):
            return Severity.WARNING if self.has_conditional else Severity.ERROR
        if all(
            len(token) <= _MAX_RETURN_TOKEN_LENGTH and _PASCAL_CASE_RETURN_TOKEN_RE.fullmatch(token)
            for token in self.tokens
        ):
            return Severity.WARNING
        return None


class _LiteralComparison(NamedTuple):
    subject: ast.expr
    literals: tuple[str, ...]
    operator: str


class _ExtractedCompare(NamedTuple):
    key: str
    literals: tuple[str, ...]
    operator: str


class _LocalBinding(NamedTuple):
    target: str
    value: ast.expr


@dataclass(frozen=True, slots=True)
class _ClassFieldDiagnostics:
    diagnostics: tuple[Diagnostic, ...]
    member_keys: Mapping[int, set[str]]


@dataclass(frozen=True, slots=True)
class _TypingNamespaceOrigins:
    namespaces: frozenset[str]
    handles: frozenset[str]


CHOICES_ATTR_NAMES = frozenset({"choices", "states", "statuses", "values", "allowed"})

CHOICE_COLLECTION_FIELDS = MappingProxyType({"statuses": "status", "states": "state"})

EXTERNAL_VOCAB = frozenset(
    {
        "is",
        "in",
        "not",
        "and",
        "or",
        "self",
        "cls",
        "rb",
        "rt",
        "wb",
        "wt",
        "ab",
        "at",
        "xb",
        "xt",
        "http",
        "https",
        "ftp",
        "ws",
        "wss",
        "ssh",
        "socks5",
        "socks5h",
        "file",
        "get",
        "post",
        "put",
        "delete",
        "patch",
        "head",
        "options",
        "trace",
        "connect",
    }
)

_SCANNER_KEY_SEGMENTS = frozenset({"c", "ch", "chr", "char", "token", "tok", "letter", "digit", "glyph"})

OPEN_DOMAIN_CODE_NAMES = frozenset(
    {
        "attr",
        "attribute",
        "action_name",
        "code",
        "country",
        "country_code",
        "currency",
        "date_str",
        "default_search",
        "encoding",
        "event_name",
        "ext",
        "extension",
        "format_key",
        "key",
        "lang",
        "language",
        "locale",
        "name",
        "protocol",
        "region",
        "timezone",
        "tool_name",
        "tz",
        "user_input",
        "username",
    }
)

_OPEN_DOMAIN_SUFFIXES = ("_encoding", "_ext", "_protocol", "_username")

_LOWER_TOKEN_RE = re.compile(r"^[a-z][a-z0-9_-]{0,30}$")
_RETURN_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9_+-]{0,30}$")
_PASCAL_CASE_RETURN_TOKEN_RE = re.compile(r"[A-Z][a-z]+(?:[A-Z][a-z]+)+")
_MAX_RETURN_TOKEN_LENGTH = 31

_FILE_MODE_RE = re.compile(r"[rwxabt+]{1,3}")

_FILE_MODE_KEYS = frozenset({"filemode", "mode", "open_mode", "openmode"})

_MIN_CLUSTER_SIZE = 2
_DICT_READ_METHODS = frozenset({"copy", "get", "items", "keys", "values"})
_DICT_READ_BUILTINS = frozenset({"frozenset", "iter", "len", "list", "set", "tuple"})

_EQ = "=="
_NE = "!="
_MEMBERSHIP = "in"

_WIRE_CALL_NAMES = frozenset(
    {
        "get",
        "get_mapping_or_attr",
        "getenv",
        "items",
        "keys",
        "next",
        "pop",
        "popleft",
        "r1",
        "traverse_obj",
        "values",
    }
)

_ITERABLE_WRAPPERS = frozenset({"enumerate", "iter", "list", "reversed", "set", "sorted", "tuple", "zip"})

_OWNED_ROOTS = frozenset({"self", "cls"})

_FOREIGN_CHAIN_DEPTH = 2
_ENUM_BASE_NAMES = frozenset({"Enum", "Flag", "IntEnum", "IntFlag", "ReprEnum", "StrEnum"})
_ENUM_BASE_SUFFIXES = ("Enum", "Flag")
_STDLIB_SYNTAX_FIELDS = MappingProxyType(
    {
        f"ast.{name}": node_type._fields
        for name, node_type in dict[str, object](vars(ast)).items()
        if isinstance(node_type, type) and issubclass(node_type, ast.AST)
    }
)


@final
class PreferStrEnum(ProjectRule):
    id: str = "prefer-str-enum"
    code: str = "SARJ006"
    documentation = RuleDocumentation(
        summary="Prefer `StrEnum` for application-owned string domains with explicit closed-set evidence.",
        rationale="A named closed domain lets type checking and review catch invalid values and incomplete handling.",
        remediation="Define a `StrEnum`, or a named `Literal` alias when enum runtime behavior is unnecessary.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Automatic fixes reuse one existing canonical module Literal alias only when its finite string domain strictly contains a closed private nested helper's handled literal match cases and every direct caller supplies a handled-case literal. Reachable fallback exceptions retain manual ownership because their tracebacks can expose private helper frames. An unhandled alias member must keep the existing rejecting fallback reachable; exact handled-domain aliases remain manual because narrowing would introduce an unreachable-pattern type error. Only the str parameter annotation changes; defaults, comments, generics, aliases/escapes, reflection/frame access, shared bodies and runtime enum creation remain manual.",
            "Containing callables must also be ordinary synchronous nongenerators with proven inert execution; unknown callouts, properties, overloads, reachable frame-exporting exceptions, and helper references crossing additional function, class, lambda, or comprehension scopes prevent fixes.",
            "Rejecting dispatch, sibling choice collections, direct literal-only string returns and unguarded parameter lookups in a fixed string-keyed mapping are errors. Literal-only returns accept short lowercase tokens that may start with a digit or contain + (such as 2-3 and 4+) when at least one returned token has a letter; prose, bracketed placeholders and fixed message text are left to other rules. Returns with at least two distinct multiword PascalCase tokens use warning severity and require every string return to match that form. Return domains inferred from both arms of a conditional expression and fields compared with fixed tokens are warnings.",
            "Literal-only returns are not reported when the contract is any text: double underscore methods, methods that a known subclass outside tests overrides, `functools.singledispatch` functions and functions registered with a `.register` decorator, and functions whose result the module splices into a template string as an SQL identifier or passes straight to the SQLAlchemy `column` or Psycopg `Identifier` constructor.",
            "A leading rejecting guard can prove a single accepted string token on an unrebound plain-str parameter. Use a Literal at a typed boundary or remove the parameter when the value is fixed. These guard findings have no automatic fix.",
            "A uniquely declared raw-string field compared with multiple short tokens in its module receives a warning. Conflicting annotations in the same distribution and fields already reported by rejecting dispatch or choice collections abstain, as do fields that share their name with a property of another class in the module.",
            "Generated code, external vocabularies, open-ended name domains, and test-only comparison clusters are excluded.",
        ),
        examples={
            "safe-autofix": RuleExample(
                title="Reuse an existing finite private domain with reachable rejection",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": 'from typing import Literal\ntype Mode = Literal["text", "image", "reserved"]\ndef outer() -> str:\n    def _render(kind: str) -> str:\n        match kind:\n            case "text":\n                return "Text"\n            case "image":\n                return "Image"\n            case _:\n                raise ValueError("unsupported kind")\n    return _render("text")\n'
                },
                fixed_files={
                    "app/service.py": 'from typing import Literal\ntype Mode = Literal["text", "image", "reserved"]\ndef outer() -> str:\n    def _render(kind: Mode) -> str:\n        match kind:\n            case "text":\n                return "Text"\n            case "image":\n                return "Image"\n            case _:\n                raise ValueError("unsupported kind")\n    return _render("text")\n'
                },
                focus_path="app/service.py",
                expected_count=1,
            ),
            "tabbed-rejecting-match": RuleExample(
                scenario="tabbed-match-admission",
                title="Tab-separated matching keeps the closed string domain",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/render.py": 'def render(kind: str) -> str:\n    match\tkind:\n        case\t"text":\n            return "Text"\n        case\t"image":\n            return "Image"\n        case\t_:\n            raise ValueError("unsupported kind")\n'
                },
                focus_path="app/render.py",
                expected_count=1,
                public=True,
            ),
            "tabbed-open-match": RuleExample(
                scenario="tabbed-match-admission",
                title="An open tab-separated match keeps string dispatch",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/render.py": 'def render(kind: str) -> str:\n    match\tkind:\n        case\t"text":\n            return "Text"\n        case\t"image":\n            return "Image"\n        case\t_:\n            return kind\n'
                },
                focus_path="app/render.py",
                expected_count=0,
                public=True,
            ),
            "parenthesized-rejecting-membership": RuleExample(
                scenario="membership-admission",
                title="Parentheses do not open a rejecting string domain",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/render.py": 'def render(kind: str) -> str:\n    if kind not in ({r"text", r"image"}):\n        raise ValueError("unsupported kind")\n    return kind\n'
                },
                focus_path="app/render.py",
                expected_count=1,
                public=True,
            ),
            "parenthesized-open-membership": RuleExample(
                scenario="membership-admission",
                title="Membership data without rejection keeps strings",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/render.py": 'def render(kind: str) -> str:\n    return kind in ({r"text", r"image"})\n'},
                focus_path="app/render.py",
                expected_count=0,
                public=True,
            ),
            "literal-only-return": RuleExample(
                title="A classifier returns only fixed lane tokens",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/voice_canary.py": "def classify_canary_lane(provider: str, custom: bool) -> str:\n"
                    '    if custom:\n        return "custom"\n'
                    '    if provider == "fast-provider":\n        return "fast"\n'
                    '    return "slow"\n'
                },
                focus_path="app/voice_canary.py",
                expected_count=1,
                public=True,
                scenario="literal-return",
            ),
            "string-enum-return": RuleExample(
                title="The classifier returns a named lane enum",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/voice_canary.py": "from enum import StrEnum\n\nclass CanaryLane(StrEnum):\n"
                    '    SLOW = "slow"\n    FAST = "fast"\n    CUSTOM = "custom"\n\n'
                    "def classify_canary_lane(provider: str, custom: bool) -> CanaryLane:\n"
                    "    if custom:\n        return CanaryLane.CUSTOM\n"
                    '    if provider == "fast-provider":\n        return CanaryLane.FAST\n'
                    "    return CanaryLane.SLOW\n"
                },
                focus_path="app/voice_canary.py",
                expected_count=0,
                public=True,
                scenario="literal-return",
            ),
            "raw-string-choice-field": RuleExample(
                title="String field backed by a closed choice collection",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/order.py": 'class Order:\n    statuses = ("pending", "shipped")\n    status: str = "pending"\n'
                },
                focus_path="app/order.py",
                expected_count=1,
                public=True,
                scenario="choice-field",
            ),
            "string-enum-field": RuleExample(
                title="Closed domain represented by a string enum",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/order.py": 'from enum import StrEnum\n\nclass Status(StrEnum):\n    PENDING = "pending"\n    SHIPPED = "shipped"\n\nclass Order:\n    status: Status = Status.PENDING\n'
                },
                focus_path="app/order.py",
                expected_count=0,
                public=True,
                scenario="choice-field",
            ),
            "rejecting-string-dispatch": RuleExample(
                title="Dispatch rejects every unlisted string",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/render.py": "def render(kind: str) -> str:\n"
                    "    match kind:\n"
                    '        case "text":\n'
                    '            return "Text"\n'
                    '        case "image":\n'
                    '            return "Image"\n'
                    "        case _:\n"
                    '            raise ValueError("unsupported kind")\n'
                },
                focus_path="app/render.py",
                expected_count=1,
                public=True,
                scenario="rejecting-dispatch",
            ),
            "open-string-dispatch": RuleExample(
                title="Dispatch forwards unlisted strings",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/render.py": "def render(kind: str) -> str:\n"
                    '    if kind == "text":\n'
                    '        return "Text"\n'
                    '    if kind == "image":\n'
                    '        return "Image"\n'
                    "    return render_plugin(kind)\n"
                },
                focus_path="app/render.py",
                expected_count=0,
                public=True,
                scenario="rejecting-dispatch",
            ),
            "generic-string-binding": RuleExample(
                scenario="provider-identity",
                title="A generic parameter does not become the builtin string type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/service.py": "class Order[str]:\n    statuses = ('pending', 'shipped')\n    status: str\n"},
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "generic-builtin-string": RuleExample(
                scenario="provider-identity",
                title="An unrelated generic parameter preserves the builtin string field",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": "class Order[T]:\n    statuses = ('pending', 'shipped')\n    status: str\n"},
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "compared-record-field": RuleExample(
                scenario="compared-record-field",
                title="A string field is compared with fixed tokens in several functions",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/render.py": "class Frame:\n    interpolation: str\n"
                    "def holds(frame: Frame) -> bool:\n    return frame.interpolation == 'hold'\n"
                    "def eases(frame: Frame) -> bool:\n    return frame.interpolation == 'cubic'\n"
                },
                focus_path="app/render.py",
                expected_count=1,
                public=True,
            ),
            "named-record-field": RuleExample(
                scenario="compared-record-field",
                title="A named field domain preserves the choices",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/render.py": "from typing import Literal\ntype Interpolation = Literal['hold', 'cubic']\n"
                    "class Frame:\n    interpolation: Interpolation\n"
                    "def holds(frame: Frame) -> bool:\n    return frame.interpolation == 'hold'\n"
                    "def eases(frame: Frame) -> bool:\n    return frame.interpolation == 'cubic'\n"
                },
                focus_path="app/render.py",
                expected_count=0,
                public=True,
            ),
            "single-bucket-guard": RuleExample(
                scenario="single-value-parameter",
                title="The seed operation only accepts one bucket",
                outcome=ExampleOutcome.MATCH,
                files={
                    "scripts/seed_sample_assets.py": 'BUCKET_NAME = "example-assets-dev"\n\n'
                    "def seed_sample_assets(bucket_name: str) -> None:\n"
                    "    if bucket_name != BUCKET_NAME:\n"
                    '        message = "Select the development bucket"\n'
                    "        raise ValueError(message)\n"
                    "    upload_assets(bucket_name)\n"
                },
                focus_path="scripts/seed_sample_assets.py",
                expected_count=1,
                public=True,
            ),
            "fixed-seed-bucket": RuleExample(
                scenario="single-value-parameter",
                title="Seed the development bucket directly",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "scripts/seed_sample_assets.py": 'BUCKET_NAME = "example-assets-dev"\n\n'
                    "def seed_sample_assets() -> None:\n"
                    "    upload_assets(BUCKET_NAME)\n"
                },
                focus_path="scripts/seed_sample_assets.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.path.suffix != ".py" or context.generated:
            return []
        source = context.symbol_source
        dispatch_signal = _has_str_enum_signal(source)
        warning_signal = not is_test_path(context.path) and "str" in source and ('"' in source or "'" in source)
        return_signal = warning_signal and "return" in source and "->" in source
        lookup_signal = warning_signal and "{" in source and "[" in source
        field_signal = warning_signal and "class" in source and "." in source
        if not (dispatch_signal or return_signal or lookup_signal or field_signal):
            return []
        tree = context.tree
        if tree is None:
            return []
        diags = self._dispatch_diagnostics(context, tree) if dispatch_signal else []
        if return_signal:
            diags.extend(_literal_return_diagnostics(context, self.code))
        if lookup_signal:
            diags.extend(_dict_lookup_diagnostics(context, tree, self.code))
        if field_signal:
            diags.extend(_compared_field_diagnostics(context, diags, self.code))
        diags.sort(key=lambda diag: (diag.line, diag.col))
        return [diag for diag in diags if not context.suppressions.is_suppressed(diag.line, self.code)]

    def _dispatch_diagnostics(  # ruff: ignore[too-many-locals] -- traversal state.
        self, context: PythonFileContext, tree: ast.Module
    ) -> list[Diagnostic]:
        path = context.path
        signals = context.symbol_source
        class_choice_signal = _has_class_choice_signal(signals)
        wrapper_signal = any(symbol in signals for symbol in ("Annotated", "Optional", "Union"))
        imports = context.imports if class_choice_signal or "assert_never" in signals or wrapper_signal else None
        rejection_imports = _assert_never_imports(context, imports)
        check_clusters = not is_test_path(path)
        child_nodes = context.node_index.children
        alias_names = _module_literal_aliases(tree).names
        closed_collections = _module_closed_collections(tree, context=context)
        raw_string_aliases = _module_raw_string_aliases(tree)
        choice_string_aliases: frozenset[str] = (
            _module_proven_raw_string_aliases(tree, imports, node_index=context.node_index)
            if imports is not None
            else frozenset()
        )
        literal_funcs = _literal_returning_functions(tree)
        module_func_names = frozenset(
            statement.name for statement in tree.body if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef))
        )
        method_owned_attributes = _class_method_owned_attributes(tree, node_index=context.node_index)
        method_closed_attributes = _class_method_closed_attributes(
            tree, alias_names, raw_string_aliases, imports=imports, node_index=context.node_index
        )
        enum_like_classes = _enum_like_class_ids(tree, node_index=context.node_index)
        unsafe_attribute_collections = (
            _unsafe_attribute_collection_uses(tree, node_index=context.node_index)
            if class_choice_signal and context.nodes(ast.ClassDef)
            else {}
        )
        class_nodes: list[ast.ClassDef] = []
        all_clusters: list[tuple[dict[str, _ClusterEntry], frozenset[str], frozenset[str] | None]] = []
        cluster_opacity: dict[int, frozenset[str]] = {}
        cluster_owned_attributes: dict[int, frozenset[str] | None] = {}
        cluster_closed_nodes: dict[int, frozenset[int]] = {}
        single_guards: dict[ast.FunctionDef | ast.AsyncFunctionDef, tuple[_SingleGuard, ...]] = {}
        cluster_methods: dict[int, int | None] = {}
        comprehension_opacity: dict[int, frozenset[str]] = {}

        def function_cluster(
            node: ast.FunctionDef | ast.AsyncFunctionDef, active: dict[str, _ClusterEntry] | None
        ) -> dict[str, _ClusterEntry] | None:
            if check_clusters:
                comprehension_opacity.update(
                    _closed_comprehension_targets(
                        node, alias_names, raw_string_aliases, imports=imports, child_nodes=child_nodes
                    )
                )
                child_active: dict[str, _ClusterEntry] = {}
                shadowed = _function_shadowed_names(node, child_nodes=child_nodes)
                inherited = cluster_opacity.get(id(active), frozenset()) - shadowed
                opaque = (
                    inherited
                    | _opaque_names(
                        node,
                        alias_names,
                        literal_funcs,
                        raw_string_aliases,
                        module_func_names,
                        closed_collections=frozenset(closed_collections),
                        imports=imports,
                        type_parameters=_annotation_type_parameters(node, context.parents),
                        child_nodes=child_nodes,
                    )
                    | method_closed_attributes.get(id(node), frozenset())
                )
                owned_attributes = method_owned_attributes.get(id(node))
                all_clusters.append((child_active, opaque, owned_attributes))
                cluster_opacity[id(child_active)] = opaque
                cluster_owned_attributes[id(child_active)] = owned_attributes
                domains = _closed_domain_evidence(node, rejection_imports, closed_collections)
                cluster_closed_nodes[id(child_active)] = domains.closed
                if domains.single:
                    single_guards[node] = domains.single
                inherited_method = cluster_methods.get(id(active))
                if not _OWNED_ROOTS.isdisjoint(shadowed):
                    inherited_method = None
                cluster_methods[id(child_active)] = (
                    id(node) if id(node) in method_owned_attributes else inherited_method
                )
            else:
                return None
            return child_active

        def comprehension_cluster(
            node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
            active: dict[str, _ClusterEntry] | None,
        ) -> dict[str, _ClusterEntry] | None:
            if active is None:
                return None
            child_active: dict[str, _ClusterEntry] = {}
            bound_targets = {name for generator in node.generators for name in _bound_target_names(generator.target)}
            wire_targets = {
                name
                for generator in node.generators
                if _is_wire_lookup(generator.iter)
                for name in _bound_target_names(generator.target)
            }
            opaque = (
                (cluster_opacity.get(id(active), frozenset()) - bound_targets)
                | wire_targets
                | comprehension_opacity.get(id(node), frozenset())
            )
            owned_attributes = cluster_owned_attributes.get(id(active))
            all_clusters.append((child_active, frozenset(opaque), owned_attributes))
            cluster_opacity[id(child_active)] = frozenset(opaque)
            cluster_owned_attributes[id(child_active)] = owned_attributes
            cluster_closed_nodes[id(child_active)] = frozenset()
            cluster_methods[id(child_active)] = cluster_methods.get(id(active))
            return child_active

        def schedule_children(
            stack: list[tuple[ast.AST, dict[str, _ClusterEntry] | None]],
            node: ast.AST,
            active: dict[str, _ClusterEntry] | None,
            child_active: dict[str, _ClusterEntry] | None,
        ) -> None:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                outer_expressions = {
                    id(expression)
                    for expression in (
                        *node.decorator_list,
                        *node.args.defaults,
                        *(default for default in node.args.kw_defaults if default is not None),
                    )
                }
                stack.extend(
                    (child, active if id(child) in outer_expressions else child_active) for child in child_nodes(node)
                )
            else:
                stack.extend((child, child_active) for child in child_nodes(node))

        def collect_clusters() -> None:
            stack: list[tuple[ast.AST, dict[str, _ClusterEntry] | None]] = [(tree, None)]
            while stack:
                node, active = stack.pop()
                child_active: dict[str, _ClusterEntry] | None
                match node:
                    case ast.ClassDef():
                        class_nodes.append(node)
                        child_active = None
                    case ast.FunctionDef() | ast.AsyncFunctionDef():
                        child_active = function_cluster(node, active)
                    case ast.Lambda():
                        child_active = None
                    case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                        child_active = comprehension_cluster(node, active)
                    case _:
                        child_active = active
                        if active is not None:
                            if isinstance(node, ast.Compare):
                                _accumulate_compare(
                                    active,
                                    node,
                                    closed=id(node) in cluster_closed_nodes.get(id(active), frozenset()),
                                    closed_collections=closed_collections,
                                )
                            elif isinstance(node, ast.Match) and id(node) in cluster_closed_nodes.get(
                                id(active), frozenset()
                            ):
                                _accumulate_match(active, node, rejection_imports)
                schedule_children(stack, node, active, child_active)

        collect_clusters()

        class_findings = self._all_class_field_diags(
            path,
            class_nodes,
            choice_string_aliases,
            enum_like_classes,
            imports,
            unsafe_attribute_collections=unsafe_attribute_collections,
            parents=context.parents,
        )
        diags: list[Diagnostic] = []

        def collect_diagnostics() -> None:
            for clusters, literal_typed, owned_attributes in all_clusters:
                for key, entry in clusters.items():
                    if _cluster_is_already_closed(key, literal_typed):
                        continue
                    if (
                        owned_attributes is not None
                        and key.startswith(("self.", "cls."))
                        and key.rsplit(".", 1)[-1] not in owned_attributes
                    ):
                        continue
                    if not _cluster_fires(key, entry):
                        continue
                    if key in class_findings.member_keys.get(cluster_methods.get(id(clusters)) or 0, set()):
                        continue
                    diags.append(
                        Diagnostic(
                            path=path,
                            line=entry[0],
                            col=entry[1],
                            code=self.code,
                            message=(
                                f"`{key}` rejects unlisted string values — define a named `Literal` alias or `StrEnum`"
                            ),
                            severity=Severity.ERROR,
                        )
                    )

        collect_diagnostics()

        diags.extend(class_findings.diagnostics)
        if single_guards:
            diags.extend(_single_guard_diagnostics(context, single_guards, self.code))
        return diags

    def _all_class_field_diags(
        self,
        path: Path,
        classes: Sequence[ast.ClassDef],
        raw_string_aliases: frozenset[str],
        enum_like_classes: frozenset[int],
        imports: ImportIndex | None,
        *,
        unsafe_attribute_collections: Mapping[str, set[str]],
        parents: Mapping[ast.AST, ast.AST],
    ) -> _ClassFieldDiagnostics:
        diagnostics: list[Diagnostic] = []
        member_keys: dict[int, set[str]] = {}
        if imports is None:
            return _ClassFieldDiagnostics(tuple(diagnostics), member_keys)
        for cls in classes:
            annotation_scope = _scoped_annotation_imports(cls, imports, parents)
            current = self._class_field_diags(
                path,
                cls,
                raw_string_aliases - annotation_scope.shadowed_names,
                enum_like_classes,
                annotation_scope.imports,
                unsafe_attribute_collections=unsafe_attribute_collections,
            )
            diagnostics.extend(current)
            keys = _choice_member_keys(current)
            member_keys.update(
                (id(method), keys) for method in cls.body if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
            )
        return _ClassFieldDiagnostics(tuple(diagnostics), member_keys)

    def _class_field_diags(
        self,
        path: Path,
        cls: ast.ClassDef,
        raw_string_aliases: frozenset[str],
        enum_like_classes: frozenset[int],
        imports: ImportIndex,
        *,
        unsafe_attribute_collections: Mapping[str, set[str]],
    ) -> list[Diagnostic]:
        diags: list[Diagnostic] = []
        if id(cls) in enum_like_classes or any(_trailing_name(base) in _ENUM_BASE_NAMES for base in cls.bases):
            return diags
        choice_groups = _class_choice_groups(cls, unsafe_attribute_collections)
        candidates = _class_choice_fields(cls, raw_string_aliases, imports)
        for stmt, name, default in candidates:
            choices = _choice_values_for_field(choice_groups, name)
            if not choices.associated and not (
                default is not None and len(candidates) == 1 and default in choices.generic
            ):
                continue
            diags.append(
                Diagnostic(
                    path=path,
                    line=stmt.lineno,
                    col=stmt.col_offset + 1,
                    code=self.code,
                    message=(
                        f"`{name}: str` is used as a closed choice set — "
                        "prefer `StrEnum`. (`Literal[...]` is also acceptable.)"
                    ),
                    severity=Severity.ERROR,
                )
            )
        return diags


_PROJECT_NON_STRING_FIELDS: WeakKeyDictionary[ProjectIndexSet, dict[tuple[Path, str], bool]] = WeakKeyDictionary()


def _compared_field_diagnostics(
    context: PythonFileContext, existing: Sequence[Diagnostic], code: str
) -> Iterator[Diagnostic]:
    if context.has_wildcard_import or context.dynamic_namespace:
        return
    fields = _unique_string_fields(context)
    if not fields:
        return
    prior = {(item.line, item.col) for item in existing if item.severity is Severity.ERROR}
    for name, values in _compared_field_domains(context, fields, prior).items():
        field = fields[name]
        position = (field.lineno, field.col_offset + 1)
        if position in prior or not _string_domain_fires(name, values) or _is_project_non_string_field(context, name):
            continue
        yield Diagnostic(
            context.path,
            *position,
            code,
            f"Field `{name}` is compared with {len(values)} fixed tokens — use a named `Literal` or `StrEnum` for the choice.",
            severity=Severity.WARNING,
        )


def _unique_string_fields(context: PythonFileContext) -> dict[str, ast.AnnAssign]:
    candidates: dict[str, ast.AnnAssign] = {}
    seen: set[str] = set()
    for name, field, is_string in _annotated_class_fields(context.node_index, context.imports):
        if name in seen:
            candidates.pop(name, None)
        elif is_string and not _cluster_is_already_closed(name, frozenset()):
            candidates[name] = field
        seen.add(name)
    for owner in context.nodes(ast.ClassDef):
        for member in owner.body:
            if isinstance(member, ast.FunctionDef) and any(
                _trailing_name(decorator) in _PROPERTY_DECORATORS for decorator in member.decorator_list
            ):
                candidates.pop(member.name, None)
    return candidates


def _annotated_class_fields(index: NodeIndex, imports: ImportIndex) -> Iterator[tuple[str, ast.AnnAssign, bool]]:
    for owner in index.query((ast.ClassDef,)):
        if not isinstance(owner, ast.ClassDef):
            continue
        scope = _scoped_annotation_imports(owner, imports, index.parents)
        for statement in owner.body:
            if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                yield (
                    statement.target.id,
                    statement,
                    _is_choice_string_annotation(statement.annotation, frozenset(), scope.imports),
                )


def _is_project_non_string_field(context: PythonFileContext, name: str) -> bool:
    project = context.session.project
    facts = context.session.first_party
    root = distribution_root(context.path, facts=facts)
    if root is None or project is None:
        return False
    cache = _PROJECT_NON_STRING_FIELDS.setdefault(project, {})
    key = (root, name)
    if (cached := cache.get(key)) is not None:
        return cached
    escaped = re.escape(name)
    field_pattern = re.compile(rf"(?:^|[ \t;]){escaped}[ \t]*:(?!=)", re.MULTILINE) if name.isascii() else None
    field_bytes_pattern = (
        re.compile(rf"(?:^|[ \t;]){escaped}[ \t]*:(?!=)".encode("ascii"), re.MULTILINE) if name.isascii() else None
    )
    found = any(
        _unit_has_non_string_field(
            project,
            unit,
            root=root,
            name=name,
            field_bytes_pattern=field_bytes_pattern,
            field_pattern=field_pattern,
            facts=facts,
        )
        for unit in project.source_units
    )
    cache[key] = found
    return found


def _unit_has_non_string_field(
    project: ProjectIndexSet,
    unit: SourceUnit,
    *,
    root: Path,
    name: str,
    field_bytes_pattern: re.Pattern[bytes] | None,
    field_pattern: re.Pattern[str] | None,
    facts: FirstPartyFacts,
) -> bool:
    if (
        not unit.path.is_relative_to(root)
        or is_test_path(unit.path)
        or not project.unit_may_contain_all(unit, (name, "class"))
    ):
        return False
    matches_field = (
        field_bytes_pattern is None
        or field_pattern is None
        or project.unit_may_match_regex(unit, field_bytes_pattern, field_pattern)
    )
    if (
        not matches_field
        or distribution_root(unit.path, facts=facts) != root
        or project.is_generated_unit(unit)
        or (tree := unit.tree) is None
    ):
        return False
    return any(
        field_name == name and not is_string
        for field_name, _, is_string in _annotated_class_fields(
            NodeIndex.shared(tree) or NodeIndex(tree), ImportIndex.from_tree(tree)
        )
    )


def _compared_field_domains(
    context: PythonFileContext, fields: Mapping[str, ast.AnnAssign], prior: AbstractSet[tuple[int, int]]
) -> dict[str, set[str]]:
    domains: dict[str, set[str]] = {}
    covered: set[str] = set()
    for node in context.nodes(ast.Compare):
        comparison = _literal_comparison(node)
        if comparison is None or not isinstance(comparison.subject, ast.Attribute):
            continue
        subject = comparison.subject
        field = fields.get(subject.attr)
        if (
            field is None
            or not isinstance(subject.ctx, ast.Load)
            or _foreign_field_receiver(subject, field, context)
            or _guarded_syntax_field(node, subject, field, context)
        ):
            continue
        domains.setdefault(subject.attr, set()).update(comparison.literals)
        if (node.lineno, node.col_offset + 1) in prior:
            covered.add(subject.attr)
    return {name: values for name, values in domains.items() if name not in covered}


def _foreign_field_receiver(subject: ast.Attribute, field: ast.AnnAssign, context: PythonFileContext) -> bool:
    if not isinstance(subject.value, ast.Name):
        return False
    receiver = subject.value
    binding = context.static_resource_provenance.binding(receiver.id, receiver)
    owner = context.parents.get(field)
    match binding:
        case ast.ClassDef():
            return binding is not owner
        case ast.alias():
            return True
        case ast.Name() if isinstance(declaration := context.parents.get(binding), ast.AnnAssign):
            return _field_annotation_excludes_owner(declaration.annotation, owner, context)
        case ast.arg(annotation=ast.expr() as annotation):
            return _field_annotation_excludes_owner(annotation, owner, context)
        case ast.arg():
            parameters = context.parents.get(binding)
            method = context.parents.get(parameters) if parameters is not None else None
            declaring_class = context.parents.get(method) if method is not None else None
            return (
                receiver.id in _OWNED_ROOTS
                and isinstance(declaring_class, ast.ClassDef)
                and declaring_class is not owner
            )
        case _:
            return False


@dataclass(frozen=True, slots=True)
class _SyntaxGuard:
    receiver: ast.expr
    syntax_type: str


def _guarded_syntax_field(
    comparison: ast.Compare, subject: ast.Attribute, field: ast.AnnAssign, context: PythonFileContext
) -> bool:
    parent = context.parents.get(comparison)
    if not isinstance(parent, ast.BoolOp) or not isinstance(parent.op, ast.And):
        return False
    position = parent.values.index(comparison)
    if (
        position == 0
        or root_name(subject.value) is None
        or not isinstance(guard := parent.values[position - 1], ast.Call)
    ):
        return False
    origins = AnnotationOrigins(context)
    names = RuntimeNames(context)
    syntax_guard = _syntax_guard(guard, origins, names)
    return (
        syntax_guard is not None
        and ast.compare(syntax_guard.receiver, subject.value)
        and subject.attr in _STDLIB_SYNTAX_FIELDS[syntax_guard.syntax_type]
        and not _has_declared_field_receiver(subject.value, field, names)
        and _rooted_in_syntax(subject.value, parent.values[: position - 1], origins, names)
        and not _local_syntax_modification(context, origins, names)
    )


def _has_declared_field_receiver(receiver: ast.expr, field: ast.AnnAssign, names: RuntimeNames) -> bool:
    if not isinstance(receiver, ast.Name):
        return False
    parents = names.context.parents
    owner = parents.get(field)
    match names.declarations(receiver):
        case (ast.ClassDef() as declaration,):
            return declaration is owner
        case (ast.arg(annotation=ast.expr() as annotation),):
            return not _field_annotation_excludes_owner(annotation, owner, names.context)
        case (ast.arg() as argument,) if receiver.id in _OWNED_ROOTS:
            parameters = parents.get(argument)
            method = parents.get(parameters) if parameters is not None else None
            return method is not None and parents.get(method) is owner
        case (ast.Name() as assignment,) if isinstance(declaration := parents.get(assignment), ast.AnnAssign):
            return not _field_annotation_excludes_owner(declaration.annotation, owner, names.context)
        case _:
            return False


def _syntax_guard(guard: ast.expr, origins: AnnotationOrigins, names: RuntimeNames) -> _SyntaxGuard | None:
    match guard:
        case ast.Call(func=ast.Name(id="isinstance") as check, args=[guarded, narrowed], keywords=[]):
            if (
                root_name(guarded) is None
                or not names.builtin(check)
                or not origins.provenance.builtin_namespace_only_read
            ):
                return None
            qualified = names.imported_qualified(narrowed)
            name = root_name(narrowed)
            return (
                _SyntaxGuard(receiver=guarded, syntax_type=qualified)
                if qualified is not None
                and qualified in _STDLIB_SYNTAX_FIELDS
                and name is not None
                and name not in origins.provenance.mutated
                and name not in origins.provenance.external_bindings
                else None
            )
        case _:
            return None


def _rooted_in_syntax(
    receiver: ast.expr, preceding: Sequence[ast.expr], origins: AnnotationOrigins, names: RuntimeNames
) -> bool:
    carrier_guards: list[_SyntaxGuard] = []
    for test in reversed(preceding):
        if (guard := _syntax_guard(test, origins, names)) is None:
            break
        carrier_guards.append(guard)
    while isinstance(receiver, ast.Attribute):
        carrier = receiver.value
        if not any(
            ast.compare(guard.receiver, carrier) and receiver.attr in _STDLIB_SYNTAX_FIELDS[guard.syntax_type]
            for guard in carrier_guards
        ) and not (isinstance(carrier, ast.Name) and _syntax_parameter_field(carrier, receiver.attr, origins, names)):
            return False
        receiver = carrier
    return isinstance(receiver, ast.Name)


def _syntax_parameter_field(receiver: ast.Name, field: str, origins: AnnotationOrigins, names: RuntimeNames) -> bool:
    match names.declarations(receiver):
        case (ast.arg(annotation=ast.expr() as annotation),):
            pass
        case _:
            return False
    if (parsed := origins.context.annotation_semantics.parse(annotation)) is None:
        return False
    members = [member for member in _flatten_annotation_union(parsed) if not _is_none_annotation(member)]
    return bool(members) and all(
        (origin := origins.qualified(member, annotation)) is not None and field in _STDLIB_SYNTAX_FIELDS.get(origin, ())
        for member in members
    )


def _local_syntax_modification(context: PythonFileContext, origins: AnnotationOrigins, names: RuntimeNames) -> bool:
    return (
        origins.provenance.mock_namespace_patching
        or any(_could_inherit_syntax_field(owner, origins) for owner in context.nodes(ast.ClassDef))
        or any(
            call.args
            and names.qualified(call.func) in {"builtins.setattr", "builtins.delattr"}
            and names.qualified(call.args[0]) == "ast"
            for call in context.nodes(ast.Call)
        )
    )


def _could_inherit_syntax_field(owner: ast.AST | None, origins: AnnotationOrigins) -> bool:
    if not isinstance(owner, ast.ClassDef):
        return False
    pending = list(owner.bases)
    visited: set[ast.expr] = set()
    while pending:
        base = pending.pop()
        if base in visited:
            continue
        visited.add(base)
        qualified = origins.qualified(base, base)
        if (qualified is not None and qualified in _STDLIB_SYNTAX_FIELDS) or (
            isinstance(base, ast.Attribute)
            and (name := root_name(base)) is not None
            and isinstance(origins.binding(name, base), ast.ClassDef)
        ):
            return True
        if not isinstance(base, ast.Name):
            continue
        match origins.binding(base.id, base):
            case ast.ClassDef(bases=bases):
                pending.extend(bases)
            case ast.Name() as binding if (value := origins.provenance.assignment_value(binding, base)) is not None:
                pending.append(value)
            case _:
                pass
    return False


def _field_annotation_excludes_owner(annotation: ast.expr, owner: ast.AST | None, context: PythonFileContext) -> bool:
    if not isinstance(owner, ast.ClassDef):
        return True
    members = [
        item for item in context.annotation_semantics.transparent_members(annotation) if not _is_none_annotation(item)
    ]
    if len(members) != 1:
        return True
    member = members[0]
    base = member.value if isinstance(member, ast.Subscript) else member
    return not isinstance(base, ast.Name) or base.id != owner.name


def _literal_return_diagnostics(context: PythonFileContext, code: str) -> list[Diagnostic]:
    if context.has_wildcard_import:
        return []
    diagnostics: list[Diagnostic] = []
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        annotation = function.returns
        parsed = AnnotationSemantics.parse(annotation)
        if annotation is None or not isinstance(parsed, ast.Name | ast.Attribute | ast.BinOp):
            continue
        imports = _scoped_annotation_imports(function, context.imports, context.parents).imports
        optional = (
            isinstance(parsed, ast.BinOp)
            and isinstance(parsed.op, ast.BitOr)
            and (
                (_is_none_annotation(parsed.left) and _is_builtin_str(parsed.right, imports))
                or (_is_none_annotation(parsed.right) and _is_builtin_str(parsed.left, imports))
            )
        )
        if not optional and not _is_builtin_str(parsed, imports):
            continue
        domain = _return_tokens(function.body, optional=optional)
        if domain is None:
            continue
        severity = domain.diagnostic_severity()
        if severity is None or has_own_yield(function) or _promises_open_text(function, context):
            continue
        diagnostics.append(
            Diagnostic(
                path=context.path,
                line=annotation.lineno,
                col=annotation.col_offset + 1,
                code=code,
                message=f"Returns only {len(domain.tokens)} fixed tokens — annotate a named `Literal` or `StrEnum`",
                severity=severity,
            )
        )
    return diagnostics


def _return_tokens(body: list[ast.stmt], *, optional: bool) -> _ReturnDomain | None:
    pending = [
        statement.value for block in statement_blocks(body) for statement in block if isinstance(statement, ast.Return)
    ]
    tokens: set[str] = set()
    has_conditional = False
    while pending:
        value = pending.pop()
        if isinstance(value, ast.IfExp):
            has_conditional = True
            pending.extend((value.body, value.orelse))
            continue
        if optional and (value is None or _is_none_annotation(value)):
            continue
        token = _str_const(value) if value is not None else None
        if token is None:
            return None
        tokens.add(token)
    return _ReturnDomain(tokens=frozenset(tokens), has_conditional=has_conditional)


def _promises_open_text(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return (
        (function.name.startswith("__") and function.name.endswith("__"))
        or any(_registers_dispatch(decorator, context.imports) for decorator in function.decorator_list)
        or _names_an_sql_identifier(function.name, context)
        or _is_overridden(function, context)
    )


def _registers_dispatch(decorator: ast.expr, imports: ImportIndex) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if isinstance(target, ast.Attribute) and target.attr == "register":
        return True
    return imports.resolved_qualified_name(target) in _DISPATCH_DECORATORS


def _names_an_sql_identifier(name: str, context: PythonFileContext) -> bool:
    provenance = context.static_resource_provenance
    for call in context.nodes(ast.Call):
        if _trailing_name(call.func) != name:
            continue
        match context.parents.get(call):
            case ast.Interpolation() as part if splices_sql(part):
                return True
            case ast.Call(func=consumer) if provenance.runtime_import_name(consumer) in _SQL_IDENTIFIERS:
                return True
            case _:
                pass
    return False


def _is_overridden(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    if not isinstance(owner := context.parents.get(function), ast.ClassDef):
        return False
    project = context.session.project or ProjectIndexSet.single(context.path, context.source)
    if (unit := project.unit(context.path)) is None:
        return False
    pending = [(unit, owner.name)]
    seen = {(unit.path, owner.name)}
    while pending:
        for child_unit, child in _subclasses(project, *pending.pop()):
            if (child_unit.path, child.name) in seen:
                continue
            seen.add((child_unit.path, child.name))
            if any(isinstance(item, _FUNCTIONS) and item.name == function.name for item in child.body):
                return True
            pending.append((child_unit, child.name))
    return False


def _subclasses(project: ProjectIndexSet, unit: SourceUnit, name: str) -> Iterator[tuple[SourceUnit, ast.ClassDef]]:
    yield from ((unit, child) for child in _module_classes(unit) if name in _local_base_names(child))
    for path, subclass in project.direct_subclasses(unit, name):
        if not is_test_path(path) and (child_unit := project.unit(path)) is not None:
            yield from ((child_unit, child) for child in _module_classes(child_unit) if child.name == subclass)


def _module_classes(unit: SourceUnit) -> list[ast.ClassDef]:
    tree = unit.tree
    return [] if tree is None else [statement for statement in tree.body if isinstance(statement, ast.ClassDef)]


def _local_base_names(declaration: ast.ClassDef) -> frozenset[str]:
    roots = [base.value if isinstance(base, ast.Subscript) else base for base in declaration.bases]
    return frozenset(root.id for root in roots if isinstance(root, ast.Name))


def _dict_lookup_diagnostics(context: PythonFileContext, tree: ast.Module, code: str) -> list[Diagnostic]:
    lookups = [
        (node, node.value.id, node.slice.id)
        for node in context.nodes(ast.Subscript)
        if isinstance(node.value, ast.Name)
        and isinstance(node.slice, ast.Name)
        and isinstance(node.ctx, ast.Load)
        and not _cluster_is_already_closed(node.slice.id, frozenset())
    ]
    if not lookups:
        return []
    dictionaries = _fixed_dict_names(tree, context, {name for _node, name, _key in lookups})
    if not dictionaries:
        return []
    diagnostics: dict[ast.arg, Diagnostic] = {}
    for node, name, key in lookups:
        if name not in dictionaries:
            continue
        argument = _dict_lookup_parameter(node, key, name, context)
        if argument is None or argument in diagnostics or _dict_lookup_is_guarded(node, key, name, context):
            continue
        diagnostics[argument] = Diagnostic(
            path=context.path,
            line=argument.lineno,
            col=argument.col_offset + 1,
            code=code,
            message=f"`{key}` indexes a fixed string-keyed mapping — annotate a named `Literal` or `StrEnum`",
            severity=Severity.ERROR,
        )
    return list(diagnostics.values())


def _fixed_dict_names(tree: ast.Module, context: PythonFileContext, names: set[str]) -> set[str]:
    candidates = tuple(_module_dict_literals(tree, context, names))
    if not candidates or context.has_wildcard_import:
        return set()
    inventory = context.binding_inventory
    module_bindings = inventory.bindings.get(tree, {})
    return {
        target.id
        for target, proxy in candidates
        if module_bindings.get(target.id) == (target,)
        and target.id not in inventory.external_bindings
        and (proxy or all(_read_only_dict_use(read, context) for read in inventory.reads.get(target.id, ())))
    }


def _module_dict_literals(
    tree: ast.Module, context: PythonFileContext, names: AbstractSet[str]
) -> Iterator[tuple[ast.Name, bool]]:
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name() as target], value=value)
                | ast.AnnAssign(target=ast.Name() as target, value=ast.expr() as value)
            ) if target.id in names:
                pass
            case _:
                continue
        match value:
            case ast.Dict() if _has_fixed_string_keys(value):
                yield target, False
            case ast.Call(func=callee, args=[ast.Dict() as dictionary], keywords=[]) if _has_fixed_string_keys(
                dictionary
            ) and context.module_imports.resolves(callee, sources=frozenset({"types"}), symbol="MappingProxyType"):
                yield target, True
            case _:
                pass


def _has_fixed_string_keys(dictionary: ast.Dict) -> bool:
    keys = {_str_const(key) if key is not None else None for key in dictionary.keys}
    return None not in keys and len(keys) >= _MIN_CLUSTER_SIZE


def _read_only_dict_use(read: ast.Name, context: PythonFileContext) -> bool:
    match context.parents.get(read):
        case ast.Subscript(value=value, ctx=ast.Load()) | ast.For(iter=value) | ast.comprehension(iter=value):
            return value is read
        case ast.Compare(ops=[ast.In() | ast.NotIn()], comparators=[value]):
            return value is read
        case ast.Attribute(value=value, attr=method, ctx=ast.Load()):
            return value is read and method in _DICT_READ_METHODS
        case ast.Call(func=ast.Name(id=callee), args=[value], keywords=[]):
            return value is read and callee in _DICT_READ_BUILTINS and context.imports.builtin_is_unshadowed(callee)
        case _:
            return False


def _dict_lookup_parameter(node: ast.Subscript, key: str, mapping: str, context: PythonFileContext) -> ast.arg | None:
    inventory = context.binding_inventory
    lookup_scope = scope = inventory.scope(node)
    while isinstance(scope, ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp):
        if key in inventory.bindings.get(scope, {}):
            return None
        scope = inventory.scope(scope)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    while lookup_scope is not None and not isinstance(lookup_scope, ast.Module):
        if mapping in inventory.bindings.get(lookup_scope, {}):
            return None
        lookup_scope = inventory.scope(lookup_scope)
    bindings = inventory.bindings.get(scope, {}).get(key, ())
    if len(bindings) != 1 or not isinstance(argument := bindings[0], ast.arg):
        return None
    if argument is scope.args.vararg or argument is scope.args.kwarg:
        return None
    annotation = AnnotationSemantics.parse(argument.annotation)
    annotations = _scoped_annotation_imports(scope, context.imports, context.parents)
    return (
        argument
        if mapping not in annotations.shadowed_names
        and annotation is not None
        and _is_builtin_str(annotation, annotations.imports)
        else None
    )


def _dict_lookup_is_guarded(node: ast.Subscript, key: str, mapping: str, context: PythonFileContext) -> bool:
    child: ast.AST = node
    while (parent := context.parents.get(child)) is not None:
        if any(
            _proves_dict_membership(test, key, mapping, truth=truth)
            for test, truth in _lookup_conditions(child, parent)
        ):
            return True
        if isinstance(child, ast.stmt) and any(
            _dict_membership_on_fallthrough(stmt, key, mapping) for stmt in previous_statements(child, parent)
        ):
            return True
        if _lookup_handles_missing_key(child, parent, key, context.imports):
            return True
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
            break
        child = parent
    return False


def _lookup_conditions(child: ast.AST, parent: ast.AST) -> Iterator[tuple[ast.expr, bool]]:
    if (condition := control_condition(child, parent)) is not None:
        yield condition
    match parent:
        case ast.While() if child in parent.body:
            yield parent.test, True
        case ast.BoolOp() if isinstance(child, ast.expr) and child in parent.values:
            yield from ((test, isinstance(parent.op, ast.And)) for test in parent.values[: parent.values.index(child)])
        case ast.comprehension() if isinstance(child, ast.expr) and child in parent.ifs:
            yield from ((test, True) for test in parent.ifs[: parent.ifs.index(child)])
        case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            yield from ((test, True) for test in _preceding_comprehension_filters(child, parent.generators))
        case _:
            pass


def _preceding_comprehension_filters(child: ast.AST, generators: Sequence[ast.comprehension]) -> Iterator[ast.expr]:
    for generator in generators:
        if generator is child:
            break
        yield from generator.ifs


def _lookup_handles_missing_key(child: ast.AST, parent: ast.AST, key: str, imports: ImportIndex) -> bool:
    if not isinstance(parent, ast.Try | ast.TryStar) or child not in parent.body:
        return False
    for handler in parent.handlers:
        if _catches_missing_key(handler, imports):
            return not _statements_definitely_reject(handler.body, key, imports=None)
    return False


def _catches_missing_key(handler: ast.ExceptHandler, imports: ImportIndex) -> bool:
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(
        isinstance(exception, ast.Name)
        and exception.id in {"KeyError", "LookupError", "Exception", "BaseException"}
        and imports.builtin_is_unshadowed(exception.id)
        for exception in types
    )


def _dict_membership_on_fallthrough(statement: ast.stmt, key: str, mapping: str) -> bool:
    match statement:
        case ast.Assert(test=test):
            return _proves_dict_membership(test, key, mapping, truth=True)
        case ast.If(test=test, body=body, orelse=orelse):
            terminators = (ast.Return, ast.Raise, ast.Continue, ast.Break)
            return (
                bool(body)
                and isinstance(body[-1], terminators)
                and _proves_dict_membership(test, key, mapping, truth=False)
            ) or (
                bool(orelse)
                and isinstance(orelse[-1], terminators)
                and _proves_dict_membership(test, key, mapping, truth=True)
            )
        case _:
            return False


def _proves_dict_membership(test: ast.expr, key: str, mapping: str, *, truth: bool) -> bool:
    pending = [(test, truth)]
    while pending:
        expression, expected = pending.pop()
        match expression:
            case ast.Compare(
                left=ast.Name(id=left), ops=[ast.In() | ast.NotIn() as op], comparators=[ast.Name(id=right)]
            ) if left == key and right == mapping and expected == isinstance(op, ast.In):
                return True
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                pending.append((operand, not expected))
            case ast.BoolOp(op=op, values=values) if expected == isinstance(op, ast.And):
                pending.extend((value, expected) for value in values)
            case _:
                pass
    return False


def _has_class_choice_signal(source: str) -> bool:
    return ("str" in source or '"' in source or "'" in source) and any(
        name in source.lower() for name in CHOICES_ATTR_NAMES
    )


def _has_str_enum_signal(source: str) -> bool:
    has_string_literal = '"' in source or "'" in source
    if _has_class_choice_signal(source):
        return True
    has_rejection = "raise" in source or "assert_never" in source
    return (
        has_string_literal
        and has_rejection
        and ("==" in source or "!=" in source or "in" in source or "match" in source)
    )


def _assert_never_imports(context: PythonFileContext, imports: ImportIndex | None) -> ImportIndex | None:
    if imports is None or "assert_never" not in context.symbol_source:
        return imports
    origins = _typing_namespace_origins(context)
    for node in context.nodes(ast.Name, ast.Attribute):
        parent = context.parents.get(node)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in origins.handles:
            return None
        if _typing_namespace_exposed(node, parent, origins.namespaces):
            return None
        if (
            isinstance(node.ctx, ast.Load)
            and imports.resolves(node, sources=_TYPING_SOURCES, symbol="assert_never")
            and (not isinstance(parent, ast.Call) or parent.func is not node)
        ):
            return None
    return imports


def _typing_namespace_origins(context: PythonFileContext) -> _TypingNamespaceOrigins:
    namespaces: set[str] = set()
    handles: set[str] = set()
    for node in context.nodes(ast.Import):
        namespaces.update(alias.asname or alias.name for alias in node.names if alias.name in _TYPING_SOURCES)
    for node in context.nodes(ast.ImportFrom):
        if node.level == 0 and node.module in _TYPING_SOURCES:
            handles.update(
                alias.asname or alias.name for alias in node.names if alias.name in _NAMESPACE_ACCESS_MEMBERS
            )
    return _TypingNamespaceOrigins(frozenset(namespaces), frozenset(handles))


def _typing_namespace_exposed(node: ast.AST, parent: ast.AST | None, namespaces: frozenset[str]) -> bool:
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in namespaces:
        return not isinstance(parent, ast.Attribute) or parent.value is not node
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in namespaces
        and node.attr in _NAMESPACE_ACCESS_MEMBERS
    ):
        return True
    if not isinstance(node, ast.Attribute) or not isinstance(node.ctx, (ast.Store, ast.Del)):
        return False
    root: ast.expr = node
    while isinstance(root, ast.Attribute):
        root = root.value
    return isinstance(root, ast.Name) and root.id in namespaces


def _enum_like_class_ids(tree: ast.Module, *, node_index: NodeIndex | None) -> frozenset[int]:
    enum_names = set(_ENUM_BASE_NAMES)
    enum_modules = {"enum"}
    assignments: list[tuple[str, ast.expr]] = []
    _collect_enum_bindings(tree, enum_names, enum_modules, assignments, node_index=node_index)

    classes = [node for node in walk_ast(tree, index=node_index) if isinstance(node, ast.ClassDef)]
    enum_class_ids: set[int] = set()
    changed = True
    while changed:
        changed = False
        for name, value in assignments:
            if name not in enum_names and _is_enum_reference(value, enum_names, enum_modules):
                enum_names.add(name)
                changed = True
        if _register_enum_subclasses(classes, enum_class_ids, enum_names, enum_modules):
            changed = True
    return frozenset(enum_class_ids)


def _is_enum_reference(node: ast.expr, enum_names: AbstractSet[str], enum_modules: AbstractSet[str]) -> bool:
    match node:
        case ast.Name(id=name):
            return name in enum_names or _looks_like_enum_base_name(name)
        case ast.Attribute(value=ast.Name(id=module), attr=name):
            return _looks_like_enum_base_name(name) or (module in enum_modules and name in enum_names)
        case _:
            return False


def _looks_like_enum_base_name(name: str) -> bool:
    return name in _ENUM_BASE_NAMES or name.endswith(_ENUM_BASE_SUFFIXES)


def _cluster_fires(key: str, entry: _ClusterEntry) -> bool:
    _line, _col, _literals, eq_literals, _ne_literals, in_literals, closed = entry
    return closed and _string_domain_fires(key, eq_literals | in_literals)


def _string_domain_fires(key: str, domain_literals: AbstractSet[str]) -> bool:
    if len(domain_literals) < _MIN_CLUSTER_SIZE:
        return False
    if not all(_LOWER_TOKEN_RE.fullmatch(lit) for lit in domain_literals):
        return False
    if all(lit in EXTERNAL_VOCAB for lit in domain_literals):
        return False
    if _is_file_mode_key(key) and all(_FILE_MODE_RE.fullmatch(lit) for lit in domain_literals):
        return False
    return not (_is_scanner_key(key) and all(len(lit) == 1 for lit in domain_literals))


def _cluster_is_already_closed(
    key: str,
    literal_typed: frozenset[str],
) -> bool:
    segment = key.rsplit(".", 1)[-1].lower()
    if segment in OPEN_DOMAIN_CODE_NAMES or segment.endswith(_OPEN_DOMAIN_SUFFIXES):
        return True
    return key in literal_typed


def _module_literal_aliases(tree: ast.Module) -> _LiteralAliases:
    names: set[str] = set()
    for stmt in tree.body:
        match stmt:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                pass
            case ast.AnnAssign(target=ast.Name(id=name), value=value):
                pass
            case ast.TypeAlias(name=ast.Name(id=name), value=value):
                pass
            case _:
                continue
        if value is None:
            continue
        if _literal_string_values(value) is None:
            continue
        names.add(name)
    return _LiteralAliases(frozenset(names))


def _module_raw_string_aliases(tree: ast.Module) -> frozenset[str]:
    aliases = _raw_alias_assignments(tree)
    raw: set[str] = set()
    for _round in range(len(aliases)):
        grown = {
            name
            for name, value in aliases.items()
            if name not in raw and isinstance(value, ast.Name) and (value.id == "str" or value.id in raw)
        }
        if not grown:
            break
        raw |= grown
    return frozenset(raw)


def _module_proven_raw_string_aliases(
    tree: ast.Module, imports: ImportIndex, *, node_index: NodeIndex | None
) -> frozenset[str]:
    assignments: dict[str, list[ast.expr]] = {}
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
                | ast.TypeAlias(name=ast.Name(id=name), value=value)
            ):
                assignments.setdefault(name, []).append(value)
            case _:
                pass
    binding_counts = _alias_binding_counts(tree, node_index=node_index)
    unique = {
        name: values[0] for name, values in assignments.items() if len(values) == 1 and binding_counts.get(name) == 1
    }
    aliases: set[str] = set()
    for _round in range(len(unique)):
        grown = {
            name
            for name, value in unique.items()
            if name not in aliases
            and (_is_builtin_str(value, imports) or (isinstance(value, ast.Name) and value.id in aliases))
        }
        if not grown:
            break
        aliases.update(grown)
    return frozenset(aliases)


def _is_builtin_str(node: ast.expr, imports: ImportIndex) -> bool:
    return (isinstance(node, ast.Name) and node.id == "str" and imports.builtin_is_unshadowed("str")) or (
        imports.resolves(node, sources=frozenset({"builtins"}), symbol="str")
    )


def _opaque_names(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    alias_names: frozenset[str],
    literal_funcs: frozenset[str],
    raw_string_aliases: frozenset[str],
    module_func_names: frozenset[str],
    *,
    closed_collections: frozenset[str],
    imports: ImportIndex | None,
    type_parameters: frozenset[str],
    child_nodes: ChildNodes = children,
) -> frozenset[str]:
    base = (
        _literal_typed_names(func, alias_names, child_nodes=child_nodes)
        | _explicitly_open_literal_union_names(func, raw_string_aliases, child_nodes=child_nodes)
        | _dynamically_constrained_names(func, closed_collections, child_nodes=child_nodes)
        | _foreign_typed_names(
            func, raw_string_aliases, imports=imports, type_parameters=type_parameters, child_nodes=child_nodes
        )
        | _wire_bound_names(func, literal_funcs, module_func_names, child_nodes=child_nodes)
        | _fallback_consumed_names(func, child_nodes=child_nodes)
    )
    return _close_over_assignments(func, base, child_nodes=child_nodes)


def _class_method_owned_attributes(tree: ast.Module, *, node_index: NodeIndex | None) -> dict[int, frozenset[str]]:
    result: dict[int, frozenset[str]] = {}
    for cls in (node for node in walk_ast(tree, index=node_index) if isinstance(node, ast.ClassDef)):
        attributes: set[str] = set()
        methods = [stmt for stmt in cls.body if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))]
        _collect_class_owned_attributes(cls, attributes)
        _collect_method_owned_attributes(
            methods, attributes, child_nodes=node_index.children if node_index is not None else children
        )
        owned = frozenset(attributes)
        result.update((id(method), owned) for method in methods)
    return result


def _class_method_closed_attributes(
    tree: ast.Module,
    alias_names: frozenset[str],
    raw_string_aliases: frozenset[str],
    *,
    imports: ImportIndex | None,
    node_index: NodeIndex | None,
) -> dict[int, frozenset[str]]:
    result: dict[int, frozenset[str]] = {}
    for cls in (node for node in walk_ast(tree, index=node_index) if isinstance(node, ast.ClassDef)):
        closed = {
            statement.target.id
            for statement in cls.body
            if isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and _is_closed_annotation(statement.annotation, alias_names, raw_string_aliases, imports=imports)
        }
        keys = frozenset(f"{receiver}.{name}" for receiver in _OWNED_ROOTS for name in closed)
        result.update(
            (id(method), keys) for method in cls.body if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
        )
    return result


def _dynamically_constrained_names(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    closed_collections: frozenset[str],
    *,
    child_nodes: ChildNodes,
) -> frozenset[str]:
    result: set[str] = set()
    stack: list[ast.AST] = list(func.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
            collection = node.comparators[0]
            if (
                isinstance(node.ops[0], (ast.In, ast.NotIn))
                and not isinstance(collection, (ast.List, ast.Set, ast.Tuple))
                and not (isinstance(collection, ast.Name) and collection.id in closed_collections)
            ):
                key = _name_key(node.left)
            else:
                key = None
            if key is not None:
                result.add(key)
        stack.extend(child_nodes(node))
    return frozenset(result)


def _fallback_consumed_names(
    func: ast.FunctionDef | ast.AsyncFunctionDef, *, child_nodes: ChildNodes
) -> frozenset[str]:
    open_names: set[str] = set()
    stack: list[ast.AST] = list(func.body)
    while stack:
        node = stack.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                continue
            case ast.If():
                _collect_fallback_chain_names(node, open_names)
            case _:
                pass
        stack.extend(child_nodes(node))
    return frozenset(open_names)


def _collect_fallback_chain_names(node: ast.If, open_names: set[str]) -> None:
    compared: set[str] = set()
    current = node
    while True:
        bare_key = _name_key(current.test)
        if bare_key is not None and bare_key in compared and _statements_read_key(current.body, bare_key):
            open_names.add(bare_key)
        extracted = _extract_compare(current.test) if isinstance(current.test, ast.Compare) else None
        if extracted is not None:
            compared.add(extracted.key)
        if len(current.orelse) != 1 or not isinstance(current.orelse[0], ast.If):
            break
        current = current.orelse[0]


def _statements_read_key(statements: Sequence[ast.stmt], key: str) -> bool:
    for statement in statements:
        for node in walk_ast(statement):
            if (
                isinstance(node, (ast.Name, ast.Attribute))
                and _name_key(node) == key
                and isinstance(node.ctx, ast.Load)
            ):
                return True
    return False


def _literal_typed_names(
    func: ast.FunctionDef | ast.AsyncFunctionDef, alias_names: frozenset[str], *, child_nodes: ChildNodes
) -> frozenset[str]:
    names: set[str] = set()
    args = func.args
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        if _is_literal_annotation(arg.annotation, alias_names):
            names.add(arg.arg)
    stack: list[ast.AST] = list(func.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and _is_literal_annotation(node.annotation, alias_names)
        ):
            names.add(node.target.id)
        stack.extend(child_nodes(node))
    return frozenset(names)


def _explicitly_open_literal_union_names(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    raw_string_aliases: frozenset[str],
    *,
    child_nodes: ChildNodes,
) -> frozenset[str]:
    names: set[str] = set()
    args = func.args
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        if _is_literal_plus_open_string(arg.annotation, raw_string_aliases):
            names.add(arg.arg)
    stack: list[ast.AST] = list(func.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and _is_literal_plus_open_string(node.annotation, raw_string_aliases)
        ):
            names.add(node.target.id)
        stack.extend(child_nodes(node))
    return frozenset(names)


def _is_literal_plus_open_string(
    annotation: ast.expr | None,
    raw_string_aliases: frozenset[str],
) -> bool:
    if annotation is None:
        return False
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        parsed = _parse_string_annotation(annotation.value)
        return parsed is not None and _is_literal_plus_open_string(parsed, raw_string_aliases)
    members = _union_annotation_members(annotation)
    if len(members) < _MIN_TYPE_ALIAS_ARGS:
        return False
    has_literal = any(_is_literal_annotation(member, frozenset()) for member in members)
    has_open_string = any(
        isinstance(member, ast.Name) and (member.id == "str" or member.id in raw_string_aliases) for member in members
    )
    return has_literal and has_open_string


def _union_annotation_members(annotation: ast.expr) -> list[ast.expr]:
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return _flatten_annotation_union(annotation)
    if isinstance(annotation, ast.Subscript) and _trailing_name(annotation.value) == "Union":
        return list(annotation.slice.elts) if isinstance(annotation.slice, ast.Tuple) else [annotation.slice]
    return [annotation]


def _closed_comprehension_targets(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    alias_names: frozenset[str],
    raw_string_aliases: frozenset[str],
    *,
    imports: ImportIndex | None,
    child_nodes: ChildNodes,
) -> dict[int, frozenset[str]]:
    annotations: dict[str, ast.expr] = {
        arg.arg: arg.annotation
        for arg in (*func.args.posonlyargs, *func.args.args, *func.args.kwonlyargs)
        if arg.annotation is not None
    }
    own_nodes: list[ast.AST] = []
    pending: list[ast.AST] = list(func.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        own_nodes.append(node)
        pending.extend(child_nodes(node))
    for node in own_nodes:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            annotations[node.target.id] = node.annotation
    result: dict[int, frozenset[str]] = {}
    for node in own_nodes:
        if not isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        closed = _closed_generator_targets(node, annotations, alias_names, raw_string_aliases, imports=imports)
        if closed:
            result[id(node)] = frozenset(closed)
    return result


def _close_over_assignments(
    func: ast.FunctionDef | ast.AsyncFunctionDef, seed: frozenset[str], *, child_nodes: ChildNodes
) -> frozenset[str]:
    edges: list[tuple[str, frozenset[str]]] = []
    for target, value in _local_bindings(func, child_nodes=child_nodes):
        if _is_valid_url_group(value):
            continue
        sources = {node.id for node in walk(value) if isinstance(node, ast.Name)}
        if sources:
            edges.append((target, frozenset(sources)))
    names = set(seed)
    for _round in range(len(edges)):
        grown = {target for target, sources in edges if target not in names and sources & names}
        if not grown:
            break
        names |= grown
    return frozenset(names)


def _is_valid_url_group(value: ast.expr) -> bool:
    return (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Attribute)
        and value.func.attr in {"group", "groupdict", "groups"}
        and isinstance(value.func.value, ast.Call)
        and _trailing_name(value.func.value.func) == "_match_valid_url"
    )


def _function_shadowed_names(func: ast.FunctionDef | ast.AsyncFunctionDef, *, child_nodes: ChildNodes) -> set[str]:
    arguments = [*func.args.posonlyargs, *func.args.args, *func.args.kwonlyargs]
    if func.args.vararg is not None:
        arguments.append(func.args.vararg)
    if func.args.kwarg is not None:
        arguments.append(func.args.kwarg)
    return {argument.arg for argument in arguments} | {
        target for target, _value in _local_bindings(func, child_nodes=child_nodes)
    }


def _local_bindings(func: ast.FunctionDef | ast.AsyncFunctionDef, *, child_nodes: ChildNodes) -> list[_LocalBinding]:
    bindings: list[_LocalBinding] = []
    stack: list[ast.AST] = list(func.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        match node:
            case ast.Assign():
                targets, value = list(node.targets), node.value
            case ast.AnnAssign() | ast.NamedExpr():
                targets, value = [node.target], node.value
            case _:
                pass
        if value is not None:
            bindings.extend(_LocalBinding(name, value) for target in targets for name in _bound_target_names(target))
        stack.extend(child_nodes(node))
    return bindings


def _foreign_typed_names(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    raw_string_aliases: frozenset[str],
    *,
    imports: ImportIndex | None,
    type_parameters: frozenset[str],
    child_nodes: ChildNodes,
) -> frozenset[str]:
    names: set[str] = set()
    args = func.args
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        if _uses_type_parameter(arg.annotation, type_parameters, imports) or _is_foreign_annotation(
            arg.annotation, raw_string_aliases, imports=imports
        ):
            names.add(arg.arg)
    stack: list[ast.AST] = list(func.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and (
                _uses_type_parameter(node.annotation, type_parameters, imports)
                or _is_foreign_annotation(node.annotation, raw_string_aliases, imports=imports)
            )
        ):
            names.add(node.target.id)
        stack.extend(child_nodes(node))
    return frozenset(names)


def _uses_type_parameter(annotation: ast.expr | None, names: frozenset[str], imports: ImportIndex | None) -> bool:
    if not names or annotation is None:
        return False
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        parsed = _parse_string_annotation(annotation.value)
        return parsed is not None and _uses_type_parameter(parsed, names, imports)
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return _uses_type_parameter(annotation.left, names, imports) or _uses_type_parameter(
            annotation.right, names, imports
        )
    root = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    while isinstance(root, ast.Attribute):
        root = root.value
    if isinstance(root, ast.Name) and root.id in names:
        return True
    wrapped = _transparent_annotation_members(annotation, imports)
    if wrapped is not None:
        return any(_uses_type_parameter(member, names, imports) for member in wrapped)
    return False


def _is_foreign_annotation(
    annotation: ast.expr | None,
    raw_string_aliases: frozenset[str],
    *,
    imports: ImportIndex | None,
) -> bool:
    if annotation is None:
        return False
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        parsed = _parse_string_annotation(annotation.value)
        return parsed is not None and _is_foreign_annotation(parsed, raw_string_aliases, imports=imports)
    if _is_literal_annotation(annotation, frozenset()):
        return True
    inner = _strip_optional(annotation)
    if (wrapped := _transparent_annotation_members(inner, imports)) is not None:
        return not wrapped or any(
            _is_foreign_annotation(member, raw_string_aliases, imports=imports) for member in wrapped
        )
    if isinstance(inner, ast.Subscript) and _trailing_name(inner.value) == "Annotated":
        first = inner.slice.elts[0] if isinstance(inner.slice, ast.Tuple) and inner.slice.elts else None
        return first is not None and _is_foreign_annotation(first, raw_string_aliases, imports=imports)
    match inner:
        case ast.Name(id=ident):
            return ident != "str" and ident not in raw_string_aliases
        case ast.Attribute(attr=attr):
            return attr != "str"
        case ast.Subscript():
            return True
        case _:
            return False


def _transparent_annotation_members(annotation: ast.expr, imports: ImportIndex | None) -> list[ast.expr] | None:
    if not isinstance(annotation, ast.Subscript) or imports is None:
        return None
    symbol = imports.resolved_symbol(annotation.value, sources=frozenset({"typing", "typing_extensions"}))
    if symbol == "Optional":
        return [annotation.slice]
    if symbol == "Annotated" and isinstance(annotation.slice, ast.Tuple) and annotation.slice.elts:
        return [annotation.slice.elts[0]]
    if symbol == "Union":
        members = annotation.slice.elts if isinstance(annotation.slice, ast.Tuple) else [annotation.slice]
        return [member for member in members if not _is_none_annotation(member)]
    return None


def _strip_optional(annotation: ast.expr) -> ast.expr:
    current = annotation
    while True:
        match current:
            case ast.BinOp(op=ast.BitOr(), left=left, right=ast.Constant(value=None)):
                current = left
            case ast.BinOp(op=ast.BitOr(), left=ast.Constant(value=None), right=right):
                current = right
            case ast.Subscript(value=head, slice=inner) if _trailing_name(head) == "Optional":
                current = inner
            case _:
                return current


def _literal_returning_functions(tree: ast.Module) -> frozenset[str]:
    return frozenset(
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and _is_literal_annotation(node.returns, frozenset())
    )


def _wire_bound_names(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    literal_funcs: frozenset[str],
    module_func_names: frozenset[str],
    *,
    child_nodes: ChildNodes,
) -> frozenset[str]:
    names: set[str] = set()
    local_shadows = {
        node.name for node in func.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    local_shadows.update(target for target, _value in _local_bindings(func, child_nodes=child_nodes))
    blocked_wire_calls = module_func_names | local_shadows
    visible_literal_funcs = literal_funcs - local_shadows
    for target, value in _local_bindings(func, child_nodes=child_nodes):
        if _is_wire_lookup(value, blocked_wire_calls) or (
            isinstance(value, ast.Call) and _trailing_name(value.func) in visible_literal_funcs
        ):
            names.add(target)
    stack: list[ast.AST] = list(func.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)) and _is_wire_lookup(
            node.iter, blocked_wire_calls
        ):
            names.update(_bound_target_names(node.target))
        stack.extend(child_nodes(node))
    return frozenset(names)


def _bound_target_names(target: ast.expr) -> set[str]:
    return {node.id for node in walk(target) if isinstance(node, ast.Name)}


def _is_wire_lookup(value: ast.expr, blocked_call_names: frozenset[str] = frozenset()) -> bool:
    match value:
        case ast.Subscript():
            return True
        case ast.Attribute():
            return _is_foreign_attribute(value)
        case ast.Call(func=callee, args=args):
            return _is_wire_call(value, callee, args, blocked_call_names)
        case ast.BoolOp(values=values):
            return any(_is_wire_lookup(item, blocked_call_names) for item in values)
        case ast.IfExp(body=body, orelse=orelse):
            return _is_wire_lookup(body, blocked_call_names) or _is_wire_lookup(orelse, blocked_call_names)
        case ast.Await() | ast.FormattedValue():
            return _is_wire_lookup(value.value, blocked_call_names)
        case ast.JoinedStr(values=values):
            return any(_is_wire_lookup(item, blocked_call_names) for item in values)
        case ast.BinOp(left=left, right=right):
            return _is_wire_lookup(left, blocked_call_names) or _is_wire_lookup(right, blocked_call_names)
        case _:
            return False


def _is_foreign_attribute(node: ast.Attribute) -> bool:
    depth = 0
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        depth += 1
        current = current.value
    if not isinstance(current, ast.Name):
        return False
    return current.id not in _OWNED_ROOTS or depth >= _FOREIGN_CHAIN_DEPTH


def _trailing_name(node: ast.AST) -> str | None:
    match node:
        case ast.Name(id=ident):
            return ident
        case ast.Attribute(attr=attr):
            return attr
        case _:
            return None


def _is_literal_annotation(annotation: ast.expr | None, alias_names: frozenset[str]) -> bool:
    match annotation:
        case ast.Constant(value=str() as value):
            parsed = _parse_string_annotation(value)
            return parsed is not None and _is_literal_annotation(parsed, alias_names)
        case None:
            return False
        case _:
            pass
    if _literal_string_values(annotation) is not None:
        return True
    stripped = _strip_optional(annotation)
    if stripped is not annotation:
        return _is_literal_annotation(stripped, alias_names)
    match annotation:
        case ast.Subscript(value=value, slice=ast.Tuple(elts=elements)) if (
            _trailing_name(value) == "Annotated" and elements
        ):
            return _is_literal_annotation(elements[0], alias_names)
        case ast.Subscript(value=value, slice=annotation_slice) if _trailing_name(value) == "Annotated":
            return _is_literal_annotation(annotation_slice, alias_names)
        case ast.Subscript(value=value, slice=annotation_slice) if _trailing_name(value) == "Union":
            members = annotation_slice.elts if isinstance(annotation_slice, ast.Tuple) else [annotation_slice]
        case ast.Name(id=name):
            return name in alias_names
        case ast.BinOp(op=ast.BitOr()):
            members = _flatten_annotation_union(annotation)
        case _:
            return False
    relevant = [member for member in members if not _is_none_annotation(member)]
    return bool(relevant) and all(_is_literal_annotation(member, alias_names) for member in relevant)


def _is_none_annotation(node: ast.expr) -> bool:
    return (isinstance(node, ast.Constant) and node.value is None) or (isinstance(node, ast.Name) and node.id == "None")


def _literal_string_values(node: ast.expr) -> list[str] | None:
    if not isinstance(node, ast.Subscript):
        return None
    head = node.value
    is_literal = (isinstance(head, ast.Name) and head.id == "Literal") or (
        isinstance(head, ast.Attribute) and head.attr == "Literal"
    )
    if not is_literal:
        return None
    elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    return [value for elt in elts if (value := _str_const(elt)) is not None]


def _is_file_mode_key(key: str) -> bool:
    segment = key.rsplit(".", 1)[-1].lstrip("_").lower()
    return segment in _FILE_MODE_KEYS or segment.endswith("_mode")


def _is_scanner_key(key: str) -> bool:
    segment = key.rsplit(".", 1)[-1].lower()
    return segment in _SCANNER_KEY_SEGMENTS or "char" in segment


def _class_choice_groups(
    cls: ast.ClassDef, unsafe_attribute_collections: Mapping[str, set[str]]
) -> list[tuple[str, set[str]]]:
    candidates: list[tuple[str, str, set[str]]] = []
    for stmt in cls.body:
        match stmt:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=value)
            ):
                pass
            case _:
                continue
        values = _string_collection_values(value)
        binding = name.lower()
        if (
            values is not None
            and len(values) >= _MIN_CLUSTER_SIZE
            and (binding in CHOICES_ATTR_NAMES or binding.endswith("_choices"))
        ):
            candidates.append((name, binding, values))
    if not candidates:
        return []
    binding_counts = _alias_binding_counts(cls)
    mutated = _non_membership_collection_reads(cls)
    local_unsafe = _unsafe_attribute_collection_uses(cls)
    mutated.update(unsafe_attribute_collections.get(cls.name, set()))
    mutated.update(local_unsafe.get("self", set()))
    mutated.update(local_unsafe.get("cls", set()))
    return [
        (binding, values)
        for name, binding, values in candidates
        if binding_counts.get(name) == 1 and name not in mutated and "*" not in mutated
    ]


def _module_closed_collections(tree: ast.Module, *, context: PythonFileContext) -> dict[str, list[str]]:
    node_index = context.node_index
    builtin_frozenset = "frozenset" in context.symbol_source and context.imports.builtin_is_unshadowed("frozenset")
    candidates = _module_literal_collections(tree, builtin_frozenset=builtin_frozenset)
    if not candidates:
        return {}
    if any(
        isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names)
        for node in node_index.query((ast.ImportFrom,))
    ):
        return {}
    bindings = _alias_binding_counts(tree, node_index=node_index)
    unsafe = _non_membership_collection_reads(tree, node_index=node_index)
    return {name: values for name, values in candidates.items() if bindings.get(name) == 1 and name not in unsafe}


def _module_literal_collections(tree: ast.Module, *, builtin_frozenset: bool) -> dict[str, list[str]]:
    candidates: dict[str, list[str]] = {}
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ):
                members = _literal_collection_members(value, builtin_frozenset=builtin_frozenset)
                if members:
                    candidates[name] = members
            case _:
                pass
    return candidates


def _literal_collection_members(value: ast.expr, *, builtin_frozenset: bool) -> list[str]:
    match value:
        case ast.Call(func=ast.Name(id="frozenset"), args=[items], keywords=[]) if builtin_frozenset:
            value = items
        case _:
            pass
    if not isinstance(value, ast.List | ast.Tuple | ast.Set):
        return []
    members = [_str_const(element) for element in value.elts]
    strings = [member for member in members if member is not None]
    return strings if len(strings) == len(members) else []


def _non_membership_collection_reads(tree: ast.AST, *, node_index: NodeIndex | None = None) -> set[str]:
    unsafe: set[str] = set()
    child_nodes = node_index.children if node_index is not None else children
    for parent in walk_ast(tree, index=node_index):
        for child in child_nodes(parent):
            if not isinstance(child, ast.Name) or not isinstance(child.ctx, ast.Load):
                continue
            if (
                isinstance(parent, ast.Compare)
                and len(parent.ops) == 1
                and isinstance(parent.ops[0], (ast.In, ast.NotIn))
                and parent.comparators == [child]
            ):
                continue
            unsafe.add(child.id)
    return unsafe


def _unsafe_attribute_collection_uses(tree: ast.AST, *, node_index: NodeIndex | None = None) -> dict[str, set[str]]:
    unsafe: dict[str, set[str]] = {}
    child_nodes = node_index.children if node_index is not None else children
    for parent in walk_ast(tree, index=node_index):
        for child in child_nodes(parent):
            if not isinstance(child, ast.Attribute) or not isinstance(child.value, ast.Name):
                continue
            if (
                isinstance(parent, ast.Compare)
                and len(parent.ops) == 1
                and isinstance(parent.ops[0], (ast.In, ast.NotIn))
                and parent.comparators == [child]
            ):
                continue
            unsafe.setdefault(child.value.id, set()).add(child.attr)
        if (
            isinstance(parent, ast.Call)
            and _trailing_name(parent.func) in {"setattr", "delattr"}
            and len(parent.args) >= _CHOICE_PAIR_ARITY
            and isinstance(parent.args[0], ast.Name)
        ):
            name = _str_const(parent.args[1])
            unsafe.setdefault(parent.args[0].id, set()).add(name if name is not None else "*")
    _propagate_collection_alias_uses(tree, unsafe, node_index=node_index)
    return unsafe


def _propagate_collection_alias_uses(
    tree: ast.AST, unsafe: dict[str, set[str]], *, node_index: NodeIndex | None
) -> None:
    aliases = _collection_owner_aliases(tree, node_index=node_index)
    for _round in range(len(aliases)):
        changed = False
        for alias, original in aliases:
            exposed = unsafe.get(alias, set())
            if exposed and not exposed <= unsafe.get(original, set()):
                unsafe.setdefault(original, set()).update(exposed)
                changed = True
        if not changed:
            break


def _collection_owner_aliases(tree: ast.AST, *, node_index: NodeIndex | None) -> list[tuple[str, str]]:
    aliases: list[tuple[str, str]] = []
    for node in walk_ast(tree, index=node_index):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name):
            aliases.extend((target.id, node.value.id) for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and isinstance(node.value, ast.Name):
            aliases.append((node.target.id, node.value.id))
    return aliases


def _string_collection_values(node: ast.AST | None) -> set[str] | None:
    if isinstance(node, ast.Dict):
        return _dictionary_choice_values(node)
    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return None
    values: set[str] = set()
    for element in node.elts:
        candidate = (
            element.elts[0]
            if isinstance(element, (ast.List, ast.Tuple)) and len(element.elts) == _CHOICE_PAIR_ARITY
            else element
        )
        if _is_none_annotation(candidate):
            continue
        value = _str_const(candidate)
        if value is None:
            return None
        values.add(value)
    return values


def _parse_string_annotation(value: str) -> ast.expr | None:
    try:
        return ast.parse(value, mode="eval").body
    except SyntaxError:
        return None


def _is_choice_string_annotation(
    annotation: ast.expr,
    raw_string_aliases: frozenset[str],
    imports: ImportIndex,
) -> bool:
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        parsed = _parse_string_annotation(annotation.value)
        return parsed is not None and _is_choice_string_annotation(parsed, raw_string_aliases, imports)
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return _is_optional_choice_union(annotation, raw_string_aliases, imports)
    if isinstance(annotation, ast.Subscript) and imports.resolves(
        annotation.value,
        sources=frozenset({"typing", "typing_extensions"}),
        symbol="Optional",
    ):
        return _is_choice_string_annotation(annotation.slice, raw_string_aliases, imports)
    if isinstance(annotation, ast.Subscript) and imports.resolves(
        annotation.value,
        sources=frozenset({"typing", "typing_extensions"}),
        symbol="Annotated",
    ):
        first = annotation.slice.elts[0] if isinstance(annotation.slice, ast.Tuple) and annotation.slice.elts else None
        return first is not None and _is_choice_string_annotation(first, raw_string_aliases, imports)
    return _is_builtin_str(annotation, imports) or (
        isinstance(annotation, ast.Name) and annotation.id in raw_string_aliases
    )


def _accumulate_compare(
    clusters: dict[str, _ClusterEntry],
    node: ast.Compare,
    *,
    closed: bool,
    closed_collections: Mapping[str, list[str]],
) -> None:
    if not closed:
        return
    extracted = _extract_compare(node) or _extract_named_membership(node, closed_collections)
    if extracted is None:
        return
    _merge_cluster(
        clusters,
        extracted.key,
        extracted.literals,
        (node.lineno, node.col_offset + 1),
        operator=extracted.operator,
        closed=closed,
    )


def _extract_named_membership(
    node: ast.Compare, closed_collections: Mapping[str, list[str]]
) -> _ExtractedCompare | None:
    if not (
        len(node.ops) == 1
        and isinstance(node.ops[0], (ast.In, ast.NotIn))
        and len(node.comparators) == 1
        and isinstance(node.comparators[0], ast.Name)
    ):
        return None
    key = _name_key(node.left)
    values = closed_collections.get(node.comparators[0].id)
    return _ExtractedCompare(key, tuple(values), _MEMBERSHIP) if key is not None and values is not None else None


def _accumulate_match(clusters: dict[str, _ClusterEntry], node: ast.Match, imports: ImportIndex | None) -> None:
    key = _name_key(node.subject)
    if key is None or not _match_rejects_unlisted_values(node, key, imports):
        return
    literals: list[str] = []
    for case in node.cases:
        literals.extend(_match_pattern_literals(case.pattern))
    if not literals:
        return
    _merge_cluster(clusters, key, literals, (node.lineno, node.col_offset + 1), operator=_EQ, closed=True)


def _match_rejects_unlisted_values(node: ast.Match, key: str, imports: ImportIndex | None) -> bool:
    rejecting_fallback = False
    for case in node.cases:
        rejects = _statements_definitely_reject(case.body, key, imports)
        if isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None:
            if not rejects:
                return False
            if case.guard is None:
                rejecting_fallback = True
        elif not rejects and not _is_finite_string_pattern(case.pattern):
            return False
    return rejecting_fallback


def _is_finite_string_pattern(pattern: ast.pattern) -> bool:
    match pattern:
        case ast.MatchValue(value=value):
            return _str_const(value) is not None
        case ast.MatchAs(pattern=inner) if inner is not None:
            return _is_finite_string_pattern(inner)
        case ast.MatchOr(patterns=patterns):
            return all(_is_finite_string_pattern(inner) for inner in patterns)
        case _:
            return False


def _statements_definitely_reject(statements: Sequence[ast.stmt], key: str, imports: ImportIndex | None) -> bool:
    if not statements:
        return False
    if any(
        not (isinstance(statement, (ast.Expr, ast.Pass)) or _is_message_assignment(statement))
        for statement in statements[:-1]
    ):
        return False
    final = statements[-1]
    return (
        isinstance(final, ast.Raise)
        or (
            isinstance(final, ast.Expr)
            and isinstance(final.value, ast.Call)
            and imports is not None
            and imports.resolves(
                final.value.func,
                sources=frozenset({"typing", "typing_extensions"}),
                symbol="assert_never",
            )
            and len(final.value.args) == 1
            and _name_key(final.value.args[0]) == key
        )
        or (
            isinstance(final, ast.If)
            and _statements_definitely_reject(final.body, key, imports)
            and _statements_definitely_reject(final.orelse, key, imports)
        )
    )


@dataclass(frozen=True, slots=True)
class _SingleGuard:
    comparison: ast.Compare
    rejection: ast.Raise


@dataclass(frozen=True, slots=True)
class _GuardEvidence:
    closed: frozenset[int]
    single: tuple[_SingleGuard, ...]


def _closed_domain_evidence(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    imports: ImportIndex | None,
    closed_collections: Mapping[str, list[str]],
) -> _GuardEvidence:
    closed: set[int] = set()
    single: list[_SingleGuard] = []
    for node in function.body:
        if isinstance(node, ast.If):
            if _collect_rejecting_if(node, imports, closed_collections, closed, single):
                continue
        elif isinstance(node, ast.Match) and _match_rejects_unlisted_values(
            node, _name_key(node.subject) or "", imports
        ):
            closed.add(id(node))
        if not _statement_always_falls_through(node):
            break
    return _GuardEvidence(frozenset(closed), tuple(single))


def _collect_rejecting_if(
    node: ast.If,
    imports: ImportIndex | None,
    closed_collections: Mapping[str, list[str]],
    closed: set[int],
    single: list[_SingleGuard],
) -> bool:
    tests = _guard_tests(node)
    for test in tests:
        _record_rejecting_membership_guard(test, node.body, imports, closed, closed_collections)
    _record_exhaustive_if_chain(node, imports, closed)
    if node.orelse or not _statements_definitely_reject(node.body, "", imports):
        return False
    if isinstance(final := node.body[-1], ast.Raise):
        single.extend(
            _SingleGuard(test, final)
            for test in tests
            if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.NotEq)
        )
    return True


def _guard_tests(node: ast.If) -> list[ast.expr]:
    if not node.orelse and isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.Or):
        return node.test.values
    return [node.test]


def _statement_always_falls_through(statement: ast.stmt) -> bool:
    stack: list[ast.AST] = [statement]
    while stack:
        node = stack.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                continue
            case ast.Return() | ast.Yield() | ast.YieldFrom() | ast.Break() | ast.Continue() | ast.Raise():
                return False
            case _:
                pass
        stack.extend(children(node))
    return True


def _record_rejecting_membership_guard(
    test: ast.expr,
    body: Sequence[ast.stmt],
    imports: ImportIndex | None,
    closed: set[int],
    closed_collections: Mapping[str, list[str]],
) -> None:
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], ast.NotIn):
        return
    key = _name_key(test.left)
    collection = test.comparators[0]
    explicit = _extract_compare(test) is not None or (
        isinstance(collection, ast.Name) and collection.id in closed_collections
    )
    if key is not None and explicit and _statements_definitely_reject(body, key, imports):
        closed.add(id(test))


def _record_exhaustive_if_chain(node: ast.If, imports: ImportIndex | None, closed: set[int]) -> None:
    comparisons: list[ast.Compare] = []
    key: str | None = None
    current = node
    while True:
        branch = _positive_domain_comparisons(current.test)
        branch_keys = {extracted.key for compare in branch if (extracted := _extract_compare(compare)) is not None}
        if not branch or len(branch_keys) != 1:
            return
        branch_key = next(iter(branch_keys))
        if key is not None and branch_key != key:
            return
        key = branch_key
        comparisons.extend(branch)
        if len(current.orelse) == 1 and isinstance(current.orelse[0], ast.If):
            current = current.orelse[0]
            continue
        if not current.orelse or not _statements_definitely_reject(current.orelse, key, imports):
            return
        closed.update(id(compare) for compare in comparisons)
        return


def _positive_domain_comparisons(node: ast.expr) -> list[ast.Compare]:
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        parts = [_positive_domain_comparisons(value) for value in node.values]
        return [comparison for part in parts for comparison in part] if all(parts) else []
    if not isinstance(node, ast.Compare) or len(node.ops) != 1 or not isinstance(node.ops[0], (ast.Eq, ast.In)):
        return []
    return [node] if _extract_compare(node) is not None else []


def _merge_cluster(
    clusters: dict[str, _ClusterEntry],
    key: str,
    literals: Sequence[str],
    pos: tuple[int, int],
    *,
    operator: str,
    closed: bool,
) -> None:
    entry = clusters.get(key, (*pos, set[str](), set[str](), set[str](), set[str](), False))
    line, col, seen, eq_seen, ne_seen, in_seen, was_closed = entry
    line, col = min((line, col), pos)
    match operator:
        case "==":
            eq_seen |= set(literals)
        case "!=":
            ne_seen |= set(literals)
        case _:
            in_seen |= set(literals)
    clusters[key] = (line, col, seen | set(literals), eq_seen, ne_seen, in_seen, was_closed or closed)


def _match_pattern_literals(pattern: ast.pattern) -> list[str]:
    match pattern:
        case ast.MatchValue(value=value_node):
            value = _str_const(value_node)
            return [value] if value is not None else []
        case ast.MatchAs(pattern=inner) if inner is not None:
            return _match_pattern_literals(inner)
        case ast.MatchOr(patterns=patterns):
            literals: list[str] = []
            for subpattern in patterns:
                literals.extend(_match_pattern_literals(subpattern))
            return literals
        case _:
            return []


@dataclass(frozen=True, slots=True)
class _ChoiceValues:
    associated: frozenset[str]
    generic: frozenset[str]


def _choice_values_for_field(choice_groups: Sequence[tuple[str, set[str]]], name: str) -> _ChoiceValues:
    associated_values = {
        value for binding, values in choice_groups if _choice_binding_field(binding) == name.lower() for value in values
    }
    generic_values = {
        value for binding, values in choice_groups if _choice_binding_field(binding) is None for value in values
    }
    return _ChoiceValues(associated=frozenset(associated_values), generic=frozenset(generic_values))


def _choice_binding_field(binding: str) -> str | None:
    if binding.endswith("_choices") and len(binding) > len("_choices"):
        return binding.removesuffix("_choices")
    return CHOICE_COLLECTION_FIELDS.get(binding)


def _extract_compare(node: ast.Compare) -> _ExtractedCompare | None:
    comparison = _literal_comparison(node)
    if comparison is not None and (key := _name_key(comparison.subject)) is not None:
        return _ExtractedCompare(key, comparison.literals, comparison.operator)
    return None


def _literal_comparison(node: ast.Compare) -> _LiteralComparison | None:
    if len(node.ops) != 1 or len(node.comparators) != 1:
        return None
    op = node.ops[0]
    left, right = node.left, node.comparators[0]
    match op:
        case ast.Eq() | ast.NotEq():
            operator = _EQ if isinstance(op, ast.Eq) else _NE
            if (value := _str_const(right)) is not None:
                return _LiteralComparison(left, (value,), operator)
            if (value := _str_const(left)) is not None:
                return _LiteralComparison(right, (value,), operator)
        case ast.In() | ast.NotIn():
            if not isinstance(right, ast.Tuple | ast.List | ast.Set) or not right.elts:
                return None
            values: list[str] = []
            for element in right.elts:
                value = _str_const(element)
                if value is None:
                    return None
                values.append(value)
            return _LiteralComparison(left, tuple(values), _MEMBERSHIP)
        case _:
            pass
    return None


def _name_key(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in {"self", "cls"}:
        return f"{node.value.id}.{node.attr}"
    return None


def _str_const(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _annotation_type_parameters(owner: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> frozenset[str]:
    names: set[str] = set()
    node: ast.AST | None = owner
    while node is not None:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.update(
                parameter.name
                for parameter in node.type_params
                if isinstance(parameter, (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))
            )
        node = parents.get(node)
    return frozenset(names)


@dataclass(frozen=True, slots=True)
class _AnnotationScope:
    imports: ImportIndex
    shadowed_names: frozenset[str]


def _scoped_annotation_imports(
    owner: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
    imports: ImportIndex,
    parents: Mapping[ast.AST, ast.AST],
) -> _AnnotationScope:
    shadowed = _annotation_type_parameters(owner, parents)
    if not shadowed:
        return _AnnotationScope(imports, shadowed)
    return _AnnotationScope(
        imports=ImportIndex(
            {name: binding for name, binding in imports.bindings.items() if name not in shadowed},
            imports.shadowed_names | shadowed,
        ),
        shadowed_names=shadowed,
    )


def _class_choice_fields(
    cls: ast.ClassDef, raw_string_aliases: frozenset[str], imports: ImportIndex
) -> list[tuple[ast.AnnAssign, str, str | None]]:
    candidates: dict[str, tuple[ast.AnnAssign, str, str | None] | None] = {}
    for stmt in cls.body:
        if not isinstance(stmt, ast.AnnAssign) or not isinstance(stmt.target, ast.Name):
            continue
        name = stmt.target.id
        if not _is_choice_string_annotation(stmt.annotation, raw_string_aliases, imports):
            candidates[name] = None
            continue
        default = _str_const(stmt.value) if stmt.value is not None else None
        previous = candidates.get(name)
        if previous is None or previous[2] != default:
            candidates[name] = (stmt, name, default)
    return [candidate for candidate in candidates.values() if candidate is not None]


def _is_wire_call(
    value: ast.Call, callee: ast.expr, args: Sequence[ast.expr], blocked_call_names: frozenset[str]
) -> bool:
    name = _trailing_name(callee)
    if name in _WIRE_CALL_NAMES and name not in blocked_call_names:
        return True
    if name == _STR_CONSTRUCTOR:
        return any(_is_wire_lookup(arg, blocked_call_names) for arg in args)
    if name == _CAST_FUNCTION and len(args) >= _MIN_CAST_ARGS:
        return _is_wire_lookup(args[1], blocked_call_names)
    if name in _ITERABLE_WRAPPERS:
        return any(_is_wire_lookup(arg, blocked_call_names) for arg in args)
    if isinstance(callee, ast.Attribute) and _is_wire_lookup(callee.value, blocked_call_names):
        return True
    if any(_is_wire_lookup(arg, blocked_call_names) for arg in args):
        return True
    if any(_is_wire_lookup(keyword.value, blocked_call_names) for keyword in value.keywords):
        return True
    return isinstance(callee, ast.Attribute) and _is_foreign_attribute(callee)


def _dictionary_choice_values(node: ast.Dict) -> set[str] | None:
    keys: set[str] = set()
    for key in node.keys:
        if key is not None and _is_none_annotation(key):
            continue
        value = None if key is None else _str_const(key)
        if value is None:
            return None
        keys.add(value)
    return keys


def _is_optional_choice_union(annotation: ast.BinOp, raw_string_aliases: frozenset[str], imports: ImportIndex) -> bool:
    members = _flatten_annotation_union(annotation)
    non_none = [member for member in members if not _is_none_annotation(member)]
    return (
        len(non_none) == 1
        and len(non_none) < len(members)
        and _is_choice_string_annotation(non_none[0], raw_string_aliases, imports)
    )


def _collect_enum_bindings(
    tree: ast.Module,
    enum_names: set[str],
    enum_modules: set[str],
    assignments: list[tuple[str, ast.expr]],
    *,
    node_index: NodeIndex | None,
) -> None:
    for node in walk_ast(tree, index=node_index):
        match node:
            case ast.Import(names=aliases):
                enum_modules.update(alias.asname or alias.name for alias in aliases if alias.name == "enum")
            case ast.ImportFrom(names=aliases):
                enum_names.update(
                    alias.asname or alias.name for alias in aliases if _looks_like_enum_base_name(alias.name)
                )
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ):
                assignments.append((name, value))
            case _:
                pass


def _raw_alias_assignments(tree: ast.Module) -> dict[str, ast.expr]:
    aliases: dict[str, ast.expr] = {}
    for statement in tree.body:
        if isinstance(statement, ast.TypeAlias):
            aliases[statement.name.id] = statement.value
        elif (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
        ):
            value = statement.value
            value = _unwrap_type_alias_value(value)
            aliases[statement.targets[0].id] = value
        elif (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.value is not None
        ):
            aliases[statement.target.id] = statement.value
    return aliases


def _unwrap_type_alias_value(value: ast.expr) -> ast.expr:
    if isinstance(value, ast.Call) and _trailing_name(value.func) == "TypeAliasType":
        return (
            value.args[1]
            if len(value.args) >= _MIN_TYPE_ALIAS_ARGS
            else next((keyword.value for keyword in value.keywords if keyword.arg == "value"), value)
        )
    return value


def _alias_binding_counts(tree: ast.AST, *, node_index: NodeIndex | None = None) -> dict[str, int]:
    binding_counts: dict[str, int] = {}
    for node in walk_ast(tree, index=node_index):
        match node:
            case (
                ast.Name(id=name, ctx=(ast.Store() | ast.Del()))
                | ast.arg(arg=name)
                | ast.ExceptHandler(name=str() as name)
                | ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
            ):
                binding_counts[name] = binding_counts.get(name, 0) + 1
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                binding_counts[node.name] = binding_counts.get(node.name, 0) + 1
            case ast.alias(name=name, asname=asname):
                local = asname or name.partition(".")[0]
                binding_counts[local] = binding_counts.get(local, 0) + 1
            case _:
                pass
    return binding_counts


def _collect_method_owned_attributes(
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
    attributes: set[str],
    *,
    child_nodes: ChildNodes,
) -> None:
    for method in methods:
        stack: list[ast.AST] = list(method.body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            for target in _assignment_targets(node):
                if (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id in _OWNED_ROOTS
                ):
                    attributes.add(target.attr)
            stack.extend(child_nodes(node))


def _assignment_targets(node: ast.AST) -> list[ast.expr]:
    method_targets: list[ast.expr] = []
    match node:
        case ast.Assign():
            method_targets.extend(node.targets)
        case ast.AnnAssign() | ast.AugAssign():
            method_targets.append(node.target)
        case _:
            pass
    return method_targets


def _is_closed_annotation(
    annotation: ast.expr,
    alias_names: frozenset[str],
    raw_string_aliases: frozenset[str],
    *,
    imports: ImportIndex | None,
) -> bool:
    return _is_literal_annotation(annotation, alias_names) or _is_foreign_annotation(
        annotation, raw_string_aliases, imports=imports
    )


def _closed_generator_targets(
    node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
    annotations: Mapping[str, ast.expr],
    alias_names: frozenset[str],
    raw_string_aliases: frozenset[str],
    *,
    imports: ImportIndex | None,
) -> set[str]:
    closed: set[str] = set()
    for generator in node.generators:
        if not isinstance(generator.iter, ast.Name):
            continue
        annotation = annotations.get(generator.iter.id)
        if not isinstance(annotation, ast.Subscript):
            continue
        element = annotation.slice.elts[0] if isinstance(annotation.slice, ast.Tuple) else annotation.slice
        if _is_literal_annotation(element, alias_names) or _is_foreign_annotation(
            element, raw_string_aliases, imports=imports
        ):
            closed.update(_bound_target_names(generator.target))
    return closed


def _choice_member_keys(class_diags: Sequence[Diagnostic]) -> set[str]:
    choice_field_names = {
        diag.message.split("`", maxsplit=2)[1].split(":", maxsplit=1)[0]
        for diag in class_diags
        if diag.message.startswith("`") and "`" in diag.message[1:]
    }
    return {f"{receiver}.{name}" for receiver in ("self", "cls") for name in choice_field_names}


def _register_enum_subclasses(
    classes: Sequence[ast.ClassDef], enum_class_ids: set[int], enum_names: set[str], enum_modules: set[str]
) -> bool:
    changed = False
    for cls in classes:
        if id(cls) in enum_class_ids:
            continue
        if any(_is_enum_reference(base, enum_names, enum_modules) for base in cls.bases):
            enum_class_ids.add(id(cls))
            enum_names.add(cls.name)
            changed = True
    return changed


def _collect_class_owned_attributes(cls: ast.ClassDef, attributes: set[str]) -> None:
    for statement in cls.body:
        class_targets: list[ast.expr] = []
        match statement:
            case ast.Assign():
                class_targets.extend(statement.targets)
            case ast.AnnAssign():
                class_targets.append(statement.target)
            case _:
                pass
        attributes.update(target.id for target in class_targets if isinstance(target, ast.Name))


def _is_message_assignment(statement: ast.stmt) -> bool:
    match statement:
        case ast.Assign(targets=[ast.Name()], value=ast.JoinedStr() | ast.Constant(value=str())):
            return True
        case _:
            return False


def _single_guard_diagnostics(
    context: PythonFileContext,
    guards: Mapping[ast.FunctionDef | ast.AsyncFunctionDef, tuple[_SingleGuard, ...]],
    code: str,
) -> list[Diagnostic]:
    facts = AnnotationOrigins(context)
    if facts.provenance.wildcard:
        return []
    return [
        Diagnostic(
            path=context.path,
            line=guard.comparison.lineno,
            col=guard.comparison.col_offset + 1,
            code=code,
            message=f"`{name}` accepts only one value — annotate `Literal[{value!r}]` or remove the parameter",
            severity=Severity.ERROR,
        )
        for function, candidates in guards.items()
        if _can_narrow_parameters(function, context)
        for guard in candidates
        if isinstance(guard.comparison.left, ast.Name)
        and (name := guard.comparison.left.id)
        and _single_guard_parameter(function, name, guard, facts)
        and (value := _single_guard_value(guard.comparison.comparators[0], facts)) is not None
    ]


def _can_narrow_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return (
        not function.name.startswith("__")
        and not function.decorator_list
        and isinstance(context.parents.get(function), ast.Module | ast.ClassDef)
    )


def _single_guard_parameter(
    function: ast.FunctionDef | ast.AsyncFunctionDef, name: str, guard: _SingleGuard, facts: AnnotationOrigins
) -> bool:
    bindings = facts.provenance.bindings.get(function, {}).get(name, ())
    if len(bindings) != 1 or not isinstance(parameter := bindings[0], ast.arg):
        return False
    expected = (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    raised = guard.rejection.exc
    if isinstance(raised, ast.Call):
        raised = raised.func
    return (
        parameter in expected
        and parameter.annotation is not None
        and facts.builtin(parameter.annotation, "str", parameter.annotation)
        and not _cluster_is_already_closed(name, frozenset())
        and isinstance(raised, ast.Name)
        and raised.id in {"ValueError", "TypeError"}
        and facts.builtin(raised, raised.id, raised)
        and not _other_string_comparisons(function, name, guard.comparison)
    )


def _single_guard_value(expression: ast.expr, facts: AnnotationOrigins) -> str | None:
    if isinstance(expression, ast.Name):
        if facts.provenance.dynamic_namespace or expression.id in facts.provenance.external_bindings:
            return None
        binding = facts.binding(expression.id, expression)
        assignment = facts.context.parents.get(binding) if binding is not None else None
        if not isinstance(assignment, ast.Assign | ast.AnnAssign) or not isinstance(
            facts.context.parents.get(assignment), ast.Module
        ):
            return None
        value = _str_const(assignment.value) if assignment.value is not None else None
    else:
        value = _str_const(expression)
    return value if value is not None and _LOWER_TOKEN_RE.fullmatch(value) else None


def _other_string_comparisons(function: ast.FunctionDef | ast.AsyncFunctionDef, name: str, guard: ast.Compare) -> bool:
    for node in walk(function):
        match node:
            case ast.Compare() if node is not guard:
                if any(isinstance(side, ast.Name) and side.id == name for side in (node.left, *node.comparators)):
                    return True
            case ast.Match(subject=ast.Name(id=subject)) if subject == name:
                return True
            case _:
                pass
    return False
