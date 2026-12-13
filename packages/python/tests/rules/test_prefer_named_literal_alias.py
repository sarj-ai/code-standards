from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_named_literal_alias import PreferNamedLiteralAlias


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


_TRANSFER_LITERAL = 'Literal["domestic", "internal"]'
_CARD_LITERAL = 'Literal["charge", "debit", "prepaid"]'


def _lines(source: str, path: Path) -> list[int]:
    return sorted(item.line for item in PreferNamedLiteralAlias().check(path, source))


def test_documented_examples() -> None:
    verify_native_rule(PreferNamedLiteralAlias, analyze)


@pytest.mark.parametrize(
    ("source", "second", "first_line"),
    [
        ('from typing import Literal\ndef f() -> Literal["a", "b"] | None: ...\n', 'Literal["b", "a"]', 2),
        ('import typing\ndef f(x: list[typing.Literal["a", "b"]]) -> None: ...\n', 'typing.Literal["a", "b"]', 2),
        ("from typing_extensions import Literal as L\nasync def f(*args: L[-1, 2]) -> None: ...\n", "L[2, -1]", 2),
        ('from typing import Literal\nstatus: Literal["played", "skipped"]\n', 'Literal["played", "skipped"]', 2),
        (
            'from typing import Literal, Optional\nclass Event:\n    status: Optional[Literal["played", "skipped"]]\n',
            'Literal["played", "skipped"]',
            3,
        ),
        (
            "from typing_extensions import Literal\ndef f(x: \"Literal['a', 'b']\") -> None: ...\n",
            'Literal["a", "b"]',
            2,
        ),
        (
            "from typing import Literal, Optional\ndef f(x: Optional[\"Literal['a', 'b']\"]) -> None: ...\n",
            'Literal["a", "b"]',
            2,
        ),
    ],
    ids=["nullable-return", "nested-parameter", "aliased-import-vararg", "variable", "field", "quoted", "nested-quote"],
)
def test_reports_only_repeated_inline_literals(tmp_path: Path, source: str, second: str, first_line: int) -> None:
    path = tmp_path / "case.py"
    assert _lines(source, path) == []
    assert _lines(f"{source}other: {second}\n", path) == [first_line, first_line + 1]


@pytest.mark.parametrize(
    "source",
    [
        'from typing import Literal\ntype Kind = Literal["a", "b"]\ndef f(kind: Kind) -> None: ...\n',
        'from typing import Literal\nclass Event:\n    event: Literal["played"] = "played"\n',
        'from typing import Literal, cast\nvalue = cast(Literal["a", "b"], "a")\n',
        'from typing import Literal\nKind = Literal["a", "b"]\n',
        'from somewhere import Literal\ndef f(x: Literal["a", "b"]) -> None: ...\n',
        'from typing import Literal\ndef f(x: "Literal[") -> None: ...\n',
        'from typing import Literal\ndef f(x: Literal["Literal[1, 2]"]) -> None: ...\n',
        'from typing import Annotated, Literal\ndef f(x: Annotated[str, "Literal[1, 2]"]) -> None: ...\n',
        (
            "from typing import Literal\n"
            'def route_field(name: Literal["is_default", "transfer_to", "transfer_cases"]) -> object: ...\n'
        ),
        (
            'from typing import Literal\ndef f(x: Literal["a", "b"]) -> None: ...  '
            "# sarj-noqa: SARJ586 -- Wire contract mirrors an external schema.\n"
        ),
    ],
    ids=[
        "type-alias",
        "single-member-tag",
        "runtime-cast",
        "assigned-alias",
        "foreign-literal",
        "invalid-quote",
        "literal-string",
        "metadata-string",
        "one-use-route-field",
        "suppressed",
    ],
)
def test_accepts_named_or_single_member_literal(tmp_path: Path, source: str) -> None:
    assert _lines(source, tmp_path / "case.py") == []


def _write(root: Path, files: dict[str, str]) -> list[Path]:
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return paths


def _distribution(root: Path, files: dict[str, str]) -> list[Diagnostic]:
    _write(root, {"pyproject.toml": '[project]\nname = "example"\n'})
    return analyze(
        [PreferNamedLiteralAlias.id], [path for path in _write(root, files) if path.suffix in {".py", ".pyi"}]
    )


@pytest.mark.parametrize(
    ("canonical", "duplicate", "members"),
    [
        ("CardKind", "CardKindName", '"charge", "debit", "prepaid"'),
        ("MtdTenor", "MurabahaTenor", '"ONE_WEEK", "ONE_MONTH", "THREE_MONTHS", "SIX_MONTHS"'),
        ("TransferType", "TransferType", '"domestic", "internal"'),
    ],
)
def test_reports_duplicate_alias_once(tmp_path: Path, canonical: str, duplicate: str, members: str) -> None:
    items = _distribution(
        tmp_path,
        {
            "src/app/models.py": f"from typing import Literal\n{canonical} = Literal[{members}]\n",
            "src/app/settings.py": (
                f"from typing_extensions import Literal, TypeAlias\n{duplicate}: TypeAlias = Literal[{members}]\n"
            ),
        },
    )
    [item] = items
    assert item.path.name == "settings.py"
    assert item.severity is Severity.WARNING
    assert f"`{canonical}` from `app.models`" in item.message


def test_inline_literal_suggests_the_existing_alias(tmp_path: Path) -> None:
    [item] = _distribution(
        tmp_path,
        {
            "src/app/models.py": f"from typing import Literal\ntype TransferType = {_TRANSFER_LITERAL}\n",
            "src/app/agent.py": 'from typing import Literal\ndef transfer(kind: Literal["internal", "domestic"]): ...\n',
        },
    )
    assert "Reuse the existing Literal alias `TransferType` from `app.models`" in item.message


def test_inline_literal_does_not_import_another_tests_alias(tmp_path: Path) -> None:
    assert (
        _distribution(
            tmp_path,
            {
                "tests/test_caller_turn.py": 'from typing import Literal\ntype _ChatRole = Literal["assistant", "user"]\n',
                "tests/test_reply.py": (
                    'from typing import Literal\ndef check_reply(role: Literal["assistant", "user"]): ...\n'
                ),
            },
        )
        == []
    )


@pytest.mark.parametrize("declaration", ["type CallerGender = {literal}", "def report(caller: {literal}): ..."])
def test_equal_enum_values_do_not_establish_literal_reuse(tmp_path: Path, declaration: str) -> None:
    literal = 'Literal["male", "female"]'
    items = _distribution(
        tmp_path,
        {
            "src/app/message.py": "from typing import Literal\n" + declaration.format(literal=literal),
            "src/app/gender.py": (
                'from enum import StrEnum\nclass Gender(StrEnum):\n    MALE = "male"\n    FEMALE = "female"\n'
            ),
        },
    )
    assert items == []


@pytest.mark.parametrize(
    "neighbor",
    [
        'from typing import Literal\ntype Outcome = Literal["error", "success"]\n',
        (
            'from enum import StrEnum\nclass Transfer(StrEnum):\n    DOMESTIC = "domestic"\n    INTERNAL = "internal"\n'
            '    INTERNATIONAL = "international"\n'
        ),
        (
            'from enum import Enum\nclass Transfer(Enum):\n    DOMESTIC = "domestic"\n    INTERNAL = "internal"\n'
            "    OTHER = 1\n"
        ),
        (
            'from enum import StrEnum, auto\nclass Transfer(StrEnum):\n    DOMESTIC = "domestic"\n    INTERNAL = "internal"\n'
            "    UNKNOWN = auto()\n"
        ),
        f"# @generated\nfrom typing import Literal\ntype TransferType = {_TRANSFER_LITERAL}\n",
        f"from typing import Literal\ntype TransferType = {_TRANSFER_LITERAL}\nTransferType = str\n",
        "from .models import TransferType as TransferType\n",
        'from .models import TransferType\nfrom typing import Literal\ntype Transfer = Literal[TransferType, "internal"]\n',
    ],
    ids=[
        "different-values",
        "enum-superset",
        "mixed-enum",
        "computed-enum",
        "generated",
        "rebound",
        "reexport",
        "composite",
    ],
)
def test_does_not_suggest_unproven_declarations(tmp_path: Path, neighbor: str) -> None:
    assert (
        _distribution(
            tmp_path,
            {
                "src/app/models.py": f"from typing import Literal\ntype TransferType = {_TRANSFER_LITERAL}\n",
                "src/app/neighbor.py": neighbor,
            },
        )
        == []
    )


def test_abstains_on_unrelated_small_aliases(tmp_path: Path) -> None:
    assert (
        _distribution(
            tmp_path,
            {
                "src/app/models.py": 'from typing import Literal\ntype Outcome = Literal["error", "success"]\n',
                "src/app/settings.py": 'from typing import Literal\ntype Result = Literal["success", "error"]\n',
            },
        )
        == []
    )


def test_accepts_an_alias_in_the_modules_own_stub(tmp_path: Path) -> None:
    alias = f"from typing import Literal\ntype CardKind = {_CARD_LITERAL}\n"
    assert _distribution(tmp_path, {"src/app/cards.py": alias, "src/app/cards.pyi": alias}) == []


def test_ambiguous_aliases_do_not_prove_inline_reuse(tmp_path: Path) -> None:
    items = _distribution(
        tmp_path,
        {
            "src/app/cards.py": f"from typing import Literal\ntype CardKind = {_CARD_LITERAL}\n",
            "src/app/config.py": f"from typing import Literal\ntype CardKindName = {_CARD_LITERAL}\n",
            "src/app/names.py": f"from typing import Literal\ntype CardName = {_CARD_LITERAL}\n",
            "src/app/wire.py": f"from typing import Literal\ncard: {_CARD_LITERAL}\n",
        },
    )
    assert items == []


def test_ambiguous_enums_do_not_match_an_alias(tmp_path: Path) -> None:
    enum_body = 'from enum import Enum\nclass Transfer(Enum):\n    DOMESTIC = "domestic"\n    INTERNAL = "internal"\n'
    assert (
        _distribution(
            tmp_path,
            {
                "src/app/first.py": enum_body,
                "src/app/second.py": enum_body,
                "src/app/types.py": f"from typing import Literal\ntype TransferType = {_TRANSFER_LITERAL}\n",
            },
        )
        == []
    )


@pytest.mark.parametrize(("via_bridge", "jobs"), [(False, 1), (True, 2)], ids=["direct", "transitive-parallel"])
def test_cross_distribution_alias_follows_dependency_direction(tmp_path: Path, *, via_bridge: bool, jobs: int) -> None:
    (tmp_path / ".git").mkdir()
    target = "bridge" if via_bridge else "Common_Domains[types]>=1"
    module = f"from typing import Literal\ntype TransferType = {_TRANSFER_LITERAL}\n"
    paths = _write(
        tmp_path,
        {
            "app/pyproject.toml": f'[project]\nname = "app"\ndependencies = ["{target}"]\n',
            "bridge/pyproject.toml": '[project]\nname = "bridge"\ndependencies = ["common-domains"]\n',
            "common/pyproject.toml": '[project]\nname = "common-domains"\n',
            "app/src/service/domain.py": module,
            "common/src/shared/domain.py": module,
        },
    )
    [item] = analyze([PreferNamedLiteralAlias.id], paths[-2:], jobs=jobs)
    assert item.path == paths[-2]
    assert item.severity is Severity.WARNING
    assert "repeats `TransferType` from `shared.domain`" in item.message


def test_inline_transfer_type_finds_alias_in_a_workspace_without_git(tmp_path: Path) -> None:
    paths = _write(
        tmp_path,
        {
            "pyproject.toml": '[tool.uv.workspace]\nmembers = ["packages/*"]\n',
            "packages/voice/pyproject.toml": '[project]\nname = "voice"\ndependencies = ["common"]\n',
            "packages/common/pyproject.toml": '[project]\nname = "common"\n',
            "packages/common/src/common/transfers.py": (
                f"from typing import Literal\ntype TransferType = {_TRANSFER_LITERAL}\n"
            ),
            "packages/voice/src/voice/agent.py": (
                "from typing import Annotated, Literal\n"
                'def identify(beneficiary_type: Annotated[Literal["internal", "domestic"], "bank"]): ...\n'
            ),
        },
    )
    [item] = analyze([PreferNamedLiteralAlias.id], paths[-1:])
    assert "Reuse the existing Literal alias `TransferType` from `common.transfers`" in item.message


def test_mirrors_a_public_enum_in_a_declared_dependency(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    paths = _write(
        tmp_path,
        {
            "common/pyproject.toml": '[project]\nname = "common"\n',
            "app/pyproject.toml": '[project]\nname = "app"\ndependencies = ["common"]\n',
            "common/src/shared/transfers.py": (
                'from enum import StrEnum\nclass TransferType(StrEnum):\n    DOMESTIC = "domestic"\n    INTERNAL = "internal"\n'
            ),
            "app/src/app/worker.py": f"from typing import Literal\ntype TransferType = {_TRANSFER_LITERAL}\n",
        },
    )
    [item] = analyze([PreferNamedLiteralAlias.id], paths[-2:])
    assert "mirrors `TransferType` from `shared.transfers`" in item.message


@pytest.mark.parametrize(
    ("app_dependencies", "common_dependencies", "canonical_module"),
    [
        ("", "", "common/transfers.py"),
        ("", 'dependencies = ["app"]', "common/transfers.py"),
        ('[project.optional-dependencies]\ntypes = ["common"]', "", "common/transfers.py"),
        ("dependencies = [\"common; sys_platform == 'win32'\"]", "", "common/transfers.py"),
        ('dependencies = ["common"]', 'dependencies = ["app"]', "common/transfers.py"),
        ('dependencies = ["common"]', "", "common/_transfers.py"),
        ('dependencies = ["common"]', "", "tests/transfers.py"),
    ],
    ids=["unrelated", "reverse", "optional", "conditional", "cycle", "private", "test-source"],
)
def test_cross_distribution_inline_requires_a_public_dependency(
    tmp_path: Path, app_dependencies: str, common_dependencies: str, canonical_module: str
) -> None:
    (tmp_path / ".git").mkdir()
    paths = _write(
        tmp_path,
        {
            "common/pyproject.toml": f'[project]\nname = "common"\n{common_dependencies}\n',
            "app/pyproject.toml": f'[project]\nname = "app"\n{app_dependencies}\n',
            f"common/src/{canonical_module}": f"from typing import Literal\ntype TransferType = {_TRANSFER_LITERAL}\n",
            "app/src/app/worker.py": f"from typing import Literal\nvalue: {_TRANSFER_LITERAL}\n",
        },
    )
    assert analyze([PreferNamedLiteralAlias.id], paths[-2:]) == []


def test_http_verbs_do_not_link_unrelated_protocol_domains(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    paths = _write(
        tmp_path,
        {
            "common/pyproject.toml": '[project]\nname = "common"\n',
            "app/pyproject.toml": '[project]\nname = "app"\ndependencies = ["common"]\n',
            "common/src/shared/oauth.py": (
                'from enum import StrEnum\nclass TokenMethod(StrEnum):\n    GET = "GET"\n    POST = "POST"\n'
            ),
            "app/src/app/report.py": 'from typing import Literal\nmethod: Literal["GET", "POST"]\n',
        },
    )
    assert analyze([PreferNamedLiteralAlias.id], paths[-2:]) == []


def test_excludes_nested_setup_distribution(tmp_path: Path) -> None:
    alias = f"from typing import Literal\ntype CardKind = {_CARD_LITERAL}\n"
    assert (
        _distribution(
            tmp_path,
            {
                "src/app/cards.py": alias,
                "legacy/setup.cfg": "[metadata]\nname = legacy\n",
                "legacy/cards.py": alias,
            },
        )
        == []
    )


def test_suppresses_a_duplicate_alias(tmp_path: Path) -> None:
    assert (
        _distribution(
            tmp_path,
            {
                "src/app/cards.py": f"from typing import Literal\ntype CardKind = {_CARD_LITERAL}\n",
                "src/app/config.py": (
                    f"from typing import Literal\ntype CardKindName = {_CARD_LITERAL}  "
                    "# sarj-noqa: SARJ586 -- Wire contract mirrors an external schema.\n"
                ),
            },
        )
        == []
    )


def test_inline_domain_repeated_in_another_module_is_an_error(tmp_path: Path) -> None:
    items = _distribution(
        tmp_path,
        {
            "src/app/verification.py": (
                "from typing import Literal\n"
                "class Evidence:\n"
                '    completion_status: Literal["complete", "partial"] | None = None\n'
            ),
            "src/app/latency.py": (
                'from typing import Literal\ndef read(status: list[Literal["partial", "complete"]]) -> None: ...\n'
            ),
            "src/app/other.py": 'from typing import Literal\ndef once(kind: Literal["a", "b"]) -> None: ...\n',
            "tests/test_latency.py": 'from typing import Literal\ndef stub(kind: Literal["a", "b"]) -> None: ...\n',
        },
    )
    assert sorted((item.path.name, item.line, item.severity) for item in items) == [
        ("latency.py", 2, Severity.ERROR),
        ("verification.py", 3, Severity.ERROR),
    ]


_REGIONS = 'from typing import Literal\ntype PayoutRegion = Literal["eu-west", "us-east"]\n'
_SETTINGS = "from app.regions import PayoutRegion\n\n\nclass PayoutSettings:\n    region: PayoutRegion\n"


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (
            {
                "src/app/regions.py": _REGIONS,
                "src/app/signer.py": "from typing import Literal\n\nfrom app.regions import PayoutRegion\n\n"
                'type SignerRegion = Literal["us-east", "eu-west"]\n',
            },
            "repeats `PayoutRegion` from `app.regions`",
        ),
        (
            {
                "src/app/regions.py": _REGIONS,
                "src/app/settings.py": _SETTINGS,
                "src/app/signer.py": "from typing import Literal\n\nfrom app.settings import PayoutSettings\n\n"
                'type SignerRegion = Literal["us-east", "eu-west"]\n',
            },
            "repeats `PayoutRegion` from `app.regions`",
        ),
        (
            {
                "src/app/messages.py": "from enum import StrEnum\n\n\nclass JobKind(StrEnum):\n"
                '    RUN_IMPORT = "run_import"\n    RUN_EXPORT = "run_export"\n',
                "src/app/results.py": "from typing import Literal\n\nfrom app.messages import JobKind\n\n"
                'type ResultKind = Literal["run_export", "run_import"]\n',
            },
            "mirrors `JobKind` from `app.messages`",
        ),
        (
            {
                "src/app/rules.py": "from typing import Literal\n\nfrom pydantic import BaseModel\n\n\n"
                'class ReplyRule(BaseModel):\n    match_mode: Literal["whole", "contains"] = "whole"\n',
                "src/app/engine.py": "from typing import Literal\n\nfrom app.rules import ReplyRule\n\n"
                'type MatchMode = Literal["whole", "contains"]\n',
            },
            "repeats the Literal of `ReplyRule.match_mode` from `app.rules`",
        ),
    ],
    ids=["imported-module-alias", "reexported-alias", "imported-enum", "imported-model-field"],
)
def test_reports_a_small_alias_copied_from_an_imported_domain(
    tmp_path: Path, files: dict[str, str], expected: str
) -> None:
    [item] = [item for item in _distribution(tmp_path, files) if item.severity is Severity.WARNING]
    assert item.path.name in {"signer.py", "results.py", "engine.py"}
    assert item.severity is Severity.WARNING
    assert expected in item.message


@pytest.mark.parametrize(
    "copy",
    [
        "from app.regions import PayoutRegion\n\ntype SignerRegion = PayoutRegion\n",
        'from typing import Literal\n\nfrom app.regions import PayoutRegion\n\ntype SignerRegion = Literal["eu-west"]\n',
        (
            "from typing import Literal\n\nfrom app.regions import PayoutRegion\n\n"
            'type SignerRegion = Literal["eu-west", "us-east", "ap-south"]\n'
        ),
        'from typing import Literal\n\nfrom app.other import Unrelated\n\ntype SignerRegion = Literal["us-east", "eu-west"]\n',
    ],
    ids=["reuses-alias", "subset", "superset", "no-import-edge"],
)
def test_accepts_reuse_and_unrelated_small_aliases(tmp_path: Path, copy: str) -> None:
    files = {
        "src/app/regions.py": _REGIONS,
        "src/app/other.py": "class Unrelated:\n    pass\n",
        "src/app/signer.py": copy,
    }
    assert _distribution(tmp_path, files) == []


def test_reports_an_alias_copied_from_a_dependency_model_field(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    paths = _write(
        tmp_path,
        {
            "common/pyproject.toml": '[project]\nname = "common"\n',
            "app/pyproject.toml": '[project]\nname = "app"\ndependencies = ["common"]\n',
            "common/src/shared/rules.py": "from typing import Literal\n\nfrom pydantic import BaseModel\n\n\n"
            'class ReplyRule(BaseModel):\n    match_mode: Literal["whole", "contains"] = "whole"\n',
            "app/src/app/engine.py": "from typing import Literal\n\nfrom shared.rules import ReplyRule\n\n"
            'type MatchMode = Literal["whole", "contains"]\n',
        },
    )
    [item] = analyze([PreferNamedLiteralAlias.id], paths[-2:])
    assert "`ReplyRule.match_mode` from `shared.rules`" in item.message
