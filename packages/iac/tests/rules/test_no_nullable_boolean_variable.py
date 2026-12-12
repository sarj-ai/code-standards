from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_nullable_boolean_variable import NoNullableBooleanVariable


def test_documented_examples() -> None:
    verify_native_rule(NoNullableBooleanVariable, analyze)


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        pytest.param('variable "flag" {\n  type    = bool\n  default = null\n}\n', 1, id="default-null"),
        pytest.param('variable "flag" {\n  type    = (bool)\n  default = (null)\n}\n', 1, id="parenthesized-null"),
        pytest.param('variable "flag" {\n  type     = bool\n  nullable = true\n}\n', 1, id="nullable-true-required"),
        pytest.param(
            'variable "flag" {\n  type     = bool\n  default  = false\n  nullable = true\n}\n',
            1,
            id="nullable-true-with-default",
        ),
        pytest.param(
            'variable "flag" {\n  type     = bool\n  nullable = (true)\n}\n',
            1,
            id="nullable-parenthesized-true",
        ),
        pytest.param('variable "flag" {\n  type    = bool\n  default = false\n}\n', 0, id="default-false"),
        pytest.param('variable "flag" {\n  type    = bool\n  default = true\n}\n', 0, id="default-true"),
        pytest.param('variable "flag" {\n  type     = bool\n  nullable = false\n}\n', 0, id="nullable-false"),
        pytest.param('variable "flag" {\n  type = bool\n}\n', 0, id="required-no-null-reader"),
        pytest.param('variable "mode" {\n  type    = string\n  default = null\n}\n', 0, id="nullable-string"),
    ],
)
def test_reports_top_level_nullable_boolean_variables(tmp_path: Path, declaration: str, expected: int) -> None:
    target = tmp_path / "variables.tf"
    target.write_text(declaration)

    findings = analyze([NoNullableBooleanVariable.id], [target])

    assert len(findings) == expected
    assert all(item.code == "SARJ256" and item.severity is DefaultLevel.WARNING for item in findings)


@pytest.mark.parametrize(
    ("declaration", "expected_snippet"),
    [
        pytest.param(
            'variable "cfg" {\n  type = object({\n    dry_run = optional(bool)\n  })\n}\n',
            '"dry_run"',
            id="optional-bool-bare",
        ),
        pytest.param(
            'variable "cfg" {\n  type = object({\n    audit_override = optional(bool, null)\n  })\n}\n',
            '"audit_override"',
            id="optional-bool-null",
        ),
        pytest.param(
            'variable "cfg" {\n  type = object({\n    audit_override = optional((bool), (null))\n  })\n}\n',
            '"audit_override"',
            id="optional-bool-parenthesized",
        ),
        pytest.param(
            'variable "cfg" {\n  type = object({\n    "flag" = optional(bool)\n  })\n}\n',
            '"flag"',
            id="optional-bool-quoted-key",
        ),
        pytest.param(
            (
                'variable "rules" {\n'
                "  type = list(object({\n"
                "    nested = optional(object({\n"
                "      enabled = optional(bool)\n"
                "    }))\n"
                "  }))\n"
                "}\n"
            ),
            '"enabled"',
            id="nested-optional-object-bool",
        ),
        pytest.param(
            (
                'variable "cfg" {\n'
                "  type = object({\n"
                "    zebra = optional(bool)\n"
                "    alpha = optional(bool, null)\n"
                "  })\n"
                "}\n"
            ),
            '"alpha", "zebra"',
            id="multiple-sorted-attrs-single-diagnostic",
        ),
    ],
)
def test_reports_nullable_optional_bool_object_attributes(
    tmp_path: Path, declaration: str, expected_snippet: str
) -> None:
    target = tmp_path / "variables.tf"
    target.write_text(declaration)

    findings = analyze([NoNullableBooleanVariable.id], [target])

    assert len(findings) == 1
    assert findings[0].code == "SARJ256"
    assert findings[0].severity is DefaultLevel.WARNING
    assert expected_snippet in findings[0].message


@pytest.mark.parametrize(
    "declaration",
    [
        pytest.param(
            'variable "cfg" {\n  type = object({\n    dry_run = optional(bool, false)\n  })\n}\n',
            id="optional-bool-false",
        ),
        pytest.param(
            'variable "cfg" {\n  type = object({\n    dry_run = optional(bool, true)\n  })\n}\n',
            id="optional-bool-true",
        ),
        pytest.param(
            'variable "cfg" {\n  type = object({\n    flag = bool\n  })\n}\n',
            id="required-bool-attr",
        ),
        pytest.param(
            'variable "cfg" {\n  type = object({\n    optional = bool\n  })\n}\n',
            id="attr-named-optional",
        ),
        pytest.param(
            'variable "cfg" {\n  type = object({\n    label = optional(string)\n  })\n}\n',
            id="optional-string",
        ),
        pytest.param(
            'variable "cfg" {\n  type = object({\n    flags = optional(list(bool))\n  })\n}\n',
            id="optional-list-of-bool",
        ),
    ],
)
def test_accepts_non_nullable_optional_object_attributes(tmp_path: Path, declaration: str) -> None:
    target = tmp_path / "variables.tf"
    target.write_text(declaration)

    assert analyze([NoNullableBooleanVariable.id], [target]) == []


@pytest.mark.parametrize(
    ("variables_tf", "main_tf", "expected"),
    [
        pytest.param(
            'variable "flag" {\n  type = bool\n}\n',
            "locals {\n  env = var.flag == null ? {} : { FLAG = tostring(var.flag) }\n}\n",
            1,
            id="eq-null",
        ),
        pytest.param(
            'variable "flag" {\n  type = bool\n}\n',
            "locals {\n  active = null != var.flag\n}\n",
            1,
            id="null-ne-var",
        ),
        pytest.param(
            'variable "flag" {\n  type = bool\n}\n',
            "locals {\n  unset = (var.flag) == (null)\n}\n",
            1,
            id="parenthesized-null-cmp",
        ),
        pytest.param(
            'variable "flag" {\n  type = bool\n}\n',
            "locals {\n  resolved = coalesce(var.flag, false)\n}\n",
            1,
            id="coalesce-non-final",
        ),
        pytest.param(
            'variable "flag" {\n  type = bool\n}\n',
            'locals {\n  label = "${var.flag == null ? "auto" : tostring(var.flag)}"\n}\n',
            1,
            id="template-interpolation-null-cmp",
        ),
        pytest.param(
            'variable "flag" {\n  type     = bool\n  nullable = false\n}\n',
            "locals {\n  env = var.flag == null ? {} : { FLAG = tostring(var.flag) }\n}\n",
            0,
            id="nullable-false-exempt",
        ),
        pytest.param(
            (
                'variable "flag" {\n'
                "  type = bool\n"
                "  validation {\n"
                "    condition     = var.flag != null\n"
                '    error_message = "flag must not be null."\n'
                "  }\n"
                "}\n"
            ),
            "locals {\n  enabled = var.flag\n}\n",
            0,
            id="validation-guard-excluded",
        ),
        pytest.param(
            'variable "flag" {\n  type = bool\n}\n',
            'locals {\n  result = var.flag ? null : "x"\n}\n',
            0,
            id="ternary-null-arm-not-null-check",
        ),
        pytest.param(
            'variable "flag" {\n  type = bool\n}\n',
            "locals {\n  result = tostring(var.flag) == null\n}\n",
            0,
            id="call-result-compared-to-null",
        ),
    ],
)
def test_reports_module_reader_null_checks(tmp_path: Path, variables_tf: str, main_tf: str, expected: int) -> None:
    variables_path = tmp_path / "variables.tf"
    variables_path.write_text(variables_tf)
    (tmp_path / "main.tf").write_text(main_tf)

    findings = analyze([NoNullableBooleanVariable.id], [variables_path])

    assert len(findings) == expected
    assert all(item.code == "SARJ256" and item.severity is DefaultLevel.WARNING for item in findings)


def test_coalesce_does_not_flag_final_fallback_boolean_variable(tmp_path: Path) -> None:
    variables_path = tmp_path / "variables.tf"
    variables_path.write_text('variable "override" {\n  type = bool\n}\nvariable "fallback" {\n  type = bool\n}\n')
    (tmp_path / "main.tf").write_text("locals {\n  effective = coalesce(var.override, var.fallback)\n}\n")

    findings = analyze([NoNullableBooleanVariable.id], [variables_path])

    assert len(findings) == 1
    assert '"override"' in findings[0].message


def test_malformed_hcl_abstains_cleanly() -> None:
    malformed = 'variable "flag" {\n  type    = bool\n  default = null\n'

    assert NoNullableBooleanVariable().check(Path("variables.tf"), malformed) == []


def test_suppression_silences_finding(tmp_path: Path) -> None:
    target = tmp_path / "variables.tf"
    target.write_text(
        'variable "flag" { # sarj-noqa: SARJ256 -- legacy module contract\n  type    = bool\n  default = null\n}\n'
    )

    assert analyze([NoNullableBooleanVariable.id], [target]) == []


@pytest.mark.parametrize(
    ("relative_path", "source"),
    [
        pytest.param(
            "fixtures/variables.tf",
            'variable "flag" {\n  type    = bool\n  default = null\n}\n',
            id="fixture-path",
        ),
        pytest.param(
            "variables.tf",
            '# Generated — do not edit\nvariable "flag" {\n  type    = bool\n  default = null\n}\n',
            id="generated-header",
        ),
    ],
)
def test_skips_fixtures_and_generated_files(tmp_path: Path, relative_path: str, source: str) -> None:
    target = tmp_path / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source)

    assert analyze([NoNullableBooleanVariable.id], [target]) == []
