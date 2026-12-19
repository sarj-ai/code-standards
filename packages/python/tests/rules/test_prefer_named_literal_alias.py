from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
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


def _fix(path: Path, source: str) -> str:
    return fix_source(path, source, rule_ids=[PreferNamedLiteralAlias.id])


def test_autofix_matches_documented_example(tmp_path: Path) -> None:
    documentation = PreferNamedLiteralAlias.documentation
    assert documentation is not None
    example = documentation.examples["existing-literal-alias"]
    path = tmp_path / example.focus_path
    expected = example.fixed_files[example.focus_path]
    fixed = _fix(path, example.focus_source)
    assert fixed == expected
    assert PreferNamedLiteralAlias().check(path, fixed) == []
    assert _fix(path, fixed) == fixed
    assert fix_source(path, example.focus_source, rule_ids=[]) == example.focus_source


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            (
                'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
                'def run(mode: Literal["b", "a"]) -> Literal["a", "b"]:\n'
                '    local: Literal["a", "b"] = mode\n'
                "    return local\n"
            ),
            (
                'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
                "def run(mode: Mode) -> Mode:\n"
                "    local: Mode = mode\n"
                "    return local\n"
            ),
        ),
        (
            (
                'from typing import Annotated, Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
                'async def run(modes: list[Literal["a", "b"]], tag: Annotated[Literal["b", "a"], "meta"]) -> Literal["a", "b"] | None:\n'
                "    return modes[0] if modes else tag\n"
            ),
            (
                'from typing import Annotated, Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
                'async def run(modes: list[Mode], tag: Annotated[Mode, "meta"]) -> Mode | None:\n'
                "    return modes[0] if modes else tag\n"
            ),
        ),
        (
            (
                'from typing import Literal, TypeAlias\n\nMode: TypeAlias = Literal["a", "b"]\n\n\n'
                'def run(mode: Literal["a", "b"]) -> None:\n    pass\n'
            ),
            (
                'from typing import Literal, TypeAlias\n\nMode: TypeAlias = Literal["a", "b"]\n\n\n'
                "def run(mode: Mode) -> None:\n    pass\n"
            ),
        ),
        (
            'from typing import Literal\n\nMode = Literal["a", "b"]\n\n\ndef run(mode: Literal["a", "b"]) -> None:\n    pass\n',
            'from typing import Literal\n\nMode = Literal["a", "b"]\n\n\ndef run(mode: Mode) -> None:\n    pass\n',
        ),
        (
            'import typing\n\ntype Mode = typing.Literal["a", "b"]\n\n\ndef run(mode: typing.Literal["a", "b"]) -> None:\n    pass\n',
            'import typing\n\ntype Mode = typing.Literal["a", "b"]\n\n\ndef run(mode: Mode) -> None:\n    pass\n',
        ),
        (
            (
                "from typing_extensions import Literal as L\n\ntype Code = L[-1, 2]\n\n\n"
                "def run(first: L[2, -1], second: L[-1, 2]) -> None:\n    pass\n"
            ),
            (
                "from typing_extensions import Literal as L\n\ntype Code = L[-1, 2]\n\n\n"
                "def run(first: Code, second: Code) -> None:\n    pass\n"
            ),
        ),
        (
            (
                "from __future__ import annotations\n\nfrom typing import Literal\n\n\n"
                'def run(mode: Literal["a", "b"]) -> Literal["a", "b"]:\n'
                "    return mode\n\n\n"
                'type Mode = Literal["a", "b"]\n'
            ),
            (
                "from __future__ import annotations\n\nfrom typing import Literal\n\n\n"
                "def run(mode: Mode) -> Mode:\n"
                "    return mode\n\n\n"
                'type Mode = Literal["a", "b"]\n'
            ),
        ),
        (
            (
                'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
                'def wrap[T](value: T, mode: Literal["a", "b"]) -> T:\n'
                '    def inner(nested: Literal["b", "a"]) -> None:\n'
                "        pass\n"
                "    inner(mode)\n"
                "    return value\n"
            ),
            (
                'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
                "def wrap[T](value: T, mode: Mode) -> T:\n"
                "    def inner(nested: Mode) -> None:\n"
                "        pass\n"
                "    inner(mode)\n"
                "    return value\n"
            ),
        ),
        (
            (
                'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
                "def run(\n"
                '    label: str = "café",\n'
                "    mode: Literal[\n"
                '        "a",\n'
                '        "b",\n'
                '    ] = "a",\n'
                ') -> tuple[Literal["a", "b"], Literal["b", "a"]]:  # trailing\n'
                "    return (mode, mode)\n"
            ),
            (
                'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
                "def run(\n"
                '    label: str = "café",\n'
                '    mode: Mode = "a",\n'
                ") -> tuple[Mode, Mode]:  # trailing\n"
                "    return (mode, mode)\n"
            ),
        ),
    ],
    ids=[
        "param-return-local",
        "async-compound-annotated",
        "explicit-typealias",
        "plain-assignment-alias",
        "qualified-typing-literal",
        "non-string-aliased-literal",
        "future-annotations-forward-ref",
        "generic-fn-and-nested-fn",
        "multiline-utf8-tuple-trailing-comment",
    ],
)
def test_autofix_rewrites_safe_inline_literals(tmp_path: Path, source: str, expected: str) -> None:
    path = tmp_path / "safe.py"
    assert PreferNamedLiteralAlias().check(path, source)
    fixed = _fix(path, source)
    assert fixed == expected
    assert PreferNamedLiteralAlias().check(path, fixed) == []
    assert _fix(path, fixed) == fixed


def test_autofix_preserves_crlf_and_mixed_unfixable_findings(tmp_path: Path) -> None:
    source = (
        'from typing import Literal\r\n\r\ntype Mode = Literal["a", "b"]\r\n\r\n\r\n'
        'def run(m: Literal["a", "b"], x: Literal["x", "y"], y: Literal["x", "y"]) -> None:\r\n    pass\r\n'
    )
    expected = (
        'from typing import Literal\r\n\r\ntype Mode = Literal["a", "b"]\r\n\r\n\r\n'
        'def run(m: Mode, x: Literal["x", "y"], y: Literal["x", "y"]) -> None:\r\n    pass\r\n'
    )
    path = tmp_path / "mixed.py"
    fixed = _fix(path, source)
    assert fixed == expected
    assert len(PreferNamedLiteralAlias().check(path, fixed)) == 2
    assert _fix(path, fixed) == fixed


def test_autofix_respects_suppression_and_fixes_unsuppressed_sibling(tmp_path: Path) -> None:
    source = (
        'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
        'def keep(mode: Literal["a", "b"]) -> None: ...  # sarj-noqa: SARJ586 -- keep inline\n'
        'def fix_me(mode: Literal["a", "b"]) -> None: ...\n'
    )
    expected = (
        'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
        'def keep(mode: Literal["a", "b"]) -> None: ...  # sarj-noqa: SARJ586 -- keep inline\n'
        "def fix_me(mode: Mode) -> None: ...\n"
    )
    path = tmp_path / "suppressed.py"
    fixed = _fix(path, source)
    assert fixed == expected
    assert PreferNamedLiteralAlias().check(path, fixed) == []
    assert _fix(path, fixed) == fixed


@pytest.mark.parametrize(
    "source",
    [
        (
            "from typing import Literal\n\n\n"
            'def run(first: Literal["a", "b"], second: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\nfrom pydantic import BaseModel\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'class Order(BaseModel):\n    mode: Literal["a", "b"]\n'
        ),
        (
            'from typing import Literal\nfrom pydantic import BaseModel\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'class Order(BaseModel):\n    def set_mode(self, mode: Literal["a", "b"]) -> None:\n        pass\n'
        ),
        (
            'from typing import Literal\nfrom pydantic_settings import BaseSettings\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'class AppSettings(BaseSettings):\n    mode: Literal["a", "b"] = "a"\n'
        ),
        (
            "from typing import Literal\nfrom pydantic.dataclasses import dataclass\n\n"
            'type Mode = Literal["a", "b"]\n\n\n'
            '@dataclass\nclass Payload:\n    mode: Literal["a", "b"]\n'
        ),
        (
            'from dataclasses import dataclass\nfrom typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            '@dataclass\nclass Record:\n    mode: Literal["a", "b"]\n'
        ),
        (
            'from typing import Literal, TypedDict\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'class Row(TypedDict):\n    mode: Literal["a", "b"]\n'
        ),
        (
            'from typing import Literal\nfrom fastapi import FastAPI\n\napp = FastAPI()\ntype Mode = Literal["a", "b"]\n\n\n'
            '@app.get("/items")\ndef list_items(mode: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\nfrom fastapi import FastAPI\n\napp = FastAPI()\ntype Mode = Literal["a", "b"]\n\n\n'
            'def list_items(mode: Literal["a", "b"]) -> None:\n    pass\n\n\n'
            'app.add_api_route("/items", list_items)\n'
        ),
        (
            'from typing import Literal\nfrom fastapi import Depends\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def read_mode(mode: Literal["a", "b"]) -> str:\n    return mode\n\n\n'
            "def route(value: str = Depends(read_mode)) -> str:\n    return value\n"
        ),
        (
            'from typing import Literal\nfrom fastapi import Query\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def read_mode(mode: Literal["a", "b"] = Query("a")) -> str:\n    return mode\n'
        ),
        (
            'from functools import lru_cache\nfrom typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            '@lru_cache\ndef run(mode: Literal["a", "b"]) -> str:\n    return mode\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'class Plain:\n    def handle(self, mode: Literal["a", "b"]) -> None:\n        pass\n'
        ),
        ('from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\nDEFAULT_MODE: Literal["a", "b"] = "a"\n'),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def assign_attr(holder: object) -> None:\n    holder.mode: Literal["a", "b"] = "a"\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\ntype OtherMode = Literal["b", "a"]\n\n\n'
            'def run(mode: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\nif True:\n    AltMode = Literal["a", "b"]\n\n\n'
            'def run(mode: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\n\ntype Mode[T] = Literal["a", "b"]\n\n\n'
            'def run(first: Literal["a", "b"], second: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            "from typing import Literal\n\n\n"
            'def run(mode: Literal["a", "b"]) -> None:\n    pass\n\n\n'
            'type Mode = Literal["a", "b"]\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run(Mode: int, mode: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run() -> None:\n    Mode = 1\n    local: Literal["a", "b"] = "a"\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def outer(Mode: int) -> None:\n    def inner(mode: Literal["a", "b"]) -> None:\n        pass\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run[Mode](mode: Literal["a", "b"]) -> Mode:\n    raise NotImplementedError\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run[**Mode](mode: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run[*Mode](mode: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\nMode = str\n\n\n'
            'def run(first: Literal["a", "b"], second: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            "def run(\n"
            "    mode: Literal[\n"
            '        "a",  # primary\n'
            '        "b",\n'
            "    ],\n"
            ") -> None:\n    pass\n"
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run(mode: Literal["a", "b"]) -> None:\n    pass\n\n\n'
            "HINTS = run.__annotations__\n"
        ),
        (
            'from typing import Literal, get_type_hints\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run(mode: Literal["a", "b"]) -> None:\n    pass\n\n\n'
            "HINTS = get_type_hints(run)\n"
        ),
        (
            'import inspect\nfrom typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run(mode: Literal["a", "b"]) -> None:\n    pass\n\n\n'
            "SIG = inspect.signature(run)\n"
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            "def run(mode: \"Literal['a', 'b']\") -> None:\n    pass\n"
        ),
        (
            "import typing\nfrom typing_extensions import Literal as L\n\n"
            'type Mode = typing.Literal["a", "b"]\n\n\n'
            'def run(mode: L["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\nfrom other import *\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run(mode: Literal["a", "b"]) -> None:\n    pass\n'
        ),
        (
            'from typing import Literal\n\ntype Mode = Literal["a", "b"]\n\n\n'
            'def run(mode: Literal["a", "b"]) -> object:\n    return globals()\n'
        ),
    ],
    ids=[
        "no-existing-alias",
        "pydantic-basemodel-field",
        "pydantic-basemodel-method",
        "pydantic-basesettings-field",
        "pydantic-dataclass-field",
        "stdlib-dataclass-field",
        "typeddict-field",
        "fastapi-decorated-route",
        "fastapi-add-api-route",
        "fastapi-depends",
        "fastapi-query-marker",
        "decorated-function",
        "plain-class-method",
        "module-variable-annotation",
        "attribute-annotation",
        "non-unique-module-aliases",
        "conditional-duplicate-alias",
        "generic-pep695-alias",
        "alias-declared-after-without-future",
        "shadowed-by-parameter",
        "shadowed-by-local",
        "shadowed-by-enclosing-function",
        "shadowed-by-pep695-typevar",
        "shadowed-by-pep695-paramspec",
        "shadowed-by-pep695-typevartuple",
        "rebound-alias",
        "comment-inside-literal-span",
        "dunder-annotations-inspection",
        "get-type-hints-inspection",
        "inspect-signature-inspection",
        "quoted-annotation",
        "unused-literal-import",
        "wildcard-import",
        "dynamic-namespace",
    ],
)
def test_autofix_bails_out_on_unsafe_cases(tmp_path: Path, source: str) -> None:
    path = tmp_path / "bailout.py"
    findings = PreferNamedLiteralAlias().check(path, source)
    assert findings
    assert _fix(path, source) == source


def test_autofix_bails_out_on_duplicate_alias_warning(tmp_path: Path) -> None:
    files = {
        "src/app/cards.py": f"from typing import Literal\ntype CardKind = {_CARD_LITERAL}\n",
        "src/app/config.py": f"from typing import Literal\ntype CardKindName = {_CARD_LITERAL}\n",
    }
    [item] = _distribution(tmp_path, files)
    assert item.path.name == "config.py"
    assert item.severity is Severity.WARNING
    assert not item.fixes
    assert _fix(tmp_path / "src/app/config.py", files["src/app/config.py"]) == files["src/app/config.py"]


def test_autofix_bails_out_on_cross_module_alias(tmp_path: Path) -> None:
    files = {
        "src/app/cards.py": f"from typing import Literal\ntype CardKind = {_CARD_LITERAL}\n",
        "src/app/caller.py": f"from typing import Literal\ndef read(kind: {_CARD_LITERAL}) -> None:\n    pass\n",
    }
    [item] = _distribution(tmp_path, files)
    assert item.path.name == "caller.py"
    assert item.severity is Severity.ERROR
    assert not item.fixes
    assert _fix(tmp_path / "src/app/caller.py", files["src/app/caller.py"]) == files["src/app/caller.py"]


@pytest.mark.parametrize("separator", ["\v", "\f", "\u2028", "\u2029"])
def test_autofix_preserves_physical_line_separators(tmp_path: Path, separator: str) -> None:
    source = (
        f'from typing import Literal\n\nDATA = "a{separator}b"\ntype Mode = Literal["a", "b"]\n\n\n'
        'def run(mode: Literal["a", "b"]) -> None:\n    pass\n'
    )
    path = tmp_path / "sep.py"
    fixed = _fix(path, source)
    assert f'DATA = "a{separator}b"' in fixed
    assert _fix(path, fixed) == fixed
