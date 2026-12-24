from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.optional_resource_reference import OptionalResourceReference


_MODULE = 'module "logs" {\n  source = "./logs"\n  count  = var.enabled ? 1 : 0\n}\n'


def _messages(tmp_path: Path, declaration: str, value: str) -> list[str]:
    (tmp_path / "main.tf").write_text(declaration)
    (tmp_path / "outputs.tf").write_text(f'output "bucket" {{\n  value = {value}\n}}\n')
    return [diagnostic.message for diagnostic in analyze([OptionalResourceReference.id], sorted(tmp_path.iterdir()))]


def test_documented_examples() -> None:
    verify_native_rule(OptionalResourceReference, analyze)


def test_a_hidden_output_name_blocks() -> None:
    source = _MODULE + "locals {\n  bucket = try(module.logs[0].name, null)\n}\n"

    [found] = OptionalResourceReference().check(Path("main.tf"), source)

    assert found.severity is DefaultLevel.ERROR


@pytest.mark.parametrize(
    "value",
    [
        "try(module.logs[0].name, null)",
        "{ bucket = try(module.logs[0].name, null) }",
    ],
    ids=["try", "try-in-object"],
)
def test_reports_index_reads_of_an_optional_module(tmp_path: Path, value: str) -> None:
    messages = _messages(tmp_path, _MODULE, value)

    assert [message.rsplit(" ", 1)[1] for message in messages] == ["one(module.logs[*].name)"]


def test_reports_a_module_counted_by_length(tmp_path: Path) -> None:
    module = 'module "release" {\n  source = "./release"\n  count  = length(var.apps) == 0 ? 0 : 1\n}\n'

    assert len(_messages(tmp_path, module, "try(module.release[0].configuration, null)")) == 1


@pytest.mark.parametrize(
    "value",
    [
        'try(module.logs[0].name, "")',
        "try(module.logs[0].name, var.bucket, null)",
        "try(module.logs[0].website[0].main_page_suffix, null)",
        "try(module.logs[0].output.name, null)",
        "var.enabled ? module.logs[0].name : null",
        "module.logs[0].name",
        "one(module.logs[*].name)",
    ],
    ids=["fallback-text", "two-fallbacks", "nested-index", "nested-attribute", "conditional", "required", "one"],
)
def test_keeps_reads_that_one_does_not_replace(tmp_path: Path, value: str) -> None:
    assert _messages(tmp_path, _MODULE, value) == []


@pytest.mark.parametrize("count", ["  count = 3\n", "  count = var.replicas\n", "  for_each = var.names\n", ""])
def test_keeps_modules_that_can_have_other_instances(tmp_path: Path, count: str) -> None:
    module = f'module "logs" {{\n  source = "./logs"\n{count}}}\n'

    assert _messages(tmp_path, module, "try(module.logs[0].name, null)") == []


def test_keeps_directories_whose_override_can_change_the_count(tmp_path: Path) -> None:
    (tmp_path / "main_override.tf").write_text('module "logs" {\n  count = 3\n}\n')

    assert _messages(tmp_path, _MODULE, "try(module.logs[0].name, null)") == []


def test_keeps_resources_whose_attributes_terraform_validates_inside_try(tmp_path: Path) -> None:
    resource = 'resource "google_storage_bucket" "logs" {\n  count = var.enabled ? 1 : 0\n}\n'

    assert _messages(tmp_path, resource, "try(google_storage_bucket.logs[0].name, null)") == []


_INPUT = 'variable "cache" {\n  type = object({\n    bucket = optional(string)\n  })\n  default = null\n}\n'


@pytest.mark.parametrize(
    "value",
    ["try(var.cache.bucket, null)", 'try(var.cache.bucket, null) == null ? "none" : "some"'],
    ids=["whole-value", "inside-a-condition"],
)
def test_reports_a_field_of_an_optional_object_input(tmp_path: Path, value: str) -> None:
    messages = _messages(tmp_path, _INPUT, value)

    assert [message.rsplit(" ", 1)[1] for message in messages] == ["one(var.cache[*].bucket)"]


@pytest.mark.parametrize(
    "value",
    [
        'try(var.cache.bucket, "")',
        "try(var.cache.bucket, var.other, null)",
        "try(var.cache.bucket.name, null)",
        'try(var.cache["bucket"], null)',
        "try(var.cache[0].bucket, null)",
        "try(var.cache, null)",
        "try(var.caches.bucket, null)",
        "try(local.cache.bucket, null)",
        "try(lower(var.cache.bucket), null)",
        "var.cache == null ? null : var.cache.bucket",
        "one(var.cache[*].bucket)",
    ],
    ids=[
        "fallback-text",
        "two-fallbacks",
        "nested-field",
        "computed-key",
        "index",
        "whole-input",
        "undeclared-input",
        "local",
        "call",
        "conditional",
        "one",
    ],
)
def test_keeps_input_reads_that_one_does_not_replace(tmp_path: Path, value: str) -> None:
    assert _messages(tmp_path, _INPUT, value) == []


@pytest.mark.parametrize("kind", ["any", "map(string)", "list(object({ bucket = string }))", "map(object({}))"])
def test_keeps_inputs_whose_fields_the_type_does_not_name(tmp_path: Path, kind: str) -> None:
    declaration = f'variable "cache" {{\n  type    = {kind}\n  default = null\n}}\n'

    assert _messages(tmp_path, declaration, "try(var.cache.bucket, null)") == []


@pytest.mark.parametrize("mark", ["sensitive", "ephemeral"])
def test_keeps_inputs_whose_null_one_would_mark(tmp_path: Path, mark: str) -> None:
    declaration = _INPUT[:-2] + f"  {mark} = true\n}}\n"

    assert _messages(tmp_path, declaration, "try(var.cache.bucket, null)") == []


def test_reports_an_object_input_that_cannot_be_null(tmp_path: Path) -> None:
    declaration = _INPUT.replace("default = null", "nullable = false")

    assert len(_messages(tmp_path, declaration, "try(var.cache.bucket, null)")) == 1


def test_keeps_object_inputs_in_directories_with_override_files(tmp_path: Path) -> None:
    (tmp_path / "variables_override.tf").write_text('variable "cache" {\n  type = any\n}\n')

    assert _messages(tmp_path, _INPUT, "try(var.cache.bucket, null)") == []


def test_keeps_guards_that_read_an_input_field(tmp_path: Path) -> None:
    guard = (
        _INPUT[:-2]
        + '  validation {\n    condition     = try(var.cache.bucket, null) == null\n    error_message = "x"\n  }\n}\n'
    )

    assert _messages(tmp_path, guard, "var.cache") == []


_MAP = 'variable "routes" {\n  type = map(object({\n    drain = optional(number)\n  }))\n  default = {}\n}\n'


@pytest.mark.parametrize(
    ("value", "advice"),
    [
        ("try(var.routes[each.key].drain, null)", "one(lookup(var.routes, each.key, null)[*].drain)"),
        ('try(var.routes["api"].drain, 300)', 'lookup(var.routes, "api", { drain = 300, ... }).drain'),
        (
            'try(var.routes["${var.a}/${var.b}"].drain, 300)',
            'lookup(var.routes, "${var.a}/${var.b}", { drain = 300, ... }).drain',
        ),
        (
            "{ for key in var.names : key => try(var.routes[key].drain, 300) }",
            "lookup(var.routes, key, { drain = 300, ... }).drain",
        ),
    ],
    ids=["null", "number", "template-key", "loop"],
)
def test_reports_a_field_of_a_map_entry(tmp_path: Path, value: str, advice: str) -> None:
    messages = _messages(tmp_path, _MAP, value)

    assert [message.split("read it with ")[1] for message in messages] == [advice]


@pytest.mark.parametrize(
    "value",
    [
        "try(var.routes[each.key], null)",
        "try(var.routes[each.key].drain.seconds, 300)",
        "try(var.routes[lower(each.key)].drain, 300)",
        "try(var.routes[*].drain, null)",
        "try(var.routes[each.key].drain, [])",
        "try(var.routes[each.key].drain, var.a + 1)",
        "try(var.routes[each.key].drain, var.fallback.drain)",
        'try(var.routes[each.key].drain, "${var.fallback.drain}")',
        "try(var.routes[null].drain, null)",
        "try(var.routes[each.key].drain, <<EOT\ntext\nEOT\n)",
        "try(var.routes[each.key].drain, var.drain, 300)",
        "try(var.routes.api, null)",
        "try(local.routes[each.key].drain, 300)",
        "lookup(var.routes, each.key, { drain = 300 }).drain",
    ],
    ids=[
        "entry",
        "nested-field",
        "computed-key",
        "splat",
        "list",
        "sum",
        "reference",
        "template",
        "null-key",
        "heredoc",
        "two-fallbacks",
        "attribute",
        "local",
        "lookup",
    ],
)
def test_keeps_map_reads_that_lookup_does_not_replace(tmp_path: Path, value: str) -> None:
    assert _messages(tmp_path, _MAP, value) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [("default = {}", "default = null"), ("default = {}", "sensitive = true"), ("map(object", "list(object")],
    ids=["null-map", "sensitive", "list"],
)
def test_keeps_map_inputs_that_lookup_cannot_read(tmp_path: Path, old: str, new: str) -> None:
    assert _messages(tmp_path, _MAP.replace(old, new), 'try(var.routes["api"].drain, null)') == []
