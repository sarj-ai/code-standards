from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.namespace_reference_fixes import fix_namespace_references, has_namespace_reference_candidate
from sarj_iac_lint.rules.require_namespace_reference import RequireNamespaceReference


_NAMESPACE = 'resource "kubernetes_namespace_v1" "app" {\n  metadata {\n    name = local.app_namespace\n  }\n}\n'
_LOCALS = 'locals {\n  app_namespace = "app"\n}\n'


def _findings(tmp_path: Path, files: dict[str, str]) -> list[tuple[str, int]]:
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    return [
        (diagnostic.path.name, diagnostic.line)
        for diagnostic in analyze([RequireNamespaceReference.id], sorted(tmp_path.iterdir()))
    ]


def _project_fix(root: Path, path: Path, source: str) -> str:
    sources = {item: item.read_text() for item in sorted(root.iterdir()) if item.is_file()}
    return fix_namespace_references(sources, selected=tuple(sources)).get(path, source)


def _apply_fix(tmp_path: Path, files: dict[str, str], *, selected: tuple[str, ...] | None = None) -> dict[str, str]:
    written: dict[Path, str] = {}
    for name, text in files.items():
        path = tmp_path / name
        path.write_text(text)
        written[path] = text
    chosen = tuple(written) if selected is None else tuple(tmp_path / name for name in selected)
    changed = fix_namespace_references(written, selected=chosen)
    return {path.name: changed.get(path, text) for path, text in written.items()}


def test_documented_examples() -> None:
    verify_native_rule(RequireNamespaceReference, analyze, fix=_project_fix)


def test_reports_repeated_name_in_a_sibling_file(tmp_path: Path) -> None:
    service = 'resource "kubernetes_service_v1" "api" {\n  metadata {\n    namespace = local.app_namespace\n  }\n}\n'

    assert _findings(tmp_path, {"namespace.tf": _NAMESPACE, "service.tf": service}) == [("service.tf", 3)]


def test_reports_metadata_object_in_a_manifest(tmp_path: Path) -> None:
    manifest = (
        'resource "kubernetes_manifest" "route" {\n'
        "  manifest = {\n"
        '    kind     = "HTTPRoute"\n'
        '    metadata = { name = "route", namespace = local.app_namespace }\n'
        "  }\n"
        "}\n"
    )

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + manifest}) == [("main.tf", 7)]


@pytest.mark.parametrize(
    "body",
    [
        "  metadata {\n    namespace = kubernetes_namespace_v1.app.metadata[0].name\n  }\n",
        "  metadata {\n    namespace = local.other_namespace\n  }\n",
        '  subject {\n    namespace = local.app_namespace\n  }\n  role_ref {\n    name = "view"\n  }\n',
        "  provider = kubernetes.other\n  metadata {\n    namespace = local.app_namespace\n  }\n",
    ],
    ids=["reference", "different-name", "subject-namespace", "other-cluster"],
)
def test_keeps_referenced_or_unrelated_namespaces(tmp_path: Path, body: str) -> None:
    resource = f'resource "kubernetes_role_binding_v1" "view" {{\n{body}}}\n'

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + resource}) == []


@pytest.mark.parametrize(
    "namespace",
    [
        _NAMESPACE.replace("{\n  metadata", "{\n  count = 1\n  metadata", 1),
        _NAMESPACE.replace("{\n  metadata", "{\n  for_each = local.apps\n  metadata", 1),
        'resource "kubernetes_namespace_v1" "app" {\n  metadata {\n    name = "${local.prefix}-app"\n  }\n}\n',
        _NAMESPACE + _NAMESPACE.replace('"app"', '"copy"'),
    ],
    ids=["counted", "for-each", "derived-name", "ambiguous"],
)
def test_skips_namespaces_without_one_plain_name(tmp_path: Path, namespace: str) -> None:
    service = 'resource "kubernetes_service_v1" "api" {\n  metadata {\n    namespace = local.app_namespace\n  }\n}\n'

    assert _findings(tmp_path, {"main.tf": namespace + service}) == []


def test_reports_literal_namespace_and_top_level_argument(tmp_path: Path) -> None:
    namespace = 'resource "kubernetes_namespace" "edge" {\n  metadata {\n    name = "edge"\n  }\n}\n'
    release = 'resource "helm_release" "proxy" {\n  name      = "proxy"\n  namespace = "edge"\n}\n'

    assert _findings(tmp_path, {"main.tf": namespace + release}) == [("main.tf", 8)]


def test_ignores_modules_in_other_directories(tmp_path: Path) -> None:
    child = tmp_path / "child"
    child.mkdir()
    (child / "main.tf").write_text(_NAMESPACE)
    service = 'resource "kubernetes_service_v1" "api" {\n  metadata {\n    namespace = local.app_namespace\n  }\n}\n'

    assert _findings(tmp_path, {"main.tf": service}) == []


@pytest.mark.parametrize(
    "order",
    ["  depends_on = [kubernetes_namespace_v1.app]\n", "  depends_on = [kubernetes_secret_v1.token]\n"],
    ids=["namespace", "another-object"],
)
def test_reports_a_repeated_name_that_depends_on_orders(tmp_path: Path, order: str) -> None:
    job = (
        f'resource "kubernetes_job_v1" "seed" {{\n  metadata {{\n    namespace = local.app_namespace\n  }}\n{order}}}\n'
    )

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + job}) == [("main.tf", 8)]


@pytest.mark.parametrize(("count", "lines"), [("var.enabled ? 1 : 0", [10]), ("1", [])], ids=["same", "different"])
def test_reports_a_counted_namespace_only_under_the_same_count(tmp_path: Path, count: str, lines: list[int]) -> None:
    namespace = _NAMESPACE.replace("{\n  metadata", "{\n  count = var.enabled ? 1 : 0\n  metadata", 1)
    service = f'resource "kubernetes_service_v1" "api" {{\n  count = {count}\n  metadata {{\n    namespace = local.app_namespace\n  }}\n}}\n'

    assert _findings(tmp_path, {"main.tf": namespace + service}) == [("main.tf", line) for line in lines]


def test_ignores_resources_outside_kubernetes(tmp_path: Path) -> None:
    alarm = 'resource "aws_cloudwatch_metric_alarm" "errors" {\n  namespace = local.app_namespace\n}\n'

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + alarm}) == []


def test_reports_objects_on_the_same_provider_alias(tmp_path: Path) -> None:
    namespace = _NAMESPACE.replace("{\n  metadata", "{\n  provider = kubernetes.data\n  metadata", 1)
    release = 'resource "helm_release" "api" {\n  provider  = helm.data\n  namespace = local.app_namespace\n}\n'

    assert _findings(tmp_path, {"main.tf": namespace + release}) == [("main.tf", 9)]


_RELEASE = (
    'resource "helm_release" "operator" {\n  name             = "operator"\n  namespace        = "operators"\n'
    "  create_namespace = true\n}\n"
)
_ISSUER = (
    'resource "kubernetes_manifest" "issuer" {\n  manifest = {\n    metadata = { name = "ca", namespace = "operators" }\n'
    "  }\n}\n"
)


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        (_RELEASE + _ISSUER, [7]),
        (_RELEASE + _RELEASE.replace("true", "false").replace('"operator" {', '"addon" {'), [8]),
        (_RELEASE, []),
        (_RELEASE.replace("true", "false") + _ISSUER, []),
        (_RELEASE.replace("true", "var.create") + _ISSUER, []),
        (_RELEASE.replace("{\n", "{\n  count = 1\n", 1) + _ISSUER, []),
        (_RELEASE + _RELEASE.replace('"operator" {', '"copy" {') + _ISSUER, []),
        (_RELEASE.replace("{\n", "{\n  provider = helm.data\n", 1) + _ISSUER, []),
    ],
    ids=[
        "manifest",
        "second-release",
        "own-name",
        "not-created",
        "maybe-created",
        "counted",
        "ambiguous",
        "other-cluster",
    ],
)
def test_a_release_that_creates_the_namespace_declares_it(tmp_path: Path, source: str, lines: list[int]) -> None:
    assert [line for _, line in _findings(tmp_path, {"main.tf": source})] == lines


def test_a_namespace_resource_counts_before_a_release(tmp_path: Path) -> None:
    namespace = 'resource "kubernetes_namespace_v1" "operators" {\n  metadata {\n    name = "operators"\n  }\n}\n'
    copy = namespace.replace('"operators" {', '"copy" {')

    assert _findings(tmp_path, {"main.tf": _RELEASE + namespace + _ISSUER}) == [("main.tf", 3), ("main.tf", 12)]
    assert _findings(tmp_path, {"main.tf": _RELEASE + namespace + copy + _ISSUER}) == []


@pytest.mark.parametrize(
    ("metadata", "lines"),
    [
        ('{ labels = { app = "api" }, namespace = local.app_namespace }', [7]),
        ('{ namespace = local.app_namespace == "a" ? "b" : "c" }', []),
        ("{ labels = { namespace = local.app_namespace } }", []),
    ],
    ids=["after-nested-object", "comparison", "label"],
)
def test_reads_only_the_namespace_of_a_metadata_object(tmp_path: Path, metadata: str, lines: list[int]) -> None:
    manifest = f'resource "kubernetes_manifest" "route" {{\n  manifest = {{\n    metadata = {metadata}\n  }}\n}}\n'

    assert [line for _, line in _findings(tmp_path, {"main.tf": _NAMESPACE + manifest})] == lines


def test_ignores_a_resource_without_labels(tmp_path: Path) -> None:
    assert _findings(tmp_path, {"main.tf": _NAMESPACE + "resource {\n  namespace = local.app_namespace\n}\n"}) == []


def test_fixes_sibling_file_manifest_and_drops_depends_on_idempotently(tmp_path: Path) -> None:
    service = (
        "# Keep top comment\n"
        'resource "kubernetes_manifest" "route" {\n'
        "  manifest = {\n"
        '    apiVersion = "gateway.networking.k8s.io/v1"\n'
        '    kind       = "HTTPRoute"\n'
        "    metadata = {\n"
        '      name      = "route"\n'
        "      namespace = local.app_namespace # keep inline\n"
        "      labels    = { namespace = local.app_namespace }\n"
        "    }\n"
        "    spec = {\n"
        '      parametersRef = { name = "cfg", namespace = local.app_namespace }\n'
        "    }\n"
        "  }\n"
        "  depends_on = [kubernetes_namespace_v1.app, kubernetes_secret_v1.tls]\n"
        "}\n"
    )
    expected = (
        "# Keep top comment\n"
        'resource "kubernetes_manifest" "route" {\n'
        "  manifest = {\n"
        '    apiVersion = "gateway.networking.k8s.io/v1"\n'
        '    kind       = "HTTPRoute"\n'
        "    metadata = {\n"
        '      name      = "route"\n'
        "      namespace = kubernetes_namespace_v1.app.metadata[0].name # keep inline\n"
        "      labels    = { namespace = local.app_namespace }\n"
        "    }\n"
        "    spec = {\n"
        '      parametersRef = { name = "cfg", namespace = local.app_namespace }\n'
        "    }\n"
        "  }\n"
        "  depends_on = [kubernetes_secret_v1.tls]\n"
        "}\n"
    )
    files = {"namespace.tf": _LOCALS + _NAMESPACE, "route.tf": service}
    fixed = _apply_fix(tmp_path, files, selected=("route.tf",))
    assert fixed["namespace.tf"] == files["namespace.tf"]
    assert fixed["route.tf"] == expected
    assert _apply_fix(tmp_path, fixed, selected=("route.tf",)) == fixed
    assert _findings(tmp_path, fixed) == []


def test_fixes_helm_release_namespace_and_multiline_depends_on(tmp_path: Path) -> None:
    files = {
        "main.tf": (
            _RELEASE + 'resource "kubernetes_manifest" "issuer" {\n'
            "  manifest = {\n"
            '    metadata = { name = "ca", namespace = "operators" }\n'
            "  }\n"
            "  depends_on = [\n"
            "    helm_release.operator,\n"
            "    kubernetes_secret_v1.ca,\n"
            "  ]\n"
            "}\n"
        )
    }
    fixed = _apply_fix(tmp_path, files)
    assert "namespace = helm_release.operator.namespace" in fixed["main.tf"]
    assert "helm_release.operator," not in fixed["main.tf"]
    assert "kubernetes_secret_v1.ca," in fixed["main.tf"]
    assert _findings(tmp_path, fixed) == []


@pytest.mark.parametrize(
    "files",
    [
        {
            "main.tf": (
                _LOCALS
                + _NAMESPACE.replace("{\n  metadata", "{\n  count = var.enabled ? 1 : 0\n  metadata", 1)
                + 'resource "kubernetes_service_v1" "api" {\n'
                "  count = var.enabled ? 1 : 0\n"
                "  metadata {\n    namespace = local.app_namespace\n  }\n}\n"
            )
        },
        {
            "main.tf": (
                _LOCALS + 'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n    name = local.app_namespace\n  }\n"
                "  depends_on = [kubernetes_service_v1.api]\n}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n    namespace = local.app_namespace\n  }\n}\n"
            )
        },
        {
            "main.tf": (
                _LOCALS
                + _NAMESPACE.replace("}\n", "  depends_on = [kubernetes_secret_v1.cred]\n}\n", 1)
                + 'resource "kubernetes_secret_v1" "cred" {\n'
                "  metadata {\n    name = kubernetes_config_map_v1.cfg.metadata[0].name\n  }\n}\n"
                + 'resource "kubernetes_config_map_v1" "cfg" {\n'
                "  metadata {\n    namespace = local.app_namespace\n  }\n}\n"
            )
        },
        {
            "main.tf": (
                _RELEASE + 'resource "kubernetes_secret_v1" "db_creds" {\n'
                "  metadata {\n"
                '    name      = "db-creds"\n'
                '    namespace = "operators"\n'
                "  }\n}\n"
            )
        },
        {
            "main.tf": (
                'provider "kubernetes" {\n'
                "  host = kubernetes_service_v1.proxy.status[0].load_balancer[0].ingress[0].hostname\n"
                "}\n" + _LOCALS + _NAMESPACE + 'resource "kubernetes_service_v1" "proxy" {\n'
                "  metadata {\n"
                '    name      = "proxy"\n'
                "    namespace = local.app_namespace\n"
                "  }\n}\n"
            )
        },
        {
            "main.tf": (
                'ephemeral "vault_kv_secret_v2" "creds" {\n'
                '  mount = "secret"\n'
                "  name  = kubernetes_config_map_v1.cfg.metadata[0].name\n"
                "}\n" + _LOCALS + 'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                "    name   = local.app_namespace\n"
                "    labels = { token = ephemeral.vault_kv_secret_v2.creds.data_json }\n"
                "  }\n}\n" + 'resource "kubernetes_config_map_v1" "cfg" {\n'
                "  metadata {\n"
                '    name      = "cfg"\n'
                "    namespace = local.app_namespace\n"
                "  }\n}\n"
            )
        },
        {
            "ns.tf": _LOCALS + _NAMESPACE,
            "broken.tf": (
                "locals { x = 1 }}\n"
                'resource "kubernetes_namespace_v1" "dup" {\n'
                "  metadata {\n    name = local.app_namespace\n  }\n}\n"
            ),
            "svc.tf": (
                'resource "kubernetes_service_v1" "api" {\n  metadata {\n    namespace = local.app_namespace\n  }\n}\n'
            ),
        },
        {
            "main.tf": (
                _LOCALS + _NAMESPACE + 'resource "kubernetes_manifest" "dynamic" {\n'
                "  manifest = {\n"
                "    metadata = { for namespace in var.items : namespace => var.flag ? namespace : local.app_namespace }\n"
                "  }\n}\n"
            )
        },
        {
            "main.tf": (
                'provider "kubernetes" {\n'
                '  alias = "east"\n'
                "  host  = kubernetes_service_v1.proxy.status[0].load_balancer[0].ingress[0].hostname\n"
                "}\n"
                'module "bootstrap" {\n'
                '  source = "./bootstrap"\n'
                "  providers = {\n"
                "    kubernetes = kubernetes.east\n"
                "  }\n"
                "}\n"
                + _LOCALS
                + _NAMESPACE.replace("}\n", "  depends_on = [module.bootstrap]\n}\n", 1)
                + 'resource "kubernetes_service_v1" "proxy" {\n'
                "  metadata {\n"
                '    name      = "proxy"\n'
                "    namespace = local.app_namespace\n"
                "  }\n}\n"
            )
        },
        {
            "main.tf": (
                'provider "kubernetes" {\n'
                "  host = kubernetes_service_v1.proxy.status[0].load_balancer[0].ingress[0].hostname\n"
                "}\n"
                'provider "kubernetes" {\n'
                '  alias = "bootstrap"\n'
                "}\n"
                'module "child" {\n'
                '  source = "./child"\n'
                "}\n" + _LOCALS + 'resource "kubernetes_namespace_v1" "app" {\n'
                "  provider = kubernetes.bootstrap\n"
                "  metadata {\n    name = local.app_namespace\n  }\n"
                "  depends_on = [module.child]\n}\n"
                'resource "kubernetes_service_v1" "proxy" {\n'
                "  provider = kubernetes.bootstrap\n"
                "  metadata {\n    namespace = local.app_namespace\n  }\n}\n"
            )
        },
        {
            "main.tf": (
                _LOCALS + _NAMESPACE + 'resource "kubernetes_manifest" "svc" {\n'
                "  manifest = {\n"
                '    apiVersion = "v1"\n'
                '    kind       = "Service"\n'
                '    metadata   = { name = "svc" }\n'
                "    spec = {\n"
                "      items = [\n"
                "        for metadata in var.items : var.use_existing ? metadata : {\n"
                "          namespace = local.app_namespace\n"
                "        }\n"
                "      ]\n"
                "    }\n"
                "  }\n}\n"
            )
        },
        {
            "main.tf": (
                "locals {\n  app_namespace = random_id.ns.hex\n}\n"
                + _NAMESPACE
                + 'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n    namespace = local.app_namespace\n  }\n}\n"
            )
        },
        {
            "main.tf": (
                _LOCALS + _NAMESPACE + 'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n    namespace = local.app_namespace\n  }\n"
                "  depends_on = [kubernetes_namespace_v1.app] # keep ordering note\n}\n"
            )
        },
        {
            "main.tf": (
                _LOCALS + _NAMESPACE + 'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                "    namespace = local.app_namespace # sarj-noqa: SARJ257 -- intentional\n"
                "  }\n}\n"
            )
        },
        {
            "main.tf": (
                _LOCALS + _NAMESPACE + 'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n    namespace = local.app_namespace\n  }\n}\n"
            ),
            "override.tf": 'locals {\n  x = "1"\n}\n',
        },
        {
            "main.tf": (
                _LOCALS + _NAMESPACE + 'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n    namespace = local.app_namespace\n  }\n}\n"
            ),
            "extra.tf.json": '{"locals": {"x": "1"}}\n',
        },
        {
            "main.tf": (
                'provider "kubernetes" {\n'
                '  alias = "east"\n'
                "  host  = kubernetes_service_v1.proxy.status[0].load_balancer[0].ingress[0].hostname\n"
                "}\n"
                'module "bootstrap" {\n'
                '  source = "./bootstrap"\n'
                "  providers = {\n"
                "    kubernetes : kubernetes.east\n"
                "  }\n"
                "}\n" + _LOCALS + 'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n    name = local.app_namespace\n  }\n"
                "  depends_on = [module.bootstrap]\n"
                "}\n"
                'resource "kubernetes_service_v1" "proxy" {\n'
                "  metadata {\n    namespace = local.app_namespace\n  }\n"
                "}\n"
            )
        },
        {
            "main.tf": (
                _LOCALS + _NAMESPACE + 'resource "kubernetes_manifest" "svc" {\n'
                "  manifest = {\n"
                '    apiVersion = "v1"\n'
                '    kind       = "Service"\n'
                '    metadata   = { name = "svc" }\n'
                "    spec = {\n"
                "      items = [\n"
                "        for metadata in var.groups : [\n"
                "          for x in\n"
                "          metadata : {\n"
                "            namespace = local.app_namespace\n"
                "          }\n"
                "        ]\n"
                "      ]\n"
                "    }\n"
                "  }\n"
                "}\n"
            )
        },
        {
            "main.tf": (
                _LOCALS + _NAMESPACE + 'resource "kubernetes_manifest" "svc" {\n'
                "  manifest = {\n"
                '    apiVersion = "v1"\n'
                '    kind       = "Service"\n'
                '    metadata   = { name = "svc" }\n'
                "    spec = {\n"
                "      items = [\n"
                "        for metadata in var.items : (\n"
                "          var.flag ?\n"
                "          var.fallback ||\n"
                "          metadata : {\n"
                "            namespace = local.app_namespace\n"
                "          }\n"
                "        )\n"
                "      ]\n"
                "    }\n"
                "  }\n"
                "}\n"
            )
        },
        {
            "main.tf": (
                _LOCALS + _NAMESPACE + 'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n    namespace = local.app_namespace\n  }\n"
                "  depends_on = [\n"
                "    kubernetes_namespace_v1.app, kubernetes_secret_v1.ca,\n"
                "    kubernetes_namespace_v1.app,\n"
                "  ]\n"
                "}\n"
            )
        },
        {
            "main.tf": (
                "terraform {\n"
                "  required_providers {\n"
                '    kubernetes = { source = "hashicorp/kubernetes" }\n'
                '    k8s_dr     = { source = "hashicorp/kubernetes" }\n'
                "  }\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "dr_app" {\n'
                "  provider = k8s_dr\n"
                '  metadata {\n    name = "app"\n  }\n'
                "}\n"
                'resource "kubernetes_service_v1" "primary_api" {\n'
                '  metadata {\n    namespace = "app"\n  }\n'
                "}\n"
            )
        },
        {
            "main.tf": (
                "terraform {\n"
                "  required_providers {\n"
                '    kubernetes = { source = "hashicorp/kubernetes" }\n'
                '    k8s_dr     = { source = "hashicorp/kubernetes" }\n'
                "  }\n"
                "}\n"
                'provider "kubernetes" {\n  alias = "k8s_dr"\n}\n'
                'provider "k8s_dr" {}\n'
                'resource "kubernetes_namespace_v1" "prod" {\n'
                "  provider = kubernetes.k8s_dr\n"
                '  metadata {\n    name = "app"\n  }\n'
                "}\n"
                'resource "kubernetes_service_v1" "dr_api" {\n'
                "  provider = k8s_dr\n"
                '  metadata {\n    namespace = "app"\n  }\n'
                "}\n"
            )
        },
        {
            "main.tf": (
                'resource "kubernetes_namespace_v1" "app" {\n'
                '  metadata {\n    name = "app"\n  }\n'
                "}\n"
                'resource "helm_release" "a" {\n'
                '  name /* x */ = "a"\n'
                '  namespace    = "app"\n'
                "  depends_on   = [kubernetes_namespace_v1.app]\n"
                "}\n"
            )
        },
        {
            "main.tf": (
                'resource "kubernetes_namespace_v1" "app" {\n'
                '  metadata {\n    name = "app"\n  }\n'
                "}\n"
                'resource "helm_release" "a" {\n'
                "  name       = /* multi\n"
                '    line */ "a"\n'
                '  namespace  = "app"\n'
                "  depends_on = [kubernetes_namespace_v1.app]\n"
                "}\n"
            )
        },
        {
            "main.tf": (
                'resource "kubernetes_namespace_v1" "app" {\n'
                '  metadata {\n    name = "app"\n  }\n'
                "}\n"
                'resource "helm_release" "a" {\n'
                '  name = "a"\n'
                "  chart = <<-EOT\n"
                "    ${join(\n"
                '  "-",\n'
                '  ["a", "b"]\n'
                ")}\n"
                "  EOT\n"
                '  namespace  = "app"\n'
                "  depends_on = [kubernetes_namespace_v1.app]\n"
                "}\n"
            )
        },
        {
            "main.tf": (
                'resource "kubernetes_namespace_v1" "app" {\n'
                '  metadata {\n    name = "app"\n  }\n'
                "}\n"
                "import {\n"
                "  to = kubernetes_namespace_v1.app\n"
                "  id = kubernetes_service_v1.api.metadata[0].name\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                '    name      = "api"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            )
        },
    ],
    ids=[
        "counted-namespace",
        "direct-cycle",
        "indirect-cycle",
        "helm-release-without-prior-dependency",
        "provider-cycle",
        "ephemeral-cycle",
        "unbalanced-sibling-file",
        "metadata-for-expression-ternary",
        "module-explicit-provider-cycle",
        "module-implicit-provider-cycle",
        "ternary-metadata-variable-object",
        "unknown-local-at-plan-time",
        "commented-depends-on",
        "suppressed-finding",
        "override-file",
        "tf-json-in-module",
        "module-colon-provider-cycle",
        "for-in-list-metadata-variable",
        "ternary-in-parens-metadata-variable",
        "duplicate-depends-on-shared-line",
        "distinct-required-provider-local-name",
        "aliased-default-vs-custom-provider-collision",
        "inline-comment-before-equals-realign",
        "multiline-comment-before-value-realign",
        "interpolated-heredoc-realign",
        "import-block-dynamic-id-cycle",
    ],
)
def test_refuses_unsafe_namespace_reference_fixes(tmp_path: Path, files: dict[str, str]) -> None:
    assert _apply_fix(tmp_path, files) == files


def test_removes_duplicate_depends_on_entries_and_realigns_attributes(tmp_path: Path) -> None:
    files = {
        "main.tf": (
            _LOCALS + _NAMESPACE + 'resource "helm_release" "app" {\n'
            '  name       = "app"\n'
            '  chart      = "./chart"\n'
            "  namespace  = local.app_namespace\n"
            "  depends_on = [kubernetes_namespace_v1.app]\n"
            "}\n"
            'resource "kubernetes_service_v1" "api" {\n'
            "  metadata {\n"
            "    namespace = local.app_namespace\n"
            "  }\n"
            "  depends_on = [\n"
            "    kubernetes_namespace_v1.app,\n"
            "    kubernetes_namespace_v1.app,\n"
            "    kubernetes_secret_v1.ca,\n"
            "  ]\n"
            "}\n"
        )
    }
    fixed = _apply_fix(tmp_path, files)
    assert (
        '  name      = "app"\n  chart     = "./chart"\n  namespace = kubernetes_namespace_v1.app.metadata[0].name\n'
        in fixed["main.tf"]
    )
    assert "kubernetes_namespace_v1.app," not in fixed["main.tf"]
    assert "kubernetes_secret_v1.ca," in fixed["main.tf"]
    assert _findings(tmp_path, fixed) == []


def test_realign_stops_at_multiline_attributes_and_comments(tmp_path: Path) -> None:
    files = {
        "main.tf": (
            _LOCALS + _NAMESPACE + 'resource "helm_release" "app" {\n'
            '  name      = "app"\n'
            "  namespace = local.app_namespace\n"
            "  values = [\n"
            '    "a",\n'
            "  ]\n"
            "  depends_on = [kubernetes_namespace_v1.app]\n"
            '  chart      = "./chart"\n'
            "}\n"
            'resource "kubernetes_secret_v1" "s" {\n'
            "  metadata {\n"
            '    name      = "s"\n'
            "    namespace = local.app_namespace\n"
            "  }\n"
            "  immutable  = true\n"
            "  depends_on = [kubernetes_namespace_v1.app]\n"
            "  data = {\n"
            '    a = "1"\n'
            "  }\n"
            "}\n"
            'resource "helm_release" "commented" {\n'
            '  name = "a[b"\n'
            "  # ]\n"
            "  namespace  = local.app_namespace\n"
            "  depends_on = [kubernetes_namespace_v1.app]\n"
            "}\n"
        )
    }
    fixed = _apply_fix(tmp_path, files)
    assert "  values = [\n" in fixed["main.tf"]
    assert '  chart = "./chart"\n' in fixed["main.tf"]
    assert "  immutable = true\n  data = {\n" in fixed["main.tf"]
    assert '  name = "a[b"\n  # ]\n  namespace = kubernetes_namespace_v1.app.metadata[0].name\n' in fixed["main.tf"]
    assert _findings(tmp_path, fixed) == []


def test_realign_handles_multiline_depends_on_heredoc_and_block_comments(tmp_path: Path) -> None:
    files = {
        "main.tf": (
            _LOCALS + _NAMESPACE + 'resource "helm_release" "multiline_dep" {\n'
            '  name = "app"\n'
            "  depends_on = [\n"
            "    kubernetes_namespace_v1.app,\n"
            "  ]\n"
            "  namespace = local.app_namespace\n"
            "}\n"
            'resource "helm_release" "heredoc" {\n'
            '  name       = "app"\n'
            "  chart      = <<-EOT\n"
            "    ./chart\n"
            "  EOT\n"
            "  namespace  = local.app_namespace\n"
            "  depends_on = [kubernetes_namespace_v1.app]\n"
            "}\n"
            'resource "helm_release" "trailing_comment" {\n'
            '  name       = "app" /* comment\n'
            "    continues */\n"
            "  namespace  = local.app_namespace\n"
            "  depends_on = [kubernetes_namespace_v1.app]\n"
            "}\n"
        )
    }
    fixed = _apply_fix(tmp_path, files)
    assert '  name      = "app"\n  namespace = kubernetes_namespace_v1.app.metadata[0].name\n' in fixed["main.tf"]
    assert (
        '  name      = "app"\n  chart     = <<-EOT\n    ./chart\n  EOT\n'
        "  namespace = kubernetes_namespace_v1.app.metadata[0].name\n" in fixed["main.tf"]
    )
    assert (
        '  name      = "app" /* comment\n    continues */\n'
        "  namespace = kubernetes_namespace_v1.app.metadata[0].name\n" in fixed["main.tf"]
    )
    assert _findings(tmp_path, fixed) == []


def test_rewrites_namespace_after_legacy_splat_and_matches_kubectl_provider(tmp_path: Path) -> None:
    files = {
        "main.tf": (
            'resource "kubernetes_namespace_v1" "app" {\n'
            "  provider = kubernetes.east\n"
            '  metadata {\n    name = "app"\n  }\n'
            "}\n"
            'resource "kubectl_manifest" "m" {\n'
            "  provider = kubectl.east\n"
            "  manifest = {\n"
            '    apiVersion = "v1"\n'
            '    kind       = "ConfigMap"\n'
            "    metadata = {\n"
            "      x         = var.items.*\n"
            '      namespace = "app"\n'
            "    }\n"
            "  }\n"
            "}\n"
        )
    }
    fixed = _apply_fix(tmp_path, files)
    assert "namespace = kubernetes_namespace_v1.app.metadata[0].name" in fixed["main.tf"]
    assert _findings(tmp_path, fixed) == []


@pytest.mark.parametrize(
    ("case", "hcl"),
    [
        (
            "multi-token-heredoc-realign",
            _LOCALS + _NAMESPACE + 'resource "helm_release" "a" {\n'
            '  name       = "a"\n'
            '  chart      = var.flag ? "a" : <<-EOT\n'
            "    ./chart\n"
            "  EOT\n"
            "  namespace  = local.app_namespace\n"
            "  depends_on = [kubernetes_namespace_v1.app]\n"
            "}\n",
        ),
        (
            "multiline-comment-before-heredoc",
            _LOCALS + _NAMESPACE + 'resource "helm_release" "a" {\n'
            "  chart      = /* multi\n"
            "    line */ <<-EOT\n"
            "    ./chart\n"
            "  EOT\n"
            "  namespace  = local.app_namespace\n"
            "  depends_on = [kubernetes_namespace_v1.app]\n"
            "}\n",
        ),
        (
            "multiline-comment-in-template-string",
            _LOCALS + _NAMESPACE + 'resource "helm_release" "a" {\n'
            '  name       = "prefix-${/* multi\n'
            '    line */ "a"}"\n'
            "  namespace  = local.app_namespace\n"
            "  depends_on = [kubernetes_namespace_v1.app]\n"
            "}\n",
        ),
        (
            "multiline-dot-traversal-local-cycle",
            (
                "locals {\n"
                "  dep = (\n"
                "    kubernetes_service_v1\n"
                "    .api\n"
                "    .metadata[0].name\n"
                "  )\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name   = "app"\n'
                "    labels = { dep = local.dep }\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                '    name      = "api"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "multiline-dot-traversal-unknown-namespace",
            (
                "locals {\n"
                "  app_namespace = (\n"
                "    random_id\n"
                "    .ns\n"
                "    .hex\n"
                "  )\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n    name = local.app_namespace\n  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                '  metadata {\n    name = "api"\n    namespace = local.app_namespace\n  }\n'
                "}\n"
            ),
        ),
        (
            "commented-dot-module-provider-cycle",
            (
                'provider "kubernetes" {\n'
                '  alias = "east"\n'
                "  host  = kubernetes_service_v1.proxy.status[0].load_balancer[0].ingress[0].hostname\n"
                "}\n"
                'module "bootstrap" {\n'
                '  source = "./bootstrap"\n'
                "  providers = {\n"
                "    kubernetes = kubernetes /* east */ .east\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                '  metadata {\n    name = "app"\n  }\n'
                "  depends_on = [module.bootstrap]\n"
                "}\n"
                'resource "kubernetes_service_v1" "proxy" {\n'
                '  metadata {\n    name = "proxy"\n    namespace = "app"\n  }\n'
                "}\n"
            ),
        ),
        (
            "spaced-dot-resource-provider-cycle",
            (
                'provider "kubernetes" {\n'
                '  alias = "east"\n'
                "  host  = kubernetes_service_v1.proxy.status[0].load_balancer[0].ingress[0].hostname\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  provider = kubernetes /* east */ .east\n"
                '  metadata {\n    name = "app"\n  }\n'
                "}\n"
                'resource "kubernetes_service_v1" "proxy" {\n'
                "  provider = kubernetes.east\n"
                '  metadata {\n    name = "proxy"\n    namespace = "app"\n  }\n'
                "}\n"
            ),
        ),
        (
            "leading-block-comment-before-attr",
            _LOCALS + _NAMESPACE + 'resource "helm_release" "a" {\n'
            '  /* c */ name = "a"\n'
            "  namespace    = local.app_namespace\n"
            "  depends_on   = [kubernetes_namespace_v1.app]\n"
            "}\n",
        ),
        (
            "trailing-dot-middle-token-local-cycle",
            (
                "locals {\n"
                "  dep = (\n"
                "    kubernetes_service_v1\n"
                "    .api.\n"
                "    metadata[0].name\n"
                "  )\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name   = "app"\n'
                "    labels = { dep = local.dep }\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                '    name      = "api"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "trailing-dot-data-source-cycle",
            (
                'data "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                "    name = kubernetes_service_v1.real.metadata[0].name\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name   = "app"\n'
                "    labels = {\n"
                "      dep = (\n"
                "        data.\n"
                "        kubernetes_service_v1.\n"
                "        api.id\n"
                "      )\n"
                "    }\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "real" {\n'
                "  metadata {\n"
                '    name      = "real"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "trailing-dot-unknown-namespace",
            (
                "locals {\n"
                "  app_namespace = (\n"
                "    random_id\n"
                "    .ns.\n"
                "    hex\n"
                "  )\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n    name = local.app_namespace\n  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                '  metadata {\n    name = "api"\n    namespace = local.app_namespace\n  }\n'
                "}\n"
            ),
        ),
        (
            "commented-dot-in-depends-on",
            _LOCALS + _NAMESPACE + 'resource "kubernetes_service_v1" "api" {\n'
            "  metadata {\n"
            '    name      = "api"\n'
            "    namespace = local.app_namespace\n"
            "  }\n"
            "  depends_on = [kubernetes_namespace_v1 /* keep */.app]\n"
            "}\n",
        ),
        (
            "leading-comma-multiline-depends-on",
            _LOCALS + _NAMESPACE + 'resource "kubernetes_service_v1" "api" {\n'
            "  metadata {\n"
            '    name      = "api"\n'
            "    namespace = local.app_namespace\n"
            "  }\n"
            "  depends_on = [\n"
            "    kubernetes_namespace_v1.app\n"
            "    , kubernetes_secret_v1.tls\n"
            "  ]\n"
            "}\n",
        ),
        (
            "escaped-provider-alias-cycle",
            (
                'provider "kubernetes" {\n'
                '  alias = "e\\u0061st"\n'
                "  host  = kubernetes_service_v1.proxy.status[0].load_balancer[0].ingress[0].hostname\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  provider = kubernetes.east\n"
                '  metadata {\n    name = "app"\n  }\n'
                "}\n"
                'resource "kubernetes_service_v1" "proxy" {\n'
                "  provider = kubernetes.east\n"
                '  metadata {\n    name = "proxy"\n    namespace = "app"\n  }\n'
                "}\n"
            ),
        ),
        (
            "helm-release-module-default-provider-not-dep",
            (
                'provider "aws" {\n'
                "  region = helm_release.operator.name\n"
                "}\n"
                'provider "aws" {\n'
                '  alias  = "independent"\n'
                '  region = "us-east-1"\n'
                "}\n"
                'module "network" {\n'
                '  source = "./network"\n'
                "  providers = {\n"
                "    aws = aws.independent\n"
                "  }\n"
                "}\n" + _RELEASE + 'resource "kubernetes_secret_v1" "db_creds" {\n'
                "  metadata {\n"
                '    name      = "db-creds"\n'
                '    namespace = "operators"\n'
                "  }\n"
                "  data = {\n"
                "    subnet = module.network.subnet_id\n"
                "  }\n"
                "}\n"
            ),
        ),
        (
            "helm-release-for-loop-shadowed-not-dep",
            (
                _RELEASE + 'resource "kubernetes_secret_v1" "db_creds" {\n'
                "  metadata {\n"
                '    name      = "db-creds"\n'
                '    namespace = "operators"\n'
                "  }\n"
                "  data = {\n"
                '    x = join(",", [for helm_release in var.releases : helm_release.operator])\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "helm-release-template-for-and-dynamic-shadowed-not-dep",
            (
                _RELEASE + 'resource "kubernetes_secret_v1" "db_creds" {\n'
                "  metadata {\n"
                '    name      = "db-creds"\n'
                '    namespace = "operators"\n'
                "  }\n"
                "  data = {\n"
                '    x = "%{ for helm_release in var.releases }${helm_release.operator}%{ endfor }"\n'
                "  }\n"
                '  dynamic "helm_release" {\n'
                "    for_each = var.releases\n"
                "    content {\n"
                "      y = helm_release.operator\n"
                "    }\n"
                "  }\n"
                "}\n"
            ),
        ),
        (
            "action-block-dependency-cycle",
            (
                'action "aws_lambda_invoke" "notify" {\n'
                "  config {\n"
                "    function_name = kubernetes_service_v1.api.metadata[0].name\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name = "app"\n'
                "  }\n"
                "  lifecycle {\n"
                "    action_trigger {\n"
                "      events  = [after_create]\n"
                "      actions = [action.aws_lambda_invoke.notify]\n"
                "    }\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                '    name      = "api"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "helm-release-provider-meta-argument-not-dep",
            (
                "terraform {\n"
                "  required_providers {\n"
                "    helm_release = {\n"
                '      source = "hashicorp/null"\n'
                "    }\n"
                "  }\n"
                "}\n"
                'provider "helm_release" {\n'
                '  alias = "operator"\n'
                "}\n" + _RELEASE + 'resource "null_resource" "bridge" {\n'
                "  provider = helm_release.operator\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                '    name      = "api"\n'
                '    namespace = "operators"\n'
                "  }\n"
                "  depends_on = [null_resource.bridge]\n"
                "}\n"
            ),
        ),
        (
            "helm-release-unicode-traversal-not-dep",
            (
                _RELEASE + 'resource "kubernetes_config_map_v1" "cm" {\n'
                "  metadata {\n"
                '    name      = "cm"\n'
                '    namespace = "operators"\n'
                "  }\n"
                "  data = {\n"
                "    x = var.café./* note */ helm_release.operator\n"
                "  }\n"
                "}\n"
            ),
        ),
        (
            "unicode-initial-resource-cycle",
            (
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name = "app"\n'
                "    annotations = {\n"
                "      ref = kubernetes_config_map_v1.élan.id\n"
                "    }\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_config_map_v1" "élan" {\n'
                "  metadata {\n"
                '    name      = "cm"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "unicode-initial-local-cycle",
            (
                "locals {\n"
                "  élan = kubernetes_config_map_v1.cm.id\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name = "app"\n'
                "    annotations = {\n"
                "      ref = local.élan\n"
                "    }\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_config_map_v1" "cm" {\n'
                "  metadata {\n"
                '    name      = "cm"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "unicode-initial-local-unknown-namespace",
            (
                "locals {\n"
                "  élan   = timestamp()\n"
                "  app_ns = local.élan\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                "    name = local.app_ns\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_config_map_v1" "cm" {\n'
                "  metadata {\n"
                '    name      = "cm"\n'
                "    namespace = local.app_ns\n"
                "  }\n"
                "}\n"
            ),
        ),
        (
            "combining-mark-resource-cycle",
            (
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name = "app"\n'
                "    labels = {\n"
                "      dep = kubernetes_service_v1.का.metadata[0].name\n"
                "    }\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "का" {\n'
                "  metadata {\n"
                '    name      = "api"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "combining-mark-local-cycle",
            (
                "locals {\n"
                "  का = kubernetes_service_v1.api.metadata[0].name\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name = "app"\n'
                "    labels = {\n"
                "      dep = local.का\n"
                "    }\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                '    name      = "api"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "combining-mark-provider-alias-cycle",
            (
                'provider "kubernetes" {\n'
                '  alias = "का"\n'
                "  host  = kubernetes_service_v1.api.metadata[0].name\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  provider = kubernetes.का\n"
                "  metadata {\n"
                '    name = "app"\n'
                "  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  provider = kubernetes.का\n"
                "  metadata {\n"
                '    name      = "api"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "combining-mark-helm-release-not-dep",
            (
                'resource "helm_release" "क" {\n'
                '  name             = "a"\n'
                '  chart            = "a"\n'
                '  namespace        = "app"\n'
                "  create_namespace = true\n"
                "}\n"
                'resource "helm_release" "का" {\n'
                '  name      = "b"\n'
                '  chart     = "b"\n'
                '  namespace = "other"\n'
                "}\n"
                'resource "kubernetes_config_map_v1" "cm" {\n'
                "  metadata {\n"
                '    name      = "cm"\n'
                '    namespace = "app"\n'
                "  }\n"
                "  data = {\n"
                "    ref = helm_release.का.name\n"
                "  }\n"
                "}\n"
            ),
        ),
        (
            "combining-mark-attribute-realign",
            (
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name = "app"\n'
                "  }\n"
                "}\n"
                'resource "helm_release" "api" {\n'
                '  का         = "1"\n'
                '  namespace  = "app"\n'
                "  depends_on = [kubernetes_namespace_v1.app]\n"
                "}\n"
            ),
        ),
        (
            "dot-split-ellipsis-local-cycle",
            (
                "locals {\n"
                "  dep = [kubernetes_service_v1.api.metadata[0].labels]\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                '    name = "app"\n'
                "    labels = merge(\n"
                "      local\n"
                "      .dep...\n"
                "    )\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                '    name      = "api"\n'
                '    namespace = "app"\n'
                "  }\n"
                "}\n"
            ),
        ),
        (
            "dot-split-ellipsis-unknown-namespace",
            (
                "locals {\n"
                "  parts = [random_id.ns.hex]\n"
                "  app_namespace = coalesce(\n"
                "    local\n"
                "    .parts...\n"
                "  )\n"
                "}\n"
                'resource "kubernetes_namespace_v1" "app" {\n'
                "  metadata {\n"
                "    name = local.app_namespace\n"
                "  }\n"
                "}\n"
                'resource "kubernetes_service_v1" "api" {\n'
                "  metadata {\n"
                '    name      = "api"\n'
                "    namespace = local.app_namespace\n"
                "  }\n"
                "}\n"
            ),
        ),
        (
            "dynamic-block-labels-iterator-not-dep",
            (
                'resource "helm_release" "value" {\n'
                '  name             = "operator"\n'
                '  chart            = "./chart"\n'
                '  namespace        = "operators"\n'
                "  create_namespace = true\n"
                "}\n"
                'resource "kubernetes_config_map_v1" "cm" {\n'
                "  metadata {\n"
                '    name      = "cm"\n'
                '    namespace = "operators"\n'
                "  }\n"
                '  dynamic "item" {\n'
                "    for_each = var.items\n"
                "    iterator = helm_release\n"
                "    labels   = [helm_release.value]\n"
                "    content {\n"
                '      a = "1"\n'
                "    }\n"
                "  }\n"
                "}\n"
            ),
        ),
    ],
)
def test_refuses_round6_alignment_and_traversal_edge_cases(tmp_path: Path, case: str, hcl: str) -> None:
    assert case
    assert _apply_fix(tmp_path, {"main.tf": hcl}) == {"main.tf": hcl}


@pytest.mark.parametrize(
    "expr",
    [
        'var.flag ? provider::myprov::fn(1) == "a" || namespace : "app"',
        'var.a ? var.b ? provider::myprov::fn(1) : metadata : { namespace = "app" }',
    ],
)
def test_provider_function_double_colon_in_ternary_does_not_match(tmp_path: Path, expr: str) -> None:
    files = {
        "main.tf": (
            'resource "kubernetes_namespace_v1" "app" {\n'
            "  metadata {\n"
            '    name = "app"\n'
            "  }\n"
            "}\n"
            'resource "kubernetes_manifest" "svc" {\n'
            "  manifest = {\n"
            '    apiVersion = "v1"\n'
            '    kind       = "Service"\n'
            "    spec = {\n"
            "      items = [\n"
            "        for namespace in var.items : {\n"
            "          metadata = {\n"
            '            name = "svc"\n'
            f"            x    = {expr}\n"
            "          }\n"
            "        }\n"
            "      ]\n"
            "    }\n"
            "  }\n"
            "}\n"
        )
    }
    assert _findings(tmp_path, files) == []
    assert not has_namespace_reference_candidate(tmp_path / "main.tf", files["main.tf"])
    assert _apply_fix(tmp_path, files) == files


@pytest.mark.parametrize("keyword_attr", ["in", "for", "if"])
def test_rewrites_namespace_after_keyword_attribute_traversal(tmp_path: Path, keyword_attr: str) -> None:
    files = {
        "main.tf": (
            _LOCALS + _NAMESPACE + 'resource "kubernetes_manifest" "m" {\n'
            "  manifest = {\n"
            '    apiVersion = "v1"\n'
            '    kind       = "ConfigMap"\n'
            "    metadata = {\n"
            f"      name      = var.items[0].{keyword_attr}\n"
            "      namespace = local.app_namespace\n"
            "    }\n"
            "  }\n"
            "}\n"
        )
    }
    assert has_namespace_reference_candidate(tmp_path / "main.tf", files["main.tf"])
    fixed = _apply_fix(tmp_path, files)
    assert "namespace = kubernetes_namespace_v1.app.metadata[0].name" in fixed["main.tf"]
    assert _findings(tmp_path, fixed) == []


@pytest.mark.parametrize("loop_var", ["in", "for", "if"])
def test_rewrites_namespace_after_for_loop_keyword_variable(tmp_path: Path, loop_var: str) -> None:
    files = {
        "main.tf": (
            _LOCALS + _NAMESPACE + 'resource "kubernetes_manifest" "m" {\n'
            "  manifest = {\n"
            '    apiVersion = "v1"\n'
            '    kind       = "ConfigMap"\n'
            "    spec = {\n"
            "      items = [\n"
            f"        for {loop_var} in var.items : {{\n"
            "          metadata = {\n"
            f"            name      = {loop_var}\n"
            "            namespace = local.app_namespace\n"
            "          }\n"
            "        }\n"
            "      ]\n"
            "    }\n"
            "  }\n"
            "}\n"
        )
    }
    assert has_namespace_reference_candidate(tmp_path / "main.tf", files["main.tf"])
    fixed = _apply_fix(tmp_path, files)
    assert "namespace = kubernetes_namespace_v1.app.metadata[0].name" in fixed["main.tf"]
    assert _findings(tmp_path, fixed) == []


def test_helm_namespace_transitive_fix_is_idempotent_across_order(tmp_path: Path) -> None:
    files = {
        "main.tf": (
            'resource "helm_release" "operator" {\n'
            '  name             = "operator"\n'
            '  chart            = "./chart"\n'
            '  namespace        = "operators"\n'
            "  create_namespace = true\n"
            "}\n"
            'resource "kubernetes_namespace_v1" "app" {\n'
            '  metadata {\n    name = "app"\n  }\n'
            "  depends_on = [helm_release.operator]\n"
            "}\n"
            'resource "kubernetes_secret_v1" "sec" {\n'
            '  metadata {\n    name = "sec"\n    namespace = "operators"\n  }\n'
            "  depends_on = [kubernetes_service_v1.svc]\n"
            "}\n"
            'resource "kubernetes_service_v1" "svc" {\n'
            '  metadata {\n    name = "svc"\n    namespace = "app"\n  }\n'
            "}\n"
        )
    }
    once = _apply_fix(tmp_path, files)
    twice = _apply_fix(tmp_path, once)
    assert once == twice
    assert "namespace = helm_release.operator.namespace" in once["main.tf"]
    assert "namespace = kubernetes_namespace_v1.app.metadata[0].name" in once["main.tf"]
    assert _findings(tmp_path, once) == []
