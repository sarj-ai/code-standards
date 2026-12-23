from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from itertools import chain
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import bit_or_members
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, DeclaredContracts
from sarj_python_lint.rules._local_source import LocalSourceFacts, unshadowed_import_namespace
from sarj_python_lint.rules._mapping_shape_callbacks import RawMappingCallbacks
from sarj_python_lint.rules._mapping_shape_reads import (
    MappingRead,
    MappingReadPatterns,
    iterated_keys,
    membership_projection,
)
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sdk_metadata_fields import sdk_metadata_reads
from sarj_python_lint.rules._test_composition import direct_nodes


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path
    from typing import Literal

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity


_TYPING = frozenset({"typing", "typing_extensions"})
_MAPPINGS = frozenset(
    {
        "typing.Dict",
        "typing.Mapping",
        "typing.MutableMapping",
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
    }
)
_WRAPPERS = frozenset({"Annotated", "Final", "ClassVar", "Required", "NotRequired", "ReadOnly", "Optional"})
_ITERABLES = frozenset({"List", "Tuple", "Set", "FrozenSet", "Sequence", "Iterable", "Iterator", "Collection"})
_INDEXABLE = frozenset({"List", "Tuple", "Sequence"})
_MAX_DEPTH = 32
_MAPPING_ARITY = 2
_MIN_VALIDATED_KEYS = 3
_MIN_DECODED_FIELDS = 2
_VALIDATION_METHODS = frozenset({"model_validate", "model_validate_json", "validate_python", "validate_json"})
_FIELD_MESSAGE = "Declare this opaque mapping field in a named Pydantic model or a precise internal record."
_ITERATED_MESSAGE = (
    "These keys are fixed fields of one record: declare them in a named Pydantic model "
    "(Field(pattern=...) for per-field patterns) instead of looping over their names."
)
_DECODED_RECORD_MESSAGE = "Parse this decoded record once with a named Pydantic model before reading its fields."
_HEADER_MESSAGE = "Parse these HTTP header fields through a named Pydantic model or FastAPI Header contract; preserve fallback precedence, defaults and scalar parsing behavior."
_SDK_MESSAGE = (
    "Parse this SDK metadata flag through a named Pydantic model or precise record; preserve truthiness and defaults."
)
_UNTYPED = frozenset(
    {
        "typing.Any",
        "typing_extensions.Any",
        "typing.Dict",
        "typing.Mapping",
        "typing.MutableMapping",
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
    }
)
_JSON_PARSERS = frozenset({"json.load", "json.loads"})
_OIDC_VERIFIER = "google.oauth2.id_token.verify_oauth2_token"
_OPEN_RECORD_RETURNS = frozenset({"psycopg.conninfo.conninfo_to_dict"})
_REFLECTIVE_MAPPINGS = frozenset({"runpy.run_module", "runpy.run_path"})
_HTTP_REQUESTS = frozenset({"fastapi.Request", "starlette.requests.Request", "starlette.requests.HTTPConnection"})
_HEADER_COERCIONS = frozenset({"int", "float", "bool"})
_MAX_RETURN_PROOFS = 512
_BAD_GET = "def service_name(state: dict[str, object]):\n    return state.get('name')\n"
_GOOD_GET = "from typing import TypedDict\nclass State(TypedDict):\n    name: str\ndef service_name(state: State) -> str | None:\n    return state.get('name')\n"
_BAD_HTTP_HEADER = "from fastapi import Request\ndef attempt(request: Request) -> int:\n    return int(request.headers.get('x-delivery-attempt', '1'))\n"
_GOOD_HTTP_HEADER = "from typing import Annotated\nfrom fastapi import Header\ndef attempt(value: Annotated[int, Header(alias='x-delivery-attempt')] = 1) -> int:\n    return value\n"
_BAD_SDK_METADATA = "from livekit.agents.llm import ChatMessage\ndef enabled(message: ChatMessage) -> bool:\n    if message.extra.get('enabled'):\n        return True\n    return False\n"
_GOOD_SDK_METADATA = "from typing import Annotated\nfrom livekit.agents.llm import ChatMessage\nfrom pydantic import BaseModel, BeforeValidator\nclass Flags(BaseModel):\n    enabled: Annotated[bool, BeforeValidator(bool)] = False\ndef enabled(message: ChatMessage) -> bool:\n    return Flags.model_validate(message.extra).enabled\n"

_OIDC_IMPORTS = """from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2 import id_token
"""
_OIDC_VERIFY = """
def verified_email(token: str, transport: Request, audience: str | None) -> str | GoogleAuthError | None:
    try:
        claims: dict[str, object] = id_token.verify_oauth2_token(token, transport, audience)
    except GoogleAuthError as error:
        return error
    except ValueError:
        return None
"""
_BAD_OIDC_CLAIMS = (
    _OIDC_IMPORTS
    + _OIDC_VERIFY
    + """    if not claims.get("email_verified"):
        return None
    email = claims.get("email")
    return email if isinstance(email, str) else None
"""
)
_GOOD_OIDC_CLAIMS = (
    "from typing import Annotated\n"
    + _OIDC_IMPORTS
    + """from pydantic import BaseModel, BeforeValidator, StrictStr, ValidationError

class VerifiedEmailClaims(BaseModel):
    email_verified: Annotated[bool, BeforeValidator(bool)] = False
    email: StrictStr | None = None
"""
    + _OIDC_VERIFY
    + """    try:
        parsed = VerifiedEmailClaims.model_validate(claims)
    except ValidationError:
        return None
    return parsed.email if parsed.email_verified else None
"""
)

_CASE_DECODING = (
    "import json\n"
    "from pydantic import RootModel\n\n"
    "def decode_case(value: dict[str, object]) -> dict[str, object]:\n"
    "    data = dict(value)\n"
    "    if 'tags' in value:\n"
    "        data['tags'] = RootModel[frozenset[str]].model_validate_json(json.dumps(value['tags']), strict=True).root\n"
    "    if 'task_id' in value:\n"
    "        data['task_id'] = RootModel[str].model_validate_json(json.dumps(value['task_id']), strict=True).root\n"
)

_BAD = (
    "def verified(raw: dict[str, object]) -> bool:\n"
    "    match raw.get('factor_age'):\n"
    "        case [int(), int(age)] if not isinstance(age, bool):\n"
    "            return age >= 0\n"
    "        case _:\n"
    "            return False\n"
)
_GOOD = (
    "from typing import Annotated\n"
    "from pydantic import BaseModel, Field, StrictInt, ValidationError\n"
    "class FactorClaim(BaseModel):\n"
    "    factor_age: tuple[StrictInt, Annotated[StrictInt, Field(ge=0)]]\n"
    "def verified(raw: object) -> bool:\n"
    "    try:\n"
    "        FactorClaim.model_validate(raw)\n"
    "    except ValidationError:\n"
    "        return False\n"
    "    return True\n"
)

_BAD_PEERS = """from collections.abc import Callable


type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
type ApiRequest = Callable[[str, dict[str, JsonValue] | None], JsonValue]


def _object(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise TypeError("PeerDB returned a non-object")
    return value


def _objects(value: JsonValue) -> list[dict[str, JsonValue]]:
    if not isinstance(value, list):
        raise TypeError("PeerDB returned a non-list")
    return [_object(entry) for entry in value]


def existing_peers(api_request: ApiRequest, name: str) -> list[dict[str, JsonValue]]:
    peers = _objects(_object(api_request("/v1/peers/list", None)).get("items", []))
    return [peer for peer in peers if peer.get("name") == name]
"""

_GOOD_PEERS = """# /// script
# dependencies = ["pydantic>=2"]
# ///
from collections.abc import Callable

from pydantic import BaseModel, Field


class Peer(BaseModel):
    name: str
    type: str


class PeerList(BaseModel):
    items: list[Peer] = Field(default_factory=list)


def existing_peers(api_request: Callable[[str, None], bytes], name: str) -> list[Peer]:
    peers = PeerList.model_validate_json(api_request("/v1/peers/list", None)).items
    return [peer for peer in peers if peer.name == name]
"""

_BAD_ENVIRONMENT = """import re

from pydantic import JsonValue


def check_environment(entry: dict[str, JsonValue]) -> None:
    for name, pattern in (
        ("project", r"[a-z][a-z0-9-]{4,28}[a-z0-9]"),
        ("project_number", r"[0-9]+"),
    ):
        value = entry.get(name)
        if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
            raise ValueError(f"Selected environment has invalid {name}")
"""

_GOOD_ENVIRONMENT = """from pydantic import BaseModel, Field


class SelectedEnvironment(BaseModel):
    project: str = Field(pattern=r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
    project_number: str = Field(pattern=r"^[0-9]+$")


def check_environment(entry: object) -> SelectedEnvironment:
    return SelectedEnvironment.model_validate(entry)
"""

_BAD_CONNINFO = """from psycopg.conninfo import conninfo_to_dict


def target(conninfo: str) -> tuple[str, str, str]:
    parameters = conninfo_to_dict(conninfo)
    host, name, user = (str(parameters.get(key, "")) for key in ("host", "dbname", "user"))
    return host, name, user
"""

_GOOD_CONNINFO = """from psycopg.conninfo import conninfo_to_dict
from pydantic import BaseModel


class SeedConnection(BaseModel):
    host: str = ""
    dbname: str = ""
    user: str = ""


def target(conninfo: str) -> SeedConnection:
    return SeedConnection.model_validate(conninfo_to_dict(conninfo))
"""


@final
class RequirePydanticForMappingShape(Rule):
    id = "require-pydantic-for-mapping-shape"
    code = "SARJ521"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare named contracts for fixed fields read from opaque mappings.",
        rationale=(
            "Fixed-key reads and runtime type, shape, or discriminator checks spread a record contract "
            "across control flow. An object/Any/JsonValue mapping does not declare those field contracts."
        ),
        remediation=(
            "Parse the raw object with a named Pydantic BaseModel or RootModel before using typed attributes. "
            "Prefer strict fields, Field bounds, aliases/AliasPath and discriminated unions to handwritten probes. "
            "For an already trusted internal record, declare a precise named record such as a frozen dataclass instead of "
            "parsing it again. Preserve rejection, defaults and fail-closed behavior explicitly; bool is an int subclass."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports an error for two or more distinct literal get keys on one stable local mapping assigned "
                "directly from import-resolved json.load/json.loads with default options or Google OAuth2 ID token "
                "verification. Every use of the mapping must be a literal get in the same function. "
                "In production, fixed literal get fields also report errors when a recursive annotation with only JSON values proves the receiver. "
                "Schema keyword traversal and other findings remain warnings."
            ),
            "Checks string-key get and subscript reads on open mappings. Plain subscripts require mapping provenance and production code. Probes can also read bare JSON values. A type, value, or truth check or a scalar conversion can identify a field whose key iterates two or more literal names.",
            "Source resolution follows decoded JSON, known Psycopg connection options, stable recursive JSON aliases, unique local assignments, and source-visible helper returns. In production code, receivers can also come from collection elements, mapping values, or single-element unpacking.",
            "Parameter-supplied and other unresolved keys, homogeneous typed maps, TypedDicts, and unresolved receivers are excluded. Reads followed by writes to the same field and iterated schema-key traversal are excluded. Unchanged membership-guarded projections are outside the iterated-key check.",
            "Also checks literal HTTP header fields used in scalar coercions and known SDK metadata fields used in boolean conditions. Whole-value forwarding, reflective namespaces and individual reads directly consumed by an existing Pydantic model are excluded.",
            "Checks separate validation of three or more distinct literal keys of one opaque mapping within a function, including reads wrapped in one import-resolved json.dumps call.",
            "Import-resolved Pydantic before/wrap decorators with literal or stable local mode aliases, metadata validators and registered Discriminator callbacks own raw normalization. Stable function aliases, functools.partial binding only keyword-only configuration and simple bound/static/class methods are recognized. Prefer declarative fields before introducing callbacks.",
            "Callback classes must be stable direct local declarations with no bases, class options, custom constructor or descriptor hooks. Import-proven typing.final and empty __slots__ preserve ownership. Other decorators, imported/inherited classes and directly mutated callback owners abstain. Nonescaping direct local helpers inherit raw ownership; escaped helpers remain checked. Generic type parameters shadow matching builtin/import annotation names.",
            "Registered Pydantic schema callbacks, recursive JsonValue walkers, copy-on-write adapters with raw inputs and outputs, and assertion-only test helpers are excluded. Generated/vendor sources and dynamic namespaces are excluded. Coercion, missing-field handling and error policy can differ, so there is no automatic rewrite.",
        ),
        examples={
            "oidc-claims-mapping": RuleExample(
                scenario="oidc-claims",
                title="A verified token still has an opaque claims mapping",
                outcome=ExampleOutcome.MATCH,
                files={"app/scheduler_oidc.py": _BAD_OIDC_CLAIMS},
                focus_path="app/scheduler_oidc.py",
                expected_count=2,
                public=True,
            ),
            "oidc-claims-model": RuleExample(
                scenario="oidc-claims",
                title="Parse the verified claims as a named email record",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/scheduler_oidc.py": _GOOD_OIDC_CLAIMS},
                focus_path="app/scheduler_oidc.py",
                expected_count=0,
                public=True,
            ),
            "sdk-metadata-condition": RuleExample(
                scenario="sdk-metadata-contract",
                title="Name the interpreted SDK metadata fields",
                outcome=ExampleOutcome.MATCH,
                files={"app/messages.py": _BAD_SDK_METADATA},
                focus_path="app/messages.py",
                expected_count=1,
                public=True,
            ),
            "sdk-metadata-model": RuleExample(
                scenario="sdk-metadata-contract",
                title="Parse a metadata flag while preserving truthiness",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/messages.py": _GOOD_SDK_METADATA},
                focus_path="app/messages.py",
                expected_count=0,
                public=True,
            ),
            "http-header-coercion": RuleExample(
                scenario="http-header-contract",
                title="Name the parsed HTTP header contract",
                outcome=ExampleOutcome.MATCH,
                files={"app/router.py": _BAD_HTTP_HEADER},
                focus_path="app/router.py",
                expected_count=1,
                public=True,
            ),
            "http-header-contract": RuleExample(
                scenario="http-header-contract",
                title="FastAPI owns the typed header admission",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/router.py": _GOOD_HTTP_HEADER},
                focus_path="app/router.py",
                expected_count=0,
                public=True,
            ),
            "opaque-get": RuleExample(
                scenario="fixed-field-read",
                title="The field has no declared type",
                outcome=ExampleOutcome.MATCH,
                files={"app/state.py": _BAD_GET},
                focus_path="app/state.py",
                expected_count=1,
                public=True,
            ),
            "typed-get": RuleExample(
                scenario="fixed-field-read",
                title="TypedDict retains the field contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/state.py": _GOOD_GET},
                focus_path="app/state.py",
                expected_count=0,
                public=True,
            ),
            "per-key-decode": RuleExample(
                scenario="per-key-validation",
                title="Declare a contract for fields validated separately",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/snapshot.py": _CASE_DECODING + "    if 'passed' in value:\n"
                    "        data['passed'] = RootModel[bool].model_validate_json(json.dumps(value['passed']), strict=True).root\n"
                    "    return data\n"
                },
                focus_path="app/snapshot.py",
                expected_count=3,
                public=True,
            ),
            "two-key-decode": RuleExample(
                scenario="per-key-validation",
                title="Two separately validated keys stay below the threshold",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/snapshot.py": _CASE_DECODING + "    return data\n"},
                focus_path="app/snapshot.py",
                expected_count=0,
                public=True,
            ),
            "unchecked-json": RuleExample(
                scenario="decoded-json",
                title="Decoded JSON still needs validation",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/state.py": "import json\ndef name(text: str):\n    state = json.loads(text)\n    return state.get('name')\n"
                },
                focus_path="app/state.py",
                expected_count=1,
                public=True,
            ),
            "validated-json": RuleExample(
                scenario="decoded-json",
                title="Validate JSON before reading its fields",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/state.py": "from pydantic import BaseModel\nclass State(BaseModel):\n    name: str\ndef name(text: str) -> str:\n    return State.model_validate_json(text).name\n"
                },
                focus_path="app/state.py",
                expected_count=0,
                public=True,
            ),
            "imported-parser-contract": RuleExample(
                scenario="imported-return",
                title="Imported parsing helpers keep their raw mapping contract",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/__init__.py": "# package\n",
                    "app/parser.py": "import json\ndef parse(text: str) -> dict[str, object]:\n    return json.loads(text)\n",
                    "app/state.py": "from .parser import parse\ndef name(text: str):\n    return parse(text).get('name')\n",
                },
                focus_path="app/state.py",
                expected_count=1,
                public=True,
            ),
            "imported-validated-model": RuleExample(
                scenario="imported-return",
                title="An imported parser validates a named model",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/__init__.py": "# package\n",
                    "app/parser.py": "from pydantic import BaseModel\nclass State(BaseModel):\n    labels: dict[str, str]\n"
                    "def parse(text: str) -> State:\n    return State.model_validate_json(text)\n",
                    "app/state.py": "from .parser import parse\ndef name(text: str):\n    return parse(text).labels.get('name')\n",
                },
                focus_path="app/state.py",
                expected_count=0,
                public=True,
            ),
            "opaque-json-field-shape": RuleExample(
                scenario="json-value-input",
                title="Opaque JsonValue inputs need declared field shapes",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/words.py": "from pydantic import JsonValue\ndef parts(raw: JsonValue):\n    value = raw.get('Parts')\n    return value if isinstance(value, list) else None\n"
                },
                focus_path="app/words.py",
                expected_count=1,
                public=True,
            ),
            "opaque-json-forwarding": RuleExample(
                scenario="json-value-input",
                title="Generic JSON forwarding does not invent a record contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/words.py": "from pydantic import JsonValue\ndef forward(raw: JsonValue):\n    return send(raw)\n"
                },
                focus_path="app/words.py",
                expected_count=0,
                public=True,
            ),
            "manual-mapping-shape": RuleExample(
                title="A match statement parses an opaque field by hand",
                outcome=ExampleOutcome.MATCH,
                files={"app/claims.py": _BAD},
                focus_path="app/claims.py",
                expected_count=1,
                public=True,
            ),
            "declared-mapping-shape": RuleExample(
                title="Strict fields and bounds declare the accepted shape",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/claims.py": _GOOD},
                focus_path="app/claims.py",
                expected_count=0,
                public=True,
            ),
            "hand-declared-json-alias": RuleExample(
                scenario="peer-list",
                title="A recursive JSON alias leaves PeerDB fields open",
                outcome=ExampleOutcome.MATCH,
                files={"scripts/peers.py": _BAD_PEERS},
                focus_path="scripts/peers.py",
                expected_count=2,
                public=True,
            ),
            "validated-peer-list": RuleExample(
                scenario="peer-list",
                title="A named model parses the PeerDB list response",
                outcome=ExampleOutcome.NO_MATCH,
                files={"scripts/peers.py": _GOOD_PEERS},
                focus_path="scripts/peers.py",
                expected_count=0,
                public=True,
            ),
            "iterated-environment-fields": RuleExample(
                scenario="environment-fields",
                title="A loop validates named environment fields",
                outcome=ExampleOutcome.MATCH,
                files={"scripts/resolve_environment.py": _BAD_ENVIRONMENT},
                focus_path="scripts/resolve_environment.py",
                expected_count=1,
                public=True,
            ),
            "validated-environment-fields": RuleExample(
                scenario="environment-fields",
                title="The model declares each environment pattern",
                outcome=ExampleOutcome.NO_MATCH,
                files={"scripts/resolve_environment.py": _GOOD_ENVIRONMENT},
                focus_path="scripts/resolve_environment.py",
                expected_count=0,
                public=True,
            ),
            "iterated-connection-options": RuleExample(
                scenario="connection-options",
                title="A comprehension reads fixed connection options",
                outcome=ExampleOutcome.MATCH,
                files={"scripts/seed.py": _BAD_CONNINFO},
                focus_path="scripts/seed.py",
                expected_count=1,
                public=True,
            ),
            "validated-connection-options": RuleExample(
                scenario="connection-options",
                title="A named model owns the connection option defaults",
                outcome=ExampleOutcome.NO_MATCH,
                files={"scripts/seed.py": _GOOD_CONNINFO},
                focus_path="scripts/seed.py",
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
            or not {"vendor", "vendored", "third_party"}.isdisjoint(context.path.parts)
        ):
            return []
        facts = MappingShapeFacts(context)
        if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return []
        sources: set[ast.expr] = set()
        for node in context.nodes(ast.Call, ast.Compare, ast.Match, ast.If, ast.While, ast.IfExp, ast.Assert):
            if facts.raw_boundary(node) or _test_assertion(node, context):
                continue
            sources.update(_probe_sources(node, facts))
        literal_probes = {
            field for field in sources if (read := MappingRead.of(field)) is not None and _string(read.key)
        }
        validated = set(_validated_reads(facts))
        fields = dict.fromkeys(literal_probes | validated, _FIELD_MESSAGE)
        contracts = _ReturnContracts(facts)
        fixed = _fixed_reads(facts, sources, contracts)
        fields.update(fixed)
        errors = _recursive_receiver_errors(fixed.keys() - validated, contracts, facts)
        return _field_diagnostics(fields, facts, self.code, errors)


def _recursive_receiver_errors(
    fields: AbstractSet[ast.expr], contracts: _ReturnContracts, facts: MappingShapeFacts
) -> set[ast.expr]:
    if not contracts.follow_elements or not any(owner.recursive_alias_seen for owner in contracts.owners.values()):
        return set()
    recursive = MappingShapeFacts(facts.context, require_recursive_alias=True)
    recursive_contracts = _ReturnContracts(recursive)
    return {
        field
        for field in fields
        if (receiver := _get_receiver(field)) is not None
        and _untyped_receiver(receiver, recursive, recursive_contracts)
    }


def _field_diagnostics(
    fields: Mapping[ast.expr, str], facts: MappingShapeFacts, code: str, errors: set[ast.expr]
) -> list[Diagnostic]:
    context = facts.context
    positions: dict[tuple[int, int], Diagnostic] = {}
    seen_fields: set[tuple[ast.stmt, ast.AST, tuple[str, ...]]] = set()
    decoded_records: dict[ast.Name, bool] = {}
    if not fields:
        return []
    patterns = MappingReadPatterns(facts)
    for field, message in sorted(fields.items(), key=lambda item: (item[0].lineno, item[0].col_offset)):
        if context.suppressions.is_suppressed(field.lineno, code) or _excluded_read(field, message, facts, patterns):
            continue
        if (key := _field_in_statement(field, facts, include_iterated=True)) is not None:
            if key in seen_fields:
                continue
            seen_fields.add(key)
        position = (field.lineno, field.col_offset + 1)
        if message == _FIELD_MESSAGE and _decoded_record_read(field, facts, decoded_records):
            positions[position] = Diagnostic(
                context.path, *position, code, _DECODED_RECORD_MESSAGE, severity=Severity.ERROR
            )
        else:
            level = _fixed_field_level(field, message, errors, patterns)
            previous = positions.get(position)
            if previous is None or previous.severity is Severity.WARNING:
                positions[position] = Diagnostic(context.path, *position, code, message, severity=level)
    return list(positions.values())


def _fixed_field_level(
    field: ast.expr, message: str, errors: AbstractSet[ast.expr], patterns: MappingReadPatterns
) -> DiagnosticSeverity:
    if (
        message == _FIELD_MESSAGE
        and field in errors
        and ((read := MappingRead.of(field)) is not None and not patterns.schema_document(read))
    ):
        return Severity.ERROR
    return Severity.WARNING


def _excluded_read(field: ast.expr, message: str, facts: MappingShapeFacts, patterns: MappingReadPatterns) -> bool:
    if _assertion_helper(field, facts) or _raw_mapping_adapter(field, facts) or _walks_json_values(field, facts):
        return True
    return (read := MappingRead.of(field)) is not None and (
        patterns.same_key_rewrite(read) or (message == _ITERATED_MESSAGE and patterns.schema_document(read))
    )


def _decoded_record_read(field: ast.expr, facts: MappingShapeFacts, decoded_records: dict[ast.Name, bool]) -> bool:
    receiver = _get_receiver(field)
    if not isinstance(receiver, ast.Name) or not isinstance(binding := facts.binding(receiver.id, receiver), ast.Name):
        return False
    if binding not in decoded_records:
        decoded_records[binding] = _decoded_record(binding, facts)
    return decoded_records[binding]


def _decoded_record(binding: ast.Name, facts: MappingShapeFacts) -> bool:
    provenance = facts.context.static_resource_provenance
    scope = provenance.scope(binding)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) or binding.id in provenance.external_bindings:
        return False
    if not _decoded_assignment(binding, facts):
        return False
    keys: set[str] = set()
    for read in provenance.binding_reads(binding.id, binding):
        if provenance.scope(read) is not scope or read.lineno <= binding.lineno:
            return False
        attribute = facts.context.parents.get(read)
        if not isinstance(attribute, ast.Attribute):
            return False
        site = facts.context.parents.get(attribute)
        match site:
            case ast.Call(args=[ast.Constant(value=str() as key), *_]) if _get_receiver(site) is read:
                keys.add(key)
            case _:
                return False
    return len(keys) >= _MIN_DECODED_FIELDS


def _decoded_assignment(binding: ast.Name, facts: MappingShapeFacts) -> bool:
    context = facts.context
    match context.parents.get(binding):
        case (
            ast.Assign(targets=[target], value=ast.Call() as call)
            | ast.AnnAssign(target=target, value=ast.Call() as call)
        ) if target is binding:
            decoder = context.static_resource_provenance.runtime_import_name(call.func)
        case _:
            return False
    if decoder in _JSON_PARSERS:
        if call.keywords or len(call.args) != 1 or isinstance(call.args[0], ast.Starred):
            return False
        namespace = "json"
    elif decoder == _OIDC_VERIFIER:
        namespace = "google"
    else:
        return False
    return unshadowed_import_namespace(context.path, namespace, facts=context.session.first_party)


def _assertion_helper(field: ast.expr, facts: MappingShapeFacts) -> bool:
    context = facts.context
    if not is_test_path(context.path) or (helper := facts.callbacks.enclosing_function(field)) is None:
        return False
    if helper.decorator_list or helper.name in facts.provenance.mutated | facts.provenance.external_bindings:
        return False
    reads = [read for read in facts.provenance.reads.get(helper.name, ()) if facts.binding(read.id, read) is helper]
    return bool(reads) and all(
        isinstance(call := context.parents.get(read), ast.Call) and call.func is read and _test_assertion(call, context)
        for read in reads
    )


def _raw_mapping_adapter(field: ast.expr, facts: MappingShapeFacts) -> bool:
    receiver = field.value if isinstance(field, ast.Subscript) else _get_receiver(field)
    if not isinstance(receiver, ast.Name):
        return False
    binding = facts.binding(receiver.id, receiver)
    owner = facts.callbacks.enclosing_function(field)
    if not isinstance(binding, ast.arg) or owner is None or facts.context.parents.get(binding) is not owner.args:
        return False
    if not (_bare_object(binding.annotation, facts) and _bare_object(owner.returns, facts)):
        return False
    returned = [node.value for node in direct_nodes(owner) if isinstance(node, ast.Return)]
    return any(_same_argument(value, binding, facts) for value in returned) and any(
        isinstance(value, ast.Dict)
        and any(
            key is None and _same_argument(item, binding, facts)
            for key, item in zip(value.keys, value.values, strict=True)
        )
        for value in returned
    )


def _walks_json_values(field: ast.expr, facts: MappingShapeFacts) -> bool:
    receiver = field.value if isinstance(field, ast.Subscript) else _get_receiver(field)
    if not isinstance(receiver, ast.Name):
        return False
    argument = facts.binding(receiver.id, receiver)
    owner = facts.callbacks.enclosing_function(field)
    if not isinstance(argument, ast.arg) or argument.annotation is None or owner is None:
        return False
    annotation = facts.resolve_annotation(argument.annotation)
    if annotation is None or facts.qualified(annotation.expression, annotation.at) != "pydantic.JsonValue":
        return False
    return any(
        isinstance(call := facts.context.parents.get(read), ast.Call)
        and call.func is read
        and facts.callbacks.enclosing_function(call) is owner
        and _recurses_over_values(call, argument, facts)
        for read in facts.provenance.binding_reads(owner.name, owner)
    )


def _recurses_over_values(call: ast.Call, argument: ast.arg, facts: MappingShapeFacts) -> bool:
    match call:
        case ast.Call(args=[ast.Name() as item], keywords=[]):
            target = facts.binding(item.id, item)
        case _:
            return False
    if not isinstance(target, ast.Name):
        return False
    match facts.context.parents.get(target):
        case ast.comprehension(
            target=target_node, iter=ast.Call(func=ast.Attribute(value=mapping, attr="values"), args=[], keywords=[])
        ):
            return target_node is target and _same_argument(mapping, argument, facts)
        case _:
            return False


def _bare_object(annotation: ast.expr | None, facts: MappingShapeFacts) -> bool:
    if annotation is None:
        return False
    parsed = facts.resolve_annotation(annotation)
    return parsed is not None and facts.builtin(parsed.expression, "object", parsed.at)


def _same_argument(node: ast.expr | None, binding: ast.arg, facts: MappingShapeFacts) -> bool:
    return isinstance(node, ast.Name) and facts.binding(node.id, node) is binding


def _field_in_statement(
    field: ast.expr, facts: MappingShapeFacts, *, include_iterated: bool = False
) -> tuple[ast.stmt, ast.AST, tuple[str, ...]] | None:
    if (read := MappingRead.of(field)) is None or not isinstance(read.receiver, ast.Name):
        return None
    match read.key:
        case ast.Constant(value=str() as key):
            keys = (key,)
        case _ if include_iterated:
            keys = iterated_keys(read.key, facts)
        case _:
            return None
    if not keys or (binding := facts.binding(read.receiver.id, read.receiver)) is None:
        return None
    owner = facts.context.parents.get(field)
    while owner is not None and not isinstance(owner, ast.stmt | ast.Lambda):
        owner = facts.context.parents.get(owner)
    return (owner, binding, keys) if isinstance(owner, ast.stmt) else None


def _fixed_reads(facts: MappingShapeFacts, probes: set[ast.expr], contracts: _ReturnContracts) -> dict[ast.expr, str]:
    context = facts.context
    explicit = _ReturnContracts(facts, explicit=True)
    findings: dict[ast.expr, str] = {}
    candidates = context.nodes(ast.Call, ast.Subscript) if explicit.follow_elements else context.nodes(ast.Call)
    for node in candidates:
        if (read := MappingRead.of(node)) is None:
            continue
        literal = _string(read.key)
        if not literal and not _iterated_read(node, read, probes, facts):
            continue
        if _unchecked_read(node, read, facts, explicit if isinstance(node, ast.Subscript) else contracts):
            findings[node] = _FIELD_MESSAGE if literal else _ITERATED_MESSAGE
    if "get" in context.symbol_source:
        findings.update((call, _HEADER_MESSAGE) for call in _header_coercions(facts))
        findings.update((call, _SDK_MESSAGE) for call in sdk_metadata_reads(facts))
    return findings


def _iterated_read(node: ast.expr, read: MappingRead, probes: AbstractSet[ast.expr], facts: MappingShapeFacts) -> bool:
    if not iterated_keys(read.key, facts) or membership_projection(node, read, facts):
        return False
    if node in probes:
        return True
    match facts.context.parents.get(node):
        case ast.Call(func=ast.Name(id=name) as func, args=[argument], keywords=[]) as call if argument is node:
            return name in {"str", "int", "float", "bool"} and facts.builtin(func, name, call)
        case _:
            return False


def _unchecked_read(node: ast.expr, read: MappingRead, facts: MappingShapeFacts, contracts: _ReturnContracts) -> bool:
    return (
        not facts.raw_boundary(node)
        and not _test_assertion(node, facts.context)
        and not _consumed_by_model(node, facts)
        and not (isinstance(node, ast.Subscript) and _validated_subscript(node, facts))
        and not _reflective_mapping(read.receiver, facts)
        and _untyped_receiver(read.receiver, facts, contracts)
    )


def _validated_reads(facts: MappingShapeFacts) -> Iterator[ast.expr]:
    groups: defaultdict[
        tuple[ast.FunctionDef | ast.AsyncFunctionDef, ast.AST], defaultdict[tuple[str, ...], list[ast.expr]]
    ] = defaultdict(lambda: defaultdict(list))
    for call in facts.context.nodes(ast.Call):
        if (
            (field := _validated_field(call, facts)) is None
            or (function := facts.callbacks.enclosing_function(call)) is None
            or facts.raw_boundary(call)
            or _test_assertion(call, facts.context)
            or (site := _field_in_statement(field, facts)) is None
        ):
            continue
        _, binding, key = site
        groups[function, binding][key].append(field)
    for reads in groups.values():
        if len(reads) >= _MIN_VALIDATED_KEYS:
            yield from chain.from_iterable(reads.values())


def _validated_field(call: ast.Call, facts: MappingShapeFacts) -> ast.expr | None:
    if not call.args or not isinstance(call.func, ast.Attribute) or call.func.attr not in _VALIDATION_METHODS:
        return None
    match call.args[0]:
        case ast.Call(func=serializer, args=[inner, *_]) as outer if facts.qualified(serializer, outer) == "json.dumps":
            field = inner
        case field:
            pass
    return field if facts.field(field) is field else None


def _consumed_by_model(call: ast.expr, facts: MappingShapeFacts) -> bool:
    match facts.context.parents.get(call):
        case ast.Call(func=ast.Attribute(value=receiver, attr="model_validate"), args=[first, *_]) if first is call:
            contracts = DeclaredContracts(facts.context)
            model = contracts.class_type(receiver)
            bases = MODEL_BASES | {"pydantic.RootModel", "pydantic.root_model.RootModel"}
            return model is not None and contracts.inherits(model, bases)
        case _:
            return False


def _validated_subscript(node: ast.Subscript, facts: MappingShapeFacts) -> bool:
    value: ast.expr = node
    parent = facts.context.parents.get(value)
    if (
        isinstance(parent, ast.Call)
        and parent.args
        and parent.args[0] is value
        and facts.qualified(parent.func, parent) == "json.dumps"
    ):
        value, parent = parent, facts.context.parents.get(parent)
    match parent:
        case ast.Call(func=ast.Attribute(value=ast.Subscript(value=root), attr=method), args=[first, *_]):
            return (
                first is value
                and method in _VALIDATION_METHODS
                and facts.qualified(root, root) in {"pydantic.RootModel", "pydantic.root_model.RootModel"}
            )
        case _:
            return _consumed_by_model(value, facts)


def _reflective_mapping(node: ast.expr, facts: MappingShapeFacts) -> bool:
    for _ in range(_MAX_DEPTH):
        match node:
            case ast.Name() if isinstance(binding := facts.binding(node.id, node), ast.Name):
                value = facts.provenance.assignment_value(binding, node)
                if value is None:
                    return False
                node = value
            case ast.Call(func=func):
                return facts.qualified(func, node) in _REFLECTIVE_MAPPINGS or any(
                    facts.builtin(func, name, node) for name in ("vars", "locals", "globals")
                )
            case _:
                return False
    return False


class MappingShapeFacts(AnnotationOrigins):
    def __init__(self, context: PythonFileContext, *, require_recursive_alias: bool = False) -> None:
        super().__init__(context)
        self.require_recursive_alias = require_recursive_alias
        self.recursive_alias_seen = False
        self.semantics = context.annotation_semantics
        self._annotation_cache: dict[tuple[ast.expr, ast.AST, bool | Literal["explicit"], int], bool] = {}
        self.callbacks = RawMappingCallbacks(context, self.provenance, self.qualified, self.builtin, self.shadowed)

    def annotation(self, node: ast.expr, at: ast.AST, *, mapping: bool | Literal["explicit"], depth: int = 0) -> bool:
        if depth >= _MAX_DEPTH:
            return False
        key = (node, at, mapping, depth)
        if key not in self._annotation_cache:
            self._annotation_cache[key] = self._annotation(node, at, mapping=mapping, depth=depth)
        return self._annotation_cache[key]

    def _annotation(self, node: ast.expr, at: ast.AST, *, mapping: bool | Literal["explicit"], depth: int) -> bool:
        parsed = self.semantics.parse(node)
        if parsed is None:
            return False
        if isinstance(parsed, ast.Name) and self.shadowed(parsed.id, at):
            return False
        if isinstance(parsed, ast.Name) and parsed.id in self.semantics.aliases:
            if self.recursive_json_alias(parsed, at):
                self.recursive_alias_seen = True
                return mapping != "explicit" and (not self.require_recursive_alias or self.plain_json_alias(parsed, at))
            return self.alias_annotation(parsed, at, mapping=mapping, depth=depth)
        if isinstance(parsed, ast.BinOp) and isinstance(parsed.op, ast.BitOr):
            return any(
                self.annotation(member, at, mapping=mapping, depth=depth + 1) for member in (parsed.left, parsed.right)
            )
        qualified = self.qualified(parsed, at)
        if qualified == "pydantic.JsonValue":
            return not self.require_recursive_alias and mapping != "explicit"
        if (
            not mapping
            and not self.require_recursive_alias
            and (self.builtin(parsed, "object", at) or qualified in {"typing.Any", "typing_extensions.Any"})
        ):
            return True
        if not isinstance(parsed, ast.Subscript):
            return False
        return self.subscription_annotation(parsed, at, mapping=mapping, depth=depth)

    def alias_annotation(self, node: ast.Name, at: ast.AST, *, mapping: bool | Literal["explicit"], depth: int) -> bool:
        value = self.alias_value(node, at)
        return value is not None and self.annotation(value, value, mapping=mapping, depth=depth + 1)

    def subscription_annotation(
        self, node: ast.Subscript, at: ast.AST, *, mapping: bool | Literal["explicit"], depth: int
    ) -> bool:
        qualified = self.qualified(node.value, at)
        members = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        wrapper = qualified.rpartition(".")[-1] if qualified is not None else None
        if qualified is not None and qualified.partition(".")[0] in _TYPING:
            if wrapper in _WRAPPERS and members:
                return self.annotation(members[0], at, mapping=mapping, depth=depth + 1)
            if wrapper == "Union":
                return any(self.annotation(member, at, mapping=mapping, depth=depth + 1) for member in members)
        if not mapping or len(members) != _MAPPING_ARITY:
            return False
        key, value = members
        return (
            (self.builtin(node.value, "dict", at) or qualified in _MAPPINGS)
            and self.builtin(key, "str", at)
            and self.annotation(value, at, mapping=False, depth=depth + 1)
        )

    def mapping(self, node: ast.expr, *, explicit: bool = False, seen: frozenset[ast.AST] = frozenset()) -> bool:
        if not isinstance(node, ast.Name) or len(seen) >= _MAX_DEPTH or node.id in self.provenance.external_bindings:
            return False
        binding = self.provenance.binding(node.id, node)
        if binding is None or binding in seen:
            return False
        mode = "explicit" if explicit else True
        if isinstance(binding, ast.arg):
            return binding.annotation is not None and self.annotation(binding.annotation, binding, mapping=mode)
        parent = self.context.parents.get(binding)
        if isinstance(parent, ast.AnnAssign) and parent.annotation is not None:
            return self.annotation(parent.annotation, binding, mapping=mode)
        value = _local_value(binding, node, self) if isinstance(binding, ast.Name) else None
        return value is not None and self.mapping(value, explicit=explicit, seen=seen | {binding})

    def field(self, node: ast.expr, *, seen: frozenset[ast.AST] = frozenset()) -> ast.expr | None:
        if len(seen) >= _MAX_DEPTH:
            return None
        match node:
            case ast.NamedExpr():
                return self.field(node.value, seen=seen)
            case ast.Name():
                binding = self.provenance.binding(node.id, node)
                if not isinstance(binding, ast.Name) or binding in seen or node.id in self.provenance.external_bindings:
                    return None
                value = _local_value(binding, node, self)
                return self.field(value, seen=seen | {binding}) if value is not None else None
            case _:
                pass
        if (read := MappingRead.of(node)) is not None and iterated_keys(read.key, self):
            return node
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Load)
            and _string(node.slice)
            and not _reflective_mapping(node.value, self)
            and self.mapping(node.value)
        ):
            return node
        if (
            (receiver := _get_receiver(node)) is not None
            and not _reflective_mapping(receiver, self)
            and self.mapping(receiver)
        ):
            return node
        return None

    def raw_boundary(self, node: ast.AST) -> bool:
        return self.callbacks.owns(node)


def _local_value(binding: ast.Name, at: ast.Name, facts: MappingShapeFacts) -> ast.expr | None:
    provenance = facts.provenance
    if (value := provenance.assignment_value(binding, at)) is not None:
        return value
    statement = facts.context.parents.get(binding)
    match statement:
        case ast.Assign(targets=[target], value=assigned) | ast.AnnAssign(target=target, value=ast.expr() as assigned):
            if target is not binding:
                return None
        case _:
            return None
    scope = provenance.scope(binding)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    if len(provenance.bindings.get(scope, {}).get(binding.id, ())) != 1 or binding.id in provenance.mutated:
        return None
    return assigned if statement.lineno < at.lineno else None


def _string(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _test_assertion(node: ast.AST, context: PythonFileContext) -> bool:
    if not is_test_path(context.path):
        return False
    current: ast.AST | None = node
    while current is not None:
        match current:
            case ast.Assert():
                return True
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
                return False
            case _:
                pass
        current = context.parents.get(current)
    return False


def _get_receiver(node: ast.expr) -> ast.expr | None:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != "get":
        return None
    if len(node.args) not in {1, 2} or node.keywords or not _string(node.args[0]):
        return None
    return node.func.value


def _probe_sources(node: ast.AST, facts: MappingShapeFacts) -> Iterator[ast.expr]:
    match node:
        case ast.Call(func=func, args=[value, _], keywords=[]) if facts.builtin(func, "isinstance", node):
            if (field := facts.field(value)) is not None:
                yield field
        case ast.Compare():
            yield from _comparison_fields(node, facts)
        case ast.Match(subject=subject, cases=cases):
            for case in cases:
                yield from _match_fields(subject, case.pattern, facts)
        case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test):
            yield from _truth_fields(test, facts)
        case _:
            return


def _comparison_fields(node: ast.Compare, facts: MappingShapeFacts) -> Iterator[ast.expr]:
    operands = [node.left, *node.comparators]
    for index, value in enumerate(operands):
        if (field := facts.field(value)) is not None and _field_comparison(node, operands, index, field):
            yield field
        if (field := _type_field(value, facts)) is not None:
            yield field


def _field_comparison(node: ast.Compare, operands: Sequence[ast.expr], index: int, field: ast.expr) -> bool:
    if (read := MappingRead.of(field)) is not None and not _string(read.key):
        return index == 0 or not isinstance(node.ops[index - 1], ast.In | ast.NotIn)
    return any(_literal(other) for offset, other in enumerate(operands) if offset != index)


def _literal(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) or (
        isinstance(node, ast.Set | ast.List | ast.Tuple) and all(isinstance(item, ast.Constant) for item in node.elts)
    )


def _type_field(node: ast.expr, facts: MappingShapeFacts) -> ast.expr | None:
    if not isinstance(node, ast.Call) or len(node.args) != 1 or node.keywords:
        return None
    return facts.field(node.args[0]) if facts.builtin(node.func, "type", node) else None


def _truth_fields(node: ast.expr, facts: MappingShapeFacts) -> Iterator[ast.expr]:
    if (field := facts.field(node)) is not None:
        yield field
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        yield from _truth_fields(node.operand, facts)
    elif isinstance(node, ast.BoolOp):
        for value in node.values:
            yield from _truth_fields(value, facts)


def _match_fields(subject: ast.expr, pattern: ast.pattern, facts: MappingShapeFacts) -> Iterator[ast.expr]:
    if isinstance(pattern, ast.MatchAs):
        if pattern.pattern is not None:
            yield from _match_fields(subject, pattern.pattern, facts)
    elif isinstance(pattern, ast.MatchOr):
        for member in pattern.patterns:
            yield from _match_fields(subject, member, facts)
    elif isinstance(subject, ast.Tuple | ast.List) and isinstance(pattern, ast.MatchSequence):
        if len(subject.elts) == len(pattern.patterns):
            for value, member in zip(subject.elts, pattern.patterns, strict=True):
                yield from _match_fields(value, member, facts)
    elif not isinstance(pattern, ast.MatchStar) and (field := facts.field(subject)) is not None:
        yield field


def _header_coercions(facts: MappingShapeFacts) -> list[ast.Call]:
    candidates = [
        call
        for call in facts.context.nodes(ast.Call)
        if isinstance(call.func, ast.Name)
        and call.func.id in _HEADER_COERCIONS
        and len(call.args) == 1
        and not call.keywords
        and any(facts.builtin(call.func, name, call) for name in _HEADER_COERCIONS)
        and not facts.raw_boundary(call)
        and _coerced_header(call.args[0], facts)
    ]
    eligible = set(candidates)
    return [call for call in candidates if not _inside_coercion(call, eligible, facts)]


def _inside_coercion(call: ast.Call, candidates: AbstractSet[ast.Call], facts: MappingShapeFacts) -> bool:
    parent = facts.context.parents.get(call)
    while parent is not None and not isinstance(parent, ast.stmt | ast.Lambda):
        if parent in candidates:
            return True
        parent = facts.context.parents.get(parent)
    return False


def _coerced_header(node: ast.expr, facts: MappingShapeFacts, depth: int = 0) -> bool:
    if depth >= _MAX_DEPTH:
        return False
    match node:
        case ast.Call(func=ast.Attribute(value=receiver, attr="get"), args=[ast.Constant(value=str()), *_]):
            return _header_receiver(receiver, facts)
        case ast.BoolOp(values=values):
            return any(_coerced_header(value, facts, depth + 1) for value in values)
        case ast.BinOp(left=left, right=right):
            return _coerced_header(left, facts, depth + 1) or _coerced_header(right, facts, depth + 1)
        case ast.UnaryOp(operand=operand):
            return _coerced_header(operand, facts, depth + 1)
        case ast.Call(func=func, args=[argument], keywords=[]) if any(
            facts.builtin(func, name, node) for name in (*_HEADER_COERCIONS, "str")
        ):
            return _coerced_header(argument, facts, depth + 1)
        case _:
            return False


def _header_receiver(node: ast.expr, facts: MappingShapeFacts, seen: frozenset[ast.AST] = frozenset()) -> bool:
    if len(seen) >= _MAX_DEPTH:
        return False
    match node:
        case ast.Attribute(value=request, attr="headers"):
            return _request_receiver(request, facts, seen)
        case ast.Name() if node.id not in facts.provenance.mutated | facts.provenance.external_bindings:
            binding = facts.provenance.binding(node.id, node)
            if not isinstance(binding, ast.Name) or binding in seen:
                return False
            value = facts.provenance.assignment_value(binding, node)
            return value is not None and _header_receiver(value, facts, seen | {binding})
        case _:
            return False


def _request_receiver(node: ast.expr, facts: MappingShapeFacts, seen: frozenset[ast.AST]) -> bool:
    if (
        len(seen) >= _MAX_DEPTH
        or not isinstance(node, ast.Name)
        or node.id in facts.provenance.mutated | facts.provenance.external_bindings
    ):
        return False
    binding = facts.provenance.binding(node.id, node)
    if binding is None or binding in seen:
        return False
    if isinstance(binding, ast.arg) and binding.annotation is not None:
        resolved = facts.resolve_annotation(binding.annotation)
        qualified = facts.qualified(resolved.expression, resolved.at) if resolved is not None else None
        return (
            qualified is not None
            and qualified in _HTTP_REQUESTS
            and unshadowed_import_namespace(
                facts.context.path, qualified.partition(".")[0], facts=facts.context.session.first_party
            )
        )
    value = facts.provenance.assignment_value(binding, node) if isinstance(binding, ast.Name) else None
    return value is not None and _request_receiver(value, facts, seen | {binding})


@dataclass(frozen=True, slots=True)
class _FunctionReturn:
    owner: MappingShapeFacts
    definition: ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True, slots=True)
class _ImportLocation:
    module: str
    level: int
    name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class _ReturnProofKey:
    owner_path: Path
    definition: ast.FunctionDef | ast.AsyncFunctionDef
    seen: frozenset[ast.AST]


class _ReturnContracts:
    def __init__(self, facts: MappingShapeFacts, *, explicit: bool = False) -> None:
        self.owners = {facts.context.path: facts}
        self.local_source = LocalSourceFacts(source_inputs=facts.context.session.source_inputs)
        self._return_proofs: dict[_ReturnProofKey, bool] = {}
        self._return_nodes: dict[Path, dict[ast.FunctionDef | ast.AsyncFunctionDef, tuple[ast.Return, ...]]] = {}
        self.follow_elements = not is_test_path(facts.context.path)
        self.explicit = explicit

    def returned_mapping(
        self, owner: MappingShapeFacts, function: ast.FunctionDef | ast.AsyncFunctionDef, seen: frozenset[ast.AST]
    ) -> bool:
        key = _ReturnProofKey(owner_path=owner.context.path, definition=function, seen=seen)
        if (cached := self._return_proofs.get(key)) is not None:
            return cached
        returned = self.return_nodes(owner, function)
        result = bool(returned) and all(
            node.value is not None and _untyped_receiver(node.value, owner, self, seen=seen | {function})
            for node in returned
        )
        if len(self._return_proofs) < _MAX_RETURN_PROOFS:
            self._return_proofs[key] = result
        return result

    def return_nodes(
        self, owner: MappingShapeFacts, function: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> tuple[ast.Return, ...]:
        path = owner.context.path
        if path not in self._return_nodes:
            grouped: dict[ast.FunctionDef | ast.AsyncFunctionDef, list[ast.Return]] = defaultdict(list)
            for node in owner.context.nodes(ast.Return):
                scope = owner.provenance.scope(node)
                if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
                    grouped[scope].append(node)
            self._return_nodes[path] = {scope: tuple(nodes) for scope, nodes in grouped.items()}
        return self._return_nodes[path].get(function, ())

    def function(
        self, expression: ast.expr, facts: MappingShapeFacts, seen: frozenset[ast.AST]
    ) -> _FunctionReturn | None:
        if len(seen) >= _MAX_DEPTH or facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return None
        attributes: list[str] = []
        root = expression
        while isinstance(root, ast.Attribute):
            attributes.append(root.attr)
            root = root.value
        if (
            not isinstance(root, ast.Name)
            or facts.shadowed(root.id, expression)
            or root.id in facts.provenance.mutated | facts.provenance.external_bindings
        ):
            return None
        binding = facts.provenance.binding(root.id, expression)
        if binding is None or binding in seen:
            return None
        match binding:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if not attributes:
                return _FunctionReturn(facts, binding) if not binding.decorator_list else None
            case ast.Name() if not attributes:
                value = facts.provenance.assignment_value(binding, expression)
                return (
                    self.function(value, facts, seen | {binding})
                    if isinstance(value, ast.Name | ast.Attribute)
                    else None
                )
            case ast.alias():
                return self.imported(binding, tuple(reversed(attributes)), facts, seen)
            case _:
                return None

    def imported(
        self, binding: ast.alias, attributes: tuple[str, ...], facts: MappingShapeFacts, seen: frozenset[ast.AST]
    ) -> _FunctionReturn | None:
        if len(seen) >= _MAX_DEPTH or binding in seen:
            return None
        location = _import_location(binding, attributes, facts)
        if location is None:
            return None
        path = self.local_source.resolve_module(
            facts.context.path, location.module, location.level, facts=facts.context.session.first_party
        )
        if path is None or _namespace_uncertain(facts, path):
            return None
        owner = self._owner(path, facts)
        if (
            owner is None
            or owner.context.tree is None
            or owner.provenance.wildcard
            or owner.provenance.dynamic_namespace
        ):
            return None
        bindings = owner.provenance.bindings.get(owner.context.tree, {}).get(location.name, ())
        if len(bindings) != 1 or location.name in owner.provenance.mutated | owner.provenance.external_bindings:
            return None
        [target] = bindings
        following = seen | {binding}
        match target:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                result = _FunctionReturn(owner, target) if not target.decorator_list else None
            case ast.alias():
                result = self.imported(target, (), owner, following)
            case _:
                result = None
        return result if result is not None and not _namespace_uncertain(facts, result.owner.context.path) else None

    def _owner(self, path: Path, facts: MappingShapeFacts) -> MappingShapeFacts | None:
        if path not in self.owners:
            if len(self.owners) >= _MAX_DEPTH:
                return None
            module = self.local_source.read_module(path)
            if module is None:
                return None
            from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- source owners are constructed after analysis-session initialization.

            self.owners[path] = MappingShapeFacts(
                PythonFileContext(path, module.source, facts.context.session),
                require_recursive_alias=facts.require_recursive_alias,
            )
        return self.owners[path]


def _import_location(
    binding: ast.alias, attributes: tuple[str, ...], facts: MappingShapeFacts
) -> _ImportLocation | None:
    match facts.context.parents.get(binding):
        case ast.ImportFrom(module=module, level=level):
            parts = (*((module,) if module else ()), *((binding.name, *attributes[:-1]) if attributes else ()))
            return _ImportLocation(".".join(parts), level, attributes[-1] if attributes else binding.name)
        case ast.Import() if attributes:
            prefix = binding.name if binding.asname else binding.name.partition(".")[0]
            return _ImportLocation(".".join((prefix, *attributes[:-1])), 0, attributes[-1])
        case _:
            return None


def _namespace_uncertain(facts: MappingShapeFacts, path: Path) -> bool:
    if facts.provenance.mock_namespace_patching:
        return True
    target = path.resolve()
    return any(
        target == source or (source.name == "__init__.py" and target.is_relative_to(source.parent))
        for source in facts.provenance.imported_namespace_hazards
    )


def _untyped_receiver(
    node: ast.expr, facts: MappingShapeFacts, contracts: _ReturnContracts, *, seen: frozenset[ast.AST] = frozenset()
) -> bool:
    if len(seen) >= _MAX_DEPTH:
        return False
    if facts.mapping(node, explicit=contracts.explicit):
        return True
    match node:
        case ast.Name():
            return _name_receiver(node, facts, contracts, seen)
        case ast.Call(func=func, keywords=keywords) if facts.qualified(func, node) in _JSON_PARSERS:
            return not facts.require_recursive_alias and not any(
                keyword.arg in {None, "object_hook", "object_pairs_hook", "cls"} for keyword in keywords
            )
        case ast.Call(func=func) if facts.qualified(func, node) in _OPEN_RECORD_RETURNS:
            return not facts.require_recursive_alias and unshadowed_import_namespace(
                facts.context.path, "psycopg", facts=facts.context.session.first_party
            )
        case ast.Call(func=ast.Attribute(value=receiver, attr="get")) | ast.Subscript(value=receiver):
            path = seen | {node}
            return _untyped_receiver(receiver, facts, contracts, seen=path) or (
                contracts.follow_elements
                and not (isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice))
                and _element_receiver(receiver, "item", facts, contracts, path)
            )
        case ast.Await(value=ast.Call() as call):
            return _returned_mapping(call, facts, contracts, seen, awaited=True)
        case ast.Call():
            return _returned_mapping(node, facts, contracts, seen, awaited=False)
        case _:
            return False


def _returned_mapping(
    call: ast.Call, facts: MappingShapeFacts, contracts: _ReturnContracts, seen: frozenset[ast.AST], *, awaited: bool
) -> bool:
    resolved = contracts.function(call.func, facts, seen)
    if resolved is None:
        return False
    owner, function = resolved.owner, resolved.definition
    if function in seen or isinstance(function, ast.AsyncFunctionDef) != awaited:
        return False
    if function.returns is not None:
        return owner.annotation(
            function.returns, function.returns, mapping="explicit" if contracts.explicit else True
        ) or (not contracts.explicit and _erased_annotation(function.returns, owner))
    return contracts.returned_mapping(owner, function, seen)


def _name_receiver(
    node: ast.Name, facts: MappingShapeFacts, contracts: _ReturnContracts, seen: frozenset[ast.AST]
) -> bool:
    if node.id in facts.provenance.external_bindings:
        return False
    binding = facts.provenance.binding(node.id, node)
    if binding is None or binding in seen:
        return False
    if isinstance(binding, ast.arg):
        return (
            not contracts.explicit and binding.annotation is not None and _erased_annotation(binding.annotation, facts)
        )
    parent = facts.context.parents.get(binding)
    if isinstance(parent, ast.AnnAssign):
        return not contracts.explicit and _erased_annotation(parent.annotation, facts)
    if contracts.follow_elements and isinstance(binding, ast.Name) and (source := _iteration_source(binding, facts)):
        iterable, access = source
        return _element_receiver(iterable, access, facts, contracts, seen | {binding})
    value = _local_value(binding, node, facts) if isinstance(binding, ast.Name) else None
    return value is not None and _untyped_receiver(value, facts, contracts, seen=seen | {binding})


type _ElementAccess = Literal["elements", "values", "item"]


def _iteration_source(binding: ast.Name, facts: MappingShapeFacts) -> tuple[ast.expr, _ElementAccess] | None:
    parent = facts.context.parents.get(binding)
    target: ast.AST = binding
    if isinstance(parent, ast.Tuple | ast.List):
        assignment = facts.context.parents.get(parent)
        if len(parent.elts) == 1 and isinstance(assignment, ast.Assign) and assignment.targets == [parent]:
            return assignment.value, "elements"
        if len(parent.elts) != _MAPPING_ARITY or parent.elts[1] is not binding:
            return None
        target, parent = parent, assignment
    unpacked = target is not binding
    if not isinstance(parent, ast.For | ast.AsyncFor | ast.comprehension) or parent.target is not target:
        return None
    iterable = parent.iter
    match iterable:
        case ast.Call(func=ast.Attribute(value=owner, attr="items"), args=[], keywords=[]) if unpacked:
            return owner, "values"
        case ast.Call(func=ast.Attribute(value=owner, attr="values"), args=[], keywords=[]) if not unpacked:
            return owner, "values"
        case _ if not unpacked:
            return iterable, "elements"
        case _:
            return None


def _element_receiver(
    node: ast.expr, via: _ElementAccess, facts: MappingShapeFacts, contracts: _ReturnContracts, seen: frozenset[ast.AST]
) -> bool:
    if len(seen) >= _MAX_DEPTH:
        return False
    match node:
        case ast.Name() if node.id not in facts.provenance.external_bindings:
            return _element_binding(node, via, facts, contracts, seen)
        case ast.ListComp(elt=ast.Name() as element) if via != "values":
            return _name_receiver(element, facts, contracts, seen | {node}) or facts.mapping(element)
        case ast.Await(value=ast.Call() as call):
            awaited = True
        case ast.Call(func=ast.Attribute(attr="get")) | ast.Subscript():
            return via != "values" and _untyped_receiver(node, facts, contracts, seen=seen | {node})
        case ast.Call() as call:
            awaited = False
        case _:
            return False
    resolved = contracts.function(call.func, facts, seen)
    if resolved is None or isinstance(resolved.definition, ast.AsyncFunctionDef) != awaited:
        return False
    returns = resolved.definition.returns
    return returns is not None and _element_annotation(returns, via, resolved.owner)


def _element_binding(
    node: ast.Name, via: _ElementAccess, facts: MappingShapeFacts, contracts: _ReturnContracts, seen: frozenset[ast.AST]
) -> bool:
    if (binding := facts.provenance.binding(node.id, node)) is None or binding in seen:
        return False
    if isinstance(binding, ast.arg):
        return binding.annotation is not None and _element_annotation(binding.annotation, via, facts)
    if isinstance(parent := facts.context.parents.get(binding), ast.AnnAssign):
        return _element_annotation(parent.annotation, via, facts)
    value = _local_value(binding, node, facts) if isinstance(binding, ast.Name) else None
    return value is not None and _element_receiver(value, via, facts, contracts, seen | {binding})


def _element_annotation(node: ast.expr, via: _ElementAccess, facts: MappingShapeFacts) -> bool:
    if (resolved := facts.resolve_annotation(node)) is None:
        return False
    return any(
        _open_collection_element(parsed, resolved.at, via, facts)
        for member in bit_or_members(resolved.expression)
        if isinstance(parsed := facts.semantics.parse(member), ast.Subscript)
    )


def _open_collection_element(node: ast.Subscript, at: ast.expr, via: _ElementAccess, facts: MappingShapeFacts) -> bool:
    qualified = facts.qualified(node.value, at) or ""
    match node.slice:
        case ast.Tuple(elts=[_, value]) if via != "elements" and (
            qualified in _MAPPINGS or facts.builtin(node.value, "dict", at)
        ):
            return facts.annotation(value, at, mapping=True)
        case _:
            pass
    if via == "values" or not _collection_type(node.value, at, via, qualified, facts):
        return False
    match node.slice:
        case ast.Tuple(elts=[*items, ast.Constant(value=value)]) if value is Ellipsis:
            members = items
        case ast.Tuple(elts=items):
            members = items
        case item:
            members = [item]
    return bool(members) and all(facts.annotation(member, at, mapping=True) for member in members)


def _collection_type(
    origin: ast.expr, at: ast.expr, via: _ElementAccess, qualified: str, facts: MappingShapeFacts
) -> bool:
    namespace, _, symbol = qualified.rpartition(".")
    containers = _INDEXABLE if via == "item" else _ITERABLES
    if namespace in {"typing", "collections.abc"} and symbol in containers:
        return True
    if isinstance(origin, ast.Name) and origin.id in {"list", "tuple", "set", "frozenset"}:
        return (via != "item" or origin.id in {"list", "tuple"}) and facts.builtin(origin, origin.id, at)
    return False


def _erased_annotation(node: ast.expr, facts: MappingShapeFacts) -> bool:
    if facts.require_recursive_alias:
        return False
    resolved = facts.resolve_annotation(node)
    if resolved is None:
        return False
    return (
        facts.builtin(resolved.expression, "dict", resolved.at)
        or facts.builtin(resolved.expression, "object", resolved.at)
        or facts.qualified(resolved.expression, resolved.at) in _UNTYPED
    )
