from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_fail_open_settings import NoFailOpenSettings


def test_emits_error_severity(tmp_path: Path) -> None:
    target = tmp_path / "settings.py"
    target.write_text(
        "from pydantic import Field, ValidationError\n"
        "from pydantic_settings import BaseSettings\n\n"
        "class Settings(BaseSettings):\n"
        "    secret: str = Field(alias='SECRET')\n"
        "    allowed_origins: list[str] = ['*']\n\n"
        "def load() -> Settings | None:\n"
        "    try:\n"
        "        return Settings()\n"
        "    except ValidationError:\n"
        "        return None\n",
        encoding="utf-8",
    )
    findings = analyze([NoFailOpenSettings.id], [target])
    assert len(findings) == 2
    assert all(finding.severity is Severity.ERROR for finding in findings)


_LOAD = (
    "from pydantic import Field, ValidationError\n"
    "from pydantic_settings import BaseSettings\n\n"
    "class Settings(BaseSettings):\n"
    "    secret: str = Field(alias='SECRET')\n\n"
)


@pytest.mark.parametrize(
    ("handlers", "expected"),
    [
        ("except ValueError:\n    settings = None\n", 1),
        ("except (OSError, Exception):\n    settings = None\n", 1),
        ("except BaseException:\n    settings = None\n", 1),
        ("except:\n    settings = None\n", 1),
        ("except ValidationError:\n    settings: Settings | None = None\n", 1),
        ("except OSError:\n    settings = None\n", 0),
        ("except Exception:\n    raise SystemExit(1)\n", 0),
        ("except Exception:\n    settings = None\n    raise\n", 0),
        ("except ValidationError:\n    raise\nexcept Exception:\n    settings = None\n", 0),
        ("except OSError:\n    raise\nexcept Exception:\n    settings = None\n", 1),
    ],
)
def test_first_handler_that_catches_a_validation_error_decides(tmp_path: Path, handlers: str, expected: int) -> None:
    target = tmp_path / "settings.py"
    target.write_text(f"{_LOAD}try:\n    settings = Settings()\n{handlers}", encoding="utf-8")
    assert len(analyze([NoFailOpenSettings.id], [target])) == expected


@pytest.mark.parametrize(
    ("handler_body", "expected"),
    [
        ("        if not strict:\n            return None\n        raise\n", 1),
        ("        if not strict:\n            return\n        raise\n", 1),
        ("        if dev:\n            settings = None\n        else:\n            raise\n", 1),
        ("        with suppress_logs():\n            return None\n", 1),
        (
            "        match env:\n            case 'dev':\n                return None\n            case _:\n                raise\n",
            1,
        ),
        ("        if cond:\n            settings = None\n        raise\n", 0),
        ("        if cond:\n            return fallback\n        else:\n            raise\n", 0),
        ("        def helper() -> None:\n            return None\n        raise\n", 0),
        ("        try:\n            return None\n        finally:\n            raise\n", 0),
        ("        settings = None\n        return fallback\n", 0),
        (
            "        last_err = None\n        for item in fallbacks:\n            return item\n        else:\n            raise\n",
            0,
        ),
        (
            "        for item in fallbacks:\n            continue\n            return None\n        raise\n",
            0,
        ),
        (
            "        settings = None\n        for item in fallbacks:\n            break\n        else:\n            raise\n",
            1,
        ),
        (
            "        settings = None\n        match env:\n            case 'a' | _:\n                raise\n",
            0,
        ),
    ],
)
def test_nested_control_flow_in_validation_handler(tmp_path: Path, handler_body: str, expected: int) -> None:
    target = tmp_path / "settings.py"
    source = (
        f"{_LOAD}"
        "def load(\n"
        "    strict: bool, dev: bool, cond: bool, env: str, fallback: Settings, fallbacks: list[Settings]\n"
        ") -> Settings | None:\n"
        "    try:\n"
        "        return Settings()\n"
        "    except ValidationError:\n"
        f"{handler_body}"
    )
    target.write_text(source, encoding="utf-8")
    assert len(analyze([NoFailOpenSettings.id], [target])) == expected


def test_except_star_and_builtins_exception_and_model_validate(tmp_path: Path) -> None:
    target = tmp_path / "settings.py"
    source = (
        "import builtins\n"
        f"{_LOAD}"
        "def load_star() -> Settings | None:\n"
        "    settings: Settings | None = None\n"
        "    try:\n"
        "        settings = Settings()\n"
        "    except* ValidationError:\n"
        "        settings = None\n"
        "    return settings\n\n"
        "def load_validate(raw: str) -> Settings | None:\n"
        "    try:\n"
        "        return Settings.model_validate_json(raw)\n"
        "    except builtins.ValueError:\n"
        "        return None\n"
    )
    target.write_text(source, encoding="utf-8")
    assert len(analyze([NoFailOpenSettings.id], [target])) == 2


def test_non_settings_named_subclass_imported_across_modules(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\nversion = "0.1.0"\n', encoding="utf-8")
    pkg = tmp_path / "demo"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "config.py").write_text(
        "from pydantic_settings import BaseSettings\n\nclass AppConfig(BaseSettings):\n    secret: str\n",
        encoding="utf-8",
    )
    loader = pkg / "loader.py"
    loader.write_text(
        "from pydantic import ValidationError\n"
        "from demo.config import AppConfig\n\n"
        "def load() -> AppConfig | None:\n"
        "    try:\n"
        "        return AppConfig()\n"
        "    except ValidationError:\n"
        "        return None\n",
        encoding="utf-8",
    )
    assert len(analyze([NoFailOpenSettings.id], [pkg / "config.py", loader])) == 1


def test_nested_def_inside_try_does_not_count_as_settings_load(tmp_path: Path) -> None:
    target = tmp_path / "settings.py"
    target.write_text(
        f"{_LOAD}"
        "def load() -> None:\n"
        "    try:\n"
        "        def make() -> Settings:\n"
        "            return Settings()\n"
        "        _ = make\n"
        "    except ValidationError:\n"
        "        return None\n",
        encoding="utf-8",
    )
    assert analyze([NoFailOpenSettings.id], [target]) == []


def test_shadowed_builtin_exception_does_not_catch_a_validation_error(tmp_path: Path) -> None:
    target = tmp_path / "settings.py"
    target.write_text(
        f"from app.errors import ValueError\n{_LOAD}"
        "try:\n    settings = Settings()\nexcept ValueError:\n    settings = None\n",
        encoding="utf-8",
    )
    assert analyze([NoFailOpenSettings.id], [target]) == []


@pytest.mark.parametrize(
    ("preamble", "field_line", "expected"),
    [
        ("ORIGINS = ['*']", "allowed_origins: list[str] = ORIGINS", 1),
        ("ORIGINS: list[str] = ['*']", "allowed_origins: list[str] = Field(default=ORIGINS)", 1),
        ("ORIGINS = ('*',)", "allowed_origins: list[str] = Field(default_factory=lambda: ORIGINS)", 1),
        ("ORIGINS = ['https://app.example']", "allowed_origins: list[str] = ORIGINS", 0),
        ("ORIGINS = []", "allowed_origins: list[str] = ORIGINS", 0),
        ("", "allowed_origins: frozenset[str] = frozenset({'*'})", 1),
        ("", "allowed_origins: frozenset[str] = frozenset(['*'])", 1),
        ("", "allowed_origins: frozenset[str] = frozenset('*')", 1),
        ("", "allowed_origins: set[str] = Field(default_factory=lambda: set(['*']))", 1),
        ("", "allowed_origins: tuple[str, ...] = tuple(['*'])", 1),
        ("", "allowed_origins: frozenset[str] = frozenset({'https://app.example'})", 0),
        ("from custom import frozenset", "allowed_origins: object = frozenset({'*'})", 0),
        ("STAR = '*'", "allowed_origins: list[str] = [STAR]", 1),
        ("ORIGINS = ('*',)", "allowed_origins: list[str] = [*ORIGINS]", 1),
        ("A = ['*']\nB = A", "allowed_origins: list[str] = B", 1),
        ("ORIGINS = ['*']", "allowed_origins: list[str] = Field(default_factory=ORIGINS.copy)", 1),
        ("ORIGINS = ['*']", "allowed_origins: list[str] = Field(default_factory=lambda: ORIGINS.copy())", 1),
        (
            "from typing import Annotated",
            "allowed_origins: Annotated[list[str], Field(default=['*'])]",
            1,
        ),
        (
            "from typing import Annotated",
            "allowed_origins: \"Annotated[list[str], Field(default=['*'])]\"",
            1,
        ),
        (
            "from typing import Annotated\nORIGINS = ['*']",
            "allowed_origins: 'Annotated[list[str], Field(default=ORIGINS)]'",
            1,
        ),
        (
            "from typing import Annotated",
            "allowed_origins: Annotated[frozenset[str], Field(default_factory=lambda: frozenset({'*'}))]",
            1,
        ),
        (
            "from typing import Annotated",
            "allowed_origins: Annotated[list[str], Field(default=['*'])] = Field(alias='ALLOWED_ORIGINS')",
            1,
        ),
        (
            "from typing import Annotated",
            "allowed_origins: Annotated[list[str], Field(default=['*'])] = Field(...)",
            1,
        ),
        (
            "from typing import Annotated",
            "allowed_origins: Annotated[list[str], Field(default=['*'])] = Field(default=...)",
            1,
        ),
        (
            "from typing import Annotated",
            "allowed_origins: Annotated[list[str], Field(default=['*'])] = ...",
            0,
        ),
        (
            "from typing import Annotated\nOriginList = Annotated[list[str], Field(default=['*'])]",
            "allowed_origins: OriginList",
            1,
        ),
        (
            "from typing import Annotated\nOriginList = Annotated[list[str], Field(default=['*'])]",
            "allowed_origins: 'OriginList'",
            1,
        ),
        (
            "from typing import Annotated\nOriginList = Annotated[list[str], Field(default=['*'])]",
            "allowed_origins: Annotated[OriginList, Field(default=['https://app.example'])]",
            0,
        ),
        (
            "from typing import Annotated",
            "allowed_origins: Annotated[list[str], Field(default=['*']), Field(default=['https://app.example'])]",
            0,
        ),
        (
            "from typing import Annotated",
            "allowed_origins: Annotated[list[str], Field(default=['*'])] = ['https://app.example']",
            0,
        ),
        (
            "from typing import Annotated",
            "allowed_origins: Annotated[list[str], Field(default=['https://app.example'])]",
            0,
        ),
        (
            "def _default_origins() -> list[str]:\n    return ['*']",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            1,
        ),
        (
            "def _default_origins() -> frozenset[str]:\n    origins = frozenset({'*'})\n    return origins",
            "allowed_origins: frozenset[str] = Field(default_factory=_default_origins)",
            1,
        ),
        (
            "def _default_origins() -> list[str]:\n    if False:\n        return ['*']\n    return []",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            0,
        ),
        (
            "def _default_origins() -> list[str]:\n    return ['https://app.example']",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            0,
        ),
        (
            "def _default_origins() -> list[str]:\n    origins = ['*']\n    origins = ['https://app.example']\n    return origins",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            0,
        ),
        (
            "def _default_origins() -> list[str]:\n    origins = ['*']\n    origins.clear()\n    return origins",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            0,
        ),
        (
            "def _default_origins() -> list[str]:\n    origins = ['*']\n    origins[0] = 'https://app.example'\n    return origins",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            0,
        ),
        (
            "def _default_origins() -> list[str]:\n    origins = ['*']\n    match ['https://app.example']:\n        case origins:\n            pass\n    return origins",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            0,
        ),
        (
            "DEFAULT_HOST = 'https://app.example'\nORIGINS = [DEFAULT_HOST]\ndef _default_origins() -> list[str]:\n    DEFAULT_HOST = '*'\n    return ORIGINS",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            0,
        ),
        (
            "from collections.abc import Iterator\ndef _default_origins() -> Iterator[str]:\n    yield 'https://app.example'\n    return ['*']",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            0,
        ),
        (
            "def _default_origins() -> list[str]:\n    def list(x: str) -> list[str]:\n        return ['https://app.example']\n    return list('*')",
            "allowed_origins: list[str] = Field(default_factory=_default_origins)",
            0,
        ),
    ],
)
def test_wildcard_default_variants(tmp_path: Path, preamble: str, field_line: str, expected: int) -> None:
    target = tmp_path / "settings.py"
    target.write_text(
        "from pydantic import Field\nfrom pydantic_settings import BaseSettings\n\n"
        f"{preamble}\n\nclass Settings(BaseSettings):\n    {field_line}\n",
        encoding="utf-8",
    )
    assert len(analyze([NoFailOpenSettings.id], [target])) == expected
