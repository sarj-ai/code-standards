from pathlib import Path
import textwrap

import pytest

from sarj_python_lint.__main__ import check_source
from sarj_python_lint._autofix import fix_source
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_match_none_check import PreferMatchNoneCheck
from sarj_python_lint.rules.prefer_walrus_awaited_none_guard import PreferWalrusAwaitedNoneGuard


def _check(source: str) -> list[Diagnostic]:
    return PreferMatchNoneCheck().check(Path("service.py"), textwrap.dedent(source))


def _lines(source: str) -> list[int]:
    return [diagnostic.line for diagnostic in _check(source)]


@pytest.mark.parametrize(
    "present",
    [
        "str()",
        "False",
        "0",
        "-2",
        "1+3j",
        "''",
        "[first, *rest]",
        "{'key': name}",
        "(str() | False) as result",
        "int() if allow()",
        "value if value is not None",
        "_ if value is not None",
        "First()",
        "Second(field=value)",
        "tree.Name(id=name)",
        "Node()",
        "Text()",
    ],
)
def test_rejects_absence_before_provably_disjoint_values(present: str) -> None:
    source = (
        "import ast as tree\nfrom ast import Constant as Node\nfrom builtins import str as Text\n"
        "class First: pass\nclass Second(First): pass\n"
        "def decide(value):\n    match value:\n"
        "        case None: return 'missing'\n"
        f"        case {present}: return 'present'\n"
        "        case _: return 'unknown'\n"
    )
    [finding] = _check(source)
    assert (finding.line, finding.code, finding.severity) == (8, "SARJ589", Severity.ERROR)
    assert "Keep their relative order" in finding.message
    assert fix_source(Path("app/service.py"), source, rule_ids=["prefer-match-none-check"]) == source


@pytest.mark.parametrize(
    ("fallback", "captured"), [("_", False), ("selected", True), ("selected if selected is not None", True)]
)
def test_binary_match_prefers_an_identity_check(fallback: str, captured: bool) -> None:
    source = (
        "def render():\n    match read_once():\n"
        "        case None: return 'missing'\n"
        f"        case {fallback}: return 'present'\n"
    )
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR
    assert finding.message == (
        "Use a guard clause, `if (value := ...) is None:` followed by the exit, then continue with the present value. "
        "Do not use `case None:` for an early exit."
        + (" Preserve the binding of `selected` on the present path." if captured else "")
    )
    assert fix_source(Path("app/service.py"), source, rule_ids=["prefer-match-none-check"]) == source


@pytest.mark.parametrize("guard", ["", " if selected is not None"])
def test_a_second_name_for_a_plain_subject_is_advised_against(guard: str) -> None:
    source = (
        "def render(value):\n    match value:\n        case None: return 'missing'\n"
        f"        case selected{guard}: return selected\n"
    )
    [finding] = _check(source)
    guard_clause = (
        "Use a guard clause, `if value is None:` followed by the exit, then continue with the present value. "
        "Do not use `case None:` for an early exit."
    )
    assert finding.message == (
        f"{guard_clause} Read `value` instead of `selected`. If `selected` is assigned elsewhere or read after the "
        "match, or `value` is reassigned, preserve the binding of `selected` on the present path."
    )
    for unbound in ("value", "_"):
        [same_name] = _check(source.replace("selected", unbound).replace("if _ is", "if value is"))
        assert same_name.message == guard_clause


@pytest.mark.parametrize(
    ("absent", "present", "advice"),
    [
        ("return 'missing'", "return 'present'", "guard clause, `if (value := ...) is None:`"),
        ("raise LookupError", "pass", "guard clause, `if (value := ...) is None:`"),
        ("log()", "pass", "`if (value := ...) is None:` for the absence branch, without `else:`"),
        ("pass", "use(value)", "`if (value := ...) is not None:` for the present branch, without `else:`"),
        ("chosen = 'missing'", "chosen = value", "`if value is not None:` for the present case and `else:`"),
    ],
    ids=("returning-absence", "raising-absence", "pass-present", "pass-absence", "two-way"),
)
def test_binary_match_advice_follows_the_arm_shapes(absent: str, present: str, advice: str) -> None:
    source = f"def render(find):\n    match find():\n        case None: {absent}\n        case _: {present}\n"
    [finding] = _check(source)
    assert advice in finding.message
    [named] = _check(source.replace("find()", "found").replace("(find)", "(found)"))
    assert advice.replace("(value := ...)", "found").replace("`if value ", "`if found ") in named.message
    assert ":=" not in named.message


@pytest.mark.parametrize(
    "arms",
    [
        ["case str(): pass", "case None: pass", "case _: pass"],
        ["case str(): pass", "case None: pass", "case other: pass"],
        ["case None if enabled(): pass", "case str(): pass", "case _: pass"],
        ["case None as absent: pass", "case str(): pass"],
        ["case None: pass", "case str() | None: pass"],
        ["case None: pass", "case object(): pass", "case _: pass"],
        ["case None: pass", "case Foreign(): pass"],
        ["case None: pass", "case Markers.EMPTY: pass", "case str(): pass"],
        ["case None: pass", "case candidate if ready(candidate): pass", "case str(): pass"],
        ["case None: pass", "case candidate if unrelated is not None: pass"],
        ["case None: pass", "case _ if other is not None: pass"],
        ["case None: pass", "case _ if value.lookup is not None: pass"],
        ["case None: pass", "case candidate if ready() and candidate is not None: pass"],
        ["case None: pass"],
    ],
    ids=(
        "present-first",
        "final-capture",
        "guarded-absence",
        "bound-absence",
        "overlapping-alternative",
        "object-overlaps-none",
        "unresolved-class",
        "unresolved-value",
        "observable-capture-guard",
        "unrelated-capture-guard",
        "unrelated-wildcard-guard",
        "observed-attribute",
        "compound-guard",
        "absence-only",
    ),
)
def test_preserves_present_first_guards_and_uncertain_matches(arms: list[str]) -> None:
    assert _check("def decide(value):\n    match value:\n" + "".join(f"        {arm}\n" for arm in arms)) == []


def test_guarded_wildcard_can_check_the_existing_plain_subject() -> None:
    source = (
        "def decide(value):\n    match value:\n        case None: pass\n        case _ if value is not None: pass\n"
    )
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR
    assert "`if value is None:`" in finding.message
    assert _check(source.replace("match value:", "match value.property:")) == []


def test_reordering_preserves_captures_and_prior_changes_to_the_matched_name() -> None:
    source = """
        def keep_existing(value):
            keep = 7
            match value:
                case None: return keep
                case str(): return 2
                case keep if keep is not None: return 3

        def subject_rebound(value):
            match value:
                case _ if (value := 1) == 2: return 0
                case None: return 7
                case _ if value is not None: return 3
    """
    assert _check(source) == []


def test_unresolved_and_observable_class_patterns_keep_their_order(subtests: pytest.Subtests) -> None:
    for declarations, pattern in [
        ("class Meta(type): pass\nclass Thing(metaclass=Meta): pass", "Thing()"),
        ("class Meta(type): pass\nclass Parent(metaclass=Meta): pass\nclass Child(Parent): pass", "Child()"),
        ("@decorate\nclass Thing: pass", "Thing()"),
        ("from typing import Protocol\nclass Reader(Protocol): pass", "Reader()"),
        ("class Thing: pass\nThing = factory()", "Thing()"),
        ("def other(int): pass", "int()"),
        ("import ast\nast.Name = factory()", "ast.Name()"),
        ("from external import *", "list()"),
        ("from external import Thing", "Thing()"),
    ]:
        with subtests.test(declarations=declarations, pattern=pattern):
            source = f"{declarations}\ndef decide(value):\n    match value:\n        case None: pass\n        case {pattern}: pass\n"
            assert _check(source) == []


def test_match_does_not_assume_future_class_or_import_bindings() -> None:
    assert (
        _check(
            "match None:\n    case None: pass\n    case Later(): pass\nclass Later: pass\n"
            "match None:\n    case None: pass\n    case node.Name(): pass\nimport ast as node\n"
        )
        == []
    )


def test_keeps_explicit_none_checks_and_early_exits() -> None:
    source = """
        async def load(store, supplied):
            if supplied is None:
                return None
            if (value := await store.get()) is None:
                return None
            if isinstance(value, str) and (setting := supplied.optional) is not None:
                use(setting)
            return value.name if value is not None else supplied.name
    """
    assert _check(source) == []
    assert PreferWalrusAwaitedNoneGuard().check(Path("service.py"), textwrap.dedent(source)) == []


def test_awaited_split_guard_is_left_to_sarj432() -> None:
    source = """
        async def load(store, key):
            entry = await store.get(key)
            if entry is None:
                return
            consume(entry)
    """
    assert _check(source) == []
    [owned] = PreferWalrusAwaitedNoneGuard().check(Path("service.py"), textwrap.dedent(source))
    assert "`if (entry := await store.get(key)) is None:`" in owned.message


@pytest.mark.parametrize(
    ("lookup", "terminal", "severity"),
    [
        ("find()", "return entry", Severity.ERROR),
        ("cache.get(key)", "return entry", Severity.ERROR),
        ("find(cache, key)", "return entry", Severity.ERROR),
        ("find(cache, key, options)", "return entry", Severity.ERROR),
        ("cache.get(transform(key))", "return entry", Severity.WARNING),
        ("next((item for item in cache if item.key == key), None)", "return entry", Severity.ERROR),
        (f"cache.get({'k' * 58})", "return entry", Severity.ERROR),
        (f"cache.get({'k' * 59})", "return entry", Severity.WARNING),
        ("cache.get(key)", "return entry.value", Severity.ERROR),
        ("cache.get(key)", "raise LookupError(entry)", Severity.ERROR),
    ],
)
def test_classifies_lookup_guard_and_preserves_fix(lookup: str, terminal: str, severity: Severity) -> None:
    binding = f"if (entry := {lookup}) is not None:"
    source = (
        "def load(cache, key):\n"
        f"    entry = {lookup}\n"
        "    if entry is not None:\n"
        f"        {terminal}\n"
        "    return fallback()\n"
    )
    fixed = f"def load(cache, key):\n    {binding}\n        {terminal}\n    return fallback()\n"

    [finding] = _check(source)

    assert (finding.line, finding.col, finding.severity) == (2, 5, severity)
    assert finding.message == f"Bind a lookup in its terminal None guard as `{binding}`"
    path = Path("app/service.py")
    assert fix_source(path, source, rule_ids=["prefer-match-none-check"]) == fixed
    assert _check(fixed) == []
    assert fix_source(path, fixed, rule_ids=["prefer-match-none-check"]) == fixed


def test_binds_present_lookup_that_continues_the_loop() -> None:
    source = (
        "def collect(rows, errors):\n"
        "    for row in rows:\n"
        "        error = validate(row)\n"
        "        if error is not None:\n"
        "            errors.append(error)\n"
        "            continue\n"
        "        save(row)\n"
    )
    [finding] = _check(source)
    assert (finding.line, finding.severity) == (3, Severity.WARNING)
    fixed = fix_source(Path("app/service.py"), source, rule_ids=["prefer-match-none-check"])
    assert fixed == source.replace(
        "        error = validate(row)\n        if error is not None:\n",
        "        if (error := validate(row)) is not None:\n",
    )
    assert _check(fixed) == []
    assert _check(source.replace("save(row)", "save(row, error)")) == []


@pytest.mark.parametrize(
    ("lookup", "operator"), [("validate(row)", "is"), ("await validate(row)", "is"), ("await validate(row)", "is not")]
)
def test_absent_or_awaited_continue_guards_belong_to_sarj432(lookup: str, operator: str) -> None:
    present = operator == "is not"
    source = (
        "async def collect(rows):\n"
        "    for row in rows:\n"
        f"        entry = {lookup}\n"
        f"        if entry {operator} None:\n"
        f"            record({'entry' if present else 'row'})\n"
        "            continue\n"
        f"        save({'row' if present else 'entry'})\n"
    )
    fixed = source.replace(
        f"        entry = {lookup}\n        if entry {operator} None:\n",
        f"        if (entry := {lookup}) {operator} None:\n",
    )
    path = Path("app/service.py")
    rule = PreferWalrusAwaitedNoneGuard()
    assert _check(source) == []
    [finding] = rule.check(path, source)
    assert (finding.line, finding.severity) == (3, Severity.WARNING)
    assert fix_source(path, source, rule_ids=[rule.id]) == fixed
    assert rule.check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=[rule.id]) == fixed
    assert rule.check(path, source.replace("continue", "break")) == []


def test_lookup_fix_keeps_assignment_when_outer_if_would_have_only_a_nested_if() -> None:
    source = (
        "def load(cache, key, recover):\n"
        "    if recover:\n"
        "        entry = cache.get(key)\n"
        "        if entry is not None:\n"
        "            return entry\n"
        "    return None\n"
    )
    [finding] = _check(source)
    assert (finding.line, finding.severity) == (3, Severity.ERROR)
    assert fix_source(Path("app/service.py"), source, rule_ids=["prefer-match-none-check"]) == source


def test_respects_suppression_on_lookup_guard() -> None:
    source = (
        "def load(cache, key):\n"
        "    entry = cache.get(key)\n"
        "    if entry is not None:  # sarj-noqa: SARJ589 -- keep the lookup on its own line for tracing\n"
        "        return entry\n"
        "    return None\n"
    )
    assert _check(source) == []
    assert fix_source(Path("app/service.py"), source, rule_ids=["prefer-match-none-check"]) == source


def test_lookup_fix_keeps_guard_with_coverage_pragma() -> None:
    source = (
        "def load(cache, key):\n"
        "    entry = cache.get(key)\n"
        "    if entry is not None:  # pragma: no cover\n"
        "        return entry\n"
        "    return None\n"
    )
    [finding] = _check(source)
    assert finding.line == 2
    assert fix_source(Path("app/service.py"), source, rule_ids=["prefer-match-none-check"]) == source


def test_skips_is_not_none_lookup_with_later_use_and_regex_lookups() -> None:
    assert (
        _lines(
            """
            import re

            def load(cache, key):
                entry = cache.get(key)
                if entry is not None:
                    return entry.value
                record(entry)

            def parse(text):
                found = re.search("x", text)
                if found is not None:
                    return found.group(0)
                return None
            """
        )
        == []
    )


def test_respects_suppression_legacy_targets_and_stub_files(tmp_path: Path) -> None:
    source = textwrap.dedent(
        """
        def load(value):
            match value:
                case None:  # sarj-noqa: SARJ589 -- preserve the audited branch ordering
                    return None
                case str():
                    return value
        """
    )
    unsuppressed = source.replace("  # sarj-noqa", "  # x")
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'legacy'\nversion = '1.0.0'\nrequires-python = '>=3.9'\n"
    )

    assert check_source([PreferMatchNoneCheck()], Path("service.py"), source) == []
    assert PreferMatchNoneCheck().check(Path("service.pyi"), unsuppressed) == []
    assert PreferMatchNoneCheck().check(tmp_path / "service.py", unsuppressed) == []


def test_safe_autofix_binds_only_the_is_not_none_lookup() -> None:
    consumed = (
        "def load(cache, key):\n"
        "    entry = cache.get(key)\n"
        "    if entry is not None:\n"
        "        return entry.value\n"
        "    return None\n"
    )
    guarded = (
        "def load(cache, key):\n    entry = cache.get(key)\n    if entry is None:\n        return\n    consume(entry)\n"
    )

    assert fix_source(Path("app/service.py"), consumed, rule_ids=["prefer-match-none-check"]) == (
        "def load(cache, key):\n"
        "    if (entry := cache.get(key)) is not None:\n"
        "        return entry.value\n"
        "    return None\n"
    )
    assert fix_source(Path("app/service.py"), guarded, rule_ids=["prefer-match-none-check"]) == guarded


def test_detects_reversed_none_identity_in_match_guard_and_lookup() -> None:
    match_source = textwrap.dedent(
        """
        def render(value):
            match value:
                case None:
                    return 'missing'
                case item if None is not item:
                    return str(item)
        """
    )
    lookup_source = (
        "def load(cache, key):\n"
        "    entry = cache.get(key)\n"
        "    if None is not entry:\n"
        "        return entry.value\n"
        "    return None\n"
    )
    path = Path("app/service.py")
    assert len(PreferMatchNoneCheck().check(path, match_source)) == 1
    assert [d.line for d in PreferMatchNoneCheck().check(path, lookup_source)] == [2]
    fixed = fix_source(path, lookup_source, rule_ids=["prefer-match-none-check"])
    assert "if None is not (entry := cache.get(key)):" in fixed
    assert PreferMatchNoneCheck().check(path, fixed) == []
