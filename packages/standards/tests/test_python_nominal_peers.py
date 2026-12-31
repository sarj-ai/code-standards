from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import subprocess

import pytest

from sarj_standards.cli import main as cli
from sarj_standards.libs.linting import autofix


@dataclass(frozen=True, slots=True)
class _PeerPaths:
    owner: Path
    peer: Path


@dataclass(frozen=True, slots=True)
class _CommittedOwner:
    paths: _PeerPaths
    base_sha: str


@dataclass(frozen=True, slots=True)
class _RecordedCalls:
    routed: list[tuple[str, ...]]
    fixed: list[tuple[str, ...]]


@pytest.fixture
def adopted_git_repo(tmp_path: Path) -> Path:
    repository = tmp_path / "repo"
    repository.mkdir()
    _write(
        repository / "pyproject.toml",
        '[project]\nname = "nominal-fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n',
    )
    subprocess.run(("git", "init", "-q"), cwd=repository, check=True)
    assert cli.main(["--root", str(repository), "setup", "--no-install"]) == 0
    _commit(repository, "initial")
    return repository


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _commit(repository: Path, message: str) -> str:
    subprocess.run(("git", "add", "-A"), cwd=repository, check=True)
    subprocess.run(
        ("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", message),
        cwd=repository,
        check=True,
    )
    return subprocess.run(
        ("git", "rev-parse", "HEAD"),
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _record_checks_and_fixes(monkeypatch: pytest.MonkeyPatch, repository: Path) -> _RecordedCalls:
    routed: list[tuple[str, ...]] = []
    fixed: list[tuple[str, ...]] = []

    def record_check(root: Path, paths: Sequence[str] | None, **options: bool | int) -> int:
        assert root == repository
        assert not options["staged"]
        routed.append(tuple(paths or ()))
        return 0

    def record_fix(
        root: Path,
        files: Sequence[str],
        *,
        args: object,
        scoped: bool,
        past_missing_tools: bool,
    ) -> autofix.FixResult:
        assert root == repository
        assert args is not None
        assert scoped
        assert past_missing_tools
        fixed.append(tuple(files))
        return autofix.FixResult(0, ())

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate language tools while proving PR peer routing through the public CLI.
        cli, "_run_canonical_check", record_check
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- verify untouched peers never reach mutating fixers.
        cli, "_apply_safe_fixes", record_fix
    )
    return _RecordedCalls(routed=routed, fixed=fixed)


def _commit_python_owner(
    repository: Path,
    *,
    base_files: dict[str, str],
    head_files: dict[str, str],
    peer_rel: str,
    owner_rel: str,
) -> _CommittedOwner:
    for relative, content in base_files.items():
        _write(repository / relative, content)
    base_sha = _commit(repository, "base")
    for relative, content in head_files.items():
        _write(repository / relative, content)
    _commit(repository, "head")
    return _CommittedOwner(
        paths=_PeerPaths(owner=repository / owner_rel, peer=repository / peer_rel),
        base_sha=base_sha,
    )


def test_new_type_routes_unchanged_peer_without_fixing_it(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={
            "pkg/peer.py": "class Request:\n    user_agent: str\n",
            "pkg/other.py": "class Other:\n    other_name: str\n",
            "pkg/mention_only.py": 'LABEL = "user_agent"\n',
            "tests/test_peer.py": "class FakeRequest:\n    user_agent: str\n",
            "generated/output.py": "class Generated:\n    user_agent: str\n",
        },
        head_files={"pkg/types.py": 'from typing import NewType\n\nUserAgent = NewType("UserAgent", str)\n'},
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    _write(adopted_git_repo / "pkg/untracked.py", "class Draft:\n    user_agent: str\n")
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    command = ["--root", str(adopted_git_repo), "check"]
    assert cli.main([*command, "--fix"]) == 0
    assert cli.main([*command, str(committed.paths.owner)]) == 0
    assert calls.fixed == [(str(committed.paths.owner),)]
    assert calls.routed == [(str(committed.paths.owner), str(committed.paths.peer)), (str(committed.paths.owner),)]


def test_new_id_type_routes_plural_collection_peer(adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={"pkg/peer.py": "class Batch:\n    connector_ids: list[str]\n"},
        head_files={"pkg/types.py": 'from typing import NewType\n\nConnectorId = NewType("ConnectorId", str)\n'},
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner), str(committed.paths.peer))]


@pytest.mark.parametrize(
    "owner_source",
    [
        pytest.param(
            'from typing import Annotated\nfrom pydantic import Field\n\ntype PhoneNumber = Annotated[str, Field(pattern=r"^\\+\\d+$")]\n',
            id="pep695-pattern",
        ),
        pytest.param(
            "from typing import Annotated, TypeAlias\nfrom pydantic import AfterValidator\n\nPhoneNumber: TypeAlias = Annotated[str, AfterValidator(str.strip)]\n",
            id="typealias-validator",
        ),
    ],
)
def test_validated_annotated_alias_routes_unchanged_peer(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch, owner_source: str
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={"pkg/peer.py": "class Contact:\n    phone_number: str\n"},
        head_files={"pkg/types.py": owner_source},
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner), str(committed.paths.peer))]


@pytest.mark.parametrize(
    ("base_files", "head_files"),
    [
        pytest.param(
            {"pkg/peer.py": "class Event:\n    label_name: str\n"},
            {
                "pkg/types.py": 'from typing import NewType\n\nToolLabelName = NewType("ToolLabelName", str)\n',
                "pkg/use.py": "from pkg.types import ToolLabelName\n\ndef mark(label_name: ToolLabelName | None) -> None:\n    pass\n",
            },
            id="new",
        ),
        pytest.param(
            {
                "pkg/peer.py": "class Event:\n    label_name: str\n",
                "pkg/types.py": 'from typing import NewType\n\nToolLabelName = NewType("ToolLabelName", str)\n',
            },
            {
                "pkg/use.py": "from pkg.types import ToolLabelName\n\ndef mark(label_name: ToolLabelName | None) -> None:\n    pass\n",
            },
            id="existing",
        ),
    ],
)
def test_shared_role_nominal_use_routes_unchanged_peer(
    adopted_git_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    base_files: dict[str, str],
    head_files: dict[str, str],
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files=base_files,
        head_files=head_files,
        peer_rel="pkg/peer.py",
        owner_rel="pkg/use.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert str(committed.paths.peer) in calls.routed[0]


def test_shared_role_non_nominal_class_does_not_route_peers(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={
            "pkg/models.py": "class AppUserConfig:\n    pass\n",
            "pkg/peer.py": "class Holder:\n    user_config: str\n",
        },
        head_files={
            "pkg/use.py": "from pkg.models import AppUserConfig\n\ndef apply(user_config: AppUserConfig) -> None:\n    pass\n"
        },
        peer_rel="pkg/peer.py",
        owner_rel="pkg/use.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner),)]


def test_unchanged_nominal_in_edited_file_does_not_route_peers(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={
            "pkg/types.py": 'from typing import NewType\n\nTenantId = NewType("TenantId", str)\n',
            "pkg/peer.py": "class Account:\n    tenant_id: str\n",
        },
        head_files={
            "pkg/types.py": 'from typing import NewType\n\nTenantId = NewType("TenantId", str)\nDEFAULT_LIMIT = 10\n',
        },
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner),)]


def test_deleted_duplicate_nominal_routes_unchanged_peer(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(adopted_git_repo / "pkg/a.py", 'from typing import NewType\n\nUserAgent = NewType("UserAgent", str)\n')
    _write(adopted_git_repo / "pkg/b.py", 'from typing import NewType\n\nUserAgent = NewType("UserAgent", str)\n')
    peer = _write(adopted_git_repo / "pkg/peer.py", "class Req:\n    user_agent: str\n")
    base_sha = _commit(adopted_git_repo, "base")
    (adopted_git_repo / "pkg/b.py").unlink()
    _commit(adopted_git_repo, "remove-duplicate")
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(peer),)]


def test_private_nominal_does_not_route_peers(adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={"pkg/peer.py": "class Req:\n    internal_token: str\n"},
        head_files={"pkg/types.py": 'from typing import NewType\n\n_InternalToken = NewType("_InternalToken", str)\n'},
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner),)]


def test_skip_typescript_still_routes_python_nominal_peers(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={"pkg/peer.py": "class Req:\n    user_agent: str\n"},
        head_files={"pkg/types.py": 'from typing import NewType\n\nUserAgent = NewType("UserAgent", str)\n'},
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check", "--skip-typescript"]) == 0
    assert calls.routed == [(str(committed.paths.owner), str(committed.paths.peer))]


def test_pull_request_check_reports_real_sarj093_in_unchanged_peer(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={
            "pkg/__init__.py": "",
            "pkg/peer.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass\n"
                "class AuditRecord:\n"
                "    user_agent: str\n"
                "    tool_name: str\n"
            ),
        },
        head_files={
            "pkg/types.py": (
                "from typing import NewType\n\n"
                'UserAgent = NewType("UserAgent", str)\n'
                'AppToolName = NewType("AppToolName", str)\n'
            ),
            "pkg/use.py": (
                "from pkg.types import AppToolName\n\n"
                "def record_tool(tool_name: AppToolName) -> None:\n"
                "    _ = tool_name\n"
            ),
        },
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    capsys.readouterr()
    exit_code = cli.main(
        ["--root", str(adopted_git_repo), "check", "--skip-typescript", "--rule", "python:prefer-nominal-id-types"]
    )
    output = capsys.readouterr().out
    assert exit_code == 1
    assert "pkg/peer.py" in output
    assert "SARJ093" in output
    assert "UserAgent" in output
    assert "AppToolName" in output


def test_symlinks_in_repo_and_escaping_are_ignored_without_error(
    adopted_git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = _write(tmp_path / "outside.py", "class External:\n    user_agent: str\n")
    peer = _write(adopted_git_repo / "pkg/peer.py", "class Req:\n    user_agent: str\n")
    (adopted_git_repo / "pkg/in_repo_link.py").symlink_to(peer)
    (adopted_git_repo / "pkg/escape_link.py").symlink_to(outside)
    base_sha = _commit(adopted_git_repo, "base")
    owner = _write(
        adopted_git_repo / "pkg/types.py", 'from typing import NewType\n\nUserAgent = NewType("UserAgent", str)\n'
    )
    (adopted_git_repo / "pkg/changed_escape.py").symlink_to(outside)
    _commit(adopted_git_repo, "add-nominal")
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(owner), str(peer))]


@pytest.mark.parametrize(
    ("base_source", "head_source"),
    [
        pytest.param(
            'from typing import NewType\n\nUserId = NewType("UserId", int)\n',
            'from typing import NewType\n\nUserId = NewType("UserId", str)\n',
            id="carrier-change",
        ),
        pytest.param(
            'from typing import Annotated\nfrom pydantic import Field\n\ntype UserId = Annotated[str, Field(pattern=r"^u_\\d+$")]\n',
            'from typing import NewType\n\nUserId = NewType("UserId", str)\n',
            id="kind-change",
        ),
    ],
)
def test_carrier_or_kind_change_routes_unchanged_peer(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch, base_source: str, head_source: str
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={"pkg/types.py": base_source, "pkg/peer.py": "class Account:\n    user_id: str\n"},
        head_files={"pkg/types.py": head_source},
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner), str(committed.paths.peer))]


def test_non_carrier_new_type_does_not_route_peers(adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={"pkg/peer.py": "class Packet:\n    raw_payload: bytes\n"},
        head_files={"pkg/types.py": 'from typing import NewType\n\nRawPayload = NewType("RawPayload", bytes)\n'},
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner),)]


def test_pure_rename_of_nominal_module_does_not_route_peers(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = _write(
        adopted_git_repo / "pkg/old_types.py", 'from typing import NewType\n\nTenantId = NewType("TenantId", str)\n'
    )
    _write(adopted_git_repo / "pkg/peer.py", "class Account:\n    tenant_id: str\n")
    base_sha = _commit(adopted_git_repo, "base")
    new = adopted_git_repo / "pkg/new_types.py"
    old.rename(new)
    _commit(adopted_git_repo, "rename")
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(new),)]


def test_rename_dropping_duplicate_nominal_routes_unchanged_peer(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(adopted_git_repo / "pkg/a.py", 'from typing import NewType\n\nUserAgent = NewType("UserAgent", str)\n')
    old = _write(
        adopted_git_repo / "pkg/old_b.py",
        'from typing import NewType\n\nKEEP_ONE = 1\nKEEP_TWO = 2\nKEEP_THREE = 3\nUserAgent = NewType("UserAgent", str)\n',
    )
    peer = _write(adopted_git_repo / "pkg/peer.py", "class Req:\n    user_agent: str\n")
    base_sha = _commit(adopted_git_repo, "base")
    old.unlink()
    new = _write(adopted_git_repo / "pkg/new_b.py", "KEEP_ONE = 1\nKEEP_TWO = 2\nKEEP_THREE = 3\n")
    _commit(adopted_git_repo, "rename-drop")
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(new), str(peer))]


def test_scripts_paths_are_excluded_for_both_owners_and_peers(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={
            "pkg/peer.py": "class Req:\n    script_token: str\n",
            "scripts/tool.py": "class Tool:\n    user_agent: str\n",
        },
        head_files={
            "scripts/types.py": 'from typing import NewType\n\nScriptToken = NewType("ScriptToken", str)\n',
            "pkg/types.py": 'from typing import NewType\n\nUserAgent = NewType("UserAgent", str)\n',
        },
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner), str(adopted_git_repo / "scripts/types.py"))]


def test_non_ascii_field_name_routes_unchanged_peer(adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={"pkg/peer.py": "class Fiche:\n    numéro_client: str\n"},
        head_files={"pkg/types.py": 'from typing import NewType\n\nNuméroClient = NewType("NuméroClient", str)\n'},
        peer_rel="pkg/peer.py",
        owner_rel="pkg/types.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner), str(committed.paths.peer))]


@pytest.mark.parametrize(
    ("rule", "code", "model", "before", "after"),
    [
        pytest.param(
            "no-presence-mirror-flag",
            "SARJ744",
            "from dataclasses import dataclass\n@dataclass\nclass Route:\n    active: bool\n    value: str | None\n",
            "from pkg.models import Route\ndef build(value: str | None):\n    return Route(active=True, value=value)\n",
            "from pkg.models import Route\ndef build(value: str | None):\n    return Route(active=value is not None, value=value)\n",
            id="changed-argument",
        ),
        pytest.param(
            "prefer-discriminated-model-union",
            "SARJ510",
            "from typing import Literal\nfrom pydantic import BaseModel\n"
            "class Batch(BaseModel):\n    phase: Literal['stopped', 'completed']\n    items: list[int] | None = None\n",
            "from pkg.models import Batch as Result\nResult(phase='stopped')\nResult(phase='completed')\n",
            "from pkg.models import Batch as Result\nResult(phase='stopped')\nResult(phase='completed', items=[1])\n",
            id="aliased-constructor",
        ),
    ],
)
def test_constructor_edit_reports_finding_on_unchanged_model(
    adopted_git_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    rule: str,
    code: str,
    model: str,
    before: str,
    after: str,
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={"pkg/__init__.py": "", "pkg/models.py": model, "pkg/build.py": before},
        head_files={"pkg/build.py": after},
        peer_rel="pkg/models.py",
        owner_rel="pkg/build.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    capsys.readouterr()
    status = cli.main(["--root", str(adopted_git_repo), "check", "--skip-typescript", "--rule", f"python:{rule}"])
    output = capsys.readouterr().out
    assert status == 1
    assert "pkg/models.py" in output
    assert code in output


def test_removed_constructor_checks_only_matching_models_without_fixing_them(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={
            "pkg/models.py": "class Route:\n    active: bool\n    value: str | None\n",
            "pkg/build.py": "from pkg import models\nmodels.Route(**values)\nOther(active=True)\n",
            "pkg/nominal.py": "class Account:\n    user_agent: str\n",
            "pkg/other.py": "class Other:\n    active: bool\n    value: str | None\n",
            "pkg/mention.py": "class RoutePlan:\n    active: bool\n    value: str | None\n",
            "tests/test_route.py": "class Route:\n    active: bool\n    value: str | None\n",
        },
        head_files={
            "pkg/build.py": (
                "from typing import NewType\nfrom pkg import models\nOther( active=True )\n"
                'UserAgent = NewType("UserAgent", str)\n'
            ),
        },
        peer_rel="pkg/models.py",
        owner_rel="pkg/build.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check", "--fix"]) == 0
    assert calls.fixed == [(str(committed.paths.owner),)]
    assert calls.routed == [
        (str(committed.paths.owner), str(committed.paths.peer), str(adopted_git_repo / "pkg/nominal.py"))
    ]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("Route(" + "value + " * 400 + "last)\n", id="deep-expression"),
        pytest.param(
            "def first():\n    from pkg.models import Route as build\n    return build(active=last)\n"
            "def second():\n    from pkg.other import Delivery as build\n    return build(active=True)\n",
            id="reused-alias",
        ),
    ],
)
def test_constructor_comparison_keeps_possible_owner(
    adopted_git_repo: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    committed = _commit_python_owner(
        adopted_git_repo,
        base_files={"pkg/models.py": "class Route:\n    active: bool\n    value: str | None\n", "pkg/build.py": source},
        head_files={"pkg/build.py": source.replace("last", "updated")},
        peer_rel="pkg/models.py",
        owner_rel="pkg/build.py",
    )
    monkeypatch.setenv("SARJ_STANDARDS_BASE", committed.base_sha)
    calls = _record_checks_and_fixes(monkeypatch, adopted_git_repo)
    assert cli.main(["--root", str(adopted_git_repo), "check"]) == 0
    assert calls.routed == [(str(committed.paths.owner), str(committed.paths.peer))]
