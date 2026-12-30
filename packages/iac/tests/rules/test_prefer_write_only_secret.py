from pathlib import Path

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.prefer_write_only_secret import PreferWriteOnlySecret


@pytest.mark.parametrize(
    ("kind", "settings", "attribute"),
    [
        ("random_password", "length = 32", "result"),
        ("random_bytes", "length = 32", "base64"),
        ("tls_private_key", 'algorithm = "ED25519"', "private_key_pem"),
    ],
)
def test_migrates_other_consumers_before_switching_the_generator(
    tmp_path: Path, kind: str, settings: str, attribute: str
) -> None:
    target = tmp_path / "main.tf"
    target.write_text(
        f'resource "{kind}" "shared" {{ {settings} }}\n'
        'resource "google_secret_manager_secret_version" "copies" {\n'
        "  for_each               = { (var.primary_id) = 1, (var.replica_id) = 2 }\n"
        "  secret                 = each.key\n"
        f"  secret_data_wo         = {kind}.shared.{attribute}\n"
        "  secret_data_wo_version = each.value\n"
        "}\n"
    )

    (finding,) = analyze([PreferWriteOnlySecret.id], [target])

    anchor, _, steps = finding.message.partition(". An ephemeral value ")
    assert anchor == (
        f'{kind}.shared saves its result in Terraform state; declare it as ephemeral "{kind}" and '
        "pass the result to a write-only argument such as secret_data_wo"
    )
    assert steps == (
        "from this generator changes each run. In Secret Manager, to keep a secret in use, "
        "review each plan. Stop if it removes or replaces the active version or any consumer cannot migrate safely. "
        "With the generator still managed, store the current value using secret_data_wo. Switch every other consumer "
        "to that exact version via a native secret reference or a supported ephemeral read. "
        "Only then make the generator ephemeral without changing secret_data_wo_version."
    )
    assert PreferWriteOnlySecret.documentation is not None
    assert PreferWriteOnlySecret.documentation.remediation == (
        "Write new secrets with an ephemeral generator, secret_data_wo and secret_data_wo_version. "
        f"An ephemeral value {steps} "
        "If switching to secret_data_wo would replace a version, stage a separate version while retaining "
        "the active one. An unchanged counter cannot prevent replacement. "
        'Where supported, read the stored version through ephemeral "google_secret_manager_secret_version" '
        "and pass the value to a write-only argument such as password_wo."
    )


def test_classifies_iterated_hmac_secret(tmp_path: Path) -> None:
    target = tmp_path / "main.tf"
    target.write_text(
        'resource "google_secret_manager_secret_version" "recording_upload" {\n'
        "  for_each = {\n"
        '    "access-id" = google_storage_hmac_key.recording_upload.access_id\n'
        '    "secret"    = google_storage_hmac_key.recording_upload.secret\n'
        "  }\n"
        "  secret_data = each.value\n"
        "}\n"
    )

    (finding,) = analyze([PreferWriteOnlySecret.id], [target])

    assert (finding.code, finding.line, finding.col) == (PreferWriteOnlySecret.code, 6, 3)
    assert "google_storage_hmac_key.recording_upload.secret" in finding.message
    assert "provider-computed secret that stays in Terraform state" in finding.message
    assert "keyless access" in finding.message


@pytest.mark.parametrize(
    ("collection", "value", "expected"),
    [
        (
            '({ slot = (google_storage_hmac_key.key["primary"].secret) })',
            "((each.value))",
            'google_storage_hmac_key.key["primary"].secret',
        ),
        ("{ slot = google_storage_hmac_key.key.access_id }", "each.value", None),
        ("{ slot = google_storage_hmac_key.key.secret }", "each.key", None),
        ("{ slot = google_storage_hmac_key.key.secret }", '"each.value"', None),
        ('{ slot = "google_storage_hmac_key.key.secret" }', "each.value", None),
        ("{ slot = { id = 1, key = google_storage_hmac_key.key.secret } }", "each.value.id", None),
        ("{ slot = length(google_storage_hmac_key.key.secret) }", "each.value", None),
        ("{ slot = 1, slot = google_storage_hmac_key.key.secret }", "each.value", None),
    ],
)
def test_regional_alias_iteration_classifies_only_the_selected_value(
    tmp_path: Path, collection: str, value: str, expected: str | None
) -> None:
    target = tmp_path / "main.tf"
    target.write_text(
        'resource "google_secret_manager_regional_secret_version" "v" {\n'
        "  provider = google.regional\n"
        f"  for_each = {collection}\n"
        f"  secret_data = {value}\n"
        "}\n"
    )

    findings = analyze([PreferWriteOnlySecret.id], [target])

    if expected is None:
        assert findings == []
    else:
        (finding,) = findings
        assert (finding.line, finding.col) == (4, 3)
        assert expected in finding.message
        assert "keyless access" in finding.message


def test_rejects_unbalanced_iteration_source(tmp_path: Path) -> None:
    target = tmp_path / "main.tf"
    target.write_text(
        'resource "google_secret_manager_secret_version" "v" {\n'
        "  for_each = { slot = google_storage_hmac_key.key.secret\n"
        "  secret_data = each.value\n"
        "}\n"
    )

    with pytest.raises(ValueError, match="unbalanced delimiters"):
        analyze([PreferWriteOnlySecret.id], [target])


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('resource "random_password" "db" { length = 32 }', ["saves its result"]),
        ('ephemeral "random_password" "db" { length = 32 }', []),
        (
            'resource "google_secret_manager_secret_version" "v" { secret_data = random_password.db.result }',
            ["secret_data saves"],
        ),
        ('resource "google_secret_manager_secret_version" "v" { secret_data = var.password }', ["secret_data saves"]),
        ('resource "google_secret_manager_secret_version" "v" { secret_data = var.public_ca }', []),
        ('resource "google_secret_manager_secret_version" "v" { secret_data = "literal" }', []),
        (
            'resource "google_secret_manager_secret_version" "v" { secret_data = "google_storage_hmac_key.k.secret" }',
            [],
        ),
        (
            'resource "google_secret_manager_secret_version" "v" {\n  for_each = random_password.db\n  secret_data = each.value.result\n}',
            ["secret_data saves"],
        ),
        (
            'resource "google_secret_manager_secret_version" "v" { secret_data = google_storage_hmac_key.k.access_id }',
            [],
        ),
        (
            'resource "google_secret_manager_secret_version" "v" { secret_data = google_redis_instance.r[0].auth_string }',
            ["provider-computed"],
        ),
        (
            'resource "google_secret_manager_secret_version" "v" { secret_data = base64decode(google_service_account_key.k.private_key) }',
            ["provider-computed"],
        ),
        (
            'resource "google_secret_manager_secret_version" "v" {\n  secret_data = var.password\n  lifecycle { ignore_changes = [secret_data] }\n}',
            [],
        ),
    ],
)
def test_reports_secrets_saved_in_state(tmp_path: Path, body: str, expected: list[str]) -> None:
    (tmp_path / "variables.tf").write_text(
        'variable "password" {\n  type = string\n  sensitive = true\n}\nvariable "public_ca" { type = string }\n'
    )
    (tmp_path / "main.tf").write_text(body + "\n")

    found = analyze([PreferWriteOnlySecret.id], [tmp_path / "main.tf"])

    assert [next(text for text in expected if text in d.message) for d in found] == expected


_TOKEN = "cloudflare_zero_trust_access_service_token.relay"


def _regional_secret_findings(tmp_path: Path, value: str) -> list[tuple[int, int, str]]:
    target = tmp_path / "main.tf"
    target.write_text(
        'resource "google_secret_manager_regional_secret_version" "v" {\n'
        "  count  = 1\n"
        '  secret = "s"\n'
        f"  secret_data = {value}\n"
        "}\n"
    )
    return [(d.line, d.col, d.message) for d in analyze([PreferWriteOnlySecret.id], [target])]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            (
                f'jsonencode(merge(local.base, {{\n    host = "h"\n    relay_id = {_TOKEN}[0].client_id\n'
                f"    relay_key = {_TOKEN}[0].client_secret\n  }}))"
            ),
            f"{_TOKEN}[0].client_secret is already kept in Terraform state",
        ),
        (f'(jsonencode((merge({{ a = 1 }}, ({{ "k" = ({_TOKEN}.client_secret) }})))))', "already kept"),
        (f"jsonencode({{ one = {_TOKEN}.client_secret, two = {_TOKEN}[0].client_secret }})", "already kept"),
        (f"{_TOKEN}[0].client_secret", "already kept"),
        (f"jsonencode({{ k = {_TOKEN}.client_secret, sa = google_service_account_key.k.private_key }})", "keyless"),
    ],
)
def test_reports_access_service_token_secret_once(tmp_path: Path, value: str, expected: str) -> None:
    ((line, col, message),) = _regional_secret_findings(tmp_path, value)

    assert (line, col) == (4, 3)
    assert expected in message


@pytest.mark.parametrize(
    "value",
    [
        f"jsonencode(merge(local.base, {{ k = {_TOKEN}[0].client_id }}))",
        f"jsonencode({{ k = {_TOKEN}.id }})",
        f"jsonencode({{ k = {_TOKEN}.client_secret_version }})",
        f'jsonencode({{ k = "{_TOKEN}.client_secret" }})',
        f"jsonencode({{ k = 1 }}) # {_TOKEN}.client_secret",
        "jsonencode({ k = cloudflare_zero_trust_tunnel_cloudflared.relay.tunnel_token })",
        f"jsonencode({{ k = data.{_TOKEN}.client_secret }})",
        f"jsonencode({{ k = length({_TOKEN}.client_secret) }})",
        f"jsonencode({{ k = {_TOKEN}[count.index].client_secret }})",
        f"jsonencode(merge({{ k = {_TOKEN}.client_secret }}, {{ k = 1 }}))",
        f"jsonencode(merge({{ k = {_TOKEN}.client_secret }}, var.extra))",
        f"jsonencode({{ k = {_TOKEN}.client_secret, k = 1 }})",
        f"yamlencode({{ k = {_TOKEN}.client_secret }})",
    ],
)
def test_ignores_access_service_token_lookalikes(tmp_path: Path, value: str) -> None:
    assert _regional_secret_findings(tmp_path, value) == []


@pytest.mark.parametrize(
    "body",
    [
        f'resource "google_secret_manager_secret_version" "v" {{\n  secret_data_wo = {_TOKEN}.client_secret\n}}',
        (
            f'resource "google_secret_manager_secret_version" "v" {{\n  secret_data = {_TOKEN}.client_secret\n'
            "  lifecycle { ignore_changes = [secret_data] }\n}"
        ),
        f'output "relay" {{\n  value = {_TOKEN}.client_secret\n  sensitive = true\n}}',
    ],
)
def test_ignores_access_service_token_secret_outside_stored_secret_data(tmp_path: Path, body: str) -> None:
    (tmp_path / "main.tf").write_text(body + "\n")

    assert analyze([PreferWriteOnlySecret.id], [tmp_path / "main.tf"]) == []


_TUNNEL = "data.cloudflare_zero_trust_tunnel_cloudflared_token.relay"


def test_reports_tunnel_token_with_its_data_source(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        f'resource "google_secret_manager_secret_version" "v" {{\n  secret_data = {_TUNNEL}[0].token\n}}\n'
    )

    (message,) = [d.message for d in analyze([PreferWriteOnlySecret.id], [tmp_path / "main.tf"])]

    assert message == (
        f"{_TUNNEL}[0].token is already kept in Terraform state by its data source, and secret_data saves another "
        "copy; write it with secret_data_wo and secret_data_wo_version instead"
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (f"{_TUNNEL}[0].token", f"{_TUNNEL}[0].token is already kept in Terraform state by its data source"),
        (f"{_TUNNEL}.token", "by its data source"),
        (f"(({_TUNNEL}.token))", "by its data source"),
        (f'jsonencode({{ host = "h", "k" = {_TUNNEL}[0].token }})', "by its data source"),
        (f"jsonencode(merge(local.base, {{ k = ({_TUNNEL}.token) }}))", "by its data source"),
        (f"jsonencode({{ k = {_TUNNEL}.token, sa = google_service_account_key.k.private_key }})", "keyless"),
    ],
)
def test_reports_tunnel_token_once(tmp_path: Path, value: str, expected: str) -> None:
    ((line, col, message),) = _regional_secret_findings(tmp_path, value)

    assert (line, col) == (4, 3)
    assert expected in message


@pytest.mark.parametrize(
    "value",
    [
        "cloudflare_zero_trust_tunnel_cloudflared_token.relay.token",
        f"{_TUNNEL}.token_id",
        f"{_TUNNEL}.tunnel_id",
        f"{_TUNNEL}.tokens",
        f'"{_TUNNEL}.token"',
        f'"x" # {_TUNNEL}.token',
        f"length({_TUNNEL}.token)",
        f"base64encode({_TUNNEL}.token)",
        f"yamlencode({{ k = {_TUNNEL}.token }})",
        f'templatefile("t.tpl", {{ k = {_TUNNEL}.token }})',
        f"{_TUNNEL}[count.index].token",
        f"jsonencode(merge({{ k = {_TUNNEL}.token }}, {{ k = 1 }}))",
        f"jsonencode({{ k = {_TUNNEL}.token, k = 1 }})",
    ],
)
def test_ignores_tunnel_token_lookalikes(tmp_path: Path, value: str) -> None:
    assert _regional_secret_findings(tmp_path, value) == []


@pytest.mark.parametrize(
    "body",
    [
        f'resource "google_secret_manager_secret_version" "v" {{\n  secret_data_wo = {_TUNNEL}.token\n}}',
        *(
            f'resource "google_secret_manager_secret_version" "v" {{\n  secret_data = {_TUNNEL}.token\n'
            f"  lifecycle {{ ignore_changes = [{ignored}] }}\n}}"
            for ignored in ("secret_data", "all")
        ),
        f'output "relay" {{\n  value = {_TUNNEL}.token\n  sensitive = true\n}}',
        f'module "relay" {{\n  source = "./relay"\n  tunnel_token = {_TUNNEL}.token\n}}',
        f'resource "kubernetes_secret_v1" "relay" {{\n  data = {{ token = {_TUNNEL}.token }}\n}}',
    ],
)
def test_ignores_tunnel_token_outside_stored_secret_data(tmp_path: Path, body: str) -> None:
    (tmp_path / "main.tf").write_text(body + "\n")

    assert analyze([PreferWriteOnlySecret.id], [tmp_path / "main.tf"]) == []
