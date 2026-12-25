from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest

from sarj_iac_lint.module_default_fixes import remove_unused_defaults
from sarj_iac_lint.rules.no_unused_module_default import unused_module_defaults


_ROOT = Path("/selected")
_MAIN = PurePosixPath("main.tf")
_INPUTS = PurePosixPath("child/variables.tf")
_CALLER = 'module "child" {\n  source = "./child"\n  size   = 1\n}\n'
_DECLARATION = 'variable "size" {\n  type    = number\n  default = 2\n}\n'


def _fix(
    declaration: str, *, extra: dict[str, str] | None = None, worktree: dict[PurePosixPath, str] | None = None
) -> str:
    sources = {_MAIN: _CALLER, _INPUTS: declaration}
    sources.update({PurePosixPath(name): text for name, text in (extra or {}).items()})
    fixes = remove_unused_defaults(_ROOT, sources, selected=(_INPUTS,), worktree=worktree)
    assert fixes.keys() <= {_INPUTS}
    fixed = {**sources, **fixes}
    assert remove_unused_defaults(_ROOT, fixed, selected=(_INPUTS,)) == {} or worktree is not None
    return fixed[_INPUTS]


def test_only_the_default_line_goes(subtests: pytest.Subtests) -> None:
    for case, before, after in [
        ("last", _DECLARATION, 'variable "size" {\n  type = number\n}\n'),
        ("first", 'variable "size" {\n  default = 2\n  type = number\n}\n', 'variable "size" {\n  type = number\n}\n'),
        (
            "between-blank-lines",
            'variable "size" {\n  type = number\n\n  default = 2\n\n  nullable = true\n}\n',
            'variable "size" {\n  type = number\n\n  nullable = true\n}\n',
        ),
        (
            "before-a-validation",
            'variable "size" {\n  type = number\n  default = 2\n\n  validation {\n    condition = var.size > 0\n    error_message = "Positive."\n  }\n}\n',
            'variable "size" {\n  type = number\n\n  validation {\n    condition = var.size > 0\n    error_message = "Positive."\n  }\n}\n',
        ),
        (
            "after-a-blank-line",
            'variable "size" {\n  type = number\n\n  default = 2\n}\n',
            'variable "size" {\n  type = number\n}\n',
        ),
        (
            "one-line-map",
            'variable "size" {\n  type = any\n  default = { a = [1, 2] }\n}\n',
            'variable "size" {\n  type = any\n}\n',
        ),
        (
            "braces-in-a-string",
            'variable "size" {\n  type = string\n  default = "} # {"\n}\n',
            'variable "size" {\n  type = string\n}\n',
        ),
        (
            "first-before-a-blank-line",
            'variable "size" {\n  default = 2\n\n  type = number\n}\n',
            'variable "size" {\n  type = number\n}\n',
        ),
        (
            "longer-neighbour-keeps-the-alignment",
            'variable "size" {\n  description = "Disk"\n  type        = number\n  default     = 2\n  sensitive   = true\n}\n',
            'variable "size" {\n  description = "Disk"\n  type        = number\n  sensitive   = true\n}\n',
        ),
        (
            "both-sides-move",
            'variable "size" {\n  type      = number\n  default   = 2\n  ephemeral = true\n}\n',
            'variable "size" {\n  type      = number\n  ephemeral = true\n}\n',
        ),
        (
            "next-to-a-heredoc",
            'variable "size" {\n  description = <<-EOT\n    Disk\n  EOT\n  type        = number\n  default     = 2\n}\n',
            'variable "size" {\n  description = <<-EOT\n    Disk\n  EOT\n  type        = number\n}\n',
        ),
        ("windows-lines", _DECLARATION.replace("\n", "\r\n"), 'variable "size" {\r\n  type = number\r\n}\r\n'),
        (
            "neighbours",
            f'# Sizes\n\nvariable "other" {{\n  default = 2\n  type = number # kept\n}}\n\n{_DECLARATION}',
            '# Sizes\n\nvariable "other" {\n  default = 2\n  type = number # kept\n}\n\nvariable "size" {\n  type = number\n}\n',
        ),
    ]:
        with subtests.test(case):
            assert _fix(before) == after


def test_unclear_defaults_stay(subtests: pytest.Subtests) -> None:
    for case, declaration in [
        ("suppressed", _DECLARATION.replace("{", "{ # sarj-noqa: SARJ264 -- also applied alone", 1)),
        ("comment-inside", _DECLARATION.replace("  default", "  # two fits the demo\n  default")),
        ("comment-on-the-line", _DECLARATION.replace("= 2", "= 2 # demo")),
        ("comment-above-explains-it", f"# The default fits the demo.\n{_DECLARATION}"),
        (
            "description-names-it",
            _DECLARATION.replace("  type ", '  description = "Disk size, defaults to 2"\n  type '),
        ),
        ("description-says-optional", _DECLARATION.replace("  type ", '  description = "Optional disk size"\n  type ')),
        ("several-lines", _DECLARATION.replace("= 2", "= [\n    2,\n  ]")),
        ("heredoc", _DECLARATION.replace("= 2", "= <<EOT\ntext\nEOT")),
        ("nothing-else", 'variable "size" {\n  default = 2\n}\n'),
        ("one-line-block", 'variable "size" { default = 2 }\n'),
        ("not-nullable", _DECLARATION.replace("  type ", "  nullable = false\n  type ")),
        ("block-comment-above", f"/*\n  Two when the caller\n  leaves it out.\n*/\n{_DECLARATION}"),
        ("block-comment-further-up", f"/* Two when absent. */\n\n{_DECLARATION}"),
        ("generated", f"# Code generated by a tool. DO NOT EDIT.\n{_DECLARATION}"),
    ]:
        with subtests.test(case):
            assert _fix(declaration) == declaration


def test_modules_that_may_need_the_default_stay(subtests: pytest.Subtests) -> None:
    for case, extra in [
        ("configures-a-provider", {"child/main.tf": 'provider "google" {}\n'}),
        ("has-its-own-values", {"child/dev.tfvars": "size = 3\n"}),
        ("has-a-backend", {"child/main.tf": 'terraform {\n  backend "gcs" {}\n}\n'}),
        ("reads-its-source", {"child/main.tf": 'locals {\n  a = file("${path.module}/variables.tf")\n}\n'}),
        ("runs-a-program", {"child/main.tf": 'data "external" "a" {\n  program = ["true"]\n}\n'}),
        ("is-tested", {"child/size.tftest.hcl": 'run "plan" {}\n'}),
        ("second-caller-relies-on-it", {"other.tf": 'module "again" {\n  source = "./child"\n}\n'}),
        ("override", {"child/override.tf": "locals {}\n"}),
    ]:
        with subtests.test(case):
            assert _fix(_DECLARATION, extra=extra) == _DECLARATION


def test_a_caller_in_the_worktree_keeps_the_default() -> None:
    unstaged = {_MAIN: _CALLER.replace("  size   = 1\n", ""), _INPUTS: _DECLARATION}
    assert _fix(_DECLARATION, worktree=unstaged) == _DECLARATION
    assert _fix(_DECLARATION, worktree={_MAIN: _CALLER, _INPUTS: _DECLARATION}) != _DECLARATION


def test_only_selected_files_change() -> None:
    sources = {_MAIN: _CALLER, _INPUTS: _DECLARATION}
    assert len(unused_module_defaults(sources)) == 1
    assert remove_unused_defaults(_ROOT, sources, selected=(_MAIN,)) == {}


def test_files_that_git_does_not_list_keep_the_default(tmp_path: Path, subtests: pytest.Subtests) -> None:
    (tmp_path / "child").mkdir()
    sources = {_MAIN: _CALLER, _INPUTS: _DECLARATION}
    assert remove_unused_defaults(tmp_path, sources, selected=(_INPUTS,))
    for name in ("terraform.tfvars", "provider.tf"):
        with subtests.test(name):
            (tmp_path / "child" / name).write_text("")
            assert remove_unused_defaults(tmp_path, sources, selected=(_INPUTS,)) == {}
            (tmp_path / "child" / name).unlink()


def test_a_default_stays_when_another_rule_would_report_its_removal(subtests: pytest.Subtests) -> None:
    plain = _DECLARATION.replace("size", "plain")
    caller = _CALLER.replace("  size ", "  plain = 1\n  size ")
    for case, declaration, reader in [
        (
            "optional-map",
            'variable "size" {\n  type    = map(object({ a = string }))\n  default = null\n}\n',
            'locals {\n  a = try(var.size["k"].a, null)\n}\n',
        ),
        (
            "empty-string-test",
            'variable "size" {\n  type    = string\n  default = null\n}\n',
            'locals {\n  a = var.size == "" ? 1 : 2\n}\n',
        ),
    ]:
        with subtests.test(case):
            sources = {
                _MAIN: caller,
                _INPUTS: f"{declaration}\n{plain}",
                PurePosixPath("child/main.tf"): reader,
            }
            assert remove_unused_defaults(_ROOT, sources, selected=(_INPUTS,)) == {
                _INPUTS: f'{declaration}\nvariable "plain" {{\n  type = number\n}}\n'
            }
