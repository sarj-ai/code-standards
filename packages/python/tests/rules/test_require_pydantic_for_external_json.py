from __future__ import annotations

from pathlib import Path
from textwrap import dedent, indent
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.require_pydantic_for_external_json import (
    RequirePydanticForExternalJson,
)


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


def _check(source: str, path: str = "protocol.py"):
    return RequirePydanticForExternalJson().check(Path(path), dedent(source))


_PUBLIC_EXAMPLES = RequirePydanticForExternalJson.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(RequirePydanticForExternalJson().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


@pytest.mark.parametrize(
    "source",
    [
        "import json, os\ndef parse():\n raw=json.loads(os.environ['REPORT'])\n return raw.get('id')",
        "import json, os\ndef parse():\n raw=json.loads(os.environ['REPORT'])\n return raw['id']",
        "import json as j, os\ndef parse():\n raw=j.loads(os.environ['REPORT'])\n return raw.get('id')",
        "from json import loads as decode\nfrom os import environ\ndef parse():\n raw=decode(environ['REPORT'])\n return raw['id']",
        "import orjson, os\ndef parse():\n raw=orjson.loads(os.environ['REPORT'])\n return raw['id']",
        "import ujson as codec, os\ndef parse():\n raw=codec.loads(os.environ['REPORT'])\n return raw.get('id')",
        "import json, os\ndef parse():\n raw=json.loads(os.environ['REPORT'])\n alias=raw\n return alias['id']",
        "import json, os\ndef parse():\n raw: object=json.loads(os.environ['REPORT'])\n return raw['id']",
        "import json, os\ndef parse():\n raw=cast(dict[str, object], json.loads(os.environ['REPORT']))\n return raw['id']",
        "import json, subprocess\ndef parse():\n done=subprocess.run(['tool'], capture_output=True, text=True)\n raw=json.loads(done.stdout)\n return raw['ok']",
        "import json, os\ndef parse():\n raw=json.loads(os.environ['REPORT'])\n return raw['ok']",
        "import httpx\ndef parse():\n raw=httpx.get('https://example.test').json()\n return raw.get('id')",
        "import httpx\ndef parse(response: httpx.Response):\n raw=response.json()\n return raw['id']",
        "import json, os\ndef parse():\n raw=json.loads(os.environ['REPORT'])\n assert isinstance(raw, dict)\n return raw['id']",
        "import json, os\ndef parse():\n raw=json.loads(os.environ['REPORT'])\n value=raw['id']\n Report.model_validate(raw)\n return value",
    ],
)
def test_flags_external_json_fixed_field_access(source: str) -> None:
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].severity is Severity.ERROR


@pytest.mark.parametrize("access", ["payload[key]", "payload.get(key)"])
def test_indirect_record_reads_keep_dynamic_helper_keys(access: str) -> None:
    diagnostics = _check(
        "import httpx\n"
        "def read(payload, key):\n"
        f"    return {access}\n"
        "def fetch():\n"
        "    return read(httpx.get('https://api.example/report').json(), 'status')\n"
    )
    assert len(diagnostics) == 1


def test_flags_original_react_doctor_helper_chain_once() -> None:
    diagnostics = _check("""
        import json

        def _loads(payload: str) -> object:
            if not payload.strip():
                raise ValueError
            return json.loads(payload)

        def _table(value: object, label: str) -> dict[str, object]:
            if not isinstance(value, dict):
                raise TypeError(label)
            return {str(key): item for key, item in value.items()}

        import os

        def parse_react_doctor():
            report = _table(_loads(os.environ["REPORT"]), "React Doctor report")
            if report.get("schemaVersion") != 3:
                raise ValueError
            if report.get("ok") is not True:
                raise ValueError
            return report.get("projects")
    """)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 18


def test_flags_structural_record_helper_call() -> None:
    diagnostics = _check("""
        import json
        def field(table: object, key: str):
            return table.get(key)
        import os
        def parse():
            raw = json.loads(os.environ["REPORT"])
            return field(raw, "id")
    """)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 8


@pytest.mark.parametrize(
    "source",
    [
        "def parse(payload):\n return Report.model_validate_json(payload)",
        "def parse(payload):\n return TypeAdapter(Report).validate_json(payload)",
        "import json\ndef parse(payload):\n return Report.model_validate(json.loads(payload))",
        "import json\ndef parse(payload):\n return TypeAdapter(Report).validate_python(json.loads(payload))",
        "from json import loads\nfrom pydantic import parse_obj_as\ndef parse(payload):\n return parse_obj_as(Report, loads(payload))",
        "import json\ndef parse(payload):\n raw=json.loads(payload)\n report=Report.model_validate(raw)\n return report.id",
        "import json\ndef parse(payload):\n raw=json.loads(payload)\n return Report.parse_obj(raw)",
        "import json\ndef parse(payload):\n raw=json.loads('{\"id\": 1}')\n return raw['id']",
        "import json\nfrom pathlib import Path\ndef parse(path):\n raw=json.loads(Path(path).read_text())\n return raw['id']",
        "import json\ndef parse(handle):\n raw=json.load(handle)\n return raw['id']",
        "import json\ndef parse(payload):\n raw=json.loads(payload)\n return raw.get(key)",
        "import json\ndef parse(payload):\n raw=json.loads(payload)\n return raw",
        "def parse(table):\n return table.get('id')",
        "import json\ndef parse(payload):\n raw=json.loads(payload)",
        "import httpx, json\ndef send(request: httpx.Request):\n body=json.loads(request.content)\n return body.get('tools')",
    ],
)
def test_accepts_non_record_or_validated_json_use(source: str) -> None:
    assert _check(source) == []


def test_accepts_parameter_proven_local_at_every_module_callsite() -> None:
    assert (
        _check("""
        import json
        from pathlib import Path

        def merge_document(text: str):
            document = json.loads(text)
            return document.get("dependencies")

        def load(path: Path):
            return merge_document(path.read_text())
    """)
        == []
    )


@pytest.mark.parametrize("path", ["test_protocol.py", "tests/protocol.py", "testing/protocol.py", "docs/protocol.py"])
def test_excludes_non_production_paths(path: str) -> None:
    assert _check("import json\ndef parse(payload):\n return json.loads(payload)['id']", path) == []


def test_excludes_generated_and_malformed_files() -> None:
    assert _check("# @generated\nimport json\ndef parse(payload):\n return json.loads(payload)['id']") == []
    assert _check("import json\ndef parse(payload):\n if (") == []


def test_does_not_follow_rebound_decoder_import() -> None:
    assert (
        _check("""
        from json import loads
        loads = custom_decoder
        def parse(payload):
            raw = loads(payload)
            return raw['id']
    """)
        == []
    )


@pytest.mark.parametrize(
    "source",
    [
        """
        import httpx
        def request() -> httpx.Response: ...
        def load():
            response = request()
            return response.json()["id"]
        """,
        """
        import httpx
        class Client:
            async def _request(self) -> httpx.Response: ...
            async def load(self):
                response = await self._request()
                return response.json().get("id")
        """,
        """
        import httpx
        async def load(client: httpx.AsyncClient):
            response = await client.get("https://example.test")
            return response.json()["id"]
        """,
        """
        import httpx
        class DAO:
            def __init__(self, client: httpx.AsyncClient) -> None:
                self.client = client
            async def load(self):
                response = await self.client.get("/items")
                return response.json()["id"]
        """,
    ],
)
def test_flags_json_from_typed_http_response_helpers(source: str) -> None:
    diagnostics = _check(source)
    assert len(diagnostics) == 1


def test_arbitrary_local_json_method_is_not_treated_as_http() -> None:
    assert (
        _check("""
        class Document:
            def json(self) -> dict[str, object]: ...
        def load(document: Document):
            return document.json()["id"]
    """)
        == []
    )


def test_ambiguous_same_named_helper_is_not_treated_as_http() -> None:
    assert (
        _check("""
        import httpx
        class Remote:
            def request(self) -> httpx.Response: ...
        class Local:
            def request(self) -> object: ...
        def load(client: Local):
            response = client.request()
            return response.json()["id"]
    """)
        == []
    )


def test_unrelated_receiver_method_is_not_treated_as_typed_http_helper() -> None:
    assert (
        _check("""
        import httpx
        class Remote:
            def request(self) -> httpx.Response: ...
        class Local: ...
        def load(client: Local):
            response = client.request()
            return response.json()["id"]
    """)
        == []
    )


def test_unrelated_owner_attribute_is_not_treated_as_typed_http_client() -> None:
    assert (
        _check("""
        import httpx
        class Remote:
            def __init__(self, client: httpx.AsyncClient) -> None:
                self.client = client
        class Local:
            async def load(self):
                response = await self.client.get("/items")
                return response.json()["id"]
    """)
        == []
    )


@pytest.mark.parametrize(
    "source",
    [
        "import json\ndef parse(payload):\n raw=json.loads(payload)\n return raw['id']",
        "import json\ndef bundled(): return '{\"id\": 1}'\ndef parse():\n raw=json.loads(bundled())\n return raw['id']",
        "import json\ndef parse(template):\n raw=json.loads(template.text)\n return raw['id']",
        "import json\ndef parse(value={'id': 1}):\n raw=json.loads(json.dumps(value))\n return raw['id']",
    ],
    ids=["unknown-parameter", "local-factory", "arbitrary-text", "internal-round-trip"],
)
def test_unproven_external_sources_are_ignored(source: str) -> None:
    assert _check(source) == []


def test_jsonschema_validation_before_access_is_accepted() -> None:
    assert (
        _check("""
        import json
        import jsonschema
        import os
        raw = None
        def parse():
            raw = json.loads(os.environ["REPORT"])
            jsonschema.validate(raw, SCHEMA)
            return raw["id"]
        """)
        == []
    )


def test_keyword_jsonschema_validation_before_access_is_accepted() -> None:
    assert (
        _check("""
        import httpx
        import jsonschema
        def parse():
            raw = httpx.get("https://example.test").json()
            jsonschema.validate(instance=raw, schema=SCHEMA)
            return raw["id"]
        """)
        == []
    )


def test_jsonschema_validation_through_a_simple_alias_is_accepted() -> None:
    assert (
        _check("""
        import httpx
        import jsonschema
        def parse():
            raw = httpx.get("https://example.test").json()
            alias = raw
            jsonschema.validate(alias, SCHEMA)
            return raw["id"]
        """)
        == []
    )


def test_jsonschema_validation_propagates_to_a_later_annotated_alias() -> None:
    assert (
        _check("""
        import httpx
        import jsonschema
        def parse():
            raw = httpx.get("https://example.test").json()
            jsonschema.validate(raw, SCHEMA)
            alias: object = raw
            return alias["id"]
        """)
        == []
    )


@pytest.mark.parametrize("guard", ["if False", "if enabled"], ids=["dead", "conditional"])
def test_non_guaranteed_validation_does_not_suppress(guard: str) -> None:
    diagnostics = _check(f"""
        import httpx
        import jsonschema
        def parse():
            raw = httpx.get("https://example.test").json()
            {guard}:
                jsonschema.validate(raw, SCHEMA)
            return raw["id"]
    """)
    assert len(diagnostics) == 1


def test_unrelated_model_validate_method_does_not_suppress_raw_access() -> None:
    diagnostics = _check("""
        import httpx
        def parse():
            raw = httpx.get("https://example.test").json()
            audit.model_validate(raw)
            return raw["id"]
    """)
    assert len(diagnostics) == 1


def test_marshmallow_load_result_is_accepted() -> None:
    assert (
        _check("""
        import httpx
        from marshmallow import Schema
        def parse():
            raw = httpx.get("https://example.test").json()
            report = Schema().load(raw)
            return report["id"]
        """)
        == []
    )


def test_arbitrary_capitalized_unpack_does_not_masquerade_as_validation() -> None:
    diagnostics = _check("""
        import httpx
        def parse():
            raw = httpx.get("https://example.test").json()
            record = Record(**raw)
            return record["id"]
    """)
    assert len(diagnostics) == 1


def test_manual_field_constructor_access_still_requires_boundary_validation() -> None:
    diagnostics = _check("""
        import httpx
        def parse():
            raw = httpx.get("https://example.test").json()
            return Report(id=raw["id"])
    """)
    assert len(diagnostics) == 1


def test_module_helper_rebinding_does_not_reuse_the_helper_summary() -> None:
    assert (
        _check("""
        import httpx
        def consume(record):
            return record["id"]
        def parse():
            consume = print
            consume(httpx.get("https://example.test").json())
        """)
        == []
    )


def test_exact_suppression_is_honored() -> None:
    assert (
        _check("""
        import httpx
        def parse():
            raw = httpx.get("https://example.test").json()
            return raw["id"]  # sarj-noqa: SARJ411
        """)
        == []
    )


def test_unrelated_suppression_does_not_hide_the_warning() -> None:
    diagnostics = _check("""
        import httpx
        def parse():
            raw = httpx.get("https://example.test").json()
            return raw["id"]  # sarj-noqa: SARJ412
    """)
    assert len(diagnostics) == 1


def test_message_covers_already_decoded_json() -> None:
    diagnostic = _check("""
        import httpx
        def parse():
            return httpx.get("https://example.test").json()["id"]
    """)[0]
    assert "model_validate" in diagnostic.message
    documentation = RequirePydanticForExternalJson.documentation
    assert documentation is not None
    assert "model_validate" in documentation.remediation
    assert "RootModel" in documentation.remediation
    assert "TypeAdapter" not in documentation.remediation


def test_direct_subprocess_output_is_proven_external() -> None:
    diagnostics = _check("""
        import json
        import subprocess
        def parse():
            raw = json.loads(subprocess.check_output(["tool"]))
            return raw["id"]
    """)
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "expression",
    [
        'subprocess.check_output(["tool"]).decode()',
        'subprocess.run(["tool"], capture_output=True, text=True).stdout',
    ],
    ids=["decoded-check-output", "direct-run-stdout"],
)
def test_direct_subprocess_text_forms_are_proven_external(expression: str) -> None:
    diagnostics = _check(f"""
        import json
        import subprocess
        def parse():
            raw = json.loads({expression})
            return raw["id"]
    """)
    assert len(diagnostics) == 1


def test_assigned_subprocess_stdout_decode_is_proven_external() -> None:
    diagnostics = _check("""
        import json
        import subprocess
        def parse():
            done = subprocess.run(["tool"], capture_output=True)
            raw = json.loads(done.stdout.decode())
            return raw["id"]
    """)
    assert len(diagnostics) == 1


def test_popen_stdout_handle_is_not_assumed_to_be_json_text() -> None:
    assert (
        _check("""
        import json
        import subprocess
        def parse():
            process = subprocess.Popen(["tool"], stdout=subprocess.PIPE)
            raw = json.loads(process.stdout)
            return raw["id"]
        """)
        == []
    )


def test_simple_http_response_alias_is_followed() -> None:
    diagnostics = _check("""
        import httpx
        def parse():
            response = httpx.get("https://example.test")
            alias = response
            return alias.json()["id"]
    """)
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\ndef parse():\n response=httpx.get('https://example.test')\n response=Local()\n return response.json()['id']",
        "import httpx\ndef parse():\n response=httpx.get('https://example.test')\n alias=response\n alias=Local()\n return alias.json()['id']",
        "import httpx\ndef parse(response: httpx.Response):\n response=Local()\n return response.json()['id']",
        "import httpx\ndef parse(client: httpx.Client):\n client=Local()\n response=client.get('/')\n return response.json()['id']",
    ],
    ids=["response", "alias", "typed-response", "typed-client"],
)
def test_reassigned_http_names_do_not_retain_external_provenance(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\ndef request() -> httpx.Response: ...\nrequest=lambda: Local()\ndef parse():\n return request().json()['id']",
        "import json, os\ndef decode(value): return json.loads(value)\ndecode=lambda value: {}\ndef parse():\n return decode(os.environ['REPORT'])['id']",
        "import httpx\ndef consume(record): return record['id']\nconsume=print\ndef parse():\n consume(httpx.get('https://example.test').json())",
    ],
    ids=["response-helper", "decoder-helper", "consumer-helper"],
)
def test_module_level_helper_rebinding_invalidates_summaries(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\ndef request() -> httpx.Response: ...\ndef parse(request):\n response=request()\n return response.json()['id']",
        "import json, os\ndef decode(value): return json.loads(value)\ndef parse(decode):\n return decode(os.environ['REPORT'])['id']",
        "import httpx\ndef request() -> httpx.Response: ...\ndef parse():\n def request(): return Local()\n return request().json()['id']",
    ],
    ids=["response-parameter", "decoder-parameter", "nested-helper"],
)
def test_function_local_helper_shadowing_invalidates_module_summaries(source: str) -> None:
    assert _check(source) == []


def test_class_body_rebinding_invalidates_response_method_summary() -> None:
    assert (
        _check("""
        import httpx
        class Client:
            def request(self) -> httpx.Response: ...
            request = lambda self: Local()
            def parse(self):
                return self.request().json()["id"]
        """)
        == []
    )


@pytest.mark.parametrize(
    "expression",
    ["FakeSchema().load(raw)", "audit.model_validate(raw)"],
    ids=["fake-schema", "method-name-lookalike"],
)
def test_unproven_validator_names_do_not_hide_external_origins(expression: str) -> None:
    diagnostics = _check(f"""
        import httpx
        def parse():
            raw = httpx.get("https://example.test").json()
            result = {expression}
            return result["id"]
    """)
    assert len(diagnostics) == 1


def test_local_marshmallow_schema_subclass_is_recognized() -> None:
    assert (
        _check("""
        import httpx
        from marshmallow import Schema
        class ReportSchema(Schema): ...
        def parse():
            raw = httpx.get("https://example.test").json()
            report = ReportSchema().load(raw)
            return report["id"]
        """)
        == []
    )


@pytest.mark.parametrize(
    "setup",
    [
        "def parse(validator: Validator):",
        "def parse():\n    validator = jsonschema.Draft202012Validator(SCHEMA)",
    ],
    ids=["protocol", "draft-instance"],
)
def test_jsonschema_validator_instance_dominates_access(setup: str) -> None:
    assert (
        _check(f"""
        import httpx
        import jsonschema
        from jsonschema.protocols import Validator
        {setup}
            raw = httpx.get("https://example.test").json()
            validator.validate(raw)
            return raw["id"]
        """)
        == []
    )


def test_same_line_validation_dominates_later_access() -> None:
    assert (
        _check("""
        import httpx, jsonschema
        def parse():
            raw = httpx.get("https://example.test").json(); jsonschema.validate(raw, {}); return raw["id"]
        """)
        == []
    )


def test_same_line_validation_does_not_hide_earlier_access() -> None:
    diagnostics = _check("""
        import httpx, jsonschema
        def parse():
            raw = httpx.get("https://example.test").json(); value = raw["id"]; jsonschema.validate(raw, {}); return value
    """)
    assert len(diagnostics) == 1


def test_validation_through_alias_covers_existing_and_later_aliases() -> None:
    assert (
        _check("""
        import httpx, jsonschema
        def parse():
            raw = httpx.get("https://example.test").json()
            alias = raw
            jsonschema.validate(alias, {})
            later = raw
            return raw["id"], alias["id"], later["id"]
        """)
        == []
    )


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\nfrom jsonschema.protocols import Validator\ndef parse(validator: Validator):\n validator=Fake()\n raw=httpx.get('https://example.test').json()\n validator.validate(raw)\n return raw['id']",
        "import httpx, jsonschema\ndef parse():\n validator=jsonschema.Draft202012Validator({})\n validator=Fake()\n raw=httpx.get('https://example.test').json()\n validator.validate(raw)\n return raw['id']",
    ],
    ids=["reassigned-protocol", "reassigned-draft-instance"],
)
def test_reassigned_jsonschema_validator_does_not_hide_access(source: str) -> None:
    diagnostics = _check(source)
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "rebind",
    ["ReportSchema = Fake", "from fake import ReportSchema"],
    ids=["assignment", "import"],
)
def test_rebound_marshmallow_schema_does_not_hide_access(rebind: str) -> None:
    diagnostics = _check(f"""
        import httpx
        from marshmallow import Schema
        class ReportSchema(Schema): ...
        {rebind}
        def parse():
            raw = httpx.get("https://example.test").json()
            report = ReportSchema().load(raw)
            return report["id"]
    """)
    assert len(diagnostics) == 1


def test_function_local_marshmallow_shadow_does_not_hide_access() -> None:
    diagnostics = _check("""
        import httpx
        from marshmallow import Schema
        class ReportSchema(Schema): ...
        def parse():
            ReportSchema = Fake
            raw = httpx.get("https://example.test").json()
            report = ReportSchema().load(raw)
            return report["id"]
    """)
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\nfrom pydantic import TypeAdapter\nADAPTER=TypeAdapter(dict[str,str])\ndef parse():\n raw=httpx.get('https://example.test').json()\n report=ADAPTER.validate_python(raw)\n return report['id']",
        "import httpx\nfrom pydantic import TypeAdapter\ndef parse():\n adapter=TypeAdapter(dict[str,str])\n raw=httpx.get('https://example.test').json()\n report=adapter.validate_python(raw)\n return report['id']",
        "import httpx\nfrom pydantic import TypeAdapter\nADAPTER=TypeAdapter(dict[str,str])\ndef parse():\n adapter=ADAPTER\n raw=httpx.get('https://example.test').json()\n report=adapter.validate_python(raw)\n return report['id']",
        "import httpx\nfrom pydantic import TypeAdapter\nADAPTER: TypeAdapter[dict[str,str]]=TypeAdapter(dict[str,str])\ndef parse():\n raw=httpx.get('https://example.test').json()\n report=ADAPTER.validate_python(raw)\n return report['id']",
    ],
    ids=["module", "function", "module-alias", "annotated-module"],
)
def test_open_mapping_type_adapter_does_not_prove_required_fields(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize("schema", ["Report", "Report | None"])
def test_named_typed_dict_adapter_validates_required_fields(schema: str) -> None:
    source = f"""
        import httpx
        from pydantic import TypeAdapter
        from typing import TypedDict
        class Report(TypedDict):
            id: str
        ADAPTER = TypeAdapter({schema})
        def parse():
            raw = httpx.get("https://example.test").json()
            report = ADAPTER.validate_python(raw)
            return report["id"]
    """
    assert _check(source) == []


@pytest.mark.parametrize("schema", ["object", "JsonValue", "dict[str, object]"])
def test_broad_type_adapter_does_not_hide_fixed_key_access(schema: str) -> None:
    diagnostics = _check(f"""
        import httpx
        from pydantic import JsonValue, TypeAdapter
        ADAPTER = TypeAdapter({schema})
        def parse():
            raw = httpx.get("https://example.test").json()
            report = ADAPTER.validate_python(raw)
            return report["id"]
    """)
    assert len(diagnostics) == 1


def test_model_validate_result_is_not_treated_as_raw_json() -> None:
    assert (
        _check("""
        import httpx
        from pydantic import BaseModel
        class Report(BaseModel):
            data: dict[str, str]
        def parse():
            raw = httpx.get("https://example.test").json()
            report = Report.model_validate(raw)
            return report.data["id"]
        """)
        == []
    )


def test_model_validate_lookalike_does_not_hide_external_origin() -> None:
    diagnostics = _check("""
        import httpx
        class Audit:
            @classmethod
            def model_validate(cls, value): return value
        def parse():
            raw = httpx.get("https://example.test").json()
            report = Audit.model_validate(raw)
            return report["id"]
    """)
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "source",
    [
        "import httpx\nfrom pydantic import BaseModel\nclass Report(BaseModel):\n @classmethod\n def model_validate(cls,value): return value\ndef parse():\n raw=httpx.get('https://example.test').json()\n report=Report.model_validate(raw)\n return report['id']",
        "import httpx\nfrom pydantic import BaseModel\ndef replace(cls): return Audit\n@replace\nclass Report(BaseModel): ...\ndef parse():\n raw=httpx.get('https://example.test').json()\n report=Report.model_validate(raw)\n return report['id']",
    ],
    ids=["method-override", "class-decorator"],
)
def test_unproven_pydantic_class_transform_does_not_hide_origin(source: str) -> None:
    diagnostics = _check(source)
    assert len(diagnostics) == 1


def test_pydantic_model_alias_validates_result() -> None:
    assert (
        _check("""
        import httpx
        from pydantic import BaseModel
        class Report(BaseModel):
            data: dict[str, str]
        ReportAlias = Report
        def parse():
            raw = httpx.get("https://example.test").json()
            report = ReportAlias.model_validate(raw)
            return report.data["id"]
        """)
        == []
    )


@pytest.mark.parametrize(
    "binding",
    [
        "VALIDATOR=jsonschema.Draft202012Validator({})",
        "VALIDATOR: jsonschema.protocols.Validator=jsonschema.Draft202012Validator({})",
    ],
    ids=["assignment", "annotated-assignment"],
)
def test_module_jsonschema_validator_dominates_access(binding: str) -> None:
    assert (
        _check(f"""
        import httpx, jsonschema
        {binding}
        def parse():
            raw = httpx.get("https://example.test").json()
            VALIDATOR.validate(raw)
            return raw["id"]
        """)
        == []
    )


def test_aliased_jsonschema_constructor_dominates_access() -> None:
    assert (
        _check("""
        import httpx
        from jsonschema import Draft202012Validator as V
        VALIDATOR = V({})
        def unrelated():
            VALIDATOR = object()
        def parse():
            raw = httpx.get("https://example.test").json()
            VALIDATOR.validate(raw)
            return raw["id"]
        """)
        == []
    )


def test_parameter_shadowing_invalidates_module_validator() -> None:
    diagnostics = _check("""
        import httpx, jsonschema
        VALIDATOR = jsonschema.Draft202012Validator({})
        def parse(VALIDATOR):
            raw = httpx.get("https://example.test").json()
            VALIDATOR.validate(raw)
            return raw["id"]
    """)
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "source",
    [
        "import httpx,jsonschema\nVALIDATOR=jsonschema.Draft202012Validator({})\ndef unrelated(value=(VALIDATOR := Fake())): ...\ndef parse():\n raw=httpx.get('https://example.test').json()\n VALIDATOR.validate(raw)\n return raw['id']",
        "import httpx,jsonschema\nVALIDATOR=jsonschema.Draft202012Validator({})\n@((VALIDATOR := FakeDecorator()))\ndef unrelated(): ...\ndef parse():\n raw=httpx.get('https://example.test').json()\n VALIDATOR.validate(raw)\n return raw['id']",
    ],
    ids=["default-walrus", "decorator-walrus"],
)
def test_definition_header_rebinding_invalidates_module_validator(source: str) -> None:
    diagnostics = _check(source)
    assert len(diagnostics) == 1


def test_overridden_marshmallow_load_does_not_hide_origin() -> None:
    diagnostics = _check("""
        import httpx
        from marshmallow import Schema
        class ReportSchema(Schema):
            def load(self, value): return value
        def parse():
            raw = httpx.get("https://example.test").json()
            report = ReportSchema().load(raw)
            return report["id"]
    """)
    assert len(diagnostics) == 1


@pytest.mark.parametrize("scope", ["module", "function"])
def test_bound_marshmallow_schema_validates_result(scope: str) -> None:
    if scope == "module":
        source = "from marshmallow import Schema\nimport httpx\nSCHEMA=Schema()\ndef parse():\n raw=httpx.get('https://example.test').json()\n report=SCHEMA.load(raw)\n return report['id']"
    else:
        source = "from marshmallow import Schema\nimport httpx\ndef parse():\n schema=Schema()\n raw=httpx.get('https://example.test').json()\n report=schema.load(raw)\n return report['id']"
    assert _check(source) == []


@pytest.mark.parametrize("method", ["items", "keys", "values"])
def test_open_record_iteration_is_out_of_scope(method: str) -> None:
    assert (
        _check(f"""
        import httpx
        def parse():
            raw = httpx.get("https://example.test").json()
            return raw.{method}()
        """)
        == []
    )


def test_rule_metadata_preserves_the_stable_selector() -> None:
    rule = RequirePydanticForExternalJson()
    assert rule.id == "require-pydantic-for-external-json"
    assert rule.code == "SARJ411"
    assert rule.documentation is not None
    assert rule.documentation.aliases == ()


@pytest.mark.parametrize(
    "unrelated",
    [
        "try:\n    audit()\nexcept ValueError:\n    pass",
        "labels = [item.name for item in items]",
        "for item in items:\n    audit(item)",
        "with tracer.span('request'):\n    audit()",
    ],
    ids=["try", "comprehension", "loop", "context-manager"],
)
def test_unrelated_complex_binders_do_not_hide_external_json(unrelated: str) -> None:
    source = (
        'import httpx\ndef parse(items, tracer):\n    raw = httpx.get("https://example.test").json()\n'
        f"{indent(unrelated, '    ')}\n"
        '    return raw["id"]\n'
    )
    diagnostics = _check(source)
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "binder",
    [
        "for raw in records:\n    pass",
        "values = [raw['id'] for raw in records]",
        "with source() as raw:\n    pass",
        "try:\n    audit()\nexcept ValueError as raw:\n    pass",
        "match value:\n    case {'raw': raw}:\n        pass",
        "raw, other = pair",
    ],
    ids=["loop", "comprehension", "context-manager", "exception", "match", "destructuring"],
)
def test_ambiguous_complex_binder_kills_only_that_name(binder: str) -> None:
    source = (
        "import httpx\ndef parse(records, source, value, pair):\n"
        '    raw = httpx.get("https://example.test").json()\n'
        f"{indent(binder, '    ')}\n"
        '    return raw["id"]\n'
    )
    assert _check(source) == []


def test_flags_aiohttp_context_manager_response() -> None:
    diagnostics = _check("""
        import aiohttp
        class Client:
            def _session(self) -> aiohttp.ClientSession: ...
            async def parse(self):
                async with self._session().post("https://example.test") as response:
                    raw = await response.json()
                    return raw.get("id")
    """)
    assert len(diagnostics) == 1


def test_flags_aiohttp_typed_client_response() -> None:
    diagnostics = _check("""
        import aiohttp
        async def parse(session: aiohttp.ClientSession):
            async with session.get("https://example.test") as response:
                raw = await response.json()
                return raw["id"]
    """)
    assert len(diagnostics) == 1


def test_flags_get_inside_a_nested_function_with_a_typed_response() -> None:
    diagnostics = _check("""
        from aiohttp import ClientResponse
        def handler():
            async def parse(response: ClientResponse):
                raw = await response.json()
                return raw.get("id")
            return parse
    """)
    assert len(diagnostics) == 1


def test_accepts_validated_aiohttp_response() -> None:
    assert (
        _check("""
        import aiohttp
        from pydantic import BaseModel
        class Report(BaseModel):
            id: str
        async def parse(session: aiohttp.ClientSession):
            async with session.get("https://example.test") as response:
                raw = await response.json()
                report = Report.model_validate(raw)
                return report.id
        """)
        == []
    )


_WRAPPER = """
import httpx

class Envelope:
    def __init__(self, body, metadata):
        self.body = body
        self.metadata = metadata

    def payload(self):
        return self.body

    def headers(self):
        return self.metadata
"""


@pytest.mark.parametrize(
    ("case_id", "statement", "expected"),
    [
        ("method", "return result.payload().get('version')", 1),
        ("field", "return result.body.get('version')", 1),
        ("unrelated-field", "return result.headers().get('version')", 0),
        ("unknown-method", "return result.unknown().get('version')", 0),
        ("field-replaced", "result.body = {}\nreturn result.payload().get('version')", 0),
        ("unknown-mutation", "result.reset()\nreturn result.payload().get('version')", 0),
        ("escaped-instance", "change(result)\nreturn result.payload().get('version')", 0),
        ("alias", "alias = result\nreturn alias.payload().get('version')", 1),
        ("suppressed", "return result.payload().get('version')  # sarj-noqa: SARJ411", 0),
        ("duplicate", "first = result.payload().get('version')\nreturn result.payload()['version']", 1),
    ],
)
def test_wrapper_provenance_cases(case_id: str, statement: str, expected: int) -> None:
    source = (
        _WRAPPER
        + '\ndef fetch():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n'
        + indent(statement, "    ")
    )
    case = EvaluationCase(
        case_id, Language.PYTHON, source, ExpectedOutcome.MATCH if expected else ExpectedOutcome.NO_MATCH
    )
    assert len(_check(case.source)) == expected


@pytest.mark.parametrize(
    "accessor",
    [
        "return clean(self.body)",
        "return {}",
        "self.body = {}\nreturn self.body",
    ],
)
def test_wrapper_unknown_or_mutating_accessors_stop_provenance(accessor: str) -> None:
    source = _WRAPPER.replace("return self.body", indent(accessor, "        ").lstrip())
    source += '\ndef fetch():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n    return result.payload().get("version")\n'
    assert not _check(source)


def test_wrapper_inheritance_is_not_summarized() -> None:
    source = _WRAPPER.replace("class Envelope:", "class Envelope(Parent):")
    source += '\ndef fetch():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n    return result.payload().get("version")\n'
    assert not _check(source)


def test_wrapper_local_input_is_not_external() -> None:
    source = (
        _WRAPPER
        + '\ndef fetch():\n    result = Envelope({"version": 1}, {})\n    return result.payload().get("version")\n'
    )
    assert not _check(source)


def test_wrapper_local_narrowing_preserves_unvalidated_fields() -> None:
    source = _WRAPPER.replace("return self.body", "return narrow(self.body)")
    source += "\ndef narrow(value):\n    return value if isinstance(value, dict) else {}\n"
    source += '\ndef fetch():\n    result = Envelope(body=httpx.get("https://example.test").json(), metadata={})\n    return result.payload().get("version")\n'
    assert len(_check(source)) == 1


def test_wrapper_runtime_validation_stops_provenance() -> None:
    source = _WRAPPER + "\nfrom pydantic import BaseModel\nclass Document(BaseModel):\n    version: int\n"
    source += '\ndef fetch():\n    result = Envelope(Document.model_validate(httpx.get("https://example.test").json()), {})\n    return result.payload().get("version")\n'
    assert not _check(source)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("class Envelope:", "class Envelope(Parent):"),
        ("class Envelope:", "@decorated\nclass Envelope:"),
        ("return self.body", "return validate(self.body)"),
        ("self.body = body", "self.body = validate(body)"),
        ("self.body = body", "self.body = body\n        self.body = {}"),
        ("def payload(self):", "@property\n    def payload(self):"),
        ("def payload(self):", "@decorated\n    def payload(self):"),
        ("def __init__(self, body, metadata):", "def __init__(self, *body, metadata):"),
        ("def payload(self):", "def payload(self, other):"),
        ("def payload(self):", "def payload(self):\n        return {}\n\n    def payload(self):"),
    ],
)
def test_wrapper_ambiguous_declarations_are_excluded(before: str, after: str) -> None:
    source = _WRAPPER.replace(before, after)
    source += '\ndef fetch():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n    return result.payload().get("version")\n'
    assert not _check(source)


@pytest.mark.parametrize(
    "statement",
    [
        "alias = result\n    alias.body = {}",
        "alias = result\n    mutate(alias)",
        "alias = result\n    mutate(value=alias)",
        "alias = result\n    alias.reset()",
        "del result.body",
    ],
)
def test_wrapper_alias_mutation_stops_provenance(statement: str) -> None:
    source = _WRAPPER + '\ndef fetch():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n'
    source += f'    {statement}\n    return result.payload().get("version")\n'
    assert not _check(source)


def test_wrapper_direct_factory_return_is_followed() -> None:
    source = _WRAPPER + '\ndef make() -> Envelope:\n    return Envelope(httpx.get("https://example.test").json(), {})\n'
    source += '\ndef fetch():\n    result = make()\n    return result.payload().get("version")\n'
    assert len(_check(source)) == 1


@pytest.mark.parametrize("mutation", ["Envelope.payload = replacement", "Envelope.body = Descriptor()"])
def test_wrapper_class_monkeypatch_stops_provenance(mutation: str) -> None:
    source = _WRAPPER + "\n" + mutation
    source += '\ndef fetch():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n    return result.payload().get("version")\n'
    assert not _check(source)


def test_wrapper_descriptor_is_not_transparent_storage() -> None:
    source = _WRAPPER.replace("class Envelope:", "class Envelope:\n    body = Descriptor()")
    source += '\ndef fetch():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n    return result.payload().get("version")\n'
    assert not _check(source)


@pytest.mark.parametrize(
    "capture",
    [
        "def reset():\n    result.body = {}\nreset()",
        "async def reset():\n    result.body = {}\nschedule(reset())",
        "reset = lambda: mutate(result)\nreset()",
        "class Reset:\n    def run(self):\n        result.body = {}\nReset().run()",
    ],
)
def test_wrapper_nested_capture_stops_provenance(capture: str) -> None:
    source = _WRAPPER + '\ndef fetch():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n'
    source += indent(capture, "    ") + '\n    return result.payload().get("version")\n'
    assert not _check(source)


def test_wrapper_bound_unknown_method_escape_stops_provenance() -> None:
    source = _WRAPPER + "\n    def reset(self):\n        mutate(self)\n"
    source += '\ndef fetch():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n'
    source += '    reset = result.reset\n    reset()\n    return result.payload().get("version")\n'
    assert not _check(source)


_FACTORY_RETURN_CASES = tuple(
    EvaluationCase(
        case_id,
        Language.PYTHON,
        _WRAPPER + "\n" + factory + "\ndef fetch():\n" + indent(consumer, "    "),
        ExpectedOutcome.MATCH if expected else ExpectedOutcome.NO_MATCH,
    )
    for case_id, factory, consumer, expected in (
        (
            "factory-inline",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "return make().payload().get('version')",
            True,
        ),
        (
            "factory-annotated-alias",
            'def make() -> Envelope:\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "result = make()\nalias = result\nreturn alias.payload()['version']",
            True,
        ),
        (
            "factory-constructor-keywords",
            'def make():\n    return Envelope(metadata={}, body=httpx.get("https://example.test").json())',
            "return make().payload().get('version')",
            True,
        ),
        (
            "factory-docstring",
            'def make():\n    """Fetch the remote envelope."""\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "return make().payload().get('version')",
            True,
        ),
        (
            "factory-alias-captured",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "result = make()\nalias = result\ndef reset():\n    alias.body = {}\nreset()\nreturn result.payload().get('version')",
            False,
        ),
        (
            "factory-result-schema-validated",
            'from jsonschema import validate\ndef make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "body = make().payload()\nvalidate(body, {'type': 'object'})\nreturn body.get('version')",
            False,
        ),
        (
            "factory-local-input",
            'def make() -> Envelope:\n    return Envelope({"version": 1}, {})',
            "return make().payload().get('version')",
            False,
        ),
        (
            "factory-unrelated-field",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "return make().headers().get('version')",
            False,
        ),
        (
            "factory-replaced-field",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "result = make()\nresult.body = {}\nreturn result.payload().get('version')",
            False,
        ),
        (
            "factory-escaped-alias",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "result = make()\nalias = result\nmutate(alias)\nreturn result.payload().get('version')",
            False,
        ),
        (
            "factory-captured-instance",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "result = make()\ndef mutate():\n    result.body = {}\nmutate()\nreturn result.payload().get('version')",
            False,
        ),
        (
            "factory-unknown-member-escape",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "result = make()\nreset = result.reset\nreset()\nreturn result.payload().get('version')",
            False,
        ),
        (
            "factory-local-shadow",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "make = local_factory\nreturn make().payload().get('version')",
            False,
        ),
        (
            "factory-rebound-module-name",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})\nmake = local_factory',
            "return make().payload().get('version')",
            False,
        ),
        (
            "factory-constructor-rebound",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})\nEnvelope = replacement',
            "return make().payload().get('version')",
            False,
        ),
        (
            "factory-import-shadowed",
            'httpx = local_client\ndef make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "return make().payload().get('version')",
            False,
        ),
        (
            "factory-global-not-caller-local",
            "def make():\n    return Envelope(raw, {})",
            'raw = httpx.get("https://example.test").json()\nreturn make().payload().get("version")',
            False,
        ),
        (
            "factory-call-keyword",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "return make(body={}).payload().get('version')",
            False,
        ),
        (
            "factory-parameterized",
            'def make(url="https://example.test"):\n    return Envelope(httpx.get(url).json(), {})',
            "return make().payload().get('version')",
            False,
        ),
        (
            "factory-decorated",
            '@replace_result\ndef make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "return make().payload().get('version')",
            False,
        ),
        (
            "factory-async",
            'async def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "return make().payload().get('version')",
            False,
        ),
        (
            "factory-return-alias",
            'def make():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n    return result',
            "return make().payload().get('version')",
            True,
        ),
        (
            "factory-duplicate-declaration",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})\ndef make():\n    return Envelope({}, {})',
            "return make().payload().get('version')",
            False,
        ),
        (
            "factory-suppressed",
            'def make():\n    return Envelope(httpx.get("https://example.test").json(), {})',
            "return make().payload().get('version')  # sarj-noqa: SARJ411",
            False,
        ),
    )
)


@pytest.mark.parametrize("case", _FACTORY_RETURN_CASES, ids=tuple(case.case_id for case in _FACTORY_RETURN_CASES))
def test_factory_return_cases(case: EvaluationCase) -> None:
    diagnostics = _check(case.source)
    assert len(diagnostics) == (1 if case.expected is ExpectedOutcome.MATCH else 0)


@pytest.mark.parametrize(
    "constructor",
    [
        'Envelope(httpx.get("https://example.test").json(), {}, body={})',
        'Envelope(httpx.get("https://example.test").json(), {}, extra=True)',
        'Envelope(httpx.get("https://example.test").json())',
        'Envelope(*[httpx.get("https://example.test").json(), {}])',
        'Envelope(**{"body": httpx.get("https://example.test").json(), "metadata": {}})',
        'Envelope((raw := httpx.get("https://example.test").json()), {})',
        'Envelope((yield httpx.get("https://example.test").json()), {})',
    ],
)
def test_factory_ambiguous_constructor_arguments_are_excluded(constructor: str) -> None:
    source = _WRAPPER + f"\ndef make():\n    return {constructor}\n"
    source += '\ndef fetch():\n    return make().payload().get("version")\n'
    assert not _check(source)


def test_factory_retains_conservative_import_shadow_exclusion() -> None:
    source = _WRAPPER + '\ndef make():\n    return Envelope(httpx.get("https://example.test").json(), {})\n'
    source += '\ndef fetch(httpx):\n    return make().payload().get("version")\n'
    assert not _check(source)


def test_factory_runtime_validation_stops_provenance() -> None:
    source = _WRAPPER + "\nfrom pydantic import BaseModel\nclass Report(BaseModel):\n    version: int\n"
    source += (
        '\ndef make():\n    return Envelope(Report.model_validate(httpx.get("https://example.test").json()), {})\n'
    )
    source += '\ndef fetch():\n    return make().payload().get("version")\n'
    assert not _check(source)


def test_factory_has_one_warning_per_external_origin() -> None:
    source = _WRAPPER + '\ndef make():\n    return Envelope(httpx.get("https://example.test").json(), {})\n'
    source += '\ndef fetch():\n    first = make().payload().get("version")\n    return make().payload()["version"]\n'
    assert len(_check(source)) == 1


@pytest.mark.parametrize("path", ["tests/test_protocol.py", "generated/protocol.py"])
def test_factory_existing_path_exclusions_remain(path: str) -> None:
    assert not _check(_FACTORY_RETURN_CASES[0].source, path)


def test_factory_malformed_input_remains_quiet() -> None:
    assert not _check(_FACTORY_RETURN_CASES[0].source + "\ndef broken(")


def test_factory_unknown_argument_transform_does_not_preserve_provenance() -> None:
    source = _WRAPPER + '\ndef sanitize(raw):\n    return {"version": 1}\n'
    source += '\ndef make():\n    return Envelope(sanitize(httpx.get("https://example.test").json()), {})\n'
    source += '\ndef fetch():\n    return make().payload()["version"]\n'
    assert not _check(source)


def test_factory_proven_argument_narrowing_preserves_provenance() -> None:
    source = _WRAPPER + "\ndef narrow(raw):\n    return raw if isinstance(raw, dict) else {}\n"
    source += '\ndef make():\n    return Envelope(narrow(httpx.get("https://example.test").json()), {})\n'
    source += '\ndef fetch():\n    return make().payload()["version"]\n'
    assert len(_check(source)) == 1


def test_factory_suppressed_consumer_does_not_hide_other_consumers() -> None:
    source = _WRAPPER + '\ndef make():\n    return Envelope(httpx.get("https://example.test").json(), {})\n'
    source += '\ndef ignored():\n    return make().payload()["version"]  # sarj-noqa: SARJ411\n'
    source += '\ndef fetch():\n    return make().payload()["version"]\n'
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == len(source.splitlines())


_BOUNDED_FACTORY_CASES = tuple(
    EvaluationCase(
        case_id,
        Language.PYTHON,
        _WRAPPER + "\n" + factory + "\ndef fetch():\n" + indent(consumer, "    "),
        ExpectedOutcome.MATCH if expected else ExpectedOutcome.NO_MATCH,
    )
    for case_id, factory, consumer, expected in (
        (
            "local-decoded-alias",
            'def make():\n    raw = httpx.get("https://example.test").json()\n    alias: object = raw\n    result = Envelope(alias, {})\n    returned = result\n    return returned',
            "return make().payload()['version']",
            True,
        ),
        (
            "local-response-alias",
            'def make():\n    response = httpx.get("https://example.test")\n    raw = response.json()\n    return Envelope(raw, {})',
            "return make().payload()['version']",
            True,
        ),
        (
            "transport-parameter",
            "def make(url):\n    raw = httpx.get(url).json()\n    return Envelope(raw, {})",
            'return make("https://example.test").payload()["version"]',
            True,
        ),
        (
            "positional-payload",
            "def make(raw):\n    alias = raw\n    return Envelope(alias, {})",
            'return make(httpx.get("https://example.test").json()).payload()["version"]',
            True,
        ),
        (
            "keyword-payload",
            "def make(raw):\n    return Envelope(raw, {})",
            'return make(raw=httpx.get("https://example.test").json()).payload()["version"]',
            True,
        ),
        (
            "posonly-kwonly",
            "def make(meta, /, *, raw):\n    return Envelope(raw, meta)",
            'return make({}, raw=httpx.get("https://example.test").json()).payload()["version"]',
            True,
        ),
        (
            "separate-call-origins",
            "def make(raw):\n    return Envelope(raw, {})",
            'local = make({}).payload()["version"]\nreturn make(httpx.get("https://example.test").json()).payload()["version"]',
            True,
        ),
        (
            "caller-alias",
            "def make(raw):\n    return Envelope(raw, {})",
            'raw = httpx.get("https://example.test").json()\nalias = raw\nreturn make(alias).payload()["version"]',
            True,
        ),
        (
            "local-value",
            "def make(raw):\n    return Envelope(raw, {})",
            'return make({"version": 1}).payload()["version"]',
            False,
        ),
        (
            "annotation-only",
            "def make(raw: dict[str, object]):\n    return Envelope(raw, {})",
            'return make(unknown).payload()["version"]',
            False,
        ),
        (
            "unused-external-argument",
            "def make(raw, metadata):\n    return Envelope(raw, metadata)",
            'return make({}, httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "unknown-transform-caller",
            "def make(raw):\n    return Envelope(raw, {})",
            'return make(sanitize(httpx.get("https://example.test").json())).payload()["version"]',
            False,
        ),
        (
            "unknown-transform-factory",
            "def make(raw):\n    clean = sanitize(raw)\n    return Envelope(clean, {})",
            'return make(httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "unknown-effect",
            'def make():\n    raw = httpx.get("https://example.test").json()\n    ignored = mutate(raw)\n    return Envelope(raw, {})',
            'return make().payload()["version"]',
            False,
        ),
        (
            "mutation",
            'def make():\n    result = Envelope(httpx.get("https://example.test").json(), {})\n    result.body = {}\n    return result',
            'return make().payload()["version"]',
            False,
        ),
        (
            "branch",
            'def make():\n    raw = httpx.get("https://example.test").json()\n    if flag:\n        raw = {}\n    return Envelope(raw, {})',
            'return make().payload()["version"]',
            False,
        ),
        (
            "rebinding",
            'def make():\n    raw = httpx.get("https://example.test").json()\n    raw = {}\n    return Envelope(raw, {})',
            'return make().payload()["version"]',
            False,
        ),
        (
            "forward-reference",
            'def make():\n    alias = raw\n    raw = httpx.get("https://example.test").json()\n    return Envelope(alias, {})',
            'return make().payload()["version"]',
            False,
        ),
        (
            "parameter-rebinding",
            "def make(raw):\n    raw = {}\n    return Envelope(raw, {})",
            'return make(httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "constructor-shadow",
            "def make(Envelope, raw):\n    return Envelope(raw, {})",
            'return make(replacement, httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "default-excluded",
            "def make(raw=None):\n    return Envelope(raw, {})",
            'return make(httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "invalid-posonly-keyword",
            "def make(raw, /):\n    return Envelope(raw, {})",
            'return make(raw=httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "invalid-kwonly-positional",
            "def make(*, raw):\n    return Envelope(raw, {})",
            'return make(httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "duplicate-argument",
            "def make(raw):\n    return Envelope(raw, {})",
            'return make(httpx.get("https://example.test").json(), raw={}).payload()["version"]',
            False,
        ),
        (
            "missing-argument",
            "def make(raw, metadata):\n    return Envelope(raw, metadata)",
            'return make(httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "starred-argument",
            "def make(raw):\n    return Envelope(raw, {})",
            'return make(*[httpx.get("https://example.test").json()]).payload()["version"]',
            False,
        ),
        (
            "factory-chain",
            "def make(raw):\n    return Envelope(raw, {})\ndef outer(raw):\n    return make(raw)",
            'return outer(httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "caller-validation",
            "from pydantic import BaseModel\nclass Report(BaseModel):\n    version: int\ndef make(raw):\n    return Envelope(raw, {})",
            'return make(Report.model_validate(httpx.get("https://example.test").json())).payload()["version"]',
            False,
        ),
        (
            "factory-validation",
            "from pydantic import BaseModel\nclass Report(BaseModel):\n    version: int\ndef make(raw):\n    clean = Report.model_validate(raw)\n    return Envelope(clean, {})",
            'return make(httpx.get("https://example.test").json()).payload()["version"]',
            False,
        ),
        (
            "caller-schema-validation",
            "from jsonschema import validate\ndef make(raw):\n    return Envelope(raw, {})",
            'raw = httpx.get("https://example.test").json()\nvalidate(raw, {"type": "object"})\nreturn make(raw).payload()["version"]',
            False,
        ),
    )
)


@pytest.mark.parametrize("case", _BOUNDED_FACTORY_CASES, ids=tuple(case.case_id for case in _BOUNDED_FACTORY_CASES))
def test_bounded_factory_cases(case: EvaluationCase) -> None:
    assert len(_check(case.source)) == (1 if case.expected is ExpectedOutcome.MATCH else 0)


@pytest.mark.parametrize(
    "factory",
    [
        "def make(raw):\n    callback = lambda: raw.clear()\n    return Envelope(raw, {})",
        "def make(raw):\n    return make(raw)",
        "def make(raw):\n    def captured():\n        raw.clear()\n    return Envelope(raw, {})",
        "def make(raw):\n    alias = raw\n    del alias['version']\n    return Envelope(raw, {})",
        "def make(raw):\n    alias = raw\n    alias['version'] = 1\n    return Envelope(raw, {})",
    ],
)
def test_factory_effects_and_recursion_remain_excluded(factory: str) -> None:
    source = _WRAPPER + "\n" + factory
    source += '\ndef fetch():\n    return make(httpx.get("https://example.test").json()).payload()["version"]\n'
    assert not _check(source)


def test_async_method_response_chain_remains_an_explicit_limitation() -> None:
    source = (
        _WRAPPER
        + """
class Client:
    def __init__(self, transport: httpx.AsyncClient):
        self.transport = transport

    async def request(self, endpoint):
        response = await self.transport.get(endpoint)
        try:
            raw = response.json()
        except ValueError:
            raw = {}
        return Envelope(raw, {})

async def fetch(client: Client):
    result = await client.request("/report")
    return result.payload()["version"]
"""
    )
    assert not _check(source)


def test_parameter_shadowed_decoder_is_not_an_external_source() -> None:
    source = (
        _WRAPPER
        + """
import json
import os

def make(json):
    return Envelope(json.loads(os.environ["REPORT"]), {})

def fetch():
    return make(local_decoder).payload()["version"]
"""
    )
    assert not _check(source)


@pytest.mark.parametrize(
    "effect",
    [
        "raw.clear()\nraw.update({'version': 1})",
        "reset(raw)",
        "alias = raw\nreset(alias)",
        "reset([raw])",
        "items = [raw]\nreset(items)",
        "raw['version'] = 1",
        "alias = raw\nalias['version'] = 1",
        "def reset():\n    raw.clear()\nreset()",
    ],
)
@pytest.mark.parametrize("after_factory", [False, True])
def test_forwarded_argument_mutation_and_escape_stop_provenance(effect: str, *, after_factory: bool) -> None:
    source = _WRAPPER + "\ndef make(raw):\n    return Envelope(raw, {})\n"
    statements = ['raw = httpx.get("https://example.test").json()']
    if after_factory:
        statements.extend(["result = make(raw)", effect, 'return result.payload()["version"]'])
    else:
        statements.extend([effect, 'return make(raw).payload()["version"]'])
    source += "\ndef fetch():\n" + indent("\n".join(statements), "    ")
    assert not _check(source)


def test_factory_argument_effect_during_call_stops_provenance() -> None:
    source = (
        _WRAPPER
        + """
def make(raw, metadata):
    return Envelope(raw, metadata)

def fetch():
    raw = httpx.get("https://example.test").json()
    return make(raw, reset(raw)).payload()["version"]
"""
    )
    assert not _check(source)


def test_forwarded_argument_validation_after_factory_stops_provenance() -> None:
    source = (
        _WRAPPER
        + """
from jsonschema import validate

def make(raw):
    return Envelope(raw, {})

def fetch():
    raw = httpx.get("https://example.test").json()
    result = make(raw)
    validate(raw, {"type": "object"})
    return result.payload()["version"]
"""
    )
    assert not _check(source)


@pytest.mark.parametrize("construction", ["direct", "no-argument-factory", "parameter-factory"])
@pytest.mark.parametrize("effect", ["reset([result])", "result.body['version'] = 1", "items = [result]\nreset(items)"])
def test_wrapper_nested_escape_and_stored_field_mutation_stop_provenance(construction: str, effect: str) -> None:
    source = _WRAPPER
    match construction:
        case "direct":
            expression = 'Envelope(httpx.get("https://example.test").json(), {})'
        case "no-argument-factory":
            source += '\ndef make():\n    return Envelope(httpx.get("https://example.test").json(), {})\n'
            expression = "make()"
        case "parameter-factory":
            source += "\ndef make(raw):\n    return Envelope(raw, {})\n"
            expression = 'make(httpx.get("https://example.test").json())'
        case _:
            raise AssertionError(construction)
    source += "\ndef fetch():\n" + indent(
        f'result = {expression}\n{effect}\nreturn result.payload()["version"]', "    "
    )
    assert not _check(source)


@pytest.mark.parametrize("construction", ["direct", "no-argument-factory", "parameter-factory"])
@pytest.mark.parametrize(
    "effect",
    [
        "result.payload().clear()",
        "result.body.clear()",
        "payload = result.payload()\npayload.clear()",
        "payload = result.body\npayload.clear()",
        "payload = result.payload()\nitems = [payload]\nreset(items)",
        "payload = result.body\nitems = {'body': payload}\nreset(items)",
        "payload = result.payload()\npayload['version'] = 1",
        "payload = result.payload()\nvalidate(payload, {'type': 'object'})",
    ],
)
def test_wrapper_stored_payload_effects_stop_provenance(construction: str, effect: str) -> None:
    source = _WRAPPER + "\nfrom jsonschema import validate\n"
    match construction:
        case "direct":
            expression = 'Envelope(httpx.get("https://example.test").json(), {})'
        case "no-argument-factory":
            source += '\ndef make():\n    return Envelope(httpx.get("https://example.test").json(), {})\n'
            expression = "make()"
        case "parameter-factory":
            source += "\ndef make(raw):\n    return Envelope(raw, {})\n"
            expression = 'make(httpx.get("https://example.test").json())'
        case _:
            raise AssertionError(construction)
    source += "\ndef fetch():\n" + indent(
        f'result = {expression}\n{effect}\nreturn result.payload()["version"]', "    "
    )
    assert not _check(source)


@pytest.mark.parametrize("expression", ["trigger.attr", "trigger + raw", "trigger[raw]", "raw if trigger else {}"])
def test_factory_unknown_operator_or_descriptor_binding_is_excluded(expression: str) -> None:
    source = _WRAPPER + f"\ndef make(raw, trigger):\n    ignored = {expression}\n    return Envelope(raw, {{}})\n"
    source += (
        '\ndef fetch():\n    return make(httpx.get("https://example.test").json(), unknown).payload()["version"]\n'
    )
    assert not _check(source)


@pytest.mark.parametrize("call", ["response.json ()", "(response.json)()", "(response.json)( )"])
def test_json_decoder_is_independent_of_source_call_spacing(call: str) -> None:
    diagnostics = _check(f"""
        import httpx
        def fetch():
            response = httpx.get("https://api.example/report")
            report = {call}
            return report.get("version")
    """)
    assert len(diagnostics) == 1


@pytest.mark.parametrize(
    "call",
    [
        "(response.json # decoder call\n    )()",
        "(response.\\\n        json)()",
        "((response.json)\n    )()",
    ],
)
def test_json_decoder_trivia_keeps_a_late_external_boundary_visible(call: str) -> None:
    unrelated = "\n".join(
        f"def describe_json_{index}():\n    return 'json loads field {index}'\n" for index in range(100)
    )
    source = (
        "import httpx\n"
        f"{unrelated}\n"
        "def fetch():\n"
        "    response = httpx.get('https://api.example/report')\n"
        f"    report = {call}\n"
        "    return report.get('version')\n"
    )
    assert len(_check(source)) == 1
