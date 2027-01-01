from __future__ import annotations

from enum import StrEnum
import re
from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_iac_lint._hcl import (
    call_arguments,
    document,
    header_comment_lines,
    literal_string,
    object_members,
    strip_outer_parentheses,
    template_expressions,
    tokens,
)
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    DiagnosticSeverity,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._deployment_identity import (
    NORMALIZERS,
    DeploymentFacts,
    Identity,
    deployment_facts,
    policy_attribute,
    reference_parts,
)
from sarj_iac_lint.rules._literal_policy import resolve_local_tokens, static_string
from sarj_iac_lint.terraform import TerraformSession, is_terraform, terraform_document


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block
_EMPTY_SESSION = TerraformSession({})
_EMPTY_FACTS = DeploymentFacts({}, {}, frozenset(), frozenset())

ENVIRONMENT_SEGMENTS = frozenset({"environment", "env"})

QUALIFIED_SEGMENTS = frozenset(
    {
        "project",
        "slug",
        "branch",
        "account",
        "tenant",
        "stage",
        "workspace",
        "deployment",
        "stack",
    }
)

_NEUTRAL_QUALIFIERS = frozenset(
    {
        "gcp",
        "google",
        "aws",
        "azure",
        "cloud",
        "build",
        "tf",
        "terraform",
        "id",
        "ids",
        "name",
        "number",
        "short",
        "target",
        "main",
        "primary",
        "host",
    }
)

_ENVIRONMENT_LITERAL_SEGMENTS = frozenset(
    {
        "dev",
        "development",
        "preview",
        "prod",
        "production",
        "qa",
        "sandbox",
        "stage",
        "staging",
        "test",
        "testing",
    }
)
_LITERAL_SEGMENT_RE = re.compile(r"[^a-z0-9]+")
_TEMPLATE_INTERPOLATION_RE = re.compile(r"\$\{([^{}]*)\}")

_WORKSPACE = "terraform.workspace"
_IDENTITY_PREFIXES = ("var.", "local.")

_CONTAINS = "contains"
_COMPARISONS = frozenset({"==", "!="})
_STRING_PREDICATES = frozenset({"startswith", "endswith", "strcontains"})
_SELECTION_FUNCTIONS = _STRING_PREDICATES | frozenset({_CONTAINS, "lookup", "can"})
_CONTAINS_ARGS = 2
_MIN_ALTERNATIVES = 2

_OPEN = frozenset({"(", "[", "{"})
_CLOSE = frozenset({")", "]", "}"})

_EXPRESSION_KEYWORDS = frozenset({"if", "for", "in"})
_OPERAND_BOUNDARIES = _COMPARISONS | _EXPRESSION_KEYWORDS | frozenset({"&&", "||", "?", ":", ",", "=", ">", "<"})
_CATALOG_FILE = re.compile(r'"\$\{path\.module\}/[a-zA-Z0-9/_.-]+\.json"')
_PROJECT_FRAGMENT = re.compile(r"[a-z0-9-]{5,30}")
_CONTEXTUAL_MARKERS = _COMPARISONS | _STRING_PREDICATES | frozenset({_CONTAINS, "regex", "lookup"})

_TEST_SUFFIXES = (".tftest.hcl", ".tftest.json")

_LIST_TOKENS = 3
_GROUP_TOKENS = 3
_MIN_QUOTED_LENGTH = 2
_GENERATED_RE = re.compile(r"generated.{0,80}(?:do not edit|don't edit)", re.IGNORECASE)


class _Use(NamedTuple):
    identity: str
    shape: str
    severity: DiagnosticSeverity = DefaultLevel.ERROR


class _AssertionBlockKind(StrEnum):
    ASSERT = "assert"
    CHECK = "check"
    LIFECYCLE = "lifecycle"
    OUTPUT = "output"
    POSTCONDITION = "postcondition"
    PRECONDITION = "precondition"
    VALIDATION = "validation"
    VARIABLE = "variable"


@final
class NoEnvironmentConditional(Rule):
    id = "no-environment-conditional"
    code = "SARJ204"
    documentation = RuleDocumentation(
        summary=(
            "Pass typed capabilities or values when Terraform chooses behavior using a fixed deployment identity."
        ),
        rationale=(
            "Hard-coded environment branches scatter deployment policy through expressions and obscure the actual "
            "capability or value that callers intend to vary."
        ),
        remediation=(
            "Pass the selected typed value or one named capability from the root configuration. Retain an explicit "
            "validation, precondition, or check when environment identity is itself the safety invariant."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Comparisons against a catalog traversal with an exact static deployment selector, such as "
                "local.catalog.prod.project, are advisory warnings when both operands have the same qualified "
                "identity leaf. Catalog keys can describe business concepts rather than deployments. Dynamic "
                "keys, computed operands, alias definitions and external catalog contents are not resolved. Existing "
                "literal-comparison findings remain errors and take precedence within the same attribute."
            ),
            (
                "A comparison inside validation, precondition, postcondition, check, or assert asserts which "
                "inputs are legal and is exempt. Terraform test files are rejected separately by SARJ206."
            ),
            "Comparison against the empty string is an unset-input test, not an environment branch, and is ignored.",
            (
                'An interpolated value such as "cache-${var.environment}" names a resource and is not a branch. '
                "Quoted templates and heredocs are inspected for embedded expressions. Escaped markers and "
                "external template files are outside this analysis. A composed comparison operand still requires "
                "references or pure normalizers in its interpolations."
            ),
            (
                "Pure case/whitespace normalization with lower, upper, or trimspace is unwrapped; arbitrary function "
                "results remain opaque."
            ),
            (
                "Unbound identity names (`project`, `account`, `tenant`, `branch`, `stack`, and `slug`) require an "
                "environment-labelled comparison literal or literal-list member such as `platform-prod`; comparisons "
                "to ordinary business values and map indexing by those names are intentionally ignored."
            ),
            (
                "Known cloud scope fields and data-source outputs establish project, region, and account identity. "
                "Analysis follows direct local aliases and exact argument forwarding between visible local modules. "
                "It skips override modules, remote modules, and computed arguments. A regional comprehension key "
                "requires the same collection to key a cloud resource whose region is each.key."
            ),
            "Only .tf, .tf.json and terragrunt.hcl are read; Packer, Nomad, and other HCL dialects are outside this rule.",
            (
                "Externally supplied maps can select configuration. Authored maps with fixed deployment keys are "
                "checked where they control resource or block presence or an access grant's maximum duration. "
                "The same deployment sinks permit strict inspection of a fixed environment's project in a local "
                "JSON catalog. Computed keys, arbitrary regular expressions, and unknown catalogs require review."
            ),
            (
                "A diagnostic is reported at the attribute's line. In a multi-line value the comparison itself "
                "may sit further down, so `# sarj-noqa: SARJ204` belongs on the attribute line."
            ),
        ),
        examples={
            "environment-gated-resource": RuleExample(
                title="Resource gated on the environment name",
                outcome=ExampleOutcome.MATCH,
                files={
                    "sandbox.tf": 'resource "google_storage_bucket" "cache" {\n'
                    '  count = var.environment == "sandbox" ? 1 : 0\n'
                    "\n"
                    "  name                        = var.bucket_name\n"
                    "  location                    = var.region\n"
                    "  uniform_bucket_level_access = true\n"
                    '  deletion_policy             = "PREVENT"\n'
                    "}\n",
                    "variables.tf": 'variable "environment" { type = string }\n'
                    'variable "bucket_name" { type = string }\n'
                    'variable "region" { type = string }\n',
                },
                focus_path="sandbox.tf",
                expected_count=1,
                public=True,
            ),
            "named-capability-input": RuleExample(
                title="The caller supplies a cache configuration or null to omit the bucket",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "sandbox.tf": 'resource "google_storage_bucket" "cache" {\n'
                    "  count = length(var.object_cache[*])\n"
                    "\n"
                    "  name                        = var.object_cache.name\n"
                    "  location                    = var.region\n"
                    "  uniform_bucket_level_access = true\n"
                    '  deletion_policy             = "PREVENT"\n'
                    "}\n",
                    "variables.tf": 'variable "object_cache" {\n'
                    "  type    = object({ name = string })\n"
                    "  default = null\n"
                    "}\n"
                    "\n"
                    'variable "region" { type = string }\n',
                },
                focus_path="sandbox.tf",
                expected_count=0,
                public=True,
            ),
            "hard-coded-environment-choice": RuleExample(
                title="Code branches on a hard-coded environment label",
                outcome=ExampleOutcome.MATCH,
                scenario="data-selection",
                files={"main.tf": 'locals {\n  redis_tier = var.environment == "prod" ? "STANDARD_HA" : "BASIC"\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "environment-keyed-input-map": RuleExample(
                title="Externally supplied map selects a value without hard-coded branches",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="data-selection",
                files={"main.tf": "locals {\n  redis_tier = var.redis_tiers_by_environment[var.environment]\n}\n"},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "literal-deployment-duration-map": RuleExample(
                title="A fixed environment map chooses an access grant duration",
                outcome=ExampleOutcome.MATCH,
                scenario="duration-map",
                files={
                    "main.tf": 'locals { durations = { prod = "3600s", preview = "7200s" } }\n'
                    'resource "google_privileged_access_manager_entitlement" "operator" {\n'
                    '  max_request_duration = lookup(local.durations, var.environment, "3600s")\n'
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "typed-grant-duration": RuleExample(
                title="The stack supplies the grant duration",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="duration-map",
                files={
                    "main.tf": 'variable "grant_duration" { type = string }\n'
                    'resource "google_privileged_access_manager_entitlement" "operator" {\n'
                    "  max_request_duration = var.grant_duration\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "module-input-derived-from-environment": RuleExample(
                title="Module input computed from the environment name",
                outcome=ExampleOutcome.MATCH,
                scenario="module-input",
                files={
                    "main.tf": 'module "iam" {\n'
                    '  source                             = "./iam"\n'
                    '  team_platform_owner_privilege      = var.environment == "dev"\n'
                    '  developer_secret_access_v2_enabled = var.environment == "dev"\n'
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=2,
                public=True,
            ),
            "module-input-passed-from-tfvars": RuleExample(
                title="Module input passed through from tfvars",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="module-input",
                files={
                    "main.tf": 'module "iam" {\n'
                    '  source                             = "./iam"\n'
                    "  team_platform_owner_privilege      = var.team_platform_owner_privilege\n"
                    "  developer_secret_access_v2_enabled = var.developer_secret_access_v2_enabled\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "project-id-with-environment-evidence": RuleExample(
                title="A Google Cloud project ID selects deployment behavior",
                outcome=ExampleOutcome.MATCH,
                scenario="ambiguous-identity",
                files={
                    "main.tf": 'provider "google" { project = var.project }\n'
                    'locals {\n  minimum_replicas = var.project == "example-billing" ? 2 : 1\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "business-project-value": RuleExample(
                title="Business project identity has no deployment evidence",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="ambiguous-identity",
                files={"main.tf": 'locals {\n  queue = var.project == "analytics" ? "events" : "default"\n}\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "composed-environment-membership": RuleExample(
                title="Composed deployment identity selects hard-coded policy",
                outcome=ExampleOutcome.MATCH,
                scenario="template-operand",
                files={
                    "main.tf": 'locals {\n  selected = !contains(["acme-dev:dev"], "${var.project}:${var.environment}")\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "environment-resource-name": RuleExample(
                title="Environment interpolation only names a resource",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="template-operand",
                files={"main.tf": 'locals { name = "cache-${var.environment}" }\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "catalog-derived-deployment-policy": RuleExample(
                title="A static deployment catalog selector derives access policy",
                outcome=ExampleOutcome.MATCH,
                scenario="catalog-comparison",
                files={"main.tf": "locals {\n  access_count = var.project == local.catalog.prod.project ? 1 : 0\n}\n"},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "explicit-deployment-policy-inputs": RuleExample(
                title="Pass the access count and roles directly as typed inputs",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="catalog-comparison",
                files={
                    "main.tf": 'resource "google_project_iam_member" "query_runner" {\n'
                    "  count   = var.access_count\n"
                    "  project = var.project\n"
                    '  role    = "roles/bigquery.jobUser"\n'
                    "  member  = var.member\n"
                    "}\n"
                    'resource "google_project_iam_member" "ai_roles" {\n'
                    "  for_each = var.ai_roles\n"
                    "  project  = var.project\n"
                    "  role     = each.value\n"
                    "  member   = var.member\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(
        self,
        *,
        session: TerraformSession = _EMPTY_SESSION,  # sarj-noqa: SARJ468 -- The rule registry requires no-argument construction.
    ) -> None:
        self.session = session
        self._facts: dict[Path, DeploymentFacts] | None = None

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        name = str(path)
        fixture_input = any(part.lower() in {"fixture", "fixtures", "testdata"} for part in path.parts)
        if (
            name.endswith(_TEST_SUFFIXES)
            or (not is_terraform(path) and path.name != "terragrunt.hcl")
            or fixture_input
            or _generated_header(source)
        ):
            return []
        root = terraform_document(path, source) if is_terraform(path) else document(source)
        facts = self._deployment_facts(path, root)
        diags = [
            Diagnostic(
                path=path,
                line=attr.line,
                col=attr.col,
                code=self.code,
                message=_message(owner, attr, use),
                severity=use.severity,
            )
            for owner, attr in _attributes((root,))
            if (use := _attribute_use(owner, attr, facts)) is not None
        ]
        return sorted(diags, key=lambda d: (d.line, d.col))

    def _deployment_facts(self, path: Path, root: Block) -> DeploymentFacts:
        if self.session is _EMPTY_SESSION or not is_terraform(path):
            return deployment_facts({path.parent: root.blocks})[path.parent]
        if self._facts is None:
            self._facts = deployment_facts(self.session.modules())
        return self._facts.get(path.parent, _EMPTY_FACTS)


def _attributes(
    bs: tuple[Block, ...],
    parents: tuple[Block, ...] = (),
) -> Iterator[tuple[Block, Attribute]]:
    for block in bs:
        if _is_assertion_block(block, parents):
            continue
        for attr in block.attributes:
            yield block, attr
        yield from _attributes(block.blocks, (*parents, block))


def _is_assertion_block(block: Block, parents: tuple[Block, ...]) -> bool:
    try:
        kind = _AssertionBlockKind(block.type)
        parent = _AssertionBlockKind(parents[-1].type) if parents else None
    except ValueError:
        return False
    return (
        (kind is _AssertionBlockKind.VALIDATION and parent is _AssertionBlockKind.VARIABLE)
        or (
            kind in {_AssertionBlockKind.PRECONDITION, _AssertionBlockKind.POSTCONDITION}
            and parent is _AssertionBlockKind.LIFECYCLE
        )
        or (kind is _AssertionBlockKind.PRECONDITION and parent is _AssertionBlockKind.OUTPUT)
        or (kind is _AssertionBlockKind.ASSERT and parent is _AssertionBlockKind.CHECK)
    )


def _attribute_use(owner: Block, attr: Attribute, facts: DeploymentFacts) -> _Use | None:
    policy = policy_attribute(owner, attr) or (owner.type == "locals" and attr.name in facts.policy_locals)
    if not any(marker in attr.value for marker in _CONTEXTUAL_MARKERS) and not (policy and "[" in attr.value):
        return None
    values = [attr.value]
    if "${" in attr.value or "%{" in attr.value:
        values.extend(template_expressions(attr.value))
    advisory = None
    for value in values:
        stripped = value.strip().removeprefix("~").removesuffix("~").strip()
        if (use := _environment_use(stripped, facts=facts, policy=policy)) is not None:
            if use.severity is DefaultLevel.ERROR:
                return use
            advisory = advisory or use
    return advisory


def _environment_use(value: str, *, facts: DeploymentFacts | None = None, policy: bool = False) -> _Use | None:
    toks = tokens(value)
    region_key = _regional_iterator(toks, facts)
    advisory: _Use | None = None
    for index, tok in enumerate(toks):
        use = None
        if tok in _COMPARISONS:
            use = _comparison(toks, index)
            if use is None and facts is not None:
                use = _deployment_comparison(toks, index, facts, region_key=region_key, policy=policy)
        elif tok == _CONTAINS and index + 1 < len(toks) and toks[index + 1] == "(":
            use = _call(toks, index)
        if use is None and facts is not None and (tok in _SELECTION_FUNCTIONS or (policy and tok == "[")):
            use = _deployment_selection(toks, index, facts, policy=policy)
        if use is not None:
            return use
        if advisory is None and tok in _COMPARISONS:
            advisory = _catalog_comparison(toks, index)
    return advisory


def uses_environment_conditional(value: str) -> bool:
    use = _environment_use(value)
    return use is not None and use.severity is DefaultLevel.ERROR


def _catalog_comparison(toks: tuple[str, ...], index: int) -> _Use | None:
    left = _operand(toks, index, direction=-1)
    right = _operand(toks, index, direction=1)
    left_parts, right_parts = _static_traversal(left), _static_traversal(right)
    if (
        left_parts is None
        or right_parts is None
        or left_parts[-1] != right_parts[-1]
        or not _is_environment_name(left_parts[-1], literal='"prod"')
        or not any(
            selector.lower() in _ENVIRONMENT_LITERAL_SEGMENTS
            for parts in (left_parts, right_parts)
            for selector in parts[2:-1]
        )
    ):
        return None
    left_shape, right_shape = " ".join(left), " ".join(right)
    return _Use(left_shape, f"{left_shape} {toks[index]} {right_shape}", DefaultLevel.WARNING)


def _operand(toks: tuple[str, ...], index: int, *, direction: int) -> tuple[str, ...]:
    depth = 0
    start = index + direction
    end = start
    for end in range(start, -1 if direction == -1 else len(toks), direction):
        tok = toks[end]
        opening = tok in (_CLOSE if direction == -1 else _OPEN)
        closing = tok in (_OPEN if direction == -1 else _CLOSE)
        if depth == 0 and (closing or tok in _OPERAND_BOUNDARIES):
            break
        if opening:
            depth += 1
        elif closing:
            depth -= 1
    else:
        end += direction
    return toks[end + 1 : index] if direction == -1 else toks[start:end]


def _static_traversal(operand: Sequence[str]) -> tuple[str, ...] | None:
    reference = reference_parts(operand)
    return reference if reference and len(reference) > 1 and reference[0] in {"var", "local"} else None


def _comparison(toks: tuple[str, ...], index: int) -> _Use | None:
    if index == 0 or index + 1 >= len(toks):
        return None
    left, right = _left_operand(toks, index), _right_operand(toks, index)
    if left is None or right is None:
        return None
    shape = f"{left} {toks[index]} {right}"
    if _is_environment_identity(left, literal=right) and _is_literal_string(right):
        return _Use(left, shape)
    if _is_environment_identity(right, literal=left) and _is_literal_string(left):
        return _Use(right, shape)
    return None


def _deployment_comparison(
    toks: tuple[str, ...], index: int, facts: DeploymentFacts, *, region_key: str | None, policy: bool
) -> _Use | None:
    left = _operand(toks, index, direction=-1)
    right = _operand(toks, index, direction=1)
    for operand, other in ((left, right), (right, left)):
        identity = _identity(operand, facts, region_key=region_key)
        literal = static_string(other, facts.locals)
        literal_choice = (
            literal is not None
            and literal.strip()
            and _identity(other, facts) is None
            and (
                identity.matches(literal) if identity is not None else _single_identity(operand, literal=f'"{literal}"')
            )
        )
        catalog_choice = policy and identity is Identity.PROJECT and _fixed_catalog_project(other, facts)
        if literal_choice or catalog_choice:
            return _Use(" ".join(operand), f"{' '.join(left)} {toks[index]} {' '.join(right)}")
    return None


def _identity(operand: Sequence[str], facts: DeploymentFacts, *, region_key: str | None = None) -> Identity | None:
    if region_key is not None and _single_token(operand) == region_key:
        return Identity.REGION
    reference = reference_parts(operand)
    return facts.identity(reference) if reference is not None else None


def _regional_iterator(toks: tuple[str, ...], facts: DeploymentFacts | None) -> str | None:
    if facts is None or not facts.regional_collections:
        return None
    toks = strip_outer_parentheses(toks)
    match toks:
        case ("{" | "[", "for", key, ",", _, "in", *tail) if toks.count("for") == 1 and ":" in tail:
            return key if reference_parts(tail[: tail.index(":")]) in facts.regional_collections else None
        case _:
            return None


def _fixed_catalog_project(operand: tuple[str, ...], facts: DeploymentFacts) -> bool:
    match resolve_local_tokens(operand, facts.locals):
        case ("jsondecode", "(", "file", "(", path, ")", ")", *tail) if _CATALOG_FILE.fullmatch(path):
            match _static_traversal(("local.catalog", *tail)):
                case ("local", "catalog", environment, "project" | "project_id"):
                    return environment in _ENVIRONMENT_LITERAL_SEGMENTS
                case _:
                    return False
        case _:
            return False


def _deployment_selection(toks: tuple[str, ...], index: int, facts: DeploymentFacts, *, policy: bool) -> _Use | None:
    selector = toks[index]
    if selector == "[" and policy and (end := _matching_close(toks, index)) is not None:
        collection = _operand(toks, index, direction=-1)
        return _map_choice(collection, toks[index + 1 : end], facts)
    if toks[index + 1 : index + 2] != ("(",):
        return None
    match selector, tuple(_call_arguments(toks, index + 1)):
        case "lookup", (table, key, fallback) if policy:
            return _map_choice(tuple(table), tuple(key), facts, fallback=tuple(fallback))
        case "contains", (collection, needle):
            return _membership_choice(tuple(collection), tuple(needle), facts, policy=policy)
        case "can", (expression,):
            return _regex_choice(tuple(expression), facts)
        case _, (subject, marker) if selector in _STRING_PREDICATES:
            return _string_choice(selector, tuple(subject), tuple(marker), facts)
        case _:
            return None


def _map_choice(
    collection: tuple[str, ...], key: tuple[str, ...], facts: DeploymentFacts, *, fallback: tuple[str, ...] = ()
) -> _Use | None:
    resolved = resolve_local_tokens(collection, facts.locals)
    members = object_members(resolved) if resolved is not None else None
    if not members or not all(_matches_key(key, member, facts) for member in members):
        return None
    alternatives = {strip_outer_parentheses(value) for value in (*members.values(), fallback) if value}
    if len(alternatives) < _MIN_ALTERNATIVES:
        return None
    return _Use(" ".join(key), f"fixed deployment keys indexed by {' '.join(key)}")


def _matches_key(key: tuple[str, ...], literal: str, facts: DeploymentFacts) -> bool:
    identity = _identity(key, facts)
    if identity is not None and identity is not Identity.ENVIRONMENT:
        return identity.matches(literal)
    return literal in _ENVIRONMENT_LITERAL_SEGMENTS and (
        identity is Identity.ENVIRONMENT or _single_identity(key) is not None
    )


def _membership_choice(
    collection: tuple[str, ...], needle: tuple[str, ...], facts: DeploymentFacts, *, policy: bool
) -> _Use | None:
    if (resolved := resolve_local_tokens(collection, facts.locals)) is None:
        return None
    if policy and resolved[:1] == ("keys",) and (args := call_arguments(resolved)) is not None and len(args) == 1:
        table = resolve_local_tokens(args[0], facts.locals)
        if (
            table is not None
            and (members := object_members(table))
            and all(_matches_key(needle, member, facts) for member in members)
        ):
            return _Use(" ".join(needle), f"contains(keys(...), {' '.join(needle)})")
    identity = _identity(needle, facts)
    if (
        identity is not None
        and _is_literal_list(list(resolved))
        and any(identity.matches(literal) for token in resolved if (literal := literal_string(token)) is not None)
    ):
        return _Use(" ".join(needle), f"contains([...], {' '.join(needle)})")
    return None


def _string_choice(
    selector: str, subject: tuple[str, ...], marker: tuple[str, ...], facts: DeploymentFacts
) -> _Use | None:
    identity = _identity(subject, facts)
    if (literal := static_string(marker, facts.locals)) is None:
        return None
    is_project_fragment = (
        identity is Identity.PROJECT and "-" in literal and _PROJECT_FRAGMENT.fullmatch(literal.lower()) is not None
    )
    if is_project_fragment or _matches_key(subject, literal, facts):
        return _Use(" ".join(subject), f"{selector}({' '.join(subject)}, {' '.join(marker)})")
    return None


def _regex_choice(expression: tuple[str, ...], facts: DeploymentFacts) -> _Use | None:
    expression = strip_outer_parentheses(expression)
    if expression[:1] != ("regex",) or (args := call_arguments(expression)) is None or len(args) != _CONTAINS_ARGS:
        return None
    pattern, input_ = args
    literal = static_string(pattern, facts.locals)
    if (
        literal is not None
        and literal.startswith("^")
        and literal.endswith("$")
        and _matches_key(input_, literal[1:-1], facts)
    ):
        return _Use(" ".join(input_), f"can(regex({' '.join(pattern)}, {' '.join(input_)}))")
    return None


def _left_operand(toks: tuple[str, ...], index: int) -> str | None:
    if toks[index - 1] != ")":
        return toks[index - 1]
    open_index = _matching_open(toks, index - 1)
    if open_index is None:
        return None
    if open_index > 0 and _is_reference(toks[open_index - 1]):
        return _normalized_identity(toks[open_index - 1], toks[open_index + 1 : index - 1])
    return _single_token(toks[open_index + 1 : index - 1])


def _right_operand(toks: tuple[str, ...], index: int) -> str | None:
    if index + 2 < len(toks) and toks[index + 1] in NORMALIZERS and toks[index + 2] == "(":
        close_index = _matching_close(toks, index + 2)
        if close_index is None:
            return None
        return _normalized_identity(toks[index + 1], toks[index + 3 : close_index])
    if toks[index + 1] != "(":
        return toks[index + 1]
    close_index = _matching_close(toks, index + 1)
    if close_index is None:
        return None
    return _single_token(toks[index + 2 : close_index])


def _call(toks: tuple[str, ...], index: int) -> _Use | None:
    args = _call_arguments(toks, index + 1)
    if len(args) != _CONTAINS_ARGS:
        return None
    items = list(_peel(args[0]))
    literal_list = _is_literal_list(items) and not any("%{" in item.replace("%%{", "") for item in items)
    literal = next((item for item in items if _literal_names_environment(item)), None) if literal_list else None
    needle = _single_identity(args[1], literal=literal)
    haystack = _single_token(args[0])
    if (
        needle is None
        or (haystack is not None and haystack.startswith("var."))
        or (needle.startswith('"') and not literal_list)
    ):
        return None
    listing = "[...]" if _is_literal_list(args[0]) else "..."
    return _Use(needle, f"contains({listing}, {needle})")


def _call_arguments(toks: tuple[str, ...], open_index: int) -> list[list[str]]:
    args: list[list[str]] = []
    current: list[str] = []
    depth = 0
    for tok in toks[open_index + 1 :]:
        if tok in _CLOSE and depth == 0:
            break
        if tok == "," and depth == 0:
            args.append(current)
            current = []
            continue
        if tok in _OPEN:
            depth += 1
        elif tok in _CLOSE:
            depth -= 1
        current.append(tok)
    if current:
        args.append(current)
    return args


def _single_identity(arg: Sequence[str], *, literal: str | None = None) -> str | None:
    peeled = _peel(arg)
    tok = _single_token(peeled)
    if tok is not None:
        return tok if _is_environment_identity(tok, literal=literal) else None
    if (
        len(peeled) >= _GROUP_TOKENS + 1
        and peeled[0] in NORMALIZERS
        and peeled[1] == "("
        and _matching_close(peeled, 1) == len(peeled) - 1
    ):
        return _normalized_identity(peeled[0], peeled[2:-1], literal=literal)
    return None


def _single_token(group: Sequence[str]) -> str | None:
    peeled = _peel(group)
    return peeled[0] if len(peeled) == 1 else None


def _peel(group: Sequence[str]) -> Sequence[str]:
    while len(group) >= _GROUP_TOKENS and group[0] == "(" and _matching_close(group, 0) == len(group) - 1:
        group = group[1:-1]
    return group


def _matching_close(toks: Sequence[str], open_index: int) -> int | None:
    depth = 0
    for index in range(open_index, len(toks)):
        if toks[index] in _OPEN:
            depth += 1
        elif toks[index] in _CLOSE:
            depth -= 1
            if depth == 0:
                return index
    return None


def _matching_open(toks: Sequence[str], close_index: int) -> int | None:
    depth = 0
    for index in range(close_index, -1, -1):
        if toks[index] in _CLOSE:
            depth += 1
        elif toks[index] in _OPEN:
            depth -= 1
            if depth == 0:
                return index
    return None


def _is_reference(tok: str) -> bool:
    return tok not in _EXPRESSION_KEYWORDS and (tok[:1].isalpha() or tok[:1] == "_")


def _is_literal_list(arg: Sequence[str]) -> bool:
    if len(arg) < _LIST_TOKENS or arg[0] != "[" or arg[-1] != "]":
        return False
    items = [tok for tok in arg[1:-1] if tok != ","]
    return bool(items) and all(_is_literal_string(tok) for tok in items)


def _is_environment_identity(tok: str, *, literal: str | None = None) -> bool:
    if tok.startswith('"'):
        return _template_identity(tok, literal=literal)
    lowered = tok.lower()
    if lowered == _WORKSPACE:
        return True
    if not lowered.startswith(_IDENTITY_PREFIXES):
        return False
    return any(_is_environment_name(component, literal=literal) for component in lowered.split(".")[1:])


def _template_identity(tok: str, *, literal: str | None) -> bool:
    if len(tok) < _MIN_QUOTED_LENGTH or not tok.endswith('"'):
        return False
    if literal is not None and "%{" in literal.replace("%%{", ""):
        return False
    body = tok[1:-1].replace("$${", "").replace("%%{", "")
    interpolations = tuple(match.group(1) for match in _TEMPLATE_INTERPOLATION_RE.finditer(body))
    if not interpolations or "${" in _TEMPLATE_INTERPOLATION_RE.sub("", body) or "%{" in body:
        return False
    references: list[str] = []
    for interpolation in interpolations:
        try:
            operand = _peel(tokens(interpolation.strip().removeprefix("~").removesuffix("~")))
        except ValueError:
            return False
        while (
            len(operand) >= _GROUP_TOKENS + 1
            and operand[0] in NORMALIZERS
            and operand[1] == "("
            and _matching_close(operand, 1) == len(operand) - 1
        ):
            operand = _peel(operand[2:-1])
        reference = _single_token(operand)
        if reference is None or not (reference.lower().startswith(_IDENTITY_PREFIXES) or reference == _WORKSPACE):
            return False
        references.append(reference)
    return any(_is_environment_identity(reference, literal=literal) for reference in references)


def _is_environment_name(name: str, *, literal: str | None) -> bool:
    segments = [segment for segment in re.split(r"[_-]", name.lower()) if segment]
    if not segments:
        return False
    if not ENVIRONMENT_SEGMENTS.isdisjoint(segments):
        return True
    if QUALIFIED_SEGMENTS.isdisjoint(segments):
        return False
    qualified = all(segment in QUALIFIED_SEGMENTS or segment in _NEUTRAL_QUALIFIERS for segment in segments)
    return qualified and literal is not None and _literal_names_environment(literal)


def _literal_names_environment(literal: str) -> bool:
    if not _is_literal_string(literal):
        return False
    segments = frozenset(_LITERAL_SEGMENT_RE.split(literal[1:-1].lower()))
    return not _ENVIRONMENT_LITERAL_SEGMENTS.isdisjoint(segments)


def _is_literal_string(tok: str) -> bool:
    if len(tok) < _MIN_QUOTED_LENGTH or not tok.startswith('"') or not tok.endswith('"'):
        return False
    if "${" in tok:
        return False
    return bool(tok[1:-1].strip())


def _message(owner: Block, attr: Attribute, use: _Use) -> str:
    labelled = " ".join([owner.type, *(f'"{label}"' for label in owner.labels)])
    where = labelled if owner.type else "the file root"
    if use.severity is DefaultLevel.WARNING:
        return (
            f"`{attr.name}` in {where} compares a deployment-shaped identity with a static catalog selector "
            f"({use.shape}); consider passing the selected typed value or one named capability from the root "
            "configuration. Catalog keys can also describe business concepts."
        )
    return (
        f"`{attr.name}` in {where} selects behavior from deployment identity ({use.shape}); pass the selected typed "
        "value or one named capability from the root configuration."
    )


def _normalized_identity(function: str, argument: Sequence[str], *, literal: str | None = None) -> str | None:
    if function not in NORMALIZERS:
        return None
    return _single_identity(argument, literal=literal)


def _generated_header(source: str) -> bool:
    header = "\n".join(
        line for line in header_comment_lines(source) if line.lstrip().startswith(("#", "//", "/*", "*"))
    )
    return _GENERATED_RE.search(header) is not None
