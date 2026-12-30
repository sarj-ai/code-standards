from __future__ import annotations

from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint._autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_redundant_literal_description import NoRedundantLiteralDescription


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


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
    ("model", "field", "description", "reported"),
    [
        ("PaymentMethodTokenizationSuccess", "id", "ID of the payment method.", False),
        ("PaymentMethodTokenizationSuccess", "id", "ID.", True),
        ("PaymentMethodTokenizationSuccess", "id", "Payment method tokenization success ID.", True),
        ("PaymentMethodTokenizationSuccess", "status", "Payment method status.", True),
        ("CallOut", "id", "Call ID", True),
        ("CallRead", "id", "Call ID", True),
        ("CallBase", "id", "Call ID", True),
        ("CallIn", "id", "Call ID", True),
        ("CallUpdate", "id", "Call ID", True),
        ("CreateCallRequest", "id", "Call ID", True),
        ("CallV2", "id", "Call ID", True),
        ("OrderDetail", "id", "ID of the order", True),
        ("OrderIdModel", "id", "The ID", True),
        ("IdDocument", "id", "ID", True),
        ("UserProfile", "id", "User ID.", False),
        ("StoredPaymentMethodSchema", "id", "ID of the stored payment method.", True),
    ],
)
def test_an_id_description_may_say_whose_id_it_is(model: str, field: str, description: str, reported: bool) -> None:
    source = f"from pydantic import BaseModel, Field\nclass {model}(BaseModel):\n    {field}: str = Field(description={description!r})\n"
    assert len(_check(source)) == int(reported)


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


def test_published_descriptions_are_not_edited_automatically(subtests: pytest.Subtests) -> None:
    path = Path("app/models.py")
    for description in ("Must be 'call' or 'chat'.", "How the customer is reached. Must be 'call' or 'chat'."):
        with subtests.test(description):
            source = (
                "from typing import Literal\nfrom pydantic import BaseModel, Field\nclass Request(BaseModel):\n"
                f"    kind: Literal['call', 'chat'] = Field(description={description!r})\n"
            )
            (finding,) = NoRedundantLiteralDescription().check(path, source)
            assert (finding.severity, finding.fixes) == (Severity.ERROR, ())
            assert fix_source(path, source, rule_ids=[NoRedundantLiteralDescription.id]) == source


def _parameter(
    parameter: str, *, imports: str = "from fastapi import Body, Depends, Header, Path, Query"
) -> list[Diagnostic]:
    return NoRedundantLiteralDescription().check(
        Path("app/routes.py"), f"from typing import Annotated\n{imports}\nasync def route(*, {parameter}):\n    ...\n"
    )


@pytest.mark.parametrize(
    "parameter",
    [
        "role_id: Annotated[RoleId, Path(description='Role id')]",
        "body: Annotated[RoleCreate, Body(description='The body.')]",
        "role_id: str = Query(..., description='Role ID')",
        "x_token: Annotated[str, Header(description='X token')] = 'a'",
        "log_param: Annotated[str, Path(alias='log_id', description='Log ID')]",
        "log_param: Annotated[str, Query(validation_alias='log-id', description='Log ID')]",
    ],
)
def test_fastapi_parameter_description_that_repeats_the_name_is_a_warning(parameter: str) -> None:
    (finding,) = _parameter(parameter)
    assert (finding.line, finding.severity, finding.fixes) == (3, Severity.WARNING, ())
    assert "only repeats its parameter name" in finding.message


@pytest.mark.parametrize(
    "parameter",
    [
        pytest.param("log_param: Annotated[str, Path(alias='log_id', description='Generation Log ID')]", id="alias"),
        pytest.param("log_id: Annotated[str, Header(alias='X-Log', description='Log ID')]", id="alias-hides-name"),
        pytest.param("log_id: Annotated[str, Query(alias=LOG, description='Log ID')]", id="computed-alias"),
        pytest.param("role_id: Annotated[RoleId, Path(description='Role id, unique per tenant')]", id="constraint"),
        pytest.param("limit: Annotated[int, Query(description='Limit in seconds')]", id="unit"),
        pytest.param("data: Annotated[RoleCreate, Body(description='Role data')]", id="type-word"),
        pytest.param("limit: Annotated[int, Query(description='Limit 5')]", id="number"),
        pytest.param("processing: Annotated[int, Query(description='Processed')]", id="other-verb-form"),
        pytest.param("line_2: Annotated[str, Query(description='Line 2')]", id="number-in-name"),
        *(
            pytest.param(f"price: Annotated[int, Query(description='Price ({sign})')]", id=f"sign-{sign}")
            for sign in "%$€<>=≥≤+/?"
        ),
        pytest.param("role_id: Annotated[RoleId, Path()]", id="bare-marker"),
        pytest.param("role_id: Annotated[RoleId, Path(description=ROLE_ID)]", id="computed-description"),
        pytest.param("role_id: Annotated[RoleId, Path(title='Role id')]", id="title"),
        pytest.param("role_id: Annotated[RoleId, Depends(description='Role id')]", id="other-marker"),
    ],
)
def test_fastapi_parameter_description_that_adds_something_is_kept(parameter: str) -> None:
    assert _parameter(parameter) == []


@pytest.mark.parametrize(
    "description", [*(f"Last name ({sign})" for sign in "%‰°$€£¥₹﷼"), "Last name (الاسم)", "Last name 2"]
)
def test_unit_signs_digits_and_other_scripts_keep_a_model_field_description(description: str) -> None:
    source = f"""\
        from pydantic import BaseModel, Field
        class Person(BaseModel):
            last_name: str = Field(description={description!r})
    """
    assert _check(source) == []


@pytest.mark.parametrize("description", ["`last_name`", "Last/name", "Last name *", "Last name?"])
def test_signs_do_not_excuse_a_model_field_description(description: str) -> None:
    source = f"""\
        from pydantic import BaseModel, Field
        class Person(BaseModel):
            last_name: str = Field(description={description!r})
    """
    assert len(_check(source)) == 1


def test_fastapi_markers_are_resolved_through_their_import() -> None:
    renamed = "role_id: Annotated[str, PathParam(description='Role id')]"
    assert len(_parameter(renamed, imports="from fastapi import Path as PathParam")) == 1
    assert _parameter(renamed, imports="from cli import Path as PathParam") == []
    assert len(_parameter("role_id=fastapi.Query(description='Role id')", imports="import fastapi")) == 1


def test_positional_defaults_are_paired_with_their_own_parameters() -> None:
    source = (
        "from fastapi import Query\n"
        "def route(role, /, slug, limit=Query(description='Limit'), page=Query(description='Limit')):\n    ...\n"
    )
    assert [
        finding.message.split()[0] for finding in NoRedundantLiteralDescription().check(Path("app.py"), source)
    ] == ["`limit`"]
