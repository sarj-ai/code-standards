from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_exception_propagation import PreferExceptionPropagation


_WRAPPER = "try:\n    send()\nexcept Exception as error:\n    raise RuntimeError(str(error)) from error\n"


def test_documented_examples() -> None:
    verify_native_rule(PreferExceptionPropagation, analyze)


@pytest.mark.parametrize(
    "source",
    [
        _WRAPPER,
        _WRAPPER.replace(" from error", ""),
        _WRAPPER.replace("RuntimeError", "ValueError"),
        _WRAPPER.replace("str(error)", "f'{error}'"),
        _WRAPPER.replace("str(error)", "f'{error!s}'"),
        _WRAPPER.replace("    raise", "    message = str(error)\n    raise").replace(
            "RuntimeError(str(error))", "RuntimeError(message)"
        ),
        "async def send_once():\n"
        + "\n".join("    " + line for line in _WRAPPER.replace("    send()", "    await send()").splitlines())
        + "\n",
    ],
    ids=["chained", "implicit-chain", "value-error", "fstring", "str-conversion", "message-local", "async"],
)
def test_message_only_wrappers_block(tmp_path: Path, source: str) -> None:
    path = tmp_path / "send.py"
    path.write_text(source)
    findings = analyze(["prefer-exception-propagation"], [path])
    assert [(finding.code, finding.severity, finding.fixes) for finding in findings] == [
        ("SARJ585", Severity.ERROR, ())
    ]


@pytest.mark.parametrize(
    "source",
    [
        "send()\n",
        _WRAPPER.replace("raise RuntimeError(str(error)) from error", "raise"),
        _WRAPPER.replace("raise RuntimeError(str(error)) from error", "raise error"),
        _WRAPPER.replace("RuntimeError", "TaskFailureError"),
        _WRAPPER.replace("RuntimeError(str(error))", "RuntimeError(str(error), retriable=True)"),
        _WRAPPER.replace("str(error)", "f'Provider failed: {error}'"),
        _WRAPPER.replace("str(error)", "f'{error!r}'"),
        _WRAPPER.replace("str(error)", "f'{error:>10}'"),
        _WRAPPER.replace("    raise", "    log(error)\n    raise"),
        _WRAPPER.replace("    raise", "    cleanup()\n    raise"),
        _WRAPPER.replace("    raise", "    if retriable(error):\n        retry()\n    raise"),
        _WRAPPER.replace("str(error)", "message_for(error)"),
        _WRAPPER.replace("from error", "from other"),
        "RuntimeError = DomainError\n" + _WRAPPER,
        "str = format_error\n" + _WRAPPER,
        "from unknown import *\n" + _WRAPPER,
    ],
    ids=[
        "propagated",
        "bare-raise",
        "named-raise",
        "domain-error",
        "retry-metadata",
        "context-fstring",
        "repr",
        "format",
        "logging",
        "cleanup",
        "retry",
        "computed-message",
        "other-cause",
        "shadowed-error",
        "shadowed-str",
        "wildcard",
    ],
)
def test_preserves_error_contracts(tmp_path: Path, source: str) -> None:
    path = tmp_path / "send.py"
    path.write_text(source)
    assert not analyze(["prefer-exception-propagation"], [path])


def test_exact_code_suppression(tmp_path: Path) -> None:
    path = tmp_path / "send.py"
    path.write_text(
        _WRAPPER.replace(
            "except Exception as error:",
            "except Exception as error:  # sarj-noqa: SARJ585 -- documented public exception contract",
        )
    )
    assert not analyze(["prefer-exception-propagation"], [path])


def test_malformed_source_preserves_engine_parse_failure(tmp_path: Path) -> None:
    path = tmp_path / "broken.py"
    path.write_text("def broken(:\n")
    assert PreferExceptionPropagation().check_context(PythonFileContext(path, path.read_text())) == []
    with pytest.raises(ValueError, match="could not be parsed"):
        analyze(["prefer-exception-propagation"], [path])


@pytest.mark.parametrize(
    "source",
    [
        _WRAPPER.replace("from error", "from None"),
        _WRAPPER.replace("str(error)", "'Provider failed'"),
        _WRAPPER + "finally:\n    cleanup()\n",
        _WRAPPER + "except OtherError:\n    recover()\n",
        "try:\n    execute()\nexcept FAILURES:\n    message = 'Operation failed'\n    raise SystemExit(message) from None\n",
        "import builtins as errors\ntry:\n    execute()\nexcept OSError:\n    raise errors.ValueError('Failed') from None\n",
        "from builtins import SystemExit as Exit\ntry:\n    execute()\nexcept OSError:\n    raise Exit('Failed')\n",
    ],
)
def test_generic_message_replacements_are_errors(tmp_path: Path, source: str) -> None:
    path = tmp_path / "send.py"
    path.write_text(source)
    findings = analyze(["prefer-exception-propagation"], [path])
    assert [(finding.code, finding.severity) for finding in findings] == [("SARJ585", Severity.ERROR)]


@pytest.mark.parametrize(
    "prefix",
    [
        "RuntimeError = First\nRuntimeError = Second\n",
        "from one import RuntimeError\nfrom two import RuntimeError\n",
    ],
)
def test_ambiguous_shadowed_error_is_not_a_builtin(tmp_path: Path, prefix: str) -> None:
    path = tmp_path / "send.py"
    path.write_text(prefix + _WRAPPER)
    assert not analyze(["prefer-exception-propagation"], [path])


@pytest.mark.parametrize(
    ("code", "expected"),
    [("SARJ585", 0), ("SARJ542", 1)],
    ids=["own-header-exception", "another-rule-does-not-suppress"],
)
def test_multiline_header_keeps_its_exact_formatter_stable_exception(code: str, expected: int) -> None:
    source = (
        "try:\n    send()\nexcept (\n    OSError\n"
        f") as error:  # sarj-noqa: {code} -- Preserve the established sanitized public rejection contract.\n"
        "    raise ValueError('Failed') from error\n"
    )
    assert len(PreferExceptionPropagation().check(Path("app.py"), source)) == expected


_EMBEDDER = (
    "class EmbedderError(Exception):\n    pass\n"
    "def embed(values: list[str]) -> list[float]:\n"
    "    try:\n        return [float(value) for value in values]\n"
    "    except ValueError as error:\n        raise EmbedderError(str(error)) from error\n"
)


def _project(tmp_path: Path, files: dict[str, str]) -> list[Diagnostic]:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.0.0'\n")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").touch()
    for name, source in files.items():
        (package / name).write_text(source)
    return analyze([PreferExceptionPropagation.id], sorted(package.glob("*.py")))


def test_relabel_that_a_caller_handles_should_return_a_result(tmp_path: Path) -> None:
    caller = (
        "from app.embedding import EmbedderError, embed\n"
        "def search(values: list[str]) -> list[float]:\n    try:\n        return embed(values)\n"
        "    except EmbedderError:\n        return []\n"
    )
    [finding] = _project(tmp_path, {"embedding.py": _EMBEDDER, "search.py": caller})
    assert finding.line == 6
    assert finding.severity is Severity.ERROR
    assert "typed result variant" in finding.message


def test_relabel_that_no_handler_names_should_propagate(tmp_path: Path) -> None:
    [finding] = _project(tmp_path, {"embedding.py": _EMBEDDER})
    assert "Remove the handler so the original exception propagates" in finding.message


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("class EmbedderError(Exception):\n    pass\n", "class EmbedderError(Exception):\n    retriable = True\n"),
        ("EmbedderError(str(error))", "EmbedderError(str(error), values)"),
        ("EmbedderError(str(error))", "EmbedderError(f'{len(values)} values: {error}')"),
        ("EmbedderError(str(error))", "EmbedderError(message=str(error))"),
        ("from error", "from other"),
        ("        raise EmbedderError", "        log(error)\n        raise EmbedderError"),
    ],
)
def test_relabel_with_data_or_context_is_allowed(old: str, new: str) -> None:
    assert PreferExceptionPropagation().check(Path("app/embedding.py"), _EMBEDDER.replace(old, new)) == []


def test_relabel_without_the_project_names_both_remedies() -> None:
    [finding] = PreferExceptionPropagation().check(Path("app/embedding.py"), _EMBEDDER)
    assert "propagate, or return a typed result variant" in finding.message


def test_relabel_into_an_application_mapped_class_is_the_http_protocol(tmp_path: Path) -> None:
    app = (
        "from fastapi import FastAPI\nfrom app.embedding import EmbedderError\napp = FastAPI()\n"
        "@app.exception_handler(EmbedderError)\nasync def unavailable(request, error):\n    return None\n"
    )
    assert _project(tmp_path, {"embedding.py": _EMBEDDER, "main.py": app}) == []


_MAPPED_BASE = (
    "from fastapi import FastAPI\nfrom app.embedding import ClientError\napp = FastAPI()\n"
    "@app.exception_handler(ClientError)\nasync def failed(request, error):\n    return None\n"
)


@pytest.mark.parametrize(("named", "expected"), [(False, 0), (True, 1)])
def test_relabel_into_a_subclass_of_a_mapped_base_reports_when_callers_name_it(
    tmp_path: Path, *, named: bool, expected: int
) -> None:
    embedding = _EMBEDDER.replace(
        "class EmbedderError(Exception):", "class ClientError(Exception):\n    pass\nclass EmbedderError(ClientError):"
    )
    files = {"embedding.py": embedding, "main.py": _MAPPED_BASE}
    if named:
        files["search.py"] = (
            "from app.embedding import EmbedderError, embed\n"
            "def search(values: list[str]) -> list[float]:\n    try:\n        return embed(values)\n"
            "    except EmbedderError:\n        return []\n"
        )
    assert len(_project(tmp_path, files)) == expected


_MODEL = (
    "from datetime import timedelta\nfrom typing import Annotated\nfrom zoneinfo import ZoneInfo, ZoneInfoNotFoundError\n"
    "from pydantic import AfterValidator, BaseModel, field_validator, model_validator\n"
    "class Window(BaseModel):\n    timezone: str\n    @model_validator(mode='after')\n    def check(self):\n"
    "        try:\n            ZoneInfo(self.timezone)\n        except ZoneInfoNotFoundError:\n"
    "            raise ValueError('invalid timezone') from None\n        return self\n"
    "def _finite(value: float) -> float:\n    try:\n        timedelta(seconds=value)\n"
    "    except OverflowError as error:\n        raise ValueError('not representable') from error\n    return value\n"
    "Seconds = Annotated[float, AfterValidator(_finite)]\n"
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_MODEL, []),
        (
            _MODEL.replace("    @model_validator(mode='after')\n", "").replace("AfterValidator(_finite)", "_finite"),
            [10, 16],
        ),
        (_MODEL.replace("ZoneInfoNotFoundError:", "ValueError:"), [11]),
        (_MODEL.replace("raise ValueError('not", "raise RuntimeError('not"), [17]),
    ],
    ids=["validators", "plain-functions", "value-error-relabel", "non-validation-error"],
)
def test_validator_conversion_into_value_error_abstains(tmp_path: Path, source: str, expected: list[int]) -> None:
    path = tmp_path / "window.py"
    path.write_text(source)
    assert sorted(finding.line for finding in analyze(["prefer-exception-propagation"], [path])) == expected


_CONTEXTUAL_VALIDATOR = (
    "from pydantic import BaseModel, field_validator\n"
    "class Address(BaseModel):\n    port: str\n"
    "    @field_validator('port')\n    @classmethod\n"
    "    def validate_port(cls, port: str) -> str:\n"
    "        try:\n            int(port)\n        except ValueError as error:\n"
    "            message = 'Port must be a decimal integer'\n"
    "            raise ValueError(message) from error\n        return port\n"
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (_CONTEXTUAL_VALIDATOR, 0),
        (_CONTEXTUAL_VALIDATOR.replace("    @field_validator('port')\n", ""), 1),
        (_CONTEXTUAL_VALIDATOR.replace("'Port must be a decimal integer'", "str(error)"), 1),
        (_CONTEXTUAL_VALIDATOR.replace("'Port must be a decimal integer'", "''"), 1),
        (_CONTEXTUAL_VALIDATOR.replace("from error", "from None"), 1),
    ],
    ids=["contextual-validation", "ordinary-method", "copied-message", "empty-message", "hidden-cause"],
)
def test_chained_validation_context_preserves_meaningful_messages(source: str, expected: int) -> None:
    assert len(PreferExceptionPropagation().check(Path("app/address.py"), source)) == expected
