from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.credential_in_arguments import CredentialInArguments
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_URL = "https://api.example.com"


def _lines(source: str, path: str = "call.sh") -> list[int]:
    return [finding.line for finding in CredentialInArguments().check(Path(path), source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:credential-in-arguments"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    "command",
    [
        f'curl -H "Authorization: Bearer $TOKEN" {_URL}',
        f'curl -sSH "Authorization: Bearer $TOKEN" {_URL}',
        f'curl -H"Authorization: $AUTH" {_URL}',
        f'curl --header "authorization: bearer ${{TOKEN:?}}" {_URL}',
        f"curl -H X-Api-Key:$KEY {_URL}",
        f'curl -H "PRIVATE-TOKEN: $TOKEN" {_URL}',
        f'curl -H "X-Vault-Token: $1" {_URL}',
        f'sudo /usr/bin/curl -H "Authorization: Bearer $TOKEN" {_URL}',
        f'body=$(curl -H "Authorization: Bearer $TOKEN" {_URL} | jq .)',
        f'curl \\\n  --fail \\\n  --header "Authorization: Bearer $TOKEN" \\\n  {_URL}',
        f'headers=(-H "Accept: */*" -H "Authorization: Bearer $TOKEN"); curl "${{headers[@]}}" {_URL}',
        f'headers+=(--header "Authorization: Bearer $TOKEN"); curl "${{headers[@]}}" {_URL}',
        f'npx example-remote {_URL} --header "Authorization: Bearer $TOKEN"',
        f'wget --header="Authorization: Bearer $TOKEN" {_URL}',
        f'api() {{ curl -fsS "$@"; }}; api -H "X-API-Key: $KEY" {_URL}',
        f'TOKEN=""; read -r TOKEN; curl -H "Authorization: Bearer $TOKEN" {_URL}',
        f'curl -H "Proxy-Authorization: Basic $LOGIN" {_URL}',
        f'curl -H "X-Client-Secret: $VALUE" {_URL}',
        f'retry() {{ "$@" || "$@"; }}; retry curl -H "Authorization: Bearer $TOKEN" {_URL}',
        f'docker exec app curl -H "Authorization: Bearer $TOKEN" {_URL}',
        f'api() {{ /usr/bin/curl "$@"; }}; api -H "X-API-Key: $KEY" {_URL}',
        f'TOKEN=unset; . ./.env; curl -H "Authorization: Bearer $TOKEN" {_URL}',
        f'for token in wrong "$TOKEN"; do curl -H "Authorization: Bearer $token" {_URL}; done',
        f'TOKEN=none; TOKEN=$(fetch); curl -H "Authorization: Bearer $TOKEN" {_URL}',
    ],
)
def test_reports_a_credential_in_the_arguments(command: str) -> None:
    assert _lines(f"#!/usr/bin/env bash\n{command}\n") == [2]


@pytest.mark.parametrize(
    "command",
    [
        f"curl -H @<(printf 'Authorization: Bearer %s\\n' \"$TOKEN\") {_URL}",
        f"printf 'Authorization: Bearer %s\\n' \"$TOKEN\" | curl -H @- {_URL}",
        f'curl --config - {_URL} <<<"header = \\"Authorization: Bearer $TOKEN\\""',
        f'curl -H "Authorization: Bearer wrong" {_URL}',
        f'curl -H "Accept: $TYPE" -H "X-Request-Id: $TOKEN" {_URL}',
        f"remote {_URL} --header 'Authorization: Bearer ${{TOKEN}}'",
        f'wrong=not-a-token; curl -H "Authorization: Bearer $wrong" {_URL}',
        'curl -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/',
        f'curl -u "$NAME:$PASSWORD" {_URL}',
        f'for token in "" wrong; do curl -H "Authorization: Bearer $token" {_URL}; done',
        f'curl -H "X-CSRF-Token: $CSRF" -H "X-Next-Page-Token: $PAGE" {_URL}',
        f'up() {{ run "$@"; curl {_URL}; }}; up --header "Authorization: Bearer $TOKEN"',
        f'log() {{ printf "%s\\n" "$*"; }}; log curl -H "Authorization: Bearer $TOKEN" {_URL}',
        f'up() {{ run "$@"; curl "${{hosts[0]}}"; }}; up --header "Authorization: Bearer $TOKEN" {_URL}',
        f'. ./lib.sh; wrong=not-a-token; curl -H "Authorization: Bearer $wrong" {_URL}',
        'set -- "$@" --header "Authorization: Bearer $TOKEN"',
        f'curl -o "$OUT:$TOKEN" {_URL}',
        f'echo curl --header "Authorization: Bearer $TOKEN" {_URL}',
        'show() { printf "%s\\n" "$2"; }; show --header "Authorization: Bearer $TOKEN"',
        f'curl -d "page=$PAGE" {_URL}',
        f'# curl -H "Authorization: Bearer $TOKEN" {_URL}',
        f"cat <<'EOF'\ncurl -H \"Authorization: Bearer $TOKEN\" {_URL}\nEOF",
        "curl -H",
        'curl -H "Authorization: Bearer $TOKEN',
    ],
)
def test_accepts_a_private_or_harmless_value(command: str) -> None:
    assert _lines(f"#!/usr/bin/env bash\n{command}\n") == []


@pytest.mark.parametrize("path", [".github/scripts/release.sh", "scripts/ci/release.sh", "call.py", "call.yaml"])
def test_skips_runners_and_other_files(path: str) -> None:
    assert _lines(f'curl -H "Authorization: Bearer $TOKEN" {_URL}\n', path) == []


def test_reads_recipes_and_keeps_their_lines() -> None:
    source = (
        "-include .env\n"
        "start:\n"
        "\t@echo starting\n"
        f'\t@npx example-remote {_URL} --header "Authorization: Bearer $(API_SECRET)"\n'
        f'\tcurl -H "Authorization: Bearer $$API_SECRET" {_URL}\n'
        f"\t@npx example-remote {_URL} --header 'Authorization: Bearer $${{API_SECRET}}'\n"
    )
    assert _lines(source, "Makefile") == [4, 5]


def test_reads_terraform_heredocs_and_keeps_their_lines() -> None:
    source = (
        'resource "terraform_data" "ready" {\n'
        '  provisioner "local-exec" {\n'
        "    command = <<-EOT\n"
        "      url=${jsonencode({\n"
        '        name = "a"\n'
        "      })}\n"
        '      code=$(curl -w \'%%{http_code}\' -H "Authorization: Bearer $token" "$url")\n'
        '      curl -H "X-API-Key: ${var.key}" "$url"\n'
        '      curl -H "X-API-Key: $${KEY}" "$url"\n'
        "      curl -H 'X-API-Key: ${var.key}' \"$url\"\n"
        '      curl -H "X-Region: ${var.region}" "$url"\n'
        "    EOT\n"
        "  }\n"
        "}\n"
    )
    assert _lines(source, "main.tf") == [7, 8, 9, 10]


def test_reads_a_rendered_startup_script() -> None:
    source = (
        "#!/usr/bin/env bash\n"
        "%{ if enabled ~}\n"
        f'curl -H "Authorization: Bearer $token" {_URL}/${{project}}\n'
        "%{ endif ~}\n"
    )
    assert _lines(source, "startup.sh.tftpl") == [3]


def test_reads_a_terraform_value_kept_in_a_shell_variable() -> None:
    source = f"TOKEN='${{token}}'\ncurl -H \"Authorization: Bearer $TOKEN\" {_URL}\n"
    assert _lines(source, "startup.sh.tftpl") == [2]


@pytest.mark.parametrize("attribute", ["description", "value"])
def test_skips_terraform_documentation(attribute: str) -> None:
    source = f'output "usage" {{\n  {attribute} = <<-EOT\n    curl -H "X-API-Key: $KEY" {_URL}\n  EOT\n}}\n'
    assert _lines(source, "outputs.tf") == []
