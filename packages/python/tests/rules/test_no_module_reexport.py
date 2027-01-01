from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_module_reexport import NoModuleReexport


_USE = "\n\ndef load() -> Invoice:\n    return Invoice()\n"


def test_documented_examples() -> None:
    verify_native_rule(NoModuleReexport, analyze)


def _lines(root: Path, source: str, *, name: str = "billing/store.py") -> list[int]:
    (root / ".git").mkdir()
    for file, text in {
        "pyproject.toml": '[project]\nname = "billing"\n',
        "billing/__init__.py": "",
        "billing/models.py": "class Invoice:\n    pass\n",
        name: source,
    }.items():
        target = root / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source if file == name else text, encoding="utf-8")
    result = analyze([NoModuleReexport.id], [root / name], root=root)
    return [diagnostic.line for diagnostic in result]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(f"from billing.models import Invoice as Invoice{_USE}", [1], id="absolute"),
        pytest.param(f"from .models import Invoice as Invoice{_USE}", [1], id="relative"),
        pytest.param(f"from . import models as models{_USE}", [1], id="submodule"),
        pytest.param(
            f"from billing.models import (\n    Invoice as Invoice,\n    Line,\n    Total as Total,\n){_USE}",
            [2, 4],
            id="one-finding-per-alias",
        ),
        pytest.param("from billing.models import Invoice as Invoice\n\nLIMIT = 3\n", [1], id="not-used-here"),
        pytest.param(f"from billing import models\n\nInvoice = models.Invoice{_USE}", [3], id="assigned"),
        pytest.param(
            f"from . import models as _models\n\nInvoice = _models.Invoice{_USE}", [3], id="assigned-relative"
        ),
        pytest.param(f"import billing.models as m\n\nInvoice: type = m.Invoice{_USE}", [3], id="assigned-annotated"),
    ],
)
def test_reports_a_reexport(tmp_path: Path, source: str, expected: list[int]) -> None:
    assert _lines(tmp_path, source) == expected


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(f"from billing.models import Invoice as Bill{_USE}", id="renamed"),
        pytest.param(f"from httpx import Client as Client{_USE}", id="third-party"),
        pytest.param(f"from typing import Self as Self{_USE}", id="stdlib"),
        pytest.param(f"from billing import models\n\nBill = models.Invoice{_USE}", id="assigned-new-name"),
        pytest.param(f"from billing.models import Invoice\n\nkind = Invoice.kind{_USE}", id="class-attribute"),
        pytest.param(f"from .models import settings\n\nDEBUG = settings.DEBUG{_USE}", id="object-attribute"),
        pytest.param(f"import decimal\n\nDecimal = decimal.Decimal{_USE}", id="assigned-stdlib"),
        pytest.param(f"import httpx\n\nClient = httpx.Client{_USE}", id="assigned-third-party"),
        pytest.param("from billing import models\n\nInvoice = models.Invoice\n", id="only-reexports"),
        pytest.param('"""Old path."""\n\nfrom billing.models import Invoice as Invoice\n', id="only-imports"),
        pytest.param(
            "try:\n    from billing.models import Invoice as Invoice\nexcept ImportError:\n    Invoice = None\n",
            id="optional-import",
        ),
    ],
)
def test_accepts_other_imports(tmp_path: Path, source: str) -> None:
    assert _lines(tmp_path, source) == []


@pytest.mark.parametrize("name", ["billing/api/__init__.py", "tests/conftest.py", "tests/test_store.py"])
def test_accepts_files_that_reexport_by_design(tmp_path: Path, name: str) -> None:
    assert _lines(tmp_path, f"from billing.models import Invoice as Invoice{_USE}", name=name) == []


def test_reports_a_reexport_from_a_sibling_script(tmp_path: Path) -> None:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "artifact.py").write_text("def read() -> None: ...\n", encoding="utf-8")
    source = "from artifact import read as read\n\nread()\n"
    assert _lines(tmp_path, source, name="scripts/build.py") == [1]


def test_reports_a_namespace_package_shared_by_distributions(tmp_path: Path) -> None:
    source = "from acme.common.ids import OrderId as OrderId\n\nLIMIT = 3\n"
    assert _lines(tmp_path, source, name="python/agent/acme/agent/tools.py") == [1]


def test_accepts_a_third_party_package_wrapped_by_a_same_named_directory(tmp_path: Path) -> None:
    source = "from redis import Redis as Redis\n\nLIMIT = 3\n"
    assert _lines(tmp_path, source, name="billing/redis/client.py") == []


def test_reports_an_assignment_from_a_module_of_a_namespace_package(tmp_path: Path) -> None:
    tools = tmp_path / "python/agent/acme/agent"
    tools.mkdir(parents=True)
    (tools / "ids.py").write_text("OrderId = int\n", encoding="utf-8")
    source = "from acme.agent import ids\n\nOrderId = ids.OrderId\nLIMIT = 3\n"
    assert _lines(tmp_path, source, name="python/agent/acme/agent/tools.py") == [3]
