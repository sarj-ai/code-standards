from pathlib import Path

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_stringified_optional import NoStringifiedOptional


def _run(source: str, tmp_path: Path) -> list[tuple[str, Severity]]:
    target = tmp_path / "app" / "service.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    diagnostics = analyze(["no-stringified-optional"], [target], root=tmp_path)
    return [(diagnostic.code, diagnostic.severity) for diagnostic in diagnostics]


def test_documented_examples() -> None:
    verify_native_rule(NoStringifiedOptional, analyze)


def test_reports_error_for_str_and_fstring_into_dict_and_constructor(tmp_path: Path) -> None:
    source = """
from pydantic import BaseModel


class Request(BaseModel):
    code: str | None = None


def build(code: str | None) -> Request:
    text = f"{code}"
    return Request(code=text)


def payload(tag: str | None) -> dict[str, str]:
    return {"tag": str(tag)}
"""
    assert _run(source, tmp_path) == [("SARJ711", Severity.ERROR), ("SARJ711", Severity.ERROR)]


def test_abstains_when_narrowed_by_match_or_none_check(tmp_path: Path) -> None:
    source = """
from pydantic import BaseModel


class Request(BaseModel):
    code: str | None = None


def via_match(code: str | None) -> Request:
    match code:
        case str():
            return Request(code=str(code))
        case None:
            return Request(code=None)


def via_if(code: str | None) -> dict[str, str]:
    if code is None:
        return {}
    return {"code": str(code)}


def non_optional(code: str) -> dict[str, str]:
    return {"code": str(code)}
"""
    assert _run(source, tmp_path) == []


def test_reports_s_conversion_str_keyword_and_annotated_local(tmp_path: Path) -> None:
    source = """
from pydantic import BaseModel


class Request(BaseModel):
    code: str | None = None


def via_annotated_and_conversion(code: str | None) -> Request:
    text: str = f"{code!s}"
    return Request(code=text)


def via_str_keyword(tag: str | None) -> dict[str, str]:
    return {"tag": str(object=tag)}
"""
    assert _run(source, tmp_path) == [("SARJ711", Severity.ERROR), ("SARJ711", Severity.ERROR)]


def test_abstains_on_annotated_rebinding(tmp_path: Path) -> None:
    source = """
def via_rebind(tag: str | None) -> dict[str, str]:
    tag: str = "fixed"
    return {"tag": str(tag)}
"""
    assert _run(source, tmp_path) == []
