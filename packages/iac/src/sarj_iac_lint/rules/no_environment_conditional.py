from __future__ import annotations

from enum import StrEnum
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_iac_lint._hcl import document, header_comment_lines, literal_string, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    DiagnosticSeverity,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.terraform import TerraformSession, is_terraform, terraform_document


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block
type _ProjectInputs = frozenset[tuple[str, ...]]

_EMPTY_SESSION = TerraformSession({})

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
_NORMALIZERS = frozenset({"lower", "trimspace", "upper"})
_CONTAINS_ARGS = 2

_OPEN = frozenset({"(", "[", "{"})
_CLOSE = frozenset({")", "]", "}"})

_EXPRESSION_KEYWORDS = frozenset({"if", "for", "in"})
_OPERAND_BOUNDARIES = _COMPARISONS | _EXPRESSION_KEYWORDS | frozenset({"&&", "||", "?", ":", ",", "="})
_REFERENCE_PART_RE = re.compile(r"[A-Za-z_][\w-]*")
_GOOGLE_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")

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
            "Warn when Terraform chooses behavior from deployment-identity comparisons; prefer explicit typed "
            "capabilities or values."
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
                "Quoted templates used as comparison operands or literal-list contains needles are inspected "
                "only when their interpolations are references or pure normalizers. Escaped markers, branches "
                "inside templates, directives, brace-containing interpolation bodies, arbitrary function results, "
                "and heredoc bodies remain opaque."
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
                "An input wired to a Google provider, resource, or data source's project field also matches when "
                "compared to a literal Google Cloud project ID without an environment suffix. CLI analysis uses "
                "same-module bindings, skips this inference for override files, and does not resolve module calls."
            ),
            "Only .tf, .tf.json and terragrunt.hcl are read; Packer, Nomad, and other HCL dialects are outside this rule.",
            "Environment-keyed map indexing and lookup are data selection rather than branching and are allowed.",
            (
                "A diagnostic is reported at the attribute's line. In a multi-line value the comparison itself "
                "may sit further down, so `# sarj-noqa: SARJ204` belongs on the attribute line."
            ),
        ),
        examples=(
            RuleExample(
                example_id="environment-gated-resource",
                title="Resource gated on the environment name",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.iac(
                        "sandbox.tf",
                        'resource "google_storage_bucket" "cache" {\n'
                        '  count = var.environment == "sandbox" ? 1 : 0\n'
                        '  name  = "cache"\n'
                        "}\n",
                    ),
                ),
                focus_path=PurePosixPath("sandbox.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="named-capability-input",
                title="Resource gated on a named capability input",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.iac(
                        "sandbox.tf",
                        'resource "google_storage_bucket" "cache" {\n'
                        "  count = var.enable_object_cache ? 1 : 0\n"
                        '  name  = "cache"\n'
                        "}\n",
                    ),
                ),
                focus_path=PurePosixPath("sandbox.tf"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="hard-coded-environment-choice",
                title="Code branches on a hard-coded environment label",
                outcome=ExampleOutcome.MATCH,
                scenario="data-selection",
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'locals {\n  redis_tier = var.environment == "prod" ? "STANDARD_HA" : "BASIC"\n}\n',
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="environment-keyed-input-map",
                title="Externally supplied map selects a value without hard-coded branches",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="data-selection",
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        "locals {\n  redis_tier = var.redis_tiers_by_environment[var.environment]\n}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="module-input-derived-from-environment",
                title="Module input computed from the environment name",
                outcome=ExampleOutcome.MATCH,
                scenario="module-input",
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'module "iam" {\n'
                        '  source                             = "./iam"\n'
                        '  team_platform_owner_privilege      = var.environment == "dev"\n'
                        '  developer_secret_access_v2_enabled = var.environment == "dev"\n'
                        "}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=2,
                public=True,
            ),
            RuleExample(
                example_id="module-input-passed-from-tfvars",
                title="Module input passed through from tfvars",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="module-input",
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'module "iam" {\n'
                        '  source                             = "./iam"\n'
                        "  team_platform_owner_privilege      = var.team_platform_owner_privilege\n"
                        "  developer_secret_access_v2_enabled = var.developer_secret_access_v2_enabled\n"
                        "}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="project-id-with-environment-evidence",
                title="A Google Cloud project ID selects deployment behavior",
                outcome=ExampleOutcome.MATCH,
                scenario="ambiguous-identity",
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'provider "google" { project = var.project }\n'
                        'locals {\n  minimum_replicas = var.project == "example-billing" ? 2 : 1\n}\n',
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="business-project-value",
                title="Business project identity has no deployment evidence",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="ambiguous-identity",
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'locals {\n  queue = var.project == "analytics" ? "events" : "default"\n}\n',
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="composed-environment-membership",
                title="Composed deployment identity selects hard-coded policy",
                outcome=ExampleOutcome.MATCH,
                scenario="template-operand",
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'locals {\n  selected = !contains(["acme-dev:dev"], "${var.project}:${var.environment}")\n}\n',
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="environment-resource-name",
                title="Environment interpolation only names a resource",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="template-operand",
                files=(ExampleFile.iac("main.tf", 'locals { name = "cache-${var.environment}" }\n'),),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="catalog-derived-deployment-policy",
                title="A static deployment catalog selector derives access policy",
                outcome=ExampleOutcome.MATCH,
                scenario="catalog-comparison",
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        "locals {\n  access_count = var.project == local.catalog.prod.project ? 1 : 0\n}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="explicit-deployment-policy-inputs",
                title="Pass the access count and roles directly as typed inputs",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="catalog-comparison",
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        'resource "google_project_iam_member" "query_runner" {\n'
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
                        "}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    def __init__(
        self,
        *,
        session: TerraformSession = _EMPTY_SESSION,  # sarj-noqa: SARJ468 -- The rule registry requires no-argument construction.
    ) -> None:
        self.session = session
        self._module_project_inputs: dict[Path, _ProjectInputs] = {}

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
        project_inputs = self._project_inputs(path, root)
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
            if _CONTAINS in attr.value or any(operator in attr.value for operator in _COMPARISONS)
            if (use := _environment_use(attr.value, project_inputs=project_inputs)) is not None
        ]
        return sorted(diags, key=lambda d: (d.line, d.col))

    def _project_inputs(self, path: Path, root: Block) -> _ProjectInputs:
        if self.session is _EMPTY_SESSION or not is_terraform(path):
            return _google_project_inputs(root.blocks)
        if self.session.has_overrides(path):
            return frozenset()
        if path.parent not in self._module_project_inputs:
            self._module_project_inputs[path.parent] = _google_project_inputs(self.session.blocks(path))
        return self._module_project_inputs[path.parent]


def _google_project_inputs(blocks: tuple[Block, ...]) -> _ProjectInputs:
    return frozenset(
        reference
        for block in blocks
        if _owns_google_project_field(block)
        for attribute in block.attributes
        if attribute.name in {"project", "project_id"}
        if (reference := _static_traversal(tokens(attribute.value))) is not None
    )


def _owns_google_project_field(block: Block) -> bool:
    if not block.labels:
        return False
    if block.type == "provider":
        return block.labels[0] in {"google", "google-beta"}
    return block.type in {"resource", "data"} and block.labels[0].startswith("google_")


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
        or (kind is _AssertionBlockKind.ASSERT and parent is _AssertionBlockKind.CHECK)
    )


def _environment_use(value: str, *, project_inputs: _ProjectInputs = frozenset()) -> _Use | None:
    toks = tokens(value)
    advisory: _Use | None = None
    for index, tok in enumerate(toks):
        if tok in _COMPARISONS:
            use = _comparison(toks, index)
            if use is None and project_inputs:
                use = _project_comparison(toks, index, project_inputs)
        elif tok == _CONTAINS and index + 1 < len(toks) and toks[index + 1] == "(":
            use = _call(toks, index, project_inputs)
        else:
            continue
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
    operand = _peel(operand)
    while (
        len(operand) >= _GROUP_TOKENS + 1
        and operand[0] in _NORMALIZERS
        and operand[1] == "("
        and _matching_close(operand, 1) == len(operand) - 1
    ):
        operand = _peel(operand[2:-1])
    if not operand:
        return None
    parts = operand[0].split(".")
    if parts[0] not in {"var", "local"} or not all(_REFERENCE_PART_RE.fullmatch(part) for part in parts):
        return None
    index = 1
    while index < len(operand):
        match operand[index : index + 3]:
            case ["[", encoded_key, "]"]:
                key = literal_string(encoded_key)
                if key is None:
                    return None
                parts.append(key)
                index += 3
            case [".", tail, *_]:
                tail_parts = tail.split(".")
                if not all(_REFERENCE_PART_RE.fullmatch(part) for part in tail_parts):
                    return None
                parts.extend(tail_parts)
                index += 2
            case _:
                return None
    return tuple(parts) if len(parts) > 1 else None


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


def _project_comparison(toks: tuple[str, ...], index: int, project_inputs: _ProjectInputs) -> _Use | None:
    left = _operand(toks, index, direction=-1)
    right = _operand(toks, index, direction=1)
    for operand, other in ((left, right), (right, left)):
        literal = _single_token(other)
        if literal is None or not _is_project_id_literal(literal):
            continue
        reference = _static_traversal(operand)
        if reference is not None and reference in project_inputs:
            return _Use(".".join(reference), f"{' '.join(left)} {toks[index]} {' '.join(right)}")
    return None


def _is_project_id_literal(token: str) -> bool:
    value = literal_string(token)
    return value is not None and _GOOGLE_PROJECT_ID.fullmatch(value.lower()) is not None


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
    if index + 2 < len(toks) and toks[index + 1] in _NORMALIZERS and toks[index + 2] == "(":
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


def _call(toks: tuple[str, ...], index: int, project_inputs: _ProjectInputs) -> _Use | None:
    args = _call_arguments(toks, index + 1)
    if len(args) != _CONTAINS_ARGS:
        return None
    items = list(_peel(args[0]))
    literal_list = _is_literal_list(items) and not any("%{" in item.replace("%%{", "") for item in items)
    literal = next((item for item in items if _literal_names_environment(item)), None) if literal_list else None
    needle = _single_identity(args[1], literal=literal)
    if needle is None and literal_list:
        needle = _project_needle(args[1], items, project_inputs)
    haystack = _single_token(args[0])
    if (
        needle is None
        or (haystack is not None and haystack.startswith("var."))
        or (needle.startswith('"') and not literal_list)
    ):
        return None
    listing = "[...]" if _is_literal_list(args[0]) else "..."
    return _Use(needle, f"contains({listing}, {needle})")


def _project_needle(operand: Sequence[str], items: list[str], project_inputs: _ProjectInputs) -> str | None:
    if not project_inputs:
        return None
    reference = _static_traversal(operand)
    if reference is None or reference not in project_inputs:
        return None
    return ".".join(reference) if any(_is_project_id_literal(item) for item in items) else None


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
        and peeled[0] in _NORMALIZERS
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


def _is_literal_list(arg: list[str]) -> bool:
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
            and operand[0] in _NORMALIZERS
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
    if function not in _NORMALIZERS:
        return None
    return _single_identity(argument, literal=literal)


def _generated_header(source: str) -> bool:
    header = "\n".join(
        line for line in header_comment_lines(source) if line.lstrip().startswith(("#", "//", "/*", "*"))
    )
    return _GENERATED_RE.search(header) is not None
