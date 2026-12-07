from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_copied_inherited_docstring import NoCopiedInheritedDocstring


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


def _check(source: str, path: Path = Path("<t>.py")) -> list[Diagnostic]:
    return NoCopiedInheritedDocstring().check(path, source)


_PUBLIC_EXAMPLES = NoCopiedInheritedDocstring.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(NoCopiedInheritedDocstring().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


def _pair(base_doc: str, override_doc: str, *, base: str = "Store", child: str = "MemoryStore") -> str:
    return (
        f"class {base}:\n"
        f"    def get(self, key: str) -> str:\n"
        f'        """{base_doc}"""\n'
        "        return key\n"
        "\n"
        f"class {child}({base}):\n"
        f"    def get(self, key: str) -> str:\n"
        f'        """{override_doc}"""\n'
        "        return key\n"
    )


def test_flags_a_verbatim_copy():
    diags = _check(_pair("Get a value by key.", "Get a value by key."))
    assert len(diags) == 1
    assert diags[0].code == "SARJ084"
    assert (diags[0].line, diags[0].col) == (8, 9)
    assert "Store.get" in diags[0].message


_ABSTRACT_PAIR = (
    "from abc import ABC, abstractmethod\n\n"
    "class Cache(ABC):\n"
    "    @abstractmethod\n"
    "    def set(self, key: str) -> None:\n"
    '        """Set a value."""\n\n'
    "class MemoryCache(Cache):\n"
    "    def set(self, key: str) -> None:\n"
    '        """Set a value."""\n'
    "        self.values[key] = 1\n"
)


@pytest.mark.parametrize(
    "source",
    [
        _ABSTRACT_PAIR,
        _ABSTRACT_PAIR.replace("from abc import ABC, abstractmethod", "import abc")
        .replace("Cache(ABC)", "Cache(abc.ABC)")
        .replace("@abstractmethod", "@abc.abstractmethod"),
    ],
    ids=["imported-abstractmethod", "qualified-abstractmethod"],
)
def test_copied_abstract_base_docstring_is_reported(source: str) -> None:
    [finding] = _check(source)
    assert (finding.code, finding.line, finding.severity) == ("SARJ084", 10, Severity.ERROR)
    assert "Cache.set" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        _ABSTRACT_PAIR.replace("from abc import ABC, abstractmethod\n", ""),
        _ABSTRACT_PAIR.replace("@abstractmethod", "@abstractmethod\n    @property"),
        _ABSTRACT_PAIR.replace("from abc import ABC, abstractmethod", "import other").replace(
            "@abstractmethod", "@other.abstractmethod"
        ),
        _ABSTRACT_PAIR.replace(
            '"""Set a value."""\n        self.values',
            '"""Store a value in process memory."""\n        self.values',
        ),
        _ABSTRACT_PAIR.replace("class Cache(ABC):", "abstractmethod = unknown\nclass Cache(ABC):"),
        _ABSTRACT_PAIR.replace("    @abstractmethod", "    @property"),
        _ABSTRACT_PAIR.replace("    @abstractmethod", "    @classmethod"),
        _ABSTRACT_PAIR.replace("    @abstractmethod", "    @contextmanager"),
        _ABSTRACT_PAIR.replace("class MemoryCache(Cache):", "class MemoryCache(Cache):\n    @abstractmethod"),
        _ABSTRACT_PAIR.replace("        self.values[key] = 1\n", ""),
    ],
    ids=[
        "unimported-abstractmethod",
        "abstract-property",
        "other-module-abstractmethod",
        "reworded-docstring",
        "rebound-abstractmethod",
        "property",
        "classmethod",
        "contextmanager",
        "decorated-override",
        "docstring-only-override",
    ],
)
def test_abstract_base_docstring_near_misses_stay_allowed(source: str) -> None:
    assert _check(source) == []


def test_flags_an_async_override():
    src = (
        "class Store:\n"
        "    async def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
        "\n"
        "class MemoryStore(Store):\n"
        "    async def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    assert len(_check(src)) == 1


def test_flags_every_copied_method_independently():
    src = (
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
        "    def put(self, key: str) -> None:\n"
        '        """Store a value under key."""\n'
        "        return None\n"
        "\n"
        "class MemoryStore(Store):\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
        "    def put(self, key: str) -> None:\n"
        '        """Store a value under key."""\n'
        "        return None\n"
    )
    assert len(_check(src)) == 2


def test_indentation_differences_do_not_hide_a_copy():
    # `ast.get_docstring(clean=True)` normalises the common indent, so the same
    # sentence pasted one level deeper is still the same sentence.
    src = (
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value.\n'
        "\n"
        "        Longer wording that wrapped.\n"
        '        """\n'
        "        return key\n"
        "\n"
        "class MemoryStore(Store):\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value.\n'
        "\n"
        "        Longer wording that wrapped.\n"
        '        """\n'
        "        return key\n"
    )
    assert len(_check(src)) == 1


def test_meaningful_wrapping_and_terminal_punctuation_are_preserved() -> None:
    source = _pair(
        "Fetch the value while preserving transactional consistency.",
        "Fetch the value while preserving\n        transactional consistency",
    )
    assert _check(source) == []


def test_a_reworded_override_is_kept():
    assert _check(_pair("Get a value by key.", "Get a value by key, hitting the replica first.")) == []


def test_an_override_the_base_does_not_document_is_kept():
    src = (
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        "        return key\n"
        "\n"
        "class MemoryStore(Store):\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    assert _check(src) == []


def test_a_base_this_file_does_not_define_is_out_of_reach():
    # A per-file linter cannot follow the import, and guessing would make every
    # same-named class in the repo a candidate parent.
    src = (
        "from elsewhere import Store\n"
        "\n"
        "class MemoryStore(Store):\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    assert _check(src) == []


def test_a_dotted_base_never_resolves_to_a_local_class():
    src = (
        "import upstream\n"
        "\n"
        "class Stream(upstream.Stream):\n"
        "    def send(self, chunk: bytes) -> None:\n"
        '        """Send one chunk."""\n'
        "        return None\n"
    )
    assert _check(src) == []


def test_a_later_same_named_class_is_not_the_base_already_inherited() -> None:
    src = (
        "from elsewhere import Store\n\n"
        "class MemoryStore(Store):\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n\n"
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    assert _check(src) == []


def test_nearest_preceding_same_named_base_controls_resolution() -> None:
    src = (
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Old contract."""\n'
        "        return key\n\n"
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Current contract."""\n'
        "        return key\n\n"
        "class MemoryStore(Store):\n"
        "    def get(self, key: str) -> str:\n"
        '        """Old contract."""\n'
        "        return key\n"
    )
    assert _check(src) == []


def test_follows_a_transitive_local_base_contract() -> None:
    src = (
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n\n"
        "class CachedStore(Store):\n"
        "    pass\n\n"
        "class MemoryStore(CachedStore):\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    [finding] = _check(src)
    assert "Store.get" in finding.message


def test_resolves_a_parameterized_local_generic_base() -> None:
    source = (
        "class Store:\n"
        "    def get(self, key):\n"
        '        """Get a value by key."""\n'
        "        return key\n\n"
        "class MemoryStore(Store[str]):\n"
        "    def get(self, key):\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    assert len(_check(source)) == 1


def test_resolves_a_simple_local_class_alias() -> None:
    source = (
        "class Store:\n"
        "    def get(self, key):\n"
        '        """Get a value by key."""\n'
        "        return key\n\n"
        "StoreContract = Store\n\n"
        "class MemoryStore(StoreContract):\n"
        "    def get(self, key):\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    assert len(_check(source)) == 1


def test_assignment_rebinding_invalidates_a_local_alias() -> None:
    source = (
        "class Store:\n"
        "    def get(self, key):\n"
        '        """Get a value by key."""\n'
        "        return key\n\n"
        "StoreContract = Store\n"
        "StoreContract = factory()\n\n"
        "class MemoryStore(StoreContract):\n"
        "    def get(self, key):\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )

    assert _check(source) == []


def test_import_rebinding_invalidates_a_local_class() -> None:
    source = (
        "class Store:\n"
        "    def get(self, key):\n"
        '        """Get a value by key."""\n'
        "        return key\n\n"
        "from upstream import Store\n\n"
        "class MemoryStore(Store):\n"
        "    def get(self, key):\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )

    assert _check(source) == []


def test_multiple_inheritance_abstains_instead_of_guessing_c3_mro() -> None:
    source = '''
class A:
    def get(self):
        """A contract."""
        return 1

class B(A):
    pass

class C(A):
    def get(self):
        """C contract."""
        return 2

class D(B, C):
    def get(self):
        """A contract."""
        return 3
'''

    assert _check(source) == []


@pytest.mark.parametrize("decorator", ["@property", "@classmethod", "@contextmanager"])
def test_decorated_override_keeps_direct_runtime_doc(decorator: str) -> None:
    source = f'''
class Store:
    {decorator}
    def get(self):
        """Get a value."""
        return "value"

class MemoryStore(Store):
    {decorator}
    def get(self):
        """Get a value."""
        return "value"
'''

    assert _check(source) == []


def test_a_sibling_class_is_not_a_parent():
    src = (
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
        "\n"
        "class OtherStore:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    assert _check(src) == []


def test_a_stub_whose_body_is_the_docstring_is_exempt():
    # "Delete the override's docstring" would leave an empty suite.
    src = (
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
        "\n"
        "class MemoryStore(Store):\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
    )
    assert _check(src) == []


@pytest.mark.parametrize("decorator", ["@overload", "@typing.overload"])
def test_overload_declarations_are_exempt(decorator: str):
    src = (
        "class Store:\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
        "\n"
        "class MemoryStore(Store):\n"
        f"    {decorator}\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    assert _check(src) == []


def test_an_overloaded_base_declaration_is_exempt():
    src = (
        "class Store:\n"
        "    @overload\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
        "\n"
        "class MemoryStore(Store):\n"
        "    def get(self, key: str) -> str:\n"
        '        """Get a value by key."""\n'
        "        return key\n"
    )
    assert _check(src) == []


def test_generated_file_is_skipped():
    assert _check(f"# Code generated by openapi-generator. DO NOT EDIT.\n{_pair('Get a value.', 'Get a value.')}") == []


def test_banner_less_generated_tree_is_skipped_by_path():
    src = _pair("Get a value.", "Get a value.")
    assert _check(src, Path("src/generated/models.py")) == []


def test_a_hand_written_path_still_reports():
    src = _pair("Get a value.", "Get a value.")
    [diagnostic] = _check(src, Path("src/app/stores.py"))
    assert diagnostic.severity is Severity.ERROR
    assert "direct `__doc__`" in diagnostic.message
    assert "every editor" not in diagnostic.message


def test_unparseable_source_returns_nothing():
    assert _check("class (:\n") == []


def test_a_class_without_bases_is_ignored():
    src = 'class Store:\n    def get(self, key: str) -> str:\n        """Get a value."""\n        return key\n'
    assert _check(src) == []
