from __future__ import annotations

from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint._autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_redundant_literal_description import NoRedundantLiteralDescription


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


def _check(source: str, path: str = "models.py"):
    return NoRedundantLiteralDescription().check(Path(path), dedent(source))


_PUBLIC_EXAMPLES = NoRedundantLiteralDescription.public_examples()


def test_deep_open_payload_union_is_not_inferred_as_a_closed_description_domain() -> None:
    annotation = " | ".join(["str"] * 3001 + ["None"])
    source = f"from pydantic import BaseModel, Field\nclass Model(BaseModel):\n    value: {annotation} = Field(default=None, description='Allowed values are alpha or beta.')\n"
    assert _check(source) == []


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(NoRedundantLiteralDescription().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


@pytest.mark.parametrize(
    ("source", "severity"),
    [
        pytest.param(
            """
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call"] = Field(description="Must be 'call'")
        """,
            Severity.ERROR,
            id="direct-literal",
        ),
        pytest.param(
            """
        from enum import StrEnum
        from pydantic import BaseModel, Field
        class Kind(StrEnum):
            CALL = "call"
            CHAT = "chat"
        class Request(BaseModel):
            kind: Kind = Field(description="Should be 'call' or 'chat'.")
        """,
            Severity.WARNING,
            id="custom-enum",
        ),
        pytest.param(
            """
        import pydantic as pd
        from typing_extensions import Annotated, Literal as L
        class Request(pd.BaseModel):
            kind: Annotated[L["call", "chat"], pd.Field(description="Must be one of 'call' or 'chat'")]
        """,
            Severity.ERROR,
            id="inert-annotated-literal",
        ),
    ],
)
def test_reports_domain_only_descriptions(source: str, severity: Severity) -> None:
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ423"
    assert findings[0].severity is severity


@pytest.mark.parametrize(
    "source",
    [
        """
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call"] = Field(description="Routes the request through the realtime call provider.")
        """,
        """
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: str = Field(description="Must be a provider-supported identifier.")
        """,
        """
        from typing import Literal
        from pydantic import BaseModel
        class Request(BaseModel):
            kind: Literal["call"]
        """,
        """
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call"] = Field(description=DESCRIPTION)
        """,
        """
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call"] = Field(description="Must be a provider-supported identifier.")
        """,
        """
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call", "chat"] = Field(description="Must be 'call' for realtime routing.")
        """,
    ],
)
def test_keeps_nonredundant_or_unprovable_descriptions(source: str) -> None:
    assert _check(source) == []


def test_skips_tests_and_generated_files() -> None:
    source = """
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call"] = Field(description="Must be 'call'")
    """
    assert _check(source, "test_models.py") == []
    assert _check(source, "generated/models.py") == []


def test_reports_local_literal_alias_and_live_clause_shape() -> None:
    findings = _check(
        """
        from typing import Literal
        from pydantic import BaseModel, Field
        AmountInterval = Literal["BETWEEN_1K_5K", "ABOVE_50K"]
        class Request(BaseModel):
            amount: AmountInterval = Field(
                description="Monthly amount this should only be one of the following values: BETWEEN_1K_5K, ABOVE_50K"
            )
        """
    )
    assert len(findings) == 1


@pytest.mark.parametrize(
    "description",
    [
        "Allowed values: `call`, `chat`.",
        "Valid values: 'chat' or 'call'.",
        "Must be either 'call' or 'chat'.",
        "Should be one of: 'call', 'chat'.",
        "Must be call or chat.",
    ],
)
def test_reports_exact_closed_domain_clause_variants(description: str) -> None:
    source = f"""\
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call", "chat"] = Field(description={description!r})
    """
    assert len(_check(source)) == 1


def test_reports_literal_union_on_direct_model_with_mixin() -> None:
    findings = _check(
        """
        from typing import Literal
        from pydantic import BaseModel, Field
        class AuditMixin: ...
        class Request(AuditMixin, BaseModel):
            kind: Literal["call"] | Literal["chat"] = Field(description="Must be 'call' or 'chat'")
        """
    )
    assert len(findings) == 1


def test_supports_pydantic_v1_namespaces() -> None:
    findings = _check(
        """
        from typing import Literal
        from pydantic.v1 import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call", "chat"] = Field(description="Allowed values: 'call', 'chat'")
        """
    )
    assert len(findings) == 1


@pytest.mark.parametrize(
    "description",
    [
        "Allowed values: 'call'.",
        "Allowed values: 'call', 'chat', 'email'.",
        "Use 'call' for realtime audio and 'chat' for text.",
        "Must be 'call' or 'chat' because the provider requires it.",
    ],
)
def test_keeps_partial_extra_mapped_or_rationale_descriptions(description: str) -> None:
    source = f"""\
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call", "chat"] = Field(description={description!r})
    """
    assert _check(source) == []


def test_rebound_local_alias_abstains() -> None:
    assert (
        _check(
            """
            from typing import Literal
            from pydantic import BaseModel, Field
            Kind = Literal["call"]
            class Request(BaseModel):
                kind: Kind = Field(description="Must be 'call'")
            Kind = str
            """
        )
        == []
    )


def test_custom_json_schema_hooks_and_with_json_schema_abstain() -> None:
    assert (
        _check(
            """
            from typing import Annotated, Literal
            from pydantic import BaseModel, Field, WithJsonSchema
            class Request(BaseModel):
                kind: Annotated[
                    Literal["call"],
                    WithJsonSchema({"type": "string"}),
                ] = Field(description="Must be 'call'")
            """
        )
        == []
    )
    assert (
        _check(
            """
            from typing import Literal
            from pydantic import BaseModel, Field
            class Request(BaseModel):
                kind: Literal["call"] = Field(description="Must be 'call'")
                @classmethod
                def __get_pydantic_json_schema__(cls, core_schema, handler):
                    return {"type": "object"}
            """
        )
        == []
    )


def test_function_local_field_name_does_not_shadow_module_import() -> None:
    findings = _check(
        """
        from typing import Literal
        from pydantic import BaseModel, Field
        def helper(Field: object) -> object:
            return Field
        class Request(BaseModel):
            kind: Literal["call"] = Field(description="Must be 'call'")
        """
    )
    assert len(findings) == 1


def test_module_field_rebinding_abstains() -> None:
    assert (
        _check(
            """
            from typing import Literal
            from pydantic import BaseModel, Field
            Field = custom_field
            class Request(BaseModel):
                kind: Literal["call"] = Field(description="Must be 'call'")
            """
        )
        == []
    )


@pytest.mark.parametrize(
    "field",
    [
        pytest.param("id: str = Field(description='Call ID.')", id="model-and-field"),
        pytest.param("ended_at: datetime = Field(description='Ended at.')", id="field-only"),
        pytest.param("caller: Annotated[CallerDetails, Field(description='Caller details')]", id="annotated-type"),
    ],
)
def test_warns_on_name_only_descriptions(field: str) -> None:
    source = (
        f"from typing import Annotated\nfrom pydantic import BaseModel, Field\nclass Call(BaseModel):\n    {field}\n"
    )
    findings = _check(source)
    assert [(finding.code, finding.severity) for finding in findings] == [("SARJ423", Severity.WARNING)]


@pytest.mark.parametrize(
    "description",
    ["Call ID assigned by the carrier.", "Rating from 1 to 5.", "Required as true when retrying the call."],
)
def test_keeps_descriptions_that_add_meaning(description: str) -> None:
    source = f"from pydantic import BaseModel, Field\nclass Call(BaseModel):\n    id: str = Field(description={description!r})\n"
    assert _check(source) == []


@pytest.mark.parametrize(
    "description",
    [
        "How the customer is reached, call or chat",
        "Purpose of the contact, it can be call, chat",
        "Channel (`call` or `chat`).",
        "call or chat",
    ],
)
def test_warns_on_bare_domain_lists(description: str) -> None:
    source = f"""\
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call", "chat"] = Field(description={description!r})
    """
    assert [finding.severity for finding in _check(source)] == [Severity.WARNING]


@pytest.mark.parametrize(
    "description",
    [
        "Channel, call for urgent work or chat for the rest",
        "Channel: call.",
        "Channel: call, chat or email",
        "Channel: call or chat; null when unknown",
    ],
)
def test_keeps_lists_that_differ_from_the_domain(description: str) -> None:
    source = f"""\
        from typing import Literal
        from pydantic import BaseModel, Field
        class Request(BaseModel):
            kind: Literal["call", "chat"] | None = Field(description={description!r})
            mode: Literal["call", "chat"] = Field(description={description!r})
    """
    assert _check(source) == []


@pytest.mark.parametrize(
    ("description", "fixed"),
    [
        ("How the customer is reached. Must be 'call' or 'chat'.", "How the customer is reached."),
        ("Retry channel, must be 'call' or 'chat'", "Retry channel, must be 'call' or 'chat'"),
    ],
)
def test_autofix_keeps_text_outside_the_domain_sentence(description: str, fixed: str) -> None:
    source = (
        "from typing import Literal\nfrom pydantic import BaseModel, Field\nclass Request(BaseModel):\n"
        "    kind: Literal['call', 'chat'] = Field(description={!r})\n"
    )
    path = Path("app/models.py")
    result = fix_source(path, source.format(description), rule_ids=[NoRedundantLiteralDescription.id])
    assert result == source.format(fixed)
    assert fix_source(path, result, rule_ids=[NoRedundantLiteralDescription.id]) == result
