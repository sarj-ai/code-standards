from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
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
    assert findings[0].severity is Severity.ERROR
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


def test_flags_keyword_argument_validator_call(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def validate_otp(otp: str) -> None:\n"
            "    if len(otp) != 6:\n"
            "        raise ValueError(otp)\n\n"
            "def submit(client: object, passcode: str) -> None:\n"
            "    validate_otp(otp=passcode)\n"
            "    client.confirm(otp=passcode)\n"
        ),
    }

    findings = _run_project(files, "app/service.py", tmp_path)
    assert len(findings) == 1
    assert findings[0].line == 6


def test_flags_raw_passthrough_and_predicate_validators(tmp_path: Path) -> None:
    passthrough_files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def validate_token(raw: str) -> str:\n"
            "    if not raw:\n"
            "        raise ValueError(raw)\n"
            "    return raw\n\n"
            "def forward(client: object, raw: str) -> str:\n"
            "    checked = validate_token(raw)\n"
            "    return raw\n"
        ),
    }
    assert len(_run_project(passthrough_files, "app/service.py", tmp_path)) == 1

    predicate_files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def validate_payload(raw: bytes) -> bool:\n"
            "    return len(raw) > 0\n\n"
            "class Writer:\n"
            "    def store(self, payload: bytes) -> None:\n"
            "        if not validate_payload(payload):\n"
            "            raise ValueError('bad')\n"
            "        self.payload = payload\n"
        ),
    }
    assert len(_run_project(predicate_files, "app/service.py", tmp_path)) == 1


def test_flags_widened_uuid_and_decimal_optional_types(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/billing.py": (
            "from decimal import Decimal\n"
            "from uuid import UUID\n\n"
            "def validate_uuid(raw: UUID) -> None:\n"
            "    if raw.int == 0:\n"
            "        raise ValueError(str(raw))\n\n"
            "def validate_fee(fee: Decimal | None) -> None:\n"
            "    if fee is not None and fee < 0:\n"
            "        raise ValueError(str(fee))\n\n"
            "def submit(client: object, item_id: UUID, fee: Decimal | None) -> UUID:\n"
            "    validate_uuid(item_id)\n"
            "    validate_fee(fee=fee)\n"
            "    client.record(fee)\n"
            "    return item_id\n"
        ),
    }
    findings = _run_project(files, "app/billing.py", tmp_path)
    assert len(findings) == 2


def test_allows_helper_using_first_str_param_only_as_error_label(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/checks.py": (
            "def _verify_item(label: str, item: object) -> None:\n"
            "    if item is None:\n"
            '        raise ValueError(f"{label}: missing")\n\n'
            "def run(label: str, item: object) -> str:\n"
            "    _verify_item(label, item)\n"
            "    return label\n"
        ),
    }
    assert _run_project(files, "app/checks.py", tmp_path) == []


def test_flags_validator_called_through_imported_module(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/utils/__init__.py": "",
        "app/utils/validator.py": (
            "def validate_iban(iban: str) -> bool:\n"
            "    if len(iban) != 24:\n"
            "        raise ValueError(iban)\n"
            "    return True\n"
        ),
        "app/service.py": (
            "from app.utils import validator\n\n"
            "async def verify(client: object, iban: str) -> None:\n"
            "    validator.validate_iban(iban)\n"
            "    await client.verify_account(iban)\n"
        ),
    }

    findings = _run_project(files, "app/service.py", tmp_path)

    assert [finding.line for finding in findings] == [4]


def test_imported_module_validator_wins_over_same_named_method(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/parsing.py": (
            "from typing import NewType\n\n"
            'Iban = NewType("Iban", str)\n\n'
            "def validate_iban(iban: str) -> Iban:\n"
            "    if len(iban) != 24:\n"
            "        raise ValueError(iban)\n"
            "    return Iban(iban)\n"
        ),
        "app/legacy.py": (
            "class Checker:\n"
            "    def validate_iban(self, iban: str) -> None:\n"
            "        if len(iban) != 24:\n"
            "            raise ValueError(iban)\n"
        ),
        "app/service.py": (
            "from app import parsing\n\n"
            "def verify(client: object, iban: str) -> None:\n"
            "    parsing.validate_iban(iban)\n"
            "    client.verify_account(iban)\n"
        ),
    }

    assert _run_project(files, "app/service.py", tmp_path) == []


@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        ("        return\n", 1),
        ("        raise RuntimeError from None\n", 1),
        ("        client.warn()\n", 0),
        ("        return\n    except TypeError:\n        client.warn()\n", 0),
        ("        return\n    else:\n        client.note()\n", 1),
    ],
)
def test_follows_raw_value_past_try_only_when_handlers_exit(tmp_path: Path, handler: str, expected: int) -> None:
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def validate_password(raw: str) -> None:\n"
            "    if len(raw) < 8:\n"
            "        raise ValueError(raw)\n\n"
            "def store(client: object, raw: str) -> None:\n"
            "    try:\n"
            "        validate_password(raw)\n"
            "    except ValueError:\n"
            f"{handler}"
            "    client.save(raw)\n"
        ),
    }

    assert len(_run_project(files, "app/service.py", tmp_path)) == expected


def test_reports_check_inside_try_once(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def validate_password(raw: str) -> None:\n"
            "    if len(raw) < 8:\n"
            "        raise ValueError(raw)\n\n"
            "def store(client: object, raw: str) -> None:\n"
            "    try:\n"
            "        validate_password(raw)\n"
            "        client.save(raw)\n"
            "    except ValueError:\n"
            "        return\n"
            "    client.audit(raw)\n"
        ),
    }

    assert len(_run_project(files, "app/service.py", tmp_path)) == 1


@pytest.mark.parametrize(
    ("signature", "test", "expected"),
    [
        ("raw: str, other: str", "raw != other", 0),
        ("raw: str, *, other: str", "raw != other", 0),
        ("raw: str, other: int = 4", "len(raw) != other", 1),
        ("raw: str, other: str", "not raw or raw != other", 0),
        ("raw: str, other: str", "not raw", 1),
    ],
)
def test_ignores_checks_that_only_relate_two_required_arguments(
    tmp_path: Path, signature: str, test: str, expected: int
) -> None:
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            f"def validate_match({signature}) -> None:\n"
            f"    if {test}:\n"
            "        raise ValueError(raw)\n\n"
            "def store(client: object, raw: str, other: str) -> None:\n"
            "    validate_match(raw, other=other)\n"
            "    client.save(raw)\n"
        ),
    }

    assert len(_run_project(files, "app/service.py", tmp_path)) == expected


def test_reports_validator_in_try_else(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def validate_password(raw: str) -> None:\n"
            "    if len(raw) < 8:\n"
            "        raise ValueError(raw)\n\n"
            "def store(client: object, raw: str) -> None:\n"
            "    try:\n"
            "        client.open()\n"
            "    except OSError:\n"
            "        return\n"
            "    else:\n"
            "        validate_password(raw)\n"
            "    client.save(raw)\n"
        ),
    }

    assert [finding.line for finding in _run_project(files, "app/service.py", tmp_path)] == [11]


def test_checks_consecutive_try_blocks_without_repeating_work(tmp_path: Path) -> None:
    block = "    try:\n        client.get()\n    except ValueError:\n        return\n"
    files = {
        "app/__init__.py": "",
        "app/service.py": (
            "def validate_password(raw: str) -> None:\n"
            "    if len(raw) < 8:\n"
            "        raise ValueError(raw)\n\n"
            "def store(client: object, raw: str) -> None:\n"
            "    try:\n"
            "        validate_password(raw)\n"
            "    except ValueError:\n"
            "        return\n"
            f"{block * 60}"
            "    client.save(raw)\n"
        ),
    }

    assert [finding.line for finding in _run_project(files, "app/service.py", tmp_path)] == [7]


def test_package_attribute_shadows_submodule_of_the_same_name(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "class _Parser:\n    def read(self, raw: str) -> tuple[str]: ...\n\nchecks = _Parser()\n",
        "app/checks.py": (
            "def validate_iban(iban: str) -> None:\n    if len(iban) != 24:\n        raise ValueError(iban)\n"
        ),
        "app/service.py": (
            "from app import checks\n\n"
            "def verify(client: object, iban: str) -> None:\n"
            "    checks.validate_iban(iban)\n"
            "    client.verify_account(iban)\n"
        ),
    }

    assert _run_project(files, "app/service.py", tmp_path) == []


@pytest.mark.parametrize(
    ("package", "expected"),
    [
        ("from app.impl import checker as checks\n", []),
        ("from . import checks\n", [4]),
        ("import app.checks as checks\n", [4]),
    ],
)
def test_package_import_can_bind_submodule_name_to_another_module(
    package: str, expected: list[int], tmp_path: Path
) -> None:
    files = {
        "app/__init__.py": package,
        "app/checks.py": (
            "def validate_iban(iban: str) -> None:\n    if len(iban) != 24:\n        raise ValueError(iban)\n"
        ),
        "app/impl/__init__.py": "",
        "app/impl/checker.py": "def validate_iban(iban: str) -> str:\n    return iban.strip()\n",
        "app/service.py": (
            "from app import checks\n\n"
            "def verify(client: object, iban: str) -> None:\n"
            "    checks.validate_iban(iban)\n"
            "    client.verify_account(iban)\n"
        ),
    }

    assert [finding.line for finding in _run_project(files, "app/service.py", tmp_path)] == expected


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("    checked = validate_token(raw)\n    return checked\n", id="new-name"),
        pytest.param("    raw = validate_token(raw)\n    return raw\n", id="same-name"),
        pytest.param("    checked: str = validate_token(raw)\n    return client.send(checked)\n", id="annotated"),
    ],
)
def test_allows_passthrough_result_used_instead_of_raw_value(tmp_path: Path, body: str) -> None:
    files = {
        "app/service.py": (
            "def validate_token(raw: str) -> str:\n"
            "    if not raw:\n"
            "        raise ValueError(raw)\n"
            "    return raw\n\n"
            "def forward(client: object, raw: str) -> str:\n" + body
        ),
    }
    assert _run_project(files, "app/service.py", tmp_path) == []
