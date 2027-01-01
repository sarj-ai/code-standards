from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_standards import __version__
from sarj_standards.libs.adoption import retired_suppressions
from sarj_standards.libs.adoption.manifest import MANIFEST_NAME, Manifest
from sarj_standards.libs.diagnostics import Diagnostic, Location, Severity, baseline
from sarj_standards.libs.release import retirement, rollout


if TYPE_CHECKING:
    from collections.abc import Mapping


SOURCE_FIXTURE = Path(__file__).parents[1] / "fixtures" / "retirement" / "guard.py.txt"


def test_canonical_retirement_removes_only_retired_suppression(tmp_path: Path) -> None:
    source = tmp_path / "guard.py"
    source.write_bytes(SOURCE_FIXTURE.read_bytes())
    expected = retirement.expected_rewrites(tmp_path, frozenset())
    assert expected == {"guard.py": b"import logging\n"}
    source.write_bytes(expected["guard.py"])
    permitted = retirement.validate_rewrites(tmp_path, expected)
    rollout.reject_unsafe_diff(("guard.py",), allowed_source_paths=permitted)


@pytest.mark.parametrize(
    "replacement",
    [b"import os\n", b"import logging\nraise RuntimeError()\n", SOURCE_FIXTURE.read_bytes()],
    ids=["changed-import", "added-executable-code", "unmigrated-suppression"],
)
def test_source_edits_and_unmigrated_suppression_are_rejected(tmp_path: Path, replacement: bytes) -> None:
    source = tmp_path / "guard.py"
    source.write_bytes(SOURCE_FIXTURE.read_bytes())
    expected = retirement.expected_rewrites(tmp_path, frozenset())
    source.write_bytes(replacement)
    with pytest.raises(ValueError, match="canonical rewrite"):
        retirement.validate_rewrites(tmp_path, expected)


def test_retirement_baseline_cannot_gain_allowances(tmp_path: Path) -> None:
    baseline = tmp_path / "suppression-baseline.json"
    baseline.write_bytes(SOURCE_FIXTURE.with_name("suppression-baseline.json.txt").read_bytes())
    expected = retirement.expected_rewrites(tmp_path, frozenset())
    assert set(expected) == {"suppression-baseline.json"}
    baseline.write_bytes(expected[baseline.name])
    assert retirement.validate_rewrites(tmp_path, expected) == frozenset({baseline.name})
    baseline.write_bytes(expected[baseline.name].replace(b'"noqa:F401": 2', b'"noqa:F401": 3'))
    with pytest.raises(ValueError, match="canonical rewrite"):
        retirement.validate_rewrites(tmp_path, expected)


def test_unrelated_source_and_active_suppressions_remain_protected(tmp_path: Path) -> None:
    (tmp_path / "active.py").write_text("import logging  # noqa: F401\n")
    assert retirement.expected_rewrites(tmp_path, frozenset()) == {}
    with pytest.raises(rollout.RolloutError, match="protected paths"):
        rollout.reject_unsafe_diff(("active.py",))


def test_managed_files_are_not_added_to_retirement_permissions(tmp_path: Path) -> None:
    (tmp_path / "guard.py").write_bytes(SOURCE_FIXTURE.read_bytes())
    assert retirement.expected_rewrites(tmp_path, frozenset({"guard.py"})) == {}


def test_deleted_retirement_target_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="canonical rewrite"):
        retirement.validate_rewrites(tmp_path, {"missing.py": b"import logging\n"})


def test_symlink_retirement_target_is_rejected(tmp_path: Path) -> None:
    original = tmp_path / "original.py"
    original.write_bytes(b"import logging\n")
    (tmp_path / "guard.py").symlink_to(original)
    with pytest.raises(ValueError, match="canonical rewrite"):
        retirement.validate_rewrites(tmp_path, {"guard.py": original.read_bytes()})


def test_mismatched_controller_cannot_authorize_retirement(tmp_path: Path) -> None:
    (tmp_path / "guard.py").write_bytes(SOURCE_FIXTURE.read_bytes())
    with pytest.raises(ValueError, match="exact target bundle"):
        retirement.expected_rewrites(tmp_path, frozenset(), target_version="0.0.0")


@pytest.mark.parametrize("suffix", [".tf", ".hcl", ".tfvars", ".ts", ".tsx"])
def test_other_source_languages_remain_protected(tmp_path: Path, suffix: str) -> None:
    target = tmp_path / f"guard{suffix}"
    target.write_bytes(SOURCE_FIXTURE.read_bytes())
    assert retirement.expected_rewrites(tmp_path, frozenset()) == {}
    with pytest.raises(rollout.RolloutError, match="protected paths"):
        rollout.reject_unsafe_diff((target.name,))


@pytest.mark.parametrize("opener", ["<<EOF", "<<-EOF", "<<END-MARKER", '<<"EOF"'])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_canonical_cleanup_preserves_hcl_heredoc_payload(tmp_path: Path, opener: str, newline: str) -> None:
    target = tmp_path / "main.tf"
    payload = SOURCE_FIXTURE.read_text().split("#", maxsplit=1)[1].strip()
    contents = newline.join((f"value = {opener}", f"# {payload}", f"// {payload}", "EOF", ""))
    target.write_bytes(contents.encode())
    assert retired_suppressions.plan((target,)) == ()
    assert target.read_bytes() == contents.encode()


@pytest.mark.parametrize("mode", ["100644", "100755"])
def test_native_pin_permission_requires_the_exact_body_and_tracked_mode(tmp_path: Path, mode: str) -> None:
    source = tmp_path / "bootstrap.sh"
    expected = {source.name: retirement.NativePinRewrite(b"printf expected\n", mode)}
    source.write_bytes(expected[source.name].contents)
    source.chmod(0o755 if mode == "100755" else 0o644)
    assert retirement.validate_native_pins(tmp_path, expected) == frozenset({source.name})
    source.chmod(0o644 if mode == "100755" else 0o755)
    with pytest.raises(ValueError, match="canonical native bootstrap"):
        retirement.validate_native_pins(tmp_path, expected)


@pytest.mark.parametrize(
    "replacement",
    [b"printf changed\n", b"printf expected\nprintf unrelated\n", b"printf expected\r\n"],
    ids=["changed-body", "added-command", "changed-bytes"],
)
def test_native_pin_permission_does_not_authorize_other_source_edits(tmp_path: Path, replacement: bytes) -> None:
    source = tmp_path / "bootstrap.sh"
    source.write_bytes(replacement)
    with pytest.raises(ValueError, match="canonical native bootstrap"):
        retirement.validate_native_pins(
            tmp_path, {source.name: retirement.NativePinRewrite(b"printf expected\n", "100644")}
        )


_NEEDED = (
    "def first(values: dict) -> object:\n"
    '    return values.get("a")  # sarj-noqa: SARJ521 -- the vendor payload has no schema\n'
)
_STALE = _NEEDED.replace("dict) -> object", "dict[str, int]) -> int | None")
_STALE_FIXED = _STALE.replace("  # sarj-noqa: SARJ521 -- the vendor payload has no schema", "")


def _consumer(
    root: Path,
    files: Mapping[str, str],
    *,
    excluded_paths: tuple[str, ...] = (),
    excluded_rules: tuple[str, ...] = (),
    diagnostic_baseline: str | None = None,
) -> None:
    (root / MANIFEST_NAME).write_text(
        Manifest(
            __version__,
            ("ruff",),
            ".",
            ".",
            excluded_paths=excluded_paths,
            excluded_rules=excluded_rules,
            diagnostic_baseline=diagnostic_baseline,
        ).render(),
        encoding="utf-8",
    )
    for relative, contents in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents.encode("utf-8"))


def _ignore_report(_message: str) -> None:
    return None


def test_upgrade_deletes_only_suppressions_that_suppress_nothing(tmp_path: Path) -> None:
    _consumer(tmp_path, {"stale.py": _STALE, "needed.py": _NEEDED, "both.py": _STALE + "\n\n" + _NEEDED})
    (tmp_path / "stale.py").chmod(0o755)

    rewrites = rollout.remove_stale_suppressions(
        tmp_path, __version__, changed=(), managed_paths=frozenset(), retired_rewrites={}, report=_ignore_report
    )

    assert rewrites == {
        "stale.py": _STALE_FIXED.encode(),
        "both.py": (_STALE_FIXED + "\n\n" + _NEEDED).encode(),
    }
    assert (tmp_path / "needed.py").read_text(encoding="utf-8") == _NEEDED
    assert (tmp_path / "stale.py").stat().st_mode & 0o777 == 0o755
    permitted = retirement.validate_rewrites(tmp_path, rewrites)
    rollout.reject_unsafe_diff(tuple(rewrites), allowed_source_paths=permitted)


def test_upgrade_leaves_stale_suppressions_it_may_not_edit(tmp_path: Path) -> None:
    files = {
        "managed.py": _STALE,
        "changed.py": _STALE,
        "vendor/copy.py": _STALE,
        "load_baseline.py": _STALE,
        ".github/workflows/helper.py": _STALE,
        "scanner.py": _STALE.replace("no schema", "no schema  # nosec B608"),
    }
    _consumer(tmp_path, files, excluded_paths=("vendor/**",))

    rewrites = rollout.remove_stale_suppressions(
        tmp_path,
        __version__,
        changed=("changed.py",),
        managed_paths=frozenset({"managed.py"}),
        retired_rewrites={},
        report=_ignore_report,
    )

    assert rewrites == {}
    assert {relative: (tmp_path / relative).read_text(encoding="utf-8") for relative in files} == files


def test_upgrade_continues_from_the_retired_rewrite_of_a_file(tmp_path: Path) -> None:
    _consumer(tmp_path, {"guard.py": _STALE})

    rewrites = rollout.remove_stale_suppressions(
        tmp_path,
        __version__,
        changed=("guard.py",),
        managed_paths=frozenset(),
        retired_rewrites={"guard.py": _STALE.encode()},
        report=_ignore_report,
    )

    assert rewrites == {"guard.py": _STALE_FIXED.encode()}


@pytest.mark.parametrize("changed", [("guard.py",), ()], ids=["edited", "never-migrated"])
def test_upgrade_does_not_adopt_bytes_that_differ_from_the_retired_rewrite(
    tmp_path: Path, changed: tuple[str, ...]
) -> None:
    _consumer(tmp_path, {"guard.py": _STALE + "EXTRA = 1\n"})

    rewrites = rollout.remove_stale_suppressions(
        tmp_path,
        __version__,
        changed=changed,
        managed_paths=frozenset(),
        retired_rewrites={"guard.py": _STALE.encode()},
        report=_ignore_report,
    )

    assert rewrites == {}


def test_upgrade_leaves_a_stale_suppression_the_baseline_accepts(tmp_path: Path) -> None:
    accepted = Diagnostic(
        "SARJ709",
        "suppresses nothing",
        Severity.ERROR,
        "sarj-python-lint",
        Location("accepted.py"),
        "no-unused-suppression",
        fingerprint="a" * 64,
    )
    files = {"accepted.py": _STALE, "stale.py": _STALE, "diagnostics.json": baseline.render((accepted,))}
    _consumer(tmp_path, files, diagnostic_baseline="diagnostics.json")

    rewrites = rollout.remove_stale_suppressions(
        tmp_path,
        __version__,
        changed=("deleted.py",),
        managed_paths=frozenset(),
        retired_rewrites={},
        report=_ignore_report,
    )

    assert rewrites == {"stale.py": _STALE_FIXED.encode()}


def test_upgrade_keeps_a_code_whose_rule_the_consumer_excludes(tmp_path: Path) -> None:
    source = _STALE.replace("SARJ521", "SARJ521, SARJ522")
    _consumer(tmp_path, {"stale.py": source}, excluded_rules=("python:SARJ521",))

    rewrites = rollout.remove_stale_suppressions(
        tmp_path, __version__, changed=(), managed_paths=frozenset(), retired_rewrites={}, report=_ignore_report
    )

    assert b"SARJ521" in rewrites.get("stale.py", source.encode())


def test_failed_analysis_is_reported_and_changes_nothing(tmp_path: Path) -> None:
    _consumer(tmp_path, {"stale.py": _STALE, "large.py": _STALE + "# filler\n" * 60_000})
    messages: list[str] = []

    rewrites = rollout.remove_stale_suppressions(
        tmp_path, __version__, changed=(), managed_paths=frozenset(), retired_rewrites={}, report=messages.append
    )

    assert rewrites == {}
    assert messages[0].startswith("leaving stale suppressions: ")


def test_stale_suppressions_wait_for_the_controller_of_the_target_release(tmp_path: Path) -> None:
    _consumer(tmp_path, {"stale.py": _STALE})
    messages: list[str] = []

    rewrites = rollout.remove_stale_suppressions(
        tmp_path, "0.0.0", changed=(), managed_paths=frozenset(), retired_rewrites={}, report=messages.append
    )

    assert rewrites == {}
    assert (tmp_path / "stale.py").read_text(encoding="utf-8") == _STALE
    assert "requires controller 0.0.0" in messages[0]


def test_unreadable_source_does_not_stop_the_upgrade(tmp_path: Path) -> None:
    _consumer(tmp_path, {"stale.py": _STALE, "broken.py": "def broken(:  # sarj-noqa: SARJ521 -- not Python\n"})

    rewrites = rollout.remove_stale_suppressions(
        tmp_path, __version__, changed=(), managed_paths=frozenset(), retired_rewrites={}, report=_ignore_report
    )

    assert rewrites == {"stale.py": _STALE_FIXED.encode()}


@pytest.mark.parametrize(
    ("parameters", "signature"),
    [
        (
            "    values: dict[str, int], name: str\n",
            "def first(values: dict[str, int], name: str) -> int | None:\n",
        ),
        (
            "  values: dict[str, int], name: str\n",
            "def first(\n  values: dict[str, int], name: str\n) -> int | None:\n",
        ),
    ],
    ids=["formatted", "never-formatted"],
)
def test_deleted_comment_keeps_a_formatted_file_formatted(tmp_path: Path, parameters: str, signature: str) -> None:
    body = '    return values.get("a")\n'
    comment = "  # sarj-noqa: SARJ521 -- the vendor payload has no schema"
    _consumer(tmp_path, {"stale.py": f"def first({comment}\n{parameters}) -> int | None:\n{body}"})

    rewrites = rollout.remove_stale_suppressions(
        tmp_path, __version__, changed=(), managed_paths=frozenset(), retired_rewrites={}, report=_ignore_report
    )

    assert rewrites == {"stale.py": f"{signature}{body}".encode()}
