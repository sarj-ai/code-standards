from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_mirror_model import NoMirrorModel


_ENUMS = "from enum import StrEnum\n\n\nclass Channel(StrEnum):\n    SMS = 'sms'\n"
_OTP = """\
import pydantic

from app.enums import Channel


class OtpChallenge(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")

    otp_id: str
    expiry_time: int
    masked_phone: str
    channel: Channel = Channel.SMS
"""


def test_documented_examples() -> None:
    verify_native_rule(NoMirrorModel, analyze)


def _project(root: Path, mirror: str, original: str = _OTP) -> list[tuple[str, int]]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "app/__init__.py": '"""Application."""\n',
        "app/enums.py": _ENUMS,
        "app/vendor.py": original,
        "app/models.py": mirror,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted((item.path.relative_to(root).as_posix(), item.line) for item in analyze([NoMirrorModel.id], paths))


_FIELDS = "    otp_id: str\n    expiry_time: int\n    masked_phone: str\n    channel: Channel = Channel.SMS\n"
_HEAD = "from pydantic import BaseModel\n\nfrom app.enums import Channel\nfrom app.vendor import OtpChallenge\n\n\n"


@pytest.mark.parametrize(
    "mirror",
    [
        _HEAD + "class GenericOtpResponse(BaseModel):\n" + _FIELDS,
        _HEAD + "class GenericOtpResponse(BaseModel, frozen=True):\n" + _FIELDS + "\n    def label(self) -> str:\n"
        "        return self.masked_phone\n",
        _HEAD.replace("from app.enums import Channel\n", "import app.enums\n")
        + "class GenericOtpResponse(BaseModel):\n"
        + _FIELDS.replace("Channel", "app.enums.Channel"),
    ],
    ids=["same-fields", "plain-method-and-config", "qualified-spelling"],
)
def test_reports_a_mirror_of_an_imported_model(tmp_path: Path, mirror: str) -> None:
    assert _project(tmp_path, mirror) == [("app/models.py", 7)]


@pytest.mark.parametrize(
    "mirror",
    [
        _HEAD + "class GenericOtpResponse(BaseModel):\n" + _FIELDS.replace("expiry_time: int", "expiry_time: float"),
        _HEAD + "class GenericOtpResponse(BaseModel):\n" + _FIELDS + "    attempts: int\n",
        _HEAD + "class GenericOtpResponse(BaseModel):\n" + _FIELDS.replace(" = Channel.SMS", ""),
        _HEAD + "class GenericOtpResponse(BaseModel):\n" + _FIELDS.replace("    masked_phone: str\n", ""),
        _HEAD.replace("from app.enums import Channel\n", "")
        + "class Channel(str):\n    SMS = 'sms'\n\n\nclass GenericOtpResponse(BaseModel):\n"
        + _FIELDS,
        _HEAD + "class GenericOtpResponse(OtpChallenge):\n" + _FIELDS,
        _HEAD + "class GenericOtpResponse(BaseModel):\n" + _FIELDS + "\n    @pydantic.field_validator('otp_id')\n"
        "    @classmethod\n    def _strip(cls, value: str) -> str:\n        return value.strip()\n",
        _HEAD
        + "class GenericOtpResponse(BaseModel):\n"
        + _FIELDS.replace("otp_id: str", "otp_id: str = pydantic.Field(alias='otpId')"),
        _HEAD.replace("from app.vendor import OtpChallenge\n", "") + "class GenericOtpResponse(BaseModel):\n" + _FIELDS,
    ],
    ids=[
        "different-type",
        "extra-field",
        "different-default",
        "fewer-fields",
        "same-name-local-type",
        "subclass",
        "validator",
        "alias",
        "not-imported",
    ],
)
def test_accepts_a_model_that_differs(tmp_path: Path, mirror: str) -> None:
    assert (
        _project(
            tmp_path,
            mirror.replace("from pydantic import BaseModel\n", "import pydantic\nfrom pydantic import BaseModel\n"),
        )
        == []
    )


def test_skips_shapes_that_are_not_plain_models(tmp_path: Path) -> None:
    typed_dict = _OTP.replace("pydantic.BaseModel", "TypedDict").replace(
        "import pydantic\n", "import pydantic\nfrom typing import TypedDict\n"
    )
    typed_dict = typed_dict.replace('    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")\n\n', "")
    mirror = _HEAD + "class GenericOtpResponse(BaseModel):\n" + _FIELDS
    assert _project(tmp_path, mirror, typed_dict) == []


def test_alias_generator_in_shared_config_is_skipped(tmp_path: Path) -> None:
    original = _OTP.replace(
        '    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")\n',
        "    model_config = _CAMEL\n",
    ).replace("class OtpChallenge", "_CAMEL = pydantic.ConfigDict(alias_generator=str.upper)\n\n\nclass OtpChallenge")
    mirror = _HEAD + "class GenericOtpResponse(BaseModel):\n" + _FIELDS
    assert _project(tmp_path, mirror, original) == []


def test_test_modules_are_ignored(tmp_path: Path) -> None:
    mirror = _HEAD + "class GenericOtpResponse(BaseModel):\n" + _FIELDS
    root = tmp_path
    _project(root, "")
    test_file = root / "tests" / "test_models.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(mirror, encoding="utf-8")
    assert list(analyze([NoMirrorModel.id], [test_file, root / "app" / "vendor.py"])) == []


_DIRECTED = """\
import pydantic

from app.enums import Channel


class ChannelDirected[Payload](pydantic.BaseModel):
    channel: Channel
    data: Payload


class ResendParams(pydantic.BaseModel):
    channel: Channel
"""
_DIRECTED_HEAD = "import pydantic\n\nfrom app.enums import Channel\nfrom app.vendor import ResendParams\n\n\n"


@pytest.mark.parametrize(
    "mirror",
    [
        _DIRECTED_HEAD
        + "class ChannelDirected[Payload](pydantic.BaseModel):\n    channel: Channel\n    data: Payload\n",
        _DIRECTED_HEAD.replace("import ResendParams", "import ChannelDirected")
        + "class ResendParams(pydantic.BaseModel):\n    channel: Channel\n",
    ],
    ids=["generic-namesake", "single-field-namesake"],
)
def test_reports_a_namesake_copy_from_an_imported_module(tmp_path: Path, mirror: str) -> None:
    assert _project(tmp_path, mirror, _DIRECTED) == [("app/models.py", 7)]


@pytest.mark.parametrize(
    "mirror",
    [
        _DIRECTED_HEAD + "class ChannelDirected[Body](pydantic.BaseModel):\n    channel: Channel\n    data: Body\n",
        _DIRECTED_HEAD + "class ChannelDirected[Payload](pydantic.BaseModel):\n    channel: str\n    data: Payload\n",
        _DIRECTED_HEAD + "class ResendRequest(pydantic.BaseModel):\n    channel: Channel\n",
        _DIRECTED_HEAD.replace("from app.vendor import ResendParams\n", "")
        + "class ResendParams(pydantic.BaseModel):\n    channel: Channel\n",
    ],
    ids=["renamed-type-parameter", "different-field-type", "different-name", "module-not-imported"],
)
def test_accepts_a_namesake_that_differs_or_is_not_imported_from(tmp_path: Path, mirror: str) -> None:
    assert _project(tmp_path, mirror, _DIRECTED) == []
