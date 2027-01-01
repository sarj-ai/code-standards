from pathlib import Path

import pytest

from sarj_iac_lint.rules.require_kubernetes_object_reference import RequireKubernetesObjectReference
from sarj_iac_lint.terraform import TerraformSession


_COUNT = "  count = var.on ? 1 : 0\n"


def _typed(kind: str, name: str, *, extra: str = "", spec: str = "", namespace: str = '"voice"') -> str:
    return (
        f'resource "{kind}" "{name}" {{\n{extra}  metadata {{\n    name      = "{name}"\n    namespace = {namespace}\n  }}\n'
        f"{spec}}}\n"
    )


def _manifest(kind: str, name: str, *, extra: str = "", spec: str = "", namespace: str = '"voice"') -> str:
    return (
        f'resource "kubernetes_manifest" "{name}" {{\n{extra}  manifest = {{\n    kind     = "{kind}"\n'
        f'    metadata = {{ name = "{name}", namespace = {namespace} }}\n    spec     = {{ {spec} }}\n  }}\n}}\n'
    )


def _deployment(pod: str, *, extra: str = "") -> str:
    return _typed(
        "kubernetes_deployment_v1",
        "api",
        extra=extra,
        spec=f"  spec {{\n    template {{\n      spec {{\n{pod}      }}\n    }}\n  }}\n",
    )


_KEY_REF = 'container {\n env {\n value_from {\n secret_key_ref {\n name = "keys"\n key = "a"\n }\n }\n }\n }\n'


def _gateway(kind: str, name: str, *, spec: str = "", namespace: str = '"voice"') -> str:
    api = '    apiVersion = "gateway.networking.k8s.io/v1"\n'
    return _manifest(kind, name, spec=spec, namespace=namespace).replace("manifest = {\n", f"manifest = {{\n{api}")


def _messages(source: str, *, session: TerraformSession | None = None) -> list[str]:
    rule = RequireKubernetesObjectReference() if session is None else RequireKubernetesObjectReference(session=session)
    return [diagnostic.message for diagnostic in rule.check(Path("main.tf"), source)]


def test_reports_a_name_that_the_module_declares(subtests: pytest.Subtests) -> None:
    for owner, reader, reference in [
        (_typed("kubernetes_secret_v1", "keys"), _deployment(_KEY_REF), "kubernetes_secret_v1.keys.metadata[0].name"),
        (
            _manifest("ExternalSecret", "sync", spec='target = { name = "keys" }'),
            _deployment(_KEY_REF),
            "kubernetes_manifest.sync.manifest.spec.target.name",
        ),
        (_manifest("ExternalSecret", "keys"), _deployment(_KEY_REF), "kubernetes_manifest.keys.manifest.metadata.name"),
        (
            _manifest("Certificate", "cert", spec='secretName = "tls"'),
            _deployment('volume {\n name = "tls"\n secret {\n secret_name = "tls"\n }\n }\n'),
            "kubernetes_manifest.cert.manifest.spec.secretName",
        ),
        (
            _typed("kubernetes_secret_v1", "keys"),
            _deployment('volume {\n projected {\n sources {\n secret {\n name = "keys"\n }\n }\n }\n }\n'),
            "kubernetes_secret_v1.keys.metadata[0].name",
        ),
        (
            _manifest("SecretStore", "store").replace("{  }", "merge(local.spec, {})"),
            _manifest("ExternalSecret", "sync", spec='secretStoreRef = { kind = "SecretStore", name = "store" }'),
            "kubernetes_manifest.store.manifest.metadata.name",
        ),
        (
            _typed("kubernetes_secret_v1", "keys"),
            _manifest("Gateway", "edge", spec='secretRef = { group = "", kind = "Secret", name = "keys" }'),
            "kubernetes_secret_v1.keys.metadata[0].name",
        ),
        (
            _typed("kubernetes_config_map_v1", "conf"),
            _deployment('dynamic "volume" {\n for_each = [1]\n content {\n config_map {\n name = "conf"\n }\n }\n }\n'),
            "kubernetes_config_map_v1.conf.metadata[0].name",
        ),
        (
            _typed("kubernetes_service_account_v1", "runner"),
            _deployment('service_account_name = "runner"\n'),
            "kubernetes_service_account_v1.runner.metadata[0].name",
        ),
        (
            _typed("kubernetes_persistent_volume_claim_v1", "disk", extra="  wait_until_bound = false\n"),
            _manifest(
                "StatefulSet",
                "db",
                spec='template = { spec = { volumes = concat([{ persistentVolumeClaim = { claimName = "disk" } }], []) } }',
            ),
            "kubernetes_persistent_volume_claim_v1.disk.metadata[0].name",
        ),
        (
            _deployment(""),
            _typed(
                "kubernetes_horizontal_pod_autoscaler_v2",
                "scale",
                spec='  spec {\n    scale_target_ref {\n      kind = "Deployment"\n      name = "api"\n    }\n  }\n',
            ),
            "kubernetes_deployment_v1.api.metadata[0].name",
        ),
        (
            _typed("kubernetes_secret_v1", "keys", extra=_COUNT),
            _deployment(_KEY_REF, extra=_COUNT),
            "kubernetes_secret_v1.keys[0].metadata[0].name",
        ),
    ]:
        with subtests.test(owner=owner, reader=reader, reference=reference):
            (message,) = _messages(owner + reader)
            assert f"use {reference} and" in message


def test_reports_names_in_gateway_api_references(subtests: pytest.Subtests) -> None:
    edge, reference = _gateway("Gateway", "edge"), "kubernetes_manifest.edge.manifest.metadata.name"
    for owner, reader, expected in [
        (
            edge,
            _gateway("HTTPRoute", "web", spec='parentRefs = [{ name = "edge", sectionName = "https" }]'),
            [reference],
        ),
        (
            edge,
            _gateway(
                "HTTPRoute",
                "web",
                spec='parentRefs = [{ name = "edge", namespace = "voice" }]',
                namespace='"other"',
            ),
            [reference],
        ),
        (
            edge,
            _manifest(
                "GCPGatewayPolicy",
                "tls",
                spec='targetRef = { group = "gateway.networking.k8s.io", kind = "Gateway", name = "edge" }',
            ),
            [reference],
        ),
        (
            _manifest("Service", "api").replace("manifest = {", 'manifest = {\n apiVersion = "v1"'),
            _manifest("Policy", "p", spec='targetRefs = [{ group = "", kind = "Service", name = "api" }]'),
            ["kubernetes_manifest.api.manifest.metadata.name"],
        ),
        (
            _gateway("GatewayClass", "turn", namespace='"ignored"'),
            _gateway("Gateway", "edge", spec='gatewayClassName = "turn"'),
            ["kubernetes_manifest.turn.manifest.metadata.name"],
        ),
        (
            _manifest("Certificate", "cert", spec='secretName = "tls"'),
            _gateway("Gateway", "edge", spec='listeners = [{ tls = { certificateRefs = [{ name = "tls" }] } }]'),
            ["kubernetes_manifest.cert.manifest.spec.secretName"],
        ),
        (
            _typed("kubernetes_service_v1", "api") + _typed("kubernetes_service_v1", "chat"),
            _gateway(
                "HTTPRoute",
                "web",
                spec='rules = [{ backendRefs = [{ name = "api", port = 80 }, { name = "chat", filters = [{ name = "x" }] }] }]',
            ),
            ["kubernetes_service_v1.api.metadata[0].name", "kubernetes_service_v1.chat.metadata[0].name"],
        ),
    ]:
        with subtests.test(reader=reader):
            messages = _messages(owner + reader)
            assert len(messages) == len(expected)
            assert all(f"use {name} and" in message for name, message in zip(expected, messages, strict=True))


def test_leaves_other_gateway_references_alone(subtests: pytest.Subtests) -> None:
    edge = _gateway("Gateway", "edge")
    for case, source in [
        (
            "gateway in another namespace",
            edge + _gateway("HTTPRoute", "web", spec='parentRefs = [{ name = "edge", namespace = "other" }]'),
        ),
        (
            "parent of another kind",
            edge + _gateway("HTTPRoute", "web", spec='parentRefs = [{ kind = "Service", name = "edge" }]'),
        ),
        (
            "target of another group",
            edge
            + _manifest("Policy", "p", spec='targetRef = { group = "example.com", kind = "Gateway", name = "edge" }'),
        ),
        (
            "target of another apiVersion",
            edge
            + _manifest(
                "Policy",
                "p",
                spec='targetRef = { apiVersion = "networking.istio.io/v1", kind = "Gateway", name = "edge" }',
            ),
        ),
        (
            "service of another group",
            _typed("kubernetes_service_v1", "api")
            + _gateway(
                "HTTPRoute", "web", spec='backendRefs = [{ group = "example.com", kind = "Service", name = "api" }]'
            ),
        ),
        (
            "Knative service",
            _manifest("Service", "api").replace("manifest = {", 'manifest = {\n apiVersion = "serving.knative.dev/v1"')
            + _gateway("HTTPRoute", "web", spec='backendRefs = [{ name = "api" }]'),
        ),
        (
            "solver of an issuer",
            edge
            + _manifest("ClusterIssuer", "acme", spec='solvers = [{ http01 = { parentRefs = [{ name = "edge" }] } }]'),
        ),
        ("target without a kind", edge + _manifest("Policy", "p", spec='targetRef = { name = "edge" }')),
        (
            "Istio gateway",
            _manifest("Gateway", "edge") + _gateway("HTTPRoute", "web", spec='parentRefs = [{ name = "edge" }]'),
        ),
        ("class of the provider", edge + _gateway("Gateway", "other", spec='gatewayClassName = "gke-l7"')),
        ("read from a local", edge + _gateway("HTTPRoute", "web", spec="parentRefs = local.parents")),
        (
            "reference to it",
            edge
            + _gateway(
                "HTTPRoute", "web", spec="parentRefs = [{ name = kubernetes_manifest.edge.manifest.metadata.name }]"
            ),
        ),
    ]:
        with subtests.test(case):
            assert _messages(source) == []


def _binding(account: str, *, extra: str = "") -> str:
    return (
        f'resource "google_service_account_iam_member" "bind" {{\n{extra}'
        f'  member = "serviceAccount:${{var.project}}.svc.id.goog[{account}]"\n}}\n'
    )


_ACCOUNT = _typed("kubernetes_service_account_v1", "runner")


def test_reports_workload_identity_members(subtests: pytest.Subtests) -> None:
    declared = 'resource "kubernetes_namespace_v1" "ns" {\n  metadata {\n    name = NAME\n  }\n}\n'
    named = _typed("kubernetes_service_account", "runner", namespace="kubernetes_namespace_v1.ns.metadata[0].name")
    release = 'resource "helm_release" "tool" {\n  namespace = "voice"\n}\n'
    local = 'locals {\n  space = "voice"\n}\n'
    for source, reference in [
        (_ACCOUNT + _binding("voice/runner"), "kubernetes_service_account_v1.runner.metadata[0]"),
        (
            declared.replace("NAME", '"voice"') + named + _binding("voice/runner"),
            "kubernetes_service_account.runner.metadata[0]",
        ),
        (
            declared.replace("NAME", "var.space") + named + _binding("${var.space}/runner"),
            "kubernetes_service_account.runner.metadata[0]",
        ),
        (
            local + declared.replace("NAME", "local.space") + named + _binding("${local.space}/runner"),
            "kubernetes_service_account.runner.metadata[0]",
        ),
        (
            release
            + _typed("kubernetes_service_account_v1", "runner", namespace="helm_release.tool.namespace")
            + _binding("voice/runner"),
            "kubernetes_service_account_v1.runner.metadata[0]",
        ),
        (
            _typed("kubernetes_service_account_v1", "runner", extra=_COUNT) + _binding("voice/runner", extra=_COUNT),
            "kubernetes_service_account_v1.runner[0].metadata[0]",
        ),
    ]:
        with subtests.test(source=source):
            (message,) = _messages(source)
            assert f"use ${{{reference}.namespace}}/${{{reference}.name}} in" in message


def test_leaves_other_workload_identity_members_alone(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("declared elsewhere", _binding("voice/runner")),
        ("other namespace", _ACCOUNT + _binding("other/runner")),
        ("other name", _ACCOUNT + _binding("voice/walker")),
        (
            "already read",
            _ACCOUNT
            + _binding(
                "${kubernetes_service_account_v1.runner.metadata[0].namespace}/${kubernetes_service_account_v1.runner.metadata[0].name}"
            ),
        ),
        ("resource without labels", _ACCOUNT + 'resource {\n  member = "x"\n}\n'),
        ("name from a variable", _ACCOUNT + _binding("voice/${var.name}")),
        ("two namespaces in one template", _ACCOUNT + _binding("${var.a}-${var.b}/runner")),
        (
            "optional account",
            _typed("kubernetes_service_account_v1", "runner", extra=_COUNT) + _binding("voice/runner"),
        ),
        (
            "one per key",
            _typed("kubernetes_service_account_v1", "runner", extra="  for_each = var.all\n")
            + _binding("voice/runner"),
        ),
        ("two accounts", _ACCOUNT + _ACCOUNT.replace('" "runner"', '" "again"') + _binding("voice/runner")),
        ("not a google resource", _ACCOUNT + _binding("voice/runner").replace("google_", "custom_")),
        (
            "locals that name each other",
            "locals {\n  a = local.b\n  b = local.a\n}\n" + _ACCOUNT + _binding("${local.a}/runner"),
        ),
    ]:
        with subtests.test(case):
            assert _messages(source) == []


def test_finds_the_account_of_a_binding_in_another_file() -> None:
    reader = _binding("voice/runner")
    session = TerraformSession({Path("main.tf"): reader, Path("account.tf"): _ACCOUNT})
    assert len(_messages(reader, session=session)) == 1


def test_leaves_other_names_alone(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("declared elsewhere", _deployment(_KEY_REF)),
        ("other kind", _typed("kubernetes_config_map_v1", "keys") + _deployment(_KEY_REF)),
        ("other namespace", _typed("kubernetes_secret_v1", "keys", namespace='"other"') + _deployment(_KEY_REF)),
        (
            "other cluster",
            _typed("kubernetes_secret_v1", "keys", extra="  provider = kubernetes.other\n") + _deployment(_KEY_REF),
        ),
        ("optional owner", _typed("kubernetes_secret_v1", "keys", extra=_COUNT) + _deployment(_KEY_REF)),
        ("one per key", _typed("kubernetes_secret_v1", "keys", extra="  for_each = var.all\n") + _deployment(_KEY_REF)),
        (
            "two owners",
            _typed("kubernetes_secret_v1", "keys") + _manifest("ExternalSecret", "keys") + _deployment(_KEY_REF),
        ),
        (
            "merged into a foreign secret",
            _manifest("ExternalSecret", "keys", spec='target = { creationPolicy = "Merge" }') + _deployment(_KEY_REF),
        ),
        (
            "not a literal",
            _typed("kubernetes_secret_v1", "keys") + _deployment(_KEY_REF.replace('"keys"', "local.keys")),
        ),
        (
            "other kind of store",
            _manifest("SecretStore", "store")
            + _manifest(
                "ExternalSecret", "keys", spec='secretStoreRef = { kind = "ClusterSecretStore", name = "store" }'
            ),
        ),
        ("own secret", _manifest("Certificate", "tls", spec='secretName = "tls"')),
        (
            "reference with its own namespace",
            _typed("kubernetes_secret_v1", "keys")
            + _manifest("Backend", "api", spec='secretRef = { name = "keys", namespace = "other" }'),
        ),
        (
            "unreadable metadata",
            _typed("kubernetes_secret_v1", "keys").replace('    namespace = "voice"\n', "")
            + 'resource "kubernetes_manifest" "api" {\n manifest = {\n kind = "Backend"\n metadata = local.meta\n'
            ' spec = { secretRef = { name = "keys" } }\n }\n}\n',
        ),
        (
            "unreadable target",
            _manifest("ExternalSecret", "keys", spec="target = merge(local.target, { name = local.real })")
            + _deployment(_KEY_REF),
        ),
        (
            "namespace per instance",
            _typed("kubernetes_secret_v1", "keys", extra="  count = 2\n", namespace="var.all[count.index]")
            + _typed(
                "kubernetes_pod_v1",
                "api",
                extra="  count = 2\n",
                namespace="var.all[count.index]",
                spec=f"spec {{\n{_KEY_REF}}}\n",
            ),
        ),
        (
            "compared literal",
            _typed("kubernetes_service_account_v1", "runner")
            + _manifest("Job", "api", spec='serviceAccountName = "runner" == var.name ? "a" : "b"'),
        ),
        (
            "issuer of another group",
            _manifest("Issuer", "ca")
            + _manifest(
                "Certificate", "tls", spec='issuerRef = { kind = "Issuer", name = "ca", group = "example.com" }'
            ),
        ),
    ]:
        with subtests.test(case):
            assert _messages(source) == []


_CLAIM = 'volume {\n persistent_volume_claim {\n claim_name = "disk"\n }\n }\n'


def test_leaves_a_claim_that_waits_for_its_pod_alone(subtests: pytest.Subtests) -> None:
    for kind in ("kubernetes_persistent_volume_claim", "kubernetes_persistent_volume_claim_v1"):
        for wait in ("", "  wait_until_bound = true\n", "  wait_until_bound = var.wait\n"):
            with subtests.test(kind=kind, wait=wait):
                assert _messages(_typed(kind, "disk", extra=wait) + _deployment(_CLAIM)) == []


def test_reports_a_claim_that_does_not_wait(subtests: pytest.Subtests) -> None:
    for owner in (
        _typed("kubernetes_persistent_volume_claim", "disk", extra="  wait_until_bound = false\n"),
        _manifest("PersistentVolumeClaim", "disk"),
    ):
        with subtests.test(owner=owner):
            assert len(_messages(owner + _deployment(_CLAIM))) == 1


def test_leaves_manifests_alone_that_wait_for_their_reader(subtests: pytest.Subtests) -> None:
    gateway = _gateway("Gateway", "edge", spec='listeners = [{ tls = { certificateRefs = [{ name = "tls" }] } }]')
    for wait in ('  wait {\n fields = { "status.phase" = "Bound" }\n }\n', "  wait_for = { fields = {} }\n"):
        for owner, reader in (
            (_manifest("PersistentVolumeClaim", "disk", extra=wait), _deployment(_CLAIM)),
            (_manifest("Certificate", "edge-cert", extra=wait, spec='secretName = "tls"'), gateway),
        ):
            with subtests.test(owner=owner):
                assert _messages(owner + reader) == []


def test_reports_manifests_that_do_not_need_their_reader(subtests: pytest.Subtests) -> None:
    gateway = _gateway("Gateway", "edge", spec='listeners = [{ tls = { certificateRefs = [{ name = "tls" }] } }]')
    wait = '  wait {\n condition {\n type = "Ready"\n status = "True"\n }\n }\n'
    for owner, reader in (
        (_manifest("Certificate", "edge-cert", spec='secretName = "tls"'), gateway),
        (_manifest("ExternalSecret", "keys", extra=wait), _deployment(_KEY_REF)),
    ):
        with subtests.test(owner=owner):
            assert len(_messages(owner + reader)) == 1


def test_skips_reverse_dependencies_through_module_calls(subtests: pytest.Subtests) -> None:
    account = _typed("kubernetes_service_account_v1", "gcp-store", namespace="module.eso.namespace")
    member = '"serviceAccount:p.svc.id.goog[${module.eso.namespace}/gcp-store]"'
    binding = f'resource "google_service_account_iam_member" "eso" {{\n  member = {member}\n}}\n'
    for link, count in (("depends_on = [google_service_account_iam_member.eso]", 0), ('chart = "eso"', 1)):
        with subtests.test(link):
            assert len(_messages(f'module "eso" {{\n  source = "./eso"\n  {link}\n}}\n{account}{binding}')) == count


def test_leaves_optional_references_alone(subtests: pytest.Subtests) -> None:
    owner = _typed("kubernetes_secret_v1", "keys")
    for optional, count in (("true", 0), ("false", 1)):
        typed = _deployment(_KEY_REF.replace('key = "a"', f'key = "a"\n optional = {optional}'))
        listed = f'secretKeyRef = {{ name = "keys", key = "a", optional = {optional} }}'
        for reader in (typed, _manifest("Deployment", "api", spec=listed)):
            with subtests.test(reader=reader):
                assert len(_messages(owner + reader)) == count


def test_leaves_the_token_of_a_service_account_alone(subtests: pytest.Subtests) -> None:
    token = _typed("kubernetes_secret_v1", "ci-token")
    for kind in (
        "kubernetes_service_account",
        "kubernetes_service_account_v1",
        "kubernetes_default_service_account_v1",
    ):
        with subtests.test(kind):
            assert _messages(token + _typed(kind, "ci", extra='  secret {\n name = "ci-token"\n }\n')) == []


def test_skips_a_claim_name_that_a_waiting_claim_also_declares() -> None:
    waiting = _typed("kubernetes_persistent_volume_claim_v1", "disk")
    assert _messages(waiting + _manifest("PersistentVolumeClaim", "disk") + _deployment(_CLAIM)) == []


def test_finds_an_owner_in_another_file_and_skips_overrides() -> None:
    reader, owner = _deployment(_KEY_REF), _typed("kubernetes_secret_v1", "keys")
    files = {Path("main.tf"): reader, Path("secrets.tf"): owner}
    assert len(_messages(reader, session=TerraformSession(files))) == 1
    assert _messages(reader, session=TerraformSession(files | {Path("x_override.tf"): ""})) == []


def test_matches_literal_namespace_locals_across_files() -> None:
    owner = _typed("kubernetes_secret_v1", "keys", namespace="local.space")
    reader = _deployment(_KEY_REF)
    files = {Path("main.tf"): reader, Path("keys.tf"): owner, Path("locals.tf"): 'locals { space = "voice" }'}
    (message,) = _messages(reader, session=TerraformSession(files))
    assert "use kubernetes_secret_v1.keys.metadata[0].name" in message


def test_matches_a_local_in_a_foreign_gateway_namespace() -> None:
    edge = _gateway("Gateway", "edge")
    route = _gateway(
        "HTTPRoute", "web", spec='parentRefs = [{ name = "edge", namespace = local.space }]', namespace='"other"'
    )
    (message,) = _messages('locals { space = "voice" }\n' + edge + route)
    assert "use kubernetes_manifest.edge.manifest.metadata.name" in message


def test_skips_ambiguous_or_computed_namespace_locals(subtests: pytest.Subtests) -> None:
    owner = _typed("kubernetes_secret_v1", "keys", namespace="local.space")
    for value in (
        '"other"',
        "var.namespace",
        'var.on ? "voice" : "other"',
        "local.space",
        "chomp(<<-EOT\nvoice\nEOT\n  )",
    ):
        with subtests.test(value):
            assert _messages(f"locals {{\n  space = {value}\n}}\n" + owner + _deployment(_KEY_REF)) == []
    second = _manifest("Secret", "keys")
    assert _messages('locals { space = "voice" }\n' + owner + second + _deployment(_KEY_REF)) == []


def test_requires_known_metadata_for_the_implicit_namespace() -> None:
    omit = '    namespace = "voice"\n'
    owner = _typed("kubernetes_secret_v1", "keys").replace(omit, "")
    reader = _deployment(_KEY_REF).replace(omit, "")
    assert len(_messages(owner + reader)) == 1
    dynamic = reader.replace(
        '  metadata {\n    name      = "api"\n  }',
        '  dynamic "metadata" {\n    for_each = ["other"]\n    content {\n      name = "api"\n      namespace = metadata.value\n    }\n  }',
    )
    assert _messages(owner + dynamic) == []
    computed = _manifest("Pod", "api", spec='volumes = [{ secret = { secretName = "keys" } }]').replace(
        'namespace = "voice"', '"${var.field}" = "other"'
    )
    assert _messages(owner + computed) == []
    route = _gateway("HTTPRoute", "web", spec='parentRefs = [{ name = "edge", "${var.field}" = "other" }]')
    assert _messages(_gateway("Gateway", "edge") + route) == []


def test_skips_direct_reverse_dependencies(subtests: pytest.Subtests) -> None:
    for dependency in (
        "  depends_on = [kubernetes_deployment_v1.api]\n",
        "  depends_on = [kubernetes_deployment_v1 . api]\n",
        '  depends_on = ["kubernetes_deployment_v1.api"]\n',
        '  data = { id = "${kubernetes_deployment_v1.api.metadata[0].name}" }\n',
        "  data = { id = kubernetes_deployment_v1.api[0].id }\n",
    ):
        with subtests.test(dependency):
            assert _messages(_typed("kubernetes_secret_v1", "keys", extra=dependency) + _deployment(_KEY_REF)) == []
    account = _typed(
        "kubernetes_service_account_v1", "runner", extra="  depends_on = [google_service_account_iam_member.bind]\n"
    )
    assert _messages(account + _binding("voice/runner")) == []


def test_keeps_forward_dependencies_and_similar_addresses() -> None:
    owner = _typed(
        "kubernetes_secret_v1",
        "keys",
        extra='  depends_on = [kubernetes_deployment_v1.api_v2]\n  data = { id = "kubernetes_deployment_v1.api", value = var.settings[0].kubernetes_deployment_v1.api }\n',
    )
    assert len(_messages(owner + _deployment(_KEY_REF, extra="  depends_on = [kubernetes_secret_v1.keys]\n"))) == 1


def test_issuer_solver_with_a_computed_spec_key_keeps_the_gateway_name() -> None:
    solver = 'acme = { solvers = [{ http01 = { gatewayHTTPRoute = { parentRefs = [{ name = "edge", namespace = "voice" }] } } }] }'
    issuer = _manifest("ClusterIssuer", "acme", spec=solver).replace("    spec", '    "${var.key}"')
    assert _messages(_gateway("Gateway", "edge") + issuer) == []


def test_compares_an_input_namespace_with_its_local_alias() -> None:
    owner = _typed("kubernetes_secret_v1", "keys", namespace="local.space")
    reader = _deployment(_KEY_REF).replace('namespace = "voice"', "namespace = var.namespace")
    aliases = "locals {\n  space = local.primary\n  primary = var.namespace\n}\n"
    files = {Path("main.tf"): reader, Path("secrets.tf"): owner, Path("locals.tf"): aliases}
    (message,) = _messages(reader, session=TerraformSession(files))
    assert "use kubernetes_secret_v1.keys.metadata[0].name" in message
    assert _messages(aliases + owner + reader.replace("var.namespace", "var.other")) == []


def test_skips_an_indirect_reverse_dependency_across_files() -> None:
    reader = _deployment(_KEY_REF)
    owner = _typed("kubernetes_secret_v1", "keys", extra="  data = { id = local.client_id }\n")
    aliases = (
        'locals {\n  client_id = "app-${local.client}"\n  client = kubernetes_deployment_v1.api.metadata[0].name\n}\n'
    )
    files = {Path("main.tf"): reader, Path("secrets.tf"): owner, Path("locals.tf"): aliases}
    assert _messages(reader, session=TerraformSession(files)) == []
    other = reader.replace('"api"', '"worker"')
    both = files | {Path("main.tf"): reader + other}
    (message,) = _messages(reader + other, session=TerraformSession(both))
    assert "use kubernetes_secret_v1.keys.metadata[0].name" in message


def test_skips_reverse_dependencies_through_resources_and_data() -> None:
    owner = _typed("kubernetes_secret_v1", "keys", extra="  depends_on = [terraform_data.ready]\n")
    bridge = (
        'resource "terraform_data" "ready" { input = data.kubernetes_service_v1.peer.id }\n'
        'data "kubernetes_service_v1" "peer" { depends_on = [kubernetes_deployment_v1.api] }\n'
    )
    assert _messages(bridge + owner + _deployment(_KEY_REF)) == []


def test_skips_a_reverse_dependency_through_an_ephemeral_resource() -> None:
    owner = _typed("kubernetes_secret_v1", "keys", extra="  data_wo = { id = ephemeral.random_password.key.result }\n")
    password = 'ephemeral "random_password" "key" { depends_on = [kubernetes_deployment_v1.api] }\n'
    assert _messages(password + owner + _deployment(_KEY_REF)) == []
    (message,) = _messages(password.replace(".api", ".worker") + owner + _deployment(_KEY_REF))
    assert "use kubernetes_secret_v1.keys.metadata[0].name" in message


def test_skips_an_identity_binding_read_through_a_local() -> None:
    account = _typed(
        "kubernetes_service_account_v1", "runner", extra="  automount_service_account_token = local.ready\n"
    )
    alias = 'locals { ready = google_service_account_iam_member.bind.id != "" }\n'
    assert _messages(alias + account + _binding("voice/runner")) == []


def test_only_follows_reachable_traversals(subtests: pytest.Subtests) -> None:
    owner = _typed("kubernetes_secret_v1", "keys", extra="  data = { id = local.client_id }\n")
    for value in (
        '"$${kubernetes_deployment_v1.api.id}"',
        "local.client_id",
        "var.settings[0].local.other",
        "data.kubernetes_deployment_v1.api.id",
        "kubernetes_deployment_v1.api_v2.id",
    ):
        with subtests.test(value):
            aliases = f"locals {{\n  client_id = {value}\n  other = kubernetes_deployment_v1.api.id\n}}\n"
            assert len(_messages(aliases + owner + _deployment(_KEY_REF))) == 1
