from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_copied_validator import NoCopiedValidator


_IMPORTS = (
    "from datetime import datetime\nfrom typing import Annotated, NewType\nfrom uuid import UUID\n\n"
    "from pydantic import AfterValidator, BeforeValidator\n\nfrom app.names import OrderId, Reference, is_list\n\n\n"
)
_UUID = "return str(UUID(value))"
_ITEMS = "return tuple(value) if is_list(value) else value"


def _module(
    body: str = _UUID,
    *,
    definition: str = "def _checked(value: str) -> str:",
    use: str = "Checked = Annotated[str, AfterValidator(_checked)]",
    head: str = "",
) -> str:
    return f"{_IMPORTS}{head}{definition}\n    {body}\n\n\n{use}\n"


def _findings(root: Path, modules: dict[str, str], *, manifest: bool = True) -> list[str]:
    files = {
        "app/__init__.py": "",
        "app/names.py": "from typing import NewType\n\nOrderId = NewType('OrderId', str)\n\n\n"
        "class Reference(str): ...\n\n\ndef is_list(value): ...\n",
        **modules,
    }
    if manifest:
        files["pyproject.toml"] = '[project]\nname = "example"\nversion = "1"\n'
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    found = analyze([NoCopiedValidator.id], paths)
    assert all((item.code, item.severity) == ("SARJ838", Severity.WARNING) for item in found)
    return sorted(item.path.relative_to(root).as_posix() for item in found)


def test_documented_examples() -> None:
    verify_native_rule(NoCopiedValidator, analyze)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(_module(), _module(), id="same-text"),
        pytest.param(
            _module(),
            _module(
                "return str(UUID(raw))",
                definition="def parse(raw: object):",
                use="class Row:\n    id: Annotated[str, BeforeValidator(parse)]",
            ),
            id="other-names-annotations-and-validator-kind",
        ),
        pytest.param(
            _module(), _module("return OrderId(str(UUID(value)))", definition="def _checked(value):"), id="new-type"
        ),
        pytest.param(
            _module(),
            _module("return RowId(str(UUID(value)))", head="RowId = NewType('RowId', str)\n\n\n"),
            id="new-type-of-the-module",
        ),
        pytest.param(_module(), _module(f'"""Return one spelling."""\n    {_UUID}'), id="docstring"),
        pytest.param(
            _module("parsed = UUID(value)\n    return parsed.hex"),
            _module("found: UUID = UUID(value)\n    return found.hex"),
            id="other-local-name",
        ),
        pytest.param(_module(_ITEMS), _module(_ITEMS), id="condition"),
        pytest.param(
            _module("return list(value) if isinstance(value, tuple) else value"),
            _module("return list(value) if isinstance(value, tuple) else value"),
            id="type-check-of-builtins",
        ),
        pytest.param(
            _module(),
            _module(use="Checked = Annotated[str, pydantic.AfterValidator(_checked)]").replace(
                "from pydantic import AfterValidator, BeforeValidator", "import pydantic"
            ),
            id="qualified-validator",
        ),
    ],
)
def test_reports_the_second_copy(tmp_path: Path, first: str, second: str) -> None:
    assert _findings(tmp_path, {"app/orders.py": first, "app/refunds.py": second}) == ["app/refunds.py"]


@pytest.mark.parametrize(
    "second",
    [
        pytest.param(_module("return UUID(value).hex"), id="other-result"),
        pytest.param(_module("return Reference(str(UUID(value)))"), id="class-instead-of-new-type"),
        pytest.param(_module(definition="def _checked(value: str, strict: bool = True) -> str:"), id="more-parameters"),
        pytest.param(_module(definition="@cached\ndef _checked(value: str) -> str:"), id="decorated"),
        pytest.param(_module(use="CHECK = _checked"), id="not-a-validator"),
        pytest.param(_module().replace("from pydantic import", "from other import"), id="not-pydantic"),
        pytest.param(_module(head="def str(value): ...\n\n\n"), id="shadowed-builtin"),
        pytest.param(_module().replace("from uuid import UUID", "from app.ids import UUID"), id="other-import"),
        pytest.param(_module(use=f"_checked = print\n{_module().splitlines()[-1]}"), id="rebound-function"),
    ],
)
def test_ignores_a_validator_that_may_differ(tmp_path: Path, second: str) -> None:
    assert _findings(tmp_path, {"app/orders.py": _module(), "app/refunds.py": second}) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("return value.strip()", id="one-method-call"),
        pytest.param("return value or None", id="one-default"),
        pytest.param("return list(dict.fromkeys(value))", id="builtins-only"),
        pytest.param("return OrderId(value)", id="only-a-new-type"),
        pytest.param("return known(value)", id="function-of-the-module"),
        pytest.param("return (lambda item: UUID(item))(value)", id="lambda"),
        pytest.param("parsed = UUID(value)\n    print(parsed)\n    return parsed", id="three-statements"),
    ],
)
def test_ignores_two_equal_functions_that_are_too_short_or_not_comparable(tmp_path: Path, body: str) -> None:
    source = _module(body, head="def known(value): ...\n\n\n")

    assert _findings(tmp_path, {"app/orders.py": source, "app/refunds.py": source}) == []


def test_the_function_that_other_modules_import_is_the_original(tmp_path: Path) -> None:
    modules = {
        "app/a_copy.py": _module(),
        "app/shared.py": "from uuid import UUID\n\n\ndef canonical(value: str) -> str:\n    return str(UUID(value))\n",
        "app/user.py": _IMPORTS
        + "from app.shared import canonical\n\nChecked = Annotated[str, AfterValidator(canonical)]\n",
        "app/z_copy.py": _module(),
    }

    assert _findings(tmp_path, modules) == ["app/a_copy.py", "app/z_copy.py"]


@pytest.mark.parametrize(
    ("name", "source"),
    [
        pytest.param("app/ids/tests/test_ids.py", _module(), id="test"),
        pytest.param("app/ids_pb2.py", f"# Generated by a tool. DO NOT EDIT.\n{_module()}", id="generated"),
    ],
)
def test_ignores_copies_outside_production_code(tmp_path: Path, name: str, source: str) -> None:
    assert _findings(tmp_path, {"app/orders.py": _module(), name: source}) == []


def test_ignores_two_copies_in_one_module(tmp_path: Path) -> None:
    twice = _module() + _module().replace(_IMPORTS, "").replace("_checked", "_other")

    assert _findings(tmp_path, {"app/orders.py": twice}) == []


def test_ignores_packages_that_nothing_links(tmp_path: Path) -> None:
    modules = {
        f"{name}/{file}": text
        for name in ("billing", "support")
        for file, text in {
            "pyproject.toml": f'[project]\nname = "{name}"\nversion = "1"\ndependencies = []\n',
            f"{name}/__init__.py": "",
            f"{name}/ids.py": _module().replace("from app.names import OrderId, Reference, is_list\n", ""),
        }.items()
    }

    assert (
        _findings(tmp_path, {"pyproject.toml": "[tool.uv.workspace]\nmembers = ['*']\n", **modules}, manifest=False)
        == []
    )


def test_suppression_on_the_copy(tmp_path: Path) -> None:
    kept = _module(definition="def _checked(value: str) -> str:  # sarj-noqa: SARJ838 -- partner format may change")

    assert _findings(tmp_path, {"app/orders.py": _module(), "app/refunds.py": kept}) == []
