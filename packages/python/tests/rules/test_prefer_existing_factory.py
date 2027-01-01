from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_existing_factory import PreferExistingFactory


_PARTS = "class OrderStore:\n    pass\n\n\nclass StockStore:\n    pass\n\n\nclass PriceStore:\n    pass\n"
_IMPORTS = "from app.stores import OrderStore, PriceStore, StockStore\n"
_FACTORY = (
    f"{_IMPORTS}\n\nclass Checkout:\n    pass\n\n\n"
    "def build_checkout(pool):\n"
    "    return Checkout(orders=OrderStore(pool), stock=StockStore(pool), prices=PriceStore(pool))\n"
)
_COPY = "Checkout(orders=OrderStore(db), stock=StockStore(db), prices=PriceStore(db))"
_HEADER = f"from app.checkout import Checkout\n{_IMPORTS}"


def _using(expression: str, header: str = _HEADER) -> str:
    return f"{header}\n\ndef start(db):\n    run({expression})\n"


def _findings(root: Path, modules: dict[str, str]) -> list[str]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\nversion = "1"\n',
        "app/__init__.py": "",
        "app/stores.py": _PARTS,
        "app/checkout.py": _FACTORY,
        "tests/__init__.py": "",
        **modules,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(item.path.relative_to(root).as_posix() for item in analyze([PreferExistingFactory.id], paths))


def test_documented_examples() -> None:
    verify_native_rule(PreferExistingFactory, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_using(_COPY), id="same-keywords"),
        pytest.param(
            _using("Checkout(prices=PriceStore(db), orders=OrderStore(db), stock=StockStore(db))"), id="keyword-order"
        ),
        pytest.param(_using(_COPY.replace("db", "db.primary")), id="attribute-value"),
        pytest.param(
            _using(
                "checkout.Checkout(orders=s.OrderStore(db), stock=s.StockStore(db), prices=s.PriceStore(db))",
                "import app.stores as s\nfrom app import checkout\n",
            ),
            id="module-imports",
        ),
        pytest.param(
            _using(
                "Checkout(orders=orders(db), stock=stock(db), prices=prices(db))",
                "from app.checkout import Checkout\n"
                "from app.stores import OrderStore as orders, PriceStore as prices, StockStore as stock\n",
            ),
            id="renamed-imports",
        ),
        pytest.param(
            _using("Basket(orders=OrderStore(db), stock=StockStore(db), prices=PriceStore(db))").replace(
                "import Checkout", "import Checkout as Basket"
            ),
            id="aliased-class",
        ),
    ],
)
def test_reports_a_copied_construction(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, {"app/worker.py": source}) == ["app/worker.py"]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _using("Checkout(orders=OrderStore(db), stock=StockStore(replica), prices=PriceStore(db))"),
            id="two-values-for-one-parameter",
        ),
        pytest.param(_using(_COPY.replace("db", "connect()")), id="value-created-for-each-part"),
        pytest.param(_using(_COPY.replace("PriceStore(db)", "PriceStore(db, cache=True)")), id="extra-argument"),
        pytest.param(_using(_COPY.replace("prices=PriceStore(db)", "prices=prices")), id="part-from-a-variable"),
        pytest.param(_using(_COPY[:-1] + ", audit=None)"), id="extra-part"),
        pytest.param(_using(_COPY[:-1] + ", **extra)"), id="unpacked-keywords"),
        pytest.param(
            _using(_COPY, _HEADER.replace("app.stores", "app.fakes")), id="same-class-names-from-another-module"
        ),
        pytest.param(
            f"{_HEADER}\n\ndef start(db, OrderStore):\n    run({_COPY})\n", id="class-name-rebound-by-a-parameter"
        ),
        pytest.param(f"{_HEADER}\n\ndef build_again(db):\n    return {_COPY}\n", id="another-factory"),
    ],
)
def test_ignores_a_different_construction(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, {"app/worker.py": source}) == []


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param("def build_checkout", "def _build_checkout", id="private"),
        pytest.param("def build_checkout", "@cache\ndef build_checkout", id="decorated"),
        pytest.param("def build_checkout", "async def build_checkout", id="async"),
        pytest.param("    return", "    pool.warm()\n    return", id="does-more-than-build"),
        pytest.param("prices=PriceStore(pool)", "prices=None", id="only-two-parts"),
        pytest.param("(pool):", "(*pool):", id="variadic"),
        pytest.param("class Checkout", "import app.worker\n\n\nclass Checkout", id="imports-the-copy"),
        pytest.param("class Checkout", "from app import worker\n\n\nclass Checkout", id="imports-the-copy-by-name"),
    ],
)
def test_ignores_a_function_that_is_not_a_reusable_factory(tmp_path: Path, before: str, after: str) -> None:
    factory = _FACTORY.replace(before, after)
    copy = _using(_COPY.replace("prices=PriceStore(db)", "prices=None") if after == "prices=None" else _COPY)

    assert _findings(tmp_path, {"app/checkout.py": factory, "app/worker.py": copy}) == []


def test_reports_a_copy_beside_the_factory_but_not_the_factory(tmp_path: Path) -> None:
    module = f"{_FACTORY}\n\ndef start(db):\n    run({_COPY})\n"

    assert _findings(tmp_path, {"app/checkout.py": module}) == ["app/checkout.py"]


def test_suggests_a_test_helper_only_to_tests(tmp_path: Path) -> None:
    modules = {
        "app/checkout.py": "class Checkout:\n    pass\n",
        "tests/factories.py": _HEADER + _FACTORY.rpartition("\n\n\n")[2],
        "tests/test_checkout.py": _using(_COPY),
        "app/worker.py": _using(_COPY),
    }

    assert _findings(tmp_path, modules) == ["tests/test_checkout.py"]


def test_ignores_a_factory_that_only_a_test_module_or_conftest_has(tmp_path: Path) -> None:
    factory = _HEADER + _FACTORY.rpartition("\n\n\n")[2]
    modules = {
        "app/checkout.py": "class Checkout:\n    pass\n",
        "tests/conftest.py": factory,
        "tests/test_other.py": factory,
        "tests/test_checkout.py": _using(_COPY),
    }

    assert _findings(tmp_path, modules) == []


def test_ignores_a_factory_in_a_package_the_copy_does_not_depend_on(tmp_path: Path) -> None:
    modules = {
        "pyproject.toml": '[tool.uv.workspace]\nmembers = ["base", "shop"]\n',
        "base/pyproject.toml": '[project]\nname = "base"\nversion = "1"\n',
        "base/base/__init__.py": "",
        "base/base/checkout.py": "class Checkout:\n    pass\n",
        "base/base/stores.py": _PARTS,
        "base/base/worker.py": _using(_COPY).replace("app.", "base."),
        "shop/pyproject.toml": '[project]\nname = "shop"\nversion = "1"\ndependencies = ["base"]\n',
        "shop/shop/__init__.py": "",
        "shop/shop/build.py": (_HEADER + _FACTORY.rpartition("\n\n\n")[2]).replace("app.", "base."),
        "shop/shop/worker.py": _using(_COPY).replace("app.", "base."),
    }

    assert _findings(tmp_path, modules) == ["shop/shop/worker.py"]
