from pathlib import Path
import textwrap

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_next_over_search_loop import PreferNextOverSearchLoop


_RULE_ID = PreferNextOverSearchLoop.id


def _check(source: str):
    return PreferNextOverSearchLoop().check(Path("service.py"), textwrap.dedent(source))


def _fix(source: str) -> str:
    return fix_source(Path("service.py"), textwrap.dedent(source), rule_ids=[_RULE_ID])


def _assert_bails_out(source: str) -> None:
    dedented = textwrap.dedent(source)
    diagnostics = PreferNextOverSearchLoop().check(Path("service.py"), dedented)
    assert len(diagnostics) == 1
    assert diagnostics[0].fixes == ()
    assert fix_source(Path("service.py"), dedented, rule_ids=[_RULE_ID]) == dedented


def _suggestions(source: str) -> list[str]:
    return [diagnostic.message.split("`")[1] for diagnostic in _check(source)]


def test_documented_examples() -> None:
    verify_native_rule(PreferNextOverSearchLoop, analyze)


def test_flags_first_match_loop_with_none_fallback() -> None:
    diagnostics = _check(
        """
        def find(users, name):
            for user in users:
                if user.name == name:
                    return user
            return None
        """
    )

    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ590"
    assert diagnostics[0].severity is Severity.ERROR
    assert diagnostics[0].line == 3
    assert "return next((user for user in users if user.name == name), None)" in diagnostics[0].message


def test_flags_bare_return_projection_and_name_default() -> None:
    assert _suggestions(
        """
        def bare(users):
            for user in users:
                if user.active:
                    return user.id
            return

        def named(users, fallback):
            for user in users:
                if user.active:
                    return user.id
            return fallback
        """
    ) == [
        "return next((user.id for user in users if user.active), None)",
        "return next((user.id for user in users if user.active), fallback)",
    ]


def test_parenthesizes_tuple_target_tuple_result_and_conditional_iterable() -> None:
    assert _suggestions(
        """
        def pair(items, wanted):
            for key, value in items:
                if key == wanted:
                    return key, value
            return None

        def choose(primary, secondary, use_primary):
            for item in primary if use_primary else secondary:
                if item.ok:
                    return item
            return None
        """
    ) == [
        "return next(((key, value) for (key, value) in items if key == wanted), None)",
        "return next((item for item in (primary if use_primary else secondary) if item.ok), None)",
    ]


def test_allows_awaited_iterable_and_nested_tuple_targets() -> None:
    assert _suggestions(
        """
        async def account(client, name):
            for subscriber in await client.list():
                if subscriber.name == name:
                    return subscriber.account
            return None

        def secret_for(items, provider):
            for (stored, _), secret in items:
                if stored == provider:
                    return secret
            return None
        """
    ) == [
        "return next((subscriber.account for subscriber in await client.list() if subscriber.name == name), None)",
        "return next((secret for ((stored, _), secret) in items if stored == provider), None)",
    ]


def test_flags_loops_in_nested_blocks() -> None:
    assert (
        len(
            _check(
                """
                def find(groups, enabled):
                    if enabled:
                        for group in groups:
                            if group.default:
                                return group
                        return None
                    return None
                """
            )
        )
        == 1
    )


def test_skips_constant_match_results_that_are_membership_tests() -> None:
    assert (
        _check(
            """
            def has_admin(users):
                for user in users:
                    if user.is_admin:
                        return True
                return False

            def drop_noise(event, texts):
                for text in texts:
                    if "noise" in text:
                        return None
                return event
            """
        )
        == []
    )


def test_skips_default_bound_by_loop_target_and_computed_default() -> None:
    assert (
        _check(
            """
            def last(users):
                for user in users:
                    if user.active:
                        return user
                return user

            def computed(users):
                for user in users:
                    if user.active:
                        return user
                return build_default()
            """
        )
        == []
    )


def test_skips_loops_with_extra_statements_else_or_effects() -> None:
    assert (
        _check(
            """
            def logged(users):
                for user in users:
                    log(user)
                    if user.active:
                        return user
                return None

            def with_else(users):
                for user in users:
                    if user.active:
                        return user
                else:
                    pass
                return None

            def with_if_else(users):
                for user in users:
                    if user.active:
                        return user
                    else:
                        continue
                return None

            async def awaited(users):
                for user in users:
                    if await user.active():
                        return user
                return None

            def walrus(users):
                for user in users:
                    if (role := user.role) is not None:
                        return role
                return None

            def no_fallback(users):
                for user in users:
                    if user.active:
                        return user
                raise LookupError
            """
        )
        == []
    )


def test_skips_async_for_and_complex_targets() -> None:
    assert (
        _check(
            """
            async def first(stream):
                async for item in stream:
                    if item.ok:
                        return item
                return None

            def attr_target(holder, items):
                for holder.item in items:
                    if holder.item.ok:
                        return holder.item
                return None
            """
        )
        == []
    )


def test_skips_comments_multiline_pieces_and_overlong_suggestions() -> None:
    long_name = "x" * 90
    assert (
        _check(
            f"""
            def commented(users):
                for user in users:
                    # first active user wins
                    if user.active:
                        return user
                return None

            def multiline(users):
                for user in users:
                    if (
                        user.active
                    ):
                        return user
                return None

            def overlong(users):
                for user in users:
                    if user.{long_name}:
                        return user
                return None
            """
        )
        == []
    )


def test_respects_suppression_generated_and_stub_files() -> None:
    source = textwrap.dedent(
        """
        def find(users):
            for user in users:  # sarj-noqa: SARJ590 -- loop body will grow logging
                if user.active:
                    return user
            return None
        """
    )

    assert PreferNextOverSearchLoop().check(Path("service.py"), source) == []
    assert PreferNextOverSearchLoop().check(Path("service.pyi"), source.replace("  # sarj-noqa", "  # x")) == []


def test_autofix_rewrites_documented_example_and_is_idempotent() -> None:
    source = textwrap.dedent(
        """
        def find_admin(users):
            for user in users:
                if user.is_admin:
                    return user
            return None
        """
    )
    expected = textwrap.dedent(
        """
        def find_admin(users):
            return next((user for user in users if user.is_admin), None)
        """
    )

    fixed = fix_source(Path("service.py"), source, rule_ids=[_RULE_ID])

    assert fixed == expected
    assert fix_source(Path("service.py"), fixed, rule_ids=[_RULE_ID]) == fixed
    assert PreferNextOverSearchLoop().check(Path("service.py"), fixed) == []
    assert fix_source(Path("service.py"), source, rule_ids=[]) == source


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            """
            def bare(users):
                for user in users:
                    if user.active:
                        return user.id
                return
            """,
            """
            def bare(users):
                return next((user.id for user in users if user.active), None)
            """,
            id="bare-return",
        ),
        pytest.param(
            """
            def named(users, fallback):
                for user in users:
                    if user.active:
                        return user.id
                return fallback
            """,
            """
            def named(users, fallback):
                return next((user.id for user in users if user.active), fallback)
            """,
            id="unmutated-parameter-default",
        ),
        pytest.param(
            """
            def constant_default(users):
                for user in users:
                    if user.name == "caf\u00e9":
                        return user.label
                return "none"
            """,
            """
            def constant_default(users):
                return next((user.label for user in users if user.name == "caf\u00e9"), "none")
            """,
            id="utf8-constant-default",
        ),
        pytest.param(
            """
            def pair(items, wanted):
                for key, value in items:
                    if key == wanted:
                        return key, value
                return None
            """,
            """
            def pair(items, wanted):
                return next(((key, value) for (key, value) in items if key == wanted), None)
            """,
            id="tuple-target-and-result",
        ),
        pytest.param(
            """
            async def account(client, name):
                for subscriber in await client.list():
                    if subscriber.name == name:
                        return subscriber.account
                return None
            """,
            """
            async def account(client, name):
                return next((subscriber.account for subscriber in await client.list() if subscriber.name == name), None)
            """,
            id="awaited-iterable",
        ),
        pytest.param(
            """
            def safe_try(users):
                try:
                    for user in users:
                        if user.active:
                            return user
                    return None
                except ValueError:
                    return None
            """,
            """
            def safe_try(users):
                try:
                    return next((user for user in users if user.active), None)
                except ValueError:
                    return None
            """,
            id="try-catching-unrelated-error",
        ),
    ],
)
def test_autofix_rewrites_safe_search_loops(source: str, expected: str) -> None:
    fixed = _fix(source)
    assert fixed == textwrap.dedent(expected)
    assert fix_source(Path("service.py"), fixed, rule_ids=[_RULE_ID]) == fixed


def test_autofix_preserves_crlf_and_fixes_multiple_findings() -> None:
    source = (
        "def find_admin(users):\r\n"
        "    for user in users:\r\n"
        "        if user.is_admin:\r\n"
        "            return user\r\n"
        "    return None\r\n"
        "\r\n"
        "def find_owner(members):\r\n"
        "    for member in members:\r\n"
        "        if member.is_owner:\r\n"
        "            return member\r\n"
        "    return None\r\n"
    )
    expected = (
        "def find_admin(users):\r\n"
        "    return next((user for user in users if user.is_admin), None)\r\n"
        "\r\n"
        "def find_owner(members):\r\n"
        "    return next((member for member in members if member.is_owner), None)\r\n"
    )

    fixed = fix_source(Path("service.py"), source, rule_ids=[_RULE_ID])

    assert fixed == expected
    assert fix_source(Path("service.py"), fixed, rule_ids=[_RULE_ID]) == fixed


def test_autofix_slices_physical_lines_with_unicode_line_separator() -> None:
    source = (
        'BANNER = "before\u2028after"\n'
        "def find_admin(users):\n"
        "    for user in users:\n"
        "        if user.is_admin:\n"
        "            return user\n"
        "    return None\n"
    )
    expected = (
        'BANNER = "before\u2028after"\n'
        "def find_admin(users):\n"
        "    return next((user for user in users if user.is_admin), None)\n"
    )

    diagnostics = PreferNextOverSearchLoop().check(Path("service.py"), source)

    assert len(diagnostics) == 1
    assert diagnostics[0].fixes
    assert apply_fixes(source, diagnostics[0].fixes) == expected


def test_autofix_respects_suppression_noop() -> None:
    source = textwrap.dedent(
        """
        def find_admin(users):
            for user in users:  # sarj-noqa: SARJ590 -- keep loop for instrumentation
                if user.is_admin:
                    return user
            return None
        """
    )

    assert fix_source(Path("service.py"), source, rule_ids=[_RULE_ID]) == source


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
            def next(values, default=None):
                return default

            def find(users):
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="module-def-next",
        ),
        pytest.param(
            """
            next = custom_next
            next = other_next

            def find(users):
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="module-rebound-next",
        ),
        pytest.param(
            """
            def outer(next):
                def find(users):
                    for user in users:
                        if user.active:
                            return user
                    return None
                return find
            """,
            id="enclosing-param-next",
        ),
        pytest.param(
            """
            def find(users, next=None):
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="local-param-next",
        ),
        pytest.param(
            """
            def find[next](users):
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="type-param-next",
        ),
        pytest.param(
            """
            import builtins

            def find(users):
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="builtins-imported",
        ),
        pytest.param(
            """
            from helpers import *

            def find(users):
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="wildcard-import",
        ),
        pytest.param(
            """
            def find(users):
                _ = globals()
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="dynamic-namespace",
        ),
        pytest.param(
            """
            from unittest.mock import patch

            def find(users):
                with patch("builtins.next"):
                    for user in users:
                        if user.active:
                            return user
                    return None
            """,
            id="mock-patch",
        ),
    ],
)
def test_autofix_bails_out_when_next_may_be_shadowed(source: str) -> None:
    _assert_bails_out(source)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
            def find(users):
                default = compute_default()
                for user in users:
                    if user.active:
                        return user
                return default
            """,
            id="local-variable-default",
        ),
        pytest.param(
            """
            DEFAULT = object()

            def find(users):
                for user in users:
                    if user.active:
                        return user
                return DEFAULT
            """,
            id="global-default",
        ),
        pytest.param(
            """
            def outer(default):
                def find(users):
                    for user in users:
                        if user.active:
                            return user
                    return default
                return find
            """,
            id="closure-default",
        ),
        pytest.param(
            """
            def find(users, default):
                default = normalize(default)
                for user in users:
                    if user.active:
                        return user
                return default
            """,
            id="rebound-parameter-default",
        ),
        pytest.param(
            """
            def find(users, default):
                def bump(user):
                    nonlocal default
                    default = user
                    return False

                for user in users:
                    if bump(user):
                        return user
                return default
            """,
            id="nonlocal-rebound-parameter-default",
        ),
        pytest.param(
            """
            def find(users, default):
                default.seen = True
                for user in users:
                    if user.active:
                        return user
                return default
            """,
            id="attribute-mutated-parameter-default",
        ),
        pytest.param(
            """
            def find(users, default):
                default["seen"] = True
                for user in users:
                    if user.active:
                        return user
                return default
            """,
            id="subscript-mutated-parameter-default",
        ),
    ],
)
def test_autofix_bails_out_for_unsafe_default_evaluation(source: str) -> None:
    _assert_bails_out(source)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
            def find(users):
                user = None
                try:
                    for user in users:
                        if user.active:
                            return user
                    return None
                finally:
                    record(user)
            """,
            id="loop-var-read-in-finally",
        ),
        pytest.param(
            """
            def find(users):
                user = None
                try:
                    for user in users:
                        if user.active:
                            return user
                    return None
                except ValueError:
                    return user
            """,
            id="loop-var-read-in-except",
        ),
        pytest.param(
            """
            def find(users):
                capture = lambda: user
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="loop-var-captured-in-closure",
        ),
        pytest.param(
            """
            def find(users, user=None):
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="loop-var-shadows-parameter",
        ),
        pytest.param(
            """
            def find():
                for user in user:
                    if user.active:
                        return user
                return None
            """,
            id="loop-var-referenced-in-iterable",
        ),
    ],
)
def test_autofix_bails_out_when_loop_variable_leaks(source: str) -> None:
    _assert_bails_out(source)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
            class Finder(Base):
                def find(self, users):
                    for user in users:
                        if super().matches(user):
                            return user
                    return None
            """,
            id="super-in-condition",
        ),
        pytest.param(
            """
            class Finder(Base):
                def find(self, users):
                    for user in users:
                        if user.active:
                            return super().wrap(user)
                    return None
            """,
            id="super-in-result",
        ),
        pytest.param(
            """
            class Finder:
                def find(self, users):
                    for user in users:
                        if isinstance(user, __class__):
                            return user
                    return None
            """,
            id="dunder-class-in-condition",
        ),
        pytest.param(
            """
            def find(streams):
                for stream in streams:
                    if next(stream):
                        return stream
                return None
            """,
            id="next-call-in-condition",
        ),
        pytest.param(
            """
            def find(streams):
                for stream in streams:
                    if stream.ready:
                        return next(stream)
                return None
            """,
            id="next-call-in-result",
        ),
        pytest.param(
            """
            def find(streams):
                for stream in streams:
                    if stream.__next__():
                        return stream
                return None
            """,
            id="dunder-next-call-in-condition",
        ),
        pytest.param(
            """
            def find(users):
                try:
                    for user in users:
                        if user.active:
                            return user
                    return None
                except StopIteration:
                    return None
            """,
            id="try-except-stop-iteration",
        ),
        pytest.param(
            """
            def find(users):
                try:
                    for user in users:
                        if user.active:
                            return user
                    return None
                except RuntimeError:
                    return None
            """,
            id="try-except-runtime-error",
        ),
        pytest.param(
            """
            def find(users):
                try:
                    for user in users:
                        if user.active:
                            return user
                    return None
                except (ValueError, StopIteration):
                    return None
            """,
            id="try-except-tuple-stop-iteration",
        ),
        pytest.param(
            """
            def find(users):
                try:
                    for user in users:
                        if user.active:
                            return user
                    return None
                except Exception:
                    return None
            """,
            id="try-except-exception",
        ),
        pytest.param(
            """
            def find(users):
                try:
                    for user in users:
                        if user.active:
                            return user
                    return None
                except:
                    return None
            """,
            id="try-bare-except",
        ),
        pytest.param(
            """
            def find(users):
                try:
                    for user in users:
                        if user.active:
                            return user
                    return None
                except* RuntimeError:
                    return None
            """,
            id="trystar-runtime-error",
        ),
    ],
)
def test_autofix_bails_out_for_generator_scope_and_pep479_hazards(source: str) -> None:
    _assert_bails_out(source)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
            import sys

            def find(users):
                _ = sys._getframe()
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="frame-metadata-observed",
        ),
        pytest.param(
            """
            def find(users):
                _ = locals()
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="locals-used",
        ),
        pytest.param(
            """
            def find(users):
                _ = vars()
                for user in users:
                    if user.active:
                        return user
                return None
            """,
            id="vars-used",
        ),
        pytest.param(
            """
            def find(users):
                for user in users:
                    if user.active:
                        return user
                return None; x = 1
            """,
            id="trailing-statement-after-fallback",
        ),
    ],
)
def test_autofix_bails_out_for_frame_metadata_and_statement_boundaries(source: str) -> None:
    _assert_bails_out(source)
