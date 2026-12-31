from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import literal_string, object_members, strip_outer_parentheses, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import balanced_blocks
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_EMPTY_SESSION = TerraformSession({})
_CONSTRAINT = re.compile(r"(~>|!=|>=|<=|=|>|<)?\s*(\d+(?:\.\d+){0,2})")
_PROVIDER_REFERENCE = re.compile(r"([a-z][a-z0-9_-]*)(?:\.[a-z0-9_-]+)?")
_REGISTRY_PREFIX = "registry.terraform.io/"


@dataclass(frozen=True, order=True, slots=True)
class _Version:
    major: int
    minor: int
    patch: int

    def successor(self) -> _Version:
        return _Version(self.major, self.minor, self.patch + 1)


@dataclass(frozen=True, order=True, slots=True)
class _Floor:
    version: _Version
    product: str
    feature: str


@dataclass(frozen=True, slots=True)
class _FeatureFloors:
    terraform: _Floor | None
    providers: Mapping[str, _Floor]


_EPHEMERAL_BLOCK = _Floor(_Version(1, 10, 0), "Terraform", "ephemeral blocks")
_WRITE_ONLY_ARGUMENT = _Floor(_Version(1, 11, 0), "Terraform", "write-only arguments")
_KUBERNETES_SECRET = _Floor(_Version(2, 36, 0), "hashicorp/kubernetes", "write-only Secret fields")
_SECRET_VALUES = ("data_wo", "binary_data_wo")
_WRITE_ONLY_SOURCE = "hashicorp/google"
_WRITE_ONLY_ARGUMENTS: Final[Mapping[str, str]] = {"google_secret_manager_secret_version": "secret_data_wo"}
_EPHEMERAL_FLOORS: Final[Mapping[str, _Floor]] = {
    "random_password": _Floor(_Version(3, 7, 0), "hashicorp/random", 'ephemeral "random_password"'),
    "random_bytes": _Floor(_Version(3, 9, 0), "hashicorp/random", 'ephemeral "random_bytes"'),
}
_FEATURE_MODULE = (
    "terraform {{\n"
    '  required_version = "{terraform}"\n'
    "  required_providers {{\n"
    '    random = {{\n      source  = "hashicorp/random"\n      version = "{random}"\n    }}\n'
    "  }}\n"
    "}}\n"
    'ephemeral "random_bytes" "key" {{\n  length = 32\n}}\n'
)


@final
class RequireBoundedTerraformVersion(Rule):
    id = "require-bounded-terraform-version"
    code = "SARJ249"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Bound root required_version and required_providers version constraints above as well as below.",
        rationale=(
            "A floor-only version constraint such as >= 1.9 or >= 5.0 accepts every future major release, so the "
            "Terraform binary or provider schema that plans and applies can drift silently beyond what the repository "
            "tested. A floor below the release that introduced a feature the module uses lets terraform init select a "
            "release that then rejects the configuration."
        ),
        remediation=(
            "Pin the series with a pessimistic constraint or explicit upper bound, for example required_version = "
            '"~> 1.16" and version = "~> 5.0" (or ">= 5.0, < 6.0"), and raise floors to the release that introduced '
            'the features the module uses, for example "~> 1.11" for write-only arguments.'
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Upper bounds on required_version are checked only in root modules: a module directory whose terraform block declares a backend or cloud block.",
            "required_providers version constraints are checked in every .tf module.",
            "A literal version constraint whose every part is >= or > is reported; ~>, =, exact versions and < upper bounds are accepted.",
            'In every module, required_version must exclude Terraform before 1.10 when a .tf file declares an ephemeral block and before 1.11 when it sets google_secret_manager_secret_version.secret_data_wo; a hashicorp/random constraint must exclude releases before 3.7 for ephemeral "random_password" and 3.9 for ephemeral "random_bytes".',
            "For kubernetes_secret and kubernetes_secret_v1, data_wo, binary_data_wo and their revision fields require hashicorp/kubernetes 2.36.0 or later, and non-null data_wo or binary_data_wo requires Terraform 1.11.0 or later. The Terraform 1.11 check skips literal null values (including parenthesized null) and does not evaluate expressions.",
            "Feature floors skip modules with override files, provider arguments that are not a provider reference, unsatisfiable constraints, prerelease versions and single-segment ~> constraints.",
        ),
        examples={
            "floor-only": RuleExample(
                title="A floor accepts every future release",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": 'terraform {\n  required_version = ">= 1.9"\n  backend "gcs" {}\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "pessimistic": RuleExample(
                title="A pessimistic constraint pins the series",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'terraform {\n  required_version = "~> 1.16"\n  backend "gcs" {}\n}\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "floor-only-provider": RuleExample(
                scenario="required-providers",
                title="A floor-only provider version accepts every future major release",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": (
                        "terraform {\n"
                        "  required_providers {\n"
                        '    google = {\n      source  = "hashicorp/google"\n      version = ">= 6.0"\n    }\n'
                        "  }\n"
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "bounded-provider": RuleExample(
                scenario="required-providers",
                title="Bound provider versions with ~> or an upper < constraint",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": (
                        "terraform {\n"
                        "  required_providers {\n"
                        '    google = {\n      source  = "hashicorp/google"\n      version = "~> 6.0"\n    }\n'
                        "  }\n"
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "below-feature-floor": RuleExample(
                scenario="feature-floors",
                title="A floor below the release that added a used feature admits releases that reject it",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _FEATURE_MODULE.format(terraform=">= 1.9", random="~> 3.7")},
                focus_path="main.tf",
                expected_count=2,
                public=True,
            ),
            "at-feature-floor": RuleExample(
                scenario="feature-floors",
                title="Floors at the releases that added the used features",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _FEATURE_MODULE.format(terraform="~> 1.10", random="~> 3.9")},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, session: TerraformSession = _EMPTY_SESSION) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or ("required_version" not in source and "required_providers" not in source):
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        module = self.session.blocks(path) or top
        is_root = any(
            block.type == "terraform" and any(child.type in {"backend", "cloud"} for child in block.blocks)
            for block in module
        )
        floors = _FeatureFloors(None, {}) if self.session.has_overrides(path) else _feature_floors(module)
        findings = [
            *_required_version_findings(path, top, self.code, is_root=is_root, floor=floors.terraform),
            *(
                diagnostic
                for attribute in _required_provider_attributes(top)
                if (diagnostic := _required_provider_finding(path, attribute, self.code, floors.providers)) is not None
            ),
        ]
        return sorted(findings, key=lambda diagnostic: (diagnostic.line, diagnostic.col))


def _is_floor_only(constraint: str) -> bool:
    parts = [stripped for part in constraint.split(",") if (stripped := part.strip())]
    return bool(parts) and all(part.startswith(">") for part in parts)


def _below_floor(constraint: str, floor: _Floor | None) -> bool:
    return floor is not None and (minimum := _minimum_admitted(constraint)) is not None and minimum < floor.version


def _floor_message(subject: str, floor: _Floor) -> str:
    version = floor.version
    return (
        f"{subject} admits {floor.product} releases before {version.major}.{version.minor}.{version.patch}, "
        f'which do not support {floor.feature}; raise the floor, for example "~> {version.major}.{version.minor}"'
    )


def _required_version_findings(
    path: Path, top: tuple[Block, ...], code: str, *, is_root: bool, floor: _Floor | None
) -> Iterator[Diagnostic]:
    for block in top:
        if (
            block.type != "terraform"
            or (version := block.attribute("required_version")) is None
            or (constraint := literal_string(version.value.strip())) is None
        ):
            continue
        subject = f'required_version = "{constraint}"'
        if _below_floor(constraint, floor) and floor is not None:
            message = _floor_message(subject, floor)
        elif is_root and _is_floor_only(constraint):
            message = f'{subject} has no upper bound; pin the series the repository uses, for example "~> 1.16"'
        else:
            continue
        yield Diagnostic(path, version.line, version.col, code, message, severity=DefaultLevel.ERROR)


def _required_provider_attributes(blocks: tuple[Block, ...]) -> Iterator[Attribute]:
    for block in blocks:
        if block.type == "terraform":
            for child in block.blocks:
                if child.type == "required_providers":
                    yield from child.attributes


def _required_provider_finding(
    path: Path, attribute: Attribute, code: str, floors: Mapping[str, _Floor]
) -> Diagnostic | None:
    members = _provider_members(attribute)
    if (constraint := _provider_version_constraint(members)) is None:
        return None
    subject = f'required_providers.{attribute.name} version = "{constraint}"'
    source = _provider_source(attribute.name, members)
    floor = floors.get(source) if source is not None else None
    if _below_floor(constraint, floor) and floor is not None:
        message = _floor_message(subject, floor)
    elif _is_floor_only(constraint):
        message = f'{subject} has no upper bound; pin with "~>" or add an upper bound such as "< N.0"'
    else:
        return None
    return Diagnostic(path, attribute.line, attribute.col, code, message, severity=DefaultLevel.ERROR)


def _provider_members(attribute: Attribute) -> dict[str, tuple[str, ...]] | None:
    try:
        parts = strip_outer_parentheses(tokens(attribute.value))
    except ValueError:
        return None
    return {"version": parts} if len(parts) == 1 else object_members(parts)


def _provider_version_constraint(members: Mapping[str, tuple[str, ...]] | None) -> str | None:
    if members is None or "version" not in members:
        return None
    version_tokens = members["version"]
    return literal_string(version_tokens[0]) if len(version_tokens) == 1 else None


def _provider_source(name: str, members: Mapping[str, tuple[str, ...]] | None) -> str | None:
    if members is None or "source" not in members:
        return f"hashicorp/{name}"
    source_tokens = members["source"]
    source = literal_string(source_tokens[0]) if len(source_tokens) == 1 else None
    return source.lower().removeprefix(_REGISTRY_PREFIX) if source is not None else None


def _feature_floors(module: tuple[Block, ...]) -> _FeatureFloors:
    sources = {
        attribute.name: _provider_source(attribute.name, _provider_members(attribute))
        for attribute in _required_provider_attributes(module)
    }
    terraform: list[_Floor] = []
    providers: dict[str, _Floor] = {}
    for block in module:
        if block.type not in {"ephemeral", "resource"} or not block.labels:
            continue
        source = _block_provider(block, sources)
        floor = _provider_feature_floor(block)
        if floor is not None and source == floor.product:
            providers[floor.product] = max(providers.get(floor.product, floor), floor)
        if block.type == "ephemeral":
            terraform.append(_EPHEMERAL_BLOCK)
        elif _uses_write_only_value(block, source, floor):
            terraform.append(_WRITE_ONLY_ARGUMENT)
    return _FeatureFloors(max(terraform, default=None), providers)


def _provider_feature_floor(block: Block) -> _Floor | None:
    kind = block.labels[0]
    if block.type == "ephemeral":
        return _EPHEMERAL_FLOORS.get(kind)
    if (
        kind in {"kubernetes_secret", "kubernetes_secret_v1"}
        and block.attribute(*_SECRET_VALUES, "data_wo_revision", "binary_data_wo_revision") is not None
    ):
        return _KUBERNETES_SECRET
    return None


def _uses_write_only_value(block: Block, source: str | None, floor: _Floor | None) -> bool:
    if source == _KUBERNETES_SECRET.product and floor == _KUBERNETES_SECRET:
        return any(
            attr.name in _SECRET_VALUES and strip_outer_parentheses(tokens(attr.value)) != ("null",)
            for attr in block.attributes
        )
    return (
        source == _WRITE_ONLY_SOURCE
        and (argument := _WRITE_ONLY_ARGUMENTS.get(block.labels[0])) is not None
        and (value := block.attribute(argument)) is not None
        and strip_outer_parentheses(tokens(value.value)) != ("null",)
    )


def _block_provider(block: Block, sources: Mapping[str, str | None]) -> str | None:
    provider = block.attribute("provider")
    if provider is None:
        local = block.labels[0].split("_", 1)[0]
    elif (reference := _PROVIDER_REFERENCE.fullmatch(provider.value.strip())) is not None:
        local = reference[1]
    else:
        return None
    return sources.get(local, f"hashicorp/{local}")


def _minimum_admitted(constraint: str) -> _Version | None:
    lowest = _Version(0, 0, 0)
    excluded: set[_Version] = set()
    ceilings: list[_Version] = []
    strict_ceilings: list[_Version] = []
    for part in constraint.split(","):
        parsed = _CONSTRAINT.fullmatch(part.strip())
        if parsed is None:
            return None
        numbers = [int(number) for number in parsed[2].split(".")]
        version = _version(numbers)
        match parsed[1] or "=":
            case "=":
                lowest = max(lowest, version)
                ceilings.append(version)
            case ">=":
                lowest = max(lowest, version)
            case ">":
                lowest = max(lowest, version.successor())
            case "<=":
                ceilings.append(version)
            case "<":
                strict_ceilings.append(version)
            case "!=":
                excluded.add(version)
            case _ if len(numbers) == 1:
                return None
            case _:
                lowest = max(lowest, version)
                strict_ceilings.append(_version([*numbers[:-2], numbers[-2] + 1]))
    while lowest in excluded:
        lowest = lowest.successor()
    if any(lowest > ceiling for ceiling in ceilings) or any(lowest >= ceiling for ceiling in strict_ceilings):
        return None
    return lowest


def _version(numbers: Sequence[int]) -> _Version:
    padded = [*numbers, 0, 0]
    return _Version(padded[0], padded[1], padded[2])
