from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_optional_field_group import PreferOptionalFieldGroup


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import DiagnosticSeverity

_RECORD = """\
from pydantic import BaseModel, BeforeValidator, Field, NonNegativeInt, model_validator
from copy import replace
from typing import Annotated, Literal

class PlaybackCounts(BaseModel):
    audio_frames: NonNegativeInt | None
    dropped_frames: NonNegativeInt | None

"""
_ABSENT = "PlaybackCounts(audio_frames=None, dropped_frames=None)"
_PRESENT = "PlaybackCounts(audio_frames=0, dropped_frames=sum(1 for frame in frames))"


def test_documented_examples() -> None:
    verify_native_rule(PreferOptionalFieldGroup, analyze)


@pytest.mark.parametrize("marker", ["", "  # sarj-noqa: SARJ700 -- Serialized fields are stable."])
def test_separate_constructors_warn_and_respect_suppression(tmp_path: Path, marker: str) -> None:
    model = _RECORD.replace("class PlaybackCounts(BaseModel):", f"class PlaybackCounts(BaseModel):{marker}")
    source = tmp_path / "playback.py"
    source.write_text(f"{model}\n{_ABSENT}\n{_PRESENT}\n", encoding="utf-8")

    diagnostics = analyze([PreferOptionalFieldGroup.id], [source])

    assert [item.severity for item in diagnostics] == ([] if marker else [Severity.WARNING])


@pytest.mark.parametrize(
    "producers",
    [
        _ABSENT,
        _PRESENT,
        f"{_ABSENT}\nPlaybackCounts(audio_frames=0)",
        f"{_ABSENT}\nPlaybackCounts(audio_frames=payload.frames, dropped_frames=0)",
        f"{_ABSENT}\nPlaybackCounts(audio_frames=load(), dropped_frames=0)",
        f"{_ABSENT}\n{_PRESENT}\nPlaybackCounts(audio_frames=0, dropped_frames=None)",
        f"{_ABSENT}\n{_PRESENT}\nPlaybackCounts(0, 1)",
        f"{_ABSENT}\n{_PRESENT}\nPlaybackCounts(**payload)",
        f"{_ABSENT}\n{_PRESENT}\nPlaybackCounts(audio_frames=0, dropped_frames=sum((1 for _ in frames), 0))",
        f"{_ABSENT}\n{_PRESENT}\nPlaybackCounts(audio_frames=0, dropped_frames=sum(True for _ in frames))",
        f"sum = get_sum()\n{_ABSENT}\n{_PRESENT}",
        f"len = get_length()\n{_ABSENT}\n{_PRESENT.replace('audio_frames=0', 'audio_frames=len(frames)')}",
        f"{_ABSENT}\nvalue = {_PRESENT}\nvalue.model_copy(update={{'audio_frames': None}})",
        f"{_ABSENT}\nvalue = {_PRESENT}\nreplace(value, audio_frames=None)",
    ],
)
def test_unproven_or_independent_presence_abstains(tmp_path: Path, producers: str) -> None:
    source = tmp_path / "playback.py"
    source.write_text(f"{_RECORD}\n{producers}\n", encoding="utf-8")

    assert analyze([PreferOptionalFieldGroup.id], [source]) == []


@pytest.mark.parametrize(
    ("measured_value", "expected_severities"),
    [
        ("sample[0]", [Severity.ERROR]),
        ("sample[1]", []),
        ("rounded(sample[0])", [Severity.ERROR]),
        ("measured(sample[1])", []),
        ("read_frames()", []),
        ("frames", [Severity.ERROR]),
    ],
)
def test_shared_guard_requires_present_values(
    tmp_path: Path, measured_value: str, expected_severities: list[DiagnosticSeverity]
) -> None:
    source = tmp_path / "playback.py"
    source.write_text(
        "from capture import read_frames\n"
        + _RECORD
        + f"""\
def rounded(value: float) -> int:
    return round(value)

def measured(value: float | None) -> int | None:
    return None if value is None else rounded(value)

def playback(frames: int, sample: tuple[int, int | None], *, recording: bool) -> PlaybackCounts:
    return PlaybackCounts(
        audio_frames=frames if recording else None,
        dropped_frames={measured_value} if recording else None,
    )
""",
        encoding="utf-8",
    )

    assert [item.severity for item in analyze([PreferOptionalFieldGroup.id], [source])] == expected_severities


@pytest.mark.parametrize(
    ("sample_type", "field_type", "audio_frames", "dropped_frames", "expected_count"),
    [
        ("tuple[int]", "int", "sample[0] if recording else None", "0 if recording else None", 1),
        ("tuple[int, int]", "int", "sample[-1] if recording else None", "0 if recording else None", 1),
        ("tuple[int, ...]", "int", "sample[-1] if recording else None", "0 if recording else None", 1),
        (
            "tuple[int, *tuple[int | None, ...]]",
            "int",
            "sample[0] if recording else None",
            "0 if recording else None",
            1,
        ),
        (
            "tuple[*tuple[int | None, ...], int]",
            "int",
            "sample[-1] if recording else None",
            "0 if recording else None",
            1,
        ),
        (
            "tuple[int, *tuple[int | None, ...]]",
            "int",
            "sample[-1] if recording else None",
            "0 if recording else None",
            0,
        ),
        ("list[int]", "list[int]", "sample if recording else None", "0 if recording else None", 1),
        ("int | None", "int", "sample if sample is not None else None", "0 if sample is not None else None", 1),
        ("int | None", "int", "None if sample is None else sample", "None if sample is None else 0", 1),
    ],
)
def test_guarded_values_proven_by_type_or_identity_check(
    tmp_path: Path, *, sample_type: str, field_type: str, audio_frames: str, dropped_frames: str, expected_count: int
) -> None:
    source = tmp_path / "playback.py"
    model = _RECORD.replace("audio_frames: NonNegativeInt", f"audio_frames: {field_type}")
    source.write_text(
        model
        + f"""\
def playback(sample: {sample_type}, *, recording: bool) -> PlaybackCounts:
    return PlaybackCounts(audio_frames={audio_frames}, dropped_frames={dropped_frames})
""",
        encoding="utf-8",
    )

    diagnostics = analyze([PreferOptionalFieldGroup.id], [source])
    assert [item.severity for item in diagnostics] == [Severity.ERROR] * expected_count


@pytest.mark.parametrize(
    ("old_field", "new_field"),
    [
        ("audio_frames: NonNegativeInt | None", 'audio_frames: NonNegativeInt | None = Field(alias="frames")'),
        (
            "audio_frames: NonNegativeInt | None",
            "audio_frames: Annotated[NonNegativeInt | None, BeforeValidator(lambda value: value or 0)]",
        ),
        (
            "dropped_frames: NonNegativeInt | None",
            (
                "dropped_frames: NonNegativeInt | None\n\n"
                '    @model_validator(mode="after")\n'
                "    def validate_counts(self):\n"
                "        return self"
            ),
        ),
    ],
)
def test_model_hooks_abstain(tmp_path: Path, old_field: str, new_field: str) -> None:
    source = tmp_path / "playback.py"
    model = _RECORD.replace(old_field, new_field)
    source.write_text(f"{model}\n{_ABSENT}\n{_PRESENT}\n", encoding="utf-8")

    assert analyze([PreferOptionalFieldGroup.id], [source]) == []


def test_literal_tag_owns_presence(tmp_path: Path) -> None:
    source = tmp_path / "playback.py"
    model = _RECORD.replace("    audio_frames:", '    status: Literal["absent", "present"]\n    audio_frames:')
    absent = _ABSENT.replace("PlaybackCounts(", 'PlaybackCounts(status="absent", ')
    present = _PRESENT.replace("PlaybackCounts(", 'PlaybackCounts(status="present", ')
    source.write_text(f"{model}\n{absent}\n{present}\n", encoding="utf-8")

    assert analyze([PreferOptionalFieldGroup.id], [source]) == []
