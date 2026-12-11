from __future__ import annotations

from typing import TYPE_CHECKING

from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.validator_returns_witness import ValidatorReturnsWitness


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


def _run_project(files: dict[str, str], focus: str, tmp_path: Path) -> list[Diagnostic]:
    root = tmp_path / "repo"
    written: list[Path] = []
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(target)
    focus_path = (root / focus).resolve()
    return [d for d in analyze([ValidatorReturnsWitness.id], written) if d.path.resolve() == focus_path]


def test_documented_examples() -> None:
    verify_native_rule(ValidatorReturnsWitness, analyze)


def test_flags_true_or_raise_otp_validator_replay(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/validators.py": (
            "import re\n\n"
            "class OtpFormatError(ValueError):\n"
            "    pass\n\n"
            "def validate_otp_code(otp: str) -> bool:\n"
            '    if not re.fullmatch(r"\\d{6}", otp):\n'
            "        raise OtpFormatError(otp)\n"
            "    return True\n"
        ),
        "app/service.py": (
            "from app.validators import validate_otp_code\n\n"
            "async def submit_otp(client: object, passcode: str) -> None:\n"
            "    validate_otp_code(passcode)\n"
            "    await client.confirm_otp(otp=passcode)\n"
        ),
    }

    findings = _run_project(files, "app/service.py", tmp_path)

    assert len(findings) == 1
    assert findings[0].code == "SARJ798"
    assert findings[0].severity is Severity.WARNING
    assert findings[0].line == 4


def test_flags_none_returning_validate_prefix_helper(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/billing.py": (
            "def validate_amount(raw: str) -> None:\n"
            "    if not raw.isdigit():\n"
            "        raise ValueError(raw)\n\n"
            "def charge(gateway: object, amount: str) -> None:\n"
            "    validate_amount(amount)\n"
            "    gateway.submit(amount)\n"
        ),
    }

    findings = _run_project(files, "app/billing.py", tmp_path)

    assert len(findings) == 1
    assert findings[0].line == 6


def test_allows_parser_returning_refined_witness(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            "from typing import NewType\n\n"
            'OtpCode = NewType("OtpCode", str)\n\n'
            "def parse_otp(raw: str) -> OtpCode:\n"
            "    if len(raw) != 6:\n"
            "        raise ValueError(raw)\n"
            "    return OtpCode(raw)\n\n"
            "def submit(client: object, raw: str) -> None:\n"
            "    otp = parse_otp(raw)\n"
            "    client.confirm(otp=otp)\n"
        ),
    }

    assert _run_project(files, "app/service.py", tmp_path) == []


def test_allows_bool_predicate_that_returns_false(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def check_code(raw: str) -> bool:\n"
            "    if not raw:\n"
            "        raise ValueError(raw)\n"
            "    if len(raw) != 6:\n"
            "        return False\n"
            "    return True\n\n"
            "def submit(client: object, raw: str) -> None:\n"
            "    check_code(raw)\n"
            "    client.confirm(raw)\n"
        ),
    }

    assert _run_project(files, "app/service.py", tmp_path) == []


def test_abstains_on_branch_local_validator_not_dominating_consumer(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def validate_token(raw: str) -> None:\n"
            "    if not raw:\n"
            "        raise ValueError(raw)\n\n"
            "def submit(client: object, raw: str, strict: bool) -> None:\n"
            "    if strict:\n"
            "        validate_token(raw)\n"
            "    client.send(raw)\n"
        ),
    }

    assert _run_project(files, "app/service.py", tmp_path) == []


def test_abstains_on_logger_only_consumer_and_script_paths(tmp_path: Path) -> None:
    source = (
        "def validate_token(raw: str) -> None:\n"
        "    if not raw:\n"
        "        raise ValueError(raw)\n\n"
        "def handle(logger: object, raw: str) -> None:\n"
        "    validate_token(raw)\n"
        "    logger.info(raw)\n"
    )
    assert _run_project({"app/__init__.py": "", "app/handler.py": source}, "app/handler.py", tmp_path) == []

    script_source = (
        "def validate_token(raw: str) -> None:\n"
        "    if not raw:\n"
        "        raise ValueError(raw)\n\n"
        "def run(client: object, raw: str) -> None:\n"
        "    validate_token(raw)\n"
        "    client.send(raw)\n"
    )
    assert _run_project({"scripts/check.py": script_source}, "scripts/check.py", tmp_path) == []


def test_respects_inline_suppression(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def validate_code(raw: str) -> None:\n"
            "    if not raw:\n"
            "        raise ValueError(raw)\n\n"
            "def send(client: object, raw: str) -> None:\n"
            "    validate_code(raw)  # sarj-noqa: SARJ798 -- legacy protocol\n"
            "    client.send(raw)\n"
        ),
    }

    assert _run_project(files, "app/service.py", tmp_path) == []
