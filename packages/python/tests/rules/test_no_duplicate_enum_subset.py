from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_duplicate_enum_subset import NoDuplicateEnumSubset


_ENUM = (
    "from enum import StrEnum\n\n"
    "class CallStatus(StrEnum):\n    QUEUED = 'queued'\n    COMPLETED = 'completed'\n    FAILED = 'failed'\n    TIMEOUT = 'timeout'\n\n"
)
_IMPORT = "from app.calls import CallStatus\n"
_FAILED = "frozenset({CallStatus.FAILED, CallStatus.TIMEOUT})\n"
_RETRYABLE = _IMPORT + "_RETRYABLE = " + _FAILED
_ADVICE = "the same `CallStatus` members. "


def test_documented_examples() -> None:
    verify_native_rule(NoDuplicateEnumSubset, analyze)


def _project(root: Path, files: dict[str, str]) -> list[tuple[str, int, str]]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(
        (item.path.relative_to(root).as_posix(), item.line, item.message)
        for item in analyze([NoDuplicateEnumSubset.id], paths)
    )


def test_reports_every_copy_outside_the_enum_module(tmp_path: Path) -> None:
    files = {"app/calls.py": _ENUM, "app/seed.py": _RETRYABLE, "app/batch.py": _IMPORT + "FAILED_ENDINGS = " + _FAILED}
    beside = _ADVICE + "Declare the subset once beside `CallStatus` and import it."
    expected = [
        ("app/batch.py", 2, f"Constant `FAILED_ENDINGS` repeats `app.seed._RETRYABLE`: {beside}"),
        ("app/seed.py", 2, f"Constant `_RETRYABLE` repeats `app.batch.FAILED_ENDINGS`: {beside}"),
    ]
    assert _project(tmp_path, files) == expected
    assert _project(tmp_path, dict(reversed(files.items()))) == expected


@pytest.mark.parametrize(
    "copy",
    [
        _RETRYABLE,
        _IMPORT + "from typing import Final\n_RETRYABLE: Final = (CallStatus.TIMEOUT, CallStatus.FAILED)\n",
        _IMPORT + "_UNUSED = 1\n_RETRYABLE = [CallStatus.FAILED, CallStatus.TIMEOUT, CallStatus.FAILED]\n",
        "import app.calls as calls\n_UNUSED = 1\n_RETRYABLE = {calls.CallStatus.FAILED, calls.CallStatus.TIMEOUT}\n",
        "from app.exports import CallStatus\n_UNUSED = 1\n_RETRYABLE = tuple([CallStatus.FAILED, CallStatus.TIMEOUT])\n",
    ],
    ids=["same-spelling", "final-tuple", "list", "module-import", "re-export"],
)
def test_reports_only_the_copy_outside_the_enum_module(tmp_path: Path, copy: str) -> None:
    assert _project(
        tmp_path,
        {
            "app/calls.py": _ENUM + "FAILED_ENDINGS = " + _FAILED,
            "app/exports.py": _IMPORT,
            "app/seed.py": copy,
        },
    ) == [
        (
            "app/seed.py",
            3 if "_UNUSED" in copy or "Final" in copy else 2,
            f"Constant `_RETRYABLE` repeats `app.calls.FAILED_ENDINGS`: {_ADVICE}Import that constant.",
        )
    ]


def test_reports_two_copies_in_one_module(tmp_path: Path) -> None:
    source = _IMPORT + "_RETRYABLE = " + _FAILED + "_ENDED = (CallStatus.FAILED, CallStatus.TIMEOUT)\n"
    assert [(path, line) for path, line, _ in _project(tmp_path, {"app/calls.py": _ENUM, "app/seed.py": source})] == [
        ("app/seed.py", 2),
        ("app/seed.py", 3),
    ]


@pytest.mark.parametrize(
    ("enum", "other"),
    [
        (_ENUM, _IMPORT + "_ENDED = frozenset({CallStatus.COMPLETED, CallStatus.FAILED})\n"),
        (_ENUM, _IMPORT + "_ENDED = frozenset({CallStatus.FAILED})\n"),
        (_ENUM, _IMPORT + "_ENDED = frozenset({CallStatus.FAILED, CallStatus.TIMEOUT, CallStatus.MISSING})\n"),
        (_ENUM, _IMPORT + "_ENDED = frozenset({CallStatus.FAILED, CallStatus.TIMEOUT, 'timeout'})\n"),
        (_ENUM, _IMPORT + "_ENDED = frozenset({CallStatus.FAILED, *(CallStatus.TIMEOUT,)})\n"),
        (_ENUM, _IMPORT + "_ENDED = frozenset({CallStatus.FAILED}) | {CallStatus.TIMEOUT}\n"),
        (_ENUM, _IMPORT + "_ENDED = frozenset(item for item in (CallStatus.FAILED, CallStatus.TIMEOUT))\n"),
        (_ENUM, _IMPORT + "_ENDED = " + _FAILED + "_ENDED = frozenset({CallStatus.FAILED})\n"),
        (_ENUM, _IMPORT + "_ENDED = {CallStatus.FAILED, CallStatus.TIMEOUT}\n_ENDED.add(CallStatus.QUEUED)\n"),
        (_ENUM, _IMPORT + "def frozenset(items: object) -> object:\n    return items\n_ENDED = " + _FAILED),
        (_ENUM, _IMPORT + "def reset() -> None:\n    global _ENDED\n    _ENDED = frozenset()\n_ENDED = " + _FAILED),
        (_ENUM, "from vendor.calls import CallStatus\n_ENDED = " + _FAILED),
        (
            _ENUM,
            "from app.calls import CallStatus\nfrom app.other import Other\n_ENDED = (CallStatus.FAILED, Other.TIMEOUT)\n",
        ),
        (_ENUM.replace("    QUEUED = 'queued'\n", ""), _IMPORT + "_ENDED = " + _FAILED),
        (_ENUM.replace("'queued'", "label()"), _IMPORT + "_ENDED = " + _FAILED),
        (_ENUM.replace("(StrEnum)", "(StrEnum, metaclass=type)"), _IMPORT + "_ENDED = " + _FAILED),
    ],
    ids=[
        "different-set",
        "one-member",
        "unknown-member",
        "non-member-element",
        "starred",
        "set-arithmetic",
        "comprehension",
        "rebound",
        "mutated",
        "shadowed-constructor",
        "global-rebinding",
        "third-party-enum",
        "two-enums",
        "three-member-enum",
        "computed-member",
        "unresolved-enum-base",
    ],
)
def test_accepts_unproven_repeats(tmp_path: Path, enum: str, other: str) -> None:
    assert (
        _project(
            tmp_path,
            {
                "app/calls.py": enum,
                "app/other.py": _ENUM.replace("CallStatus", "Other"),
                "app/seed.py": _RETRYABLE,
                "app/batch.py": other,
            },
        )
        == []
    )


def test_accepts_the_full_enum(tmp_path: Path) -> None:
    full = _IMPORT + "_ALL = (CallStatus.QUEUED, CallStatus.COMPLETED, CallStatus.FAILED, CallStatus.TIMEOUT)\n"
    assert _project(tmp_path, {"app/calls.py": _ENUM, "app/seed.py": full, "app/batch.py": full}) == []


def test_test_modules_are_ignored(tmp_path: Path) -> None:
    assert (
        _project(tmp_path, {"app/calls.py": _ENUM, "app/seed.py": _RETRYABLE, "tests/test_seed.py": _RETRYABLE}) == []
    )


def test_single_file_check_reports_nothing_for_other_modules() -> None:
    assert not NoDuplicateEnumSubset().check(Path("seed.py"), _RETRYABLE)


_INLINE = (
    _IMPORT + "def failed(status: CallStatus) -> bool:\n    return status in {CallStatus.TIMEOUT, CallStatus.FAILED}\n"
)


def test_reports_an_inline_copy_of_a_constant(tmp_path: Path) -> None:
    files = {"app/calls.py": _ENUM + "FAILED_ENDINGS = " + _FAILED, "app/seed.py": _INLINE}
    assert _project(tmp_path, files) == [
        ("app/seed.py", 3, f"This inline set repeats `app.calls.FAILED_ENDINGS`: {_ADVICE}Import that constant.")
    ]


def test_reports_repeated_inline_sets(tmp_path: Path) -> None:
    other = _INLINE.replace("status in {", "status not in (").replace("FAILED}", "FAILED)")
    beside = "The same `CallStatus` members are spelled inline more than once. "
    assert [
        (path, message.startswith(beside))
        for path, _, message in _project(
            tmp_path, {"app/calls.py": _ENUM, "app/seed.py": _INLINE, "app/batch.py": other}
        )
    ] == [("app/batch.py", True), ("app/seed.py", True)]


@pytest.mark.parametrize(
    "other",
    [_IMPORT, _INLINE.replace("TIMEOUT", "COMPLETED")],
    ids=["single-inline", "different-members"],
)
def test_accepts_unrepeated_inline_sets(tmp_path: Path, other: str) -> None:
    assert _project(tmp_path, {"app/calls.py": _ENUM, "app/seed.py": _INLINE, "app/batch.py": other}) == []
