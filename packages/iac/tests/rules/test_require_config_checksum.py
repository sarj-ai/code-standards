from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_config_checksum import RequireConfigChecksum
from sarj_iac_lint.terraform import TerraformSession


_NAME = "kubernetes_config_map_v1.proxy.metadata[0].name"
_HASH = "sha256(jsonencode(kubernetes_config_map_v1.proxy.data))"
_VOLUME = f"volume {{\n config_map {{\n name = {_NAME}\n }}\n }}\n"


def _owner(
    kind: str = "kubernetes_config_map_v1", *, name: str = '"proxy"', body: str = "data = { a = var.text }"
) -> str:
    return f'resource "{kind}" "proxy" {{\n metadata {{\n name = {name}\n namespace = "edge"\n }}\n {body}\n}}\n'


def _workload(
    pod: str = _VOLUME, *, kind: str = "kubernetes_deployment_v1", annotations: str = "", extra: str = ""
) -> str:
    return (
        f'resource "{kind}" "proxy" {{\n metadata {{\n name = "proxy"\n namespace = "edge"\n }}\n {extra}\n spec {{\n template {{\n'
        f' metadata {{\n labels = {{ app = "proxy" }}\n {annotations}\n }}\n spec {{\n {pod} }}\n }}\n }}\n}}\n'
    )


def _manifest(annotations: str = "", *, kind: str = "Deployment", name: str = _NAME) -> str:
    return (
        f'resource "kubernetes_manifest" "proxy" {{\n manifest = {{\n apiVersion = "apps/v1"\n kind = "{kind}"\n'
        f' metadata = {{ name = "proxy", namespace = "edge" }}\n spec = {{ template = {{\n metadata = {{ labels = {{ app = "proxy" }} {annotations} }}\n'
        f' spec = {{ volumes = [{{ name = "config", configMap = {{ name = {name} }} }}] }}\n }} }}\n }}\n}}\n'
    )


def _messages(source: str) -> list[str]:
    return [diagnostic.message for diagnostic in RequireConfigChecksum().check(Path("main.tf"), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireConfigChecksum, analyze)


def _env(kind: str, name: str = _NAME) -> str:
    return f"container {{\n env_from {{\n {kind} {{\n name = {name}\n }}\n }}\n }}\n"


def test_reports_pods_that_outlive_an_edit(subtests: pytest.Subtests) -> None:
    for workload in (
        _workload(),
        _workload(_env("config_map_ref")),
        _workload(kind="kubernetes_stateful_set_v1"),
        _workload(kind="kubernetes_daemonset"),
        _workload(_VOLUME.replace(_NAME, '"proxy"')),
        _workload(
            f'dynamic "volume" {{\n for_each = [1]\n content {{\n config_map {{\n name = {_NAME}\n }}\n }}\n }}\n'
        ),
        _workload(annotations='annotations = { "example.com/team" = "edge" }'),
        _workload(annotations="annotations = null"),
        _workload(annotations=f'annotations = {{ "example.com/config" = {_NAME} }}'),
        _workload(extra="depends_on = [kubernetes_config_map_v1.proxy]"),
        _manifest(),
        _manifest(kind="StatefulSet"),
        _manifest(name='"proxy"'),
        _manifest(', annotations = { "example.com/team" = "edge" }'),
        _manifest().replace(f'[{{ name = "config", configMap = {{ name = {_NAME} }} }}]', "local.volumes")
        + f"locals {{\n volumes = [{{ configMap = {{ name = {_NAME} }} }}]\n}}\n",
        _workload(f'dynamic "env_from" {{\n for_each = [1]\n content {{\n {_env("config_map_ref")} }}\n }}\n'),
        _workload(
            f'container {{\n env_from {{\n dynamic "config_map_ref" {{\n content {{\n name = {_NAME}\n }}\n }}\n }}\n }}\n'
        ),
        _workload(_VOLUME + _VOLUME.replace("metadata[0]", "metadata.0")),
        _workload(annotations="annotations = { a = var.conversion_rate }"),
        _workload(annotations='annotations = { keys = join(",", keys(kubernetes_config_map_v1.proxy.data)) }'),
        _manifest().replace("volumes = ", "containers = [{ args = [<<-EOT\n run\n EOT\n ] }], volumes = "),
        _workload('container {\n image = "proxy:${var.image_sha}"\n }\n' + _VOLUME),
        _workload(extra='lifecycle {\n ignore_changes = [spec[0].template[0].metadata[0].annotations["a"]]\n }'),
    ):
        with subtests.test(workload=workload):
            [message] = _messages(_owner() + workload)
            assert "reads kubernetes_config_map_v1.proxy, but" in message
            assert f'"checksum/config-map-proxy" = {_HASH} to' in message


@pytest.mark.parametrize(
    ("body", "trigger"),
    [
        ("data = { a = var.text }", "nonsensitive(sha256(jsonencode(kubernetes_secret_v1.proxy.data)))"),
        ("data_wo = { a = var.text }\n data_wo_revision = 1", "tostring(kubernetes_secret_v1.proxy.data_wo_revision)"),
    ],
    ids=["stored", "write-only"],
)
def test_names_the_trigger_for_a_secret(body: str, trigger: str) -> None:
    pod = _env("secret_ref", "kubernetes_secret_v1.proxy.metadata[0].name")
    [message] = _messages(_owner("kubernetes_secret_v1", body=body) + _workload(pod))
    assert f'"checksum/secret-proxy" = {trigger} to' in message


def test_keeps_the_index_and_reports_one_object_once() -> None:
    name = "kubernetes_config_map_v1.proxy[0].metadata[0].name"
    pod = _env("config_map_ref", name) + _VOLUME.replace(_NAME, name)
    [message] = _messages(_owner(body="count = 1\n data = { a = var.text }") + _workload(pod))
    assert "sha256(jsonencode(kubernetes_config_map_v1.proxy[0].data))" in message


def test_accepts_pods_that_restart_or_cannot_be_compared(subtests: pytest.Subtests) -> None:
    for workload in (
        _workload(annotations=f'annotations = {{ "checksum/proxy" = {_HASH} }}'),
        _workload(annotations='annotations = { c = sha256(kubernetes_config_map_v1.proxy.data["a"]) }'),
        _workload(annotations=f'annotations = merge(local.shared, {{ "checksum/proxy" = "v-${{{_HASH}}}" }})'),
        _workload(annotations="annotations = local.pod")
        + f"locals {{\n pod = {{ c = local.sum }}\n sum = {_HASH}\n}}\n",
        _workload(annotations="annotations = { c = sha256(var.text) }"),
        _workload(annotations="annotations = var.pod_annotations"),
        _workload(annotations="annotations = merge(var.pod_annotations, { a = 1 })"),
        _workload(annotations='annotations = { "reloader.stakater.com/auto" = "true" }'),
        _workload(annotations="annotations = { c = kubernetes_config_map_v1.proxy.metadata[0].resource_version }"),
        _workload(_VOLUME + f'container {{\n env {{\n name = "SUM"\n value = {_HASH}\n }}\n }}\n'),
        _workload(extra="lifecycle {\n replace_triggered_by = [kubernetes_config_map_v1.proxy]\n }"),
        _workload() + f'resource "kubernetes_annotations" "proxy" {{\n template_annotations = {{ c = {_HASH} }}\n}}\n',
        _workload(kind="kubernetes_cron_job_v1"),
        _workload(_VOLUME.replace(_NAME, '"other"')),
        _workload(_VOLUME.replace(_NAME, "var.config_name")),
        _workload(_VOLUME.replace("config_map", "secret").replace(_NAME, '"proxy"')),
        _workload(_VOLUME.replace(_NAME, '"proxy"')).replace('"edge"', '"core"'),
        _manifest(f", annotations = {{ c = {_HASH} }}"),
        _manifest(kind="Job"),
        _manifest(", annotations = { c = var.config_hash }"),
        _manifest().replace('{ labels = { app = "proxy" }  }', "var.pod_metadata"),
        _workload(annotations='annotations = { "example.com/text" = var.text }'),
        _workload(annotations="annotations = { c = module.config.sha256 }"),
        _workload(annotations="annotations = { c = timestamp() }"),
        _workload(annotations="annotations = { c = terraform_data.config.id }"),
        _workload(extra="lifecycle {\n replace_triggered_by = [terraform_data.config]\n }"),
        _workload(extra="lifecycle {\n ignore_changes = [spec[0].template[0].metadata[0].annotations]\n }"),
        _workload(extra='strategy_type = "OnDelete"'),
        _workload().replace('name = "proxy"\n namespace', 'name = "proxy-${sha256(var.text)}"\n namespace'),
    ):
        with subtests.test(workload=workload):
            assert _messages(_owner() + workload) == []


def test_accepts_content_that_does_not_change_in_place(subtests: pytest.Subtests) -> None:
    for owner in (
        _owner(body="immutable = true\n data = { a = var.text }"),
        _owner(body="lifecycle {\n ignore_changes = [data]\n }\n data = { a = var.text }"),
        _owner(body=""),
        _owner(name='"proxy-${substr(sha256(var.text), 0, 8)}"'),
        _owner(name='"proxy-${var.release_version}"'),
        _owner(body='lifecycle {\n ignore_changes = ["data"]\n }\n').replace('"data"', "data"),
        _owner(name="local.name") + 'locals {\n name = "proxy-${md5(var.text)}"\n}\n',
    ):
        with subtests.test(owner=owner):
            assert _messages(owner + _workload()) == []


def test_reports_content_with_a_plain_name(subtests: pytest.Subtests) -> None:
    for owner in (
        _owner(name='"currency-conversion"'),
        _owner(name='"hashicorp-agent"'),
        _owner().replace("name = ", "generate_name = "),
        _owner(body='lifecycle {\n ignore_changes = [data["b"]]\n }\n data = { a = var.text }'),
    ):
        with subtests.test(owner=owner):
            assert len(_messages(owner + _workload())) == 1


def test_accepts_a_hash_of_the_same_source(subtests: pytest.Subtests) -> None:
    for content, hashed, extra in (
        ("{ a = var.config.host, b = var.config.port }", "sha256(jsonencode(var.config))", ""),
        ("{ a = var.config.host }", 'sha256(var.config["host"])', ""),
        ('{ a = file("${path.module}/Caddyfile") }', 'filesha256("${path.module}/Caddyfile")', ""),
        (
            '{ for f in fileset("conf", "*") : f => file("conf/${f}") }',
            'sha1(join("", [for f in fileset("conf", "*") : filesha1("conf/${f}")]))',
            "",
        ),
        ("each.value.config", "sha256(jsonencode(each.value.config))", "for_each = var.apps"),
        ("each.value", 'sha256(jsonencode(local.configs["a"]))', "for_each = local.configs"),
    ):
        with subtests.test(content=content, hashed=hashed):
            source = _owner(body=f"{extra}\n data = {content}") + _workload(
                annotations=f"annotations = {{ c = {hashed} }}", extra=extra
            )
            assert _messages(source) == []


def test_asks_for_every_content_field() -> None:
    owner = _owner(body='data = { a = var.text }\n binary_data = { b = filebase64("b") }')
    [message] = _messages(owner + _workload(annotations=f"annotations = {{ c = {_HASH} }}"))
    fields = "kubernetes_config_map_v1.proxy.data, kubernetes_config_map_v1.proxy.binary_data"
    assert f"sha256(jsonencode([{fields}]))" in message


def test_asks_for_every_instance_that_is_read() -> None:
    first, second = (_NAME.replace("proxy", f'proxy["{key}"]') for key in "ab")
    pod = _VOLUME.replace(_NAME, first) + _VOLUME.replace(_NAME, second)
    owner = _owner(body="for_each = var.apps\n data = { a = each.value }")
    checksum = 'annotations = { c = sha256(jsonencode(kubernetes_config_map_v1.proxy["a"].data)) }'
    assert len(_messages(owner + _workload(pod))) == 2
    [message] = _messages(owner + _workload(pod, annotations=checksum))
    assert '"checksum/config-map-proxy-b" = sha256(jsonencode(kubernetes_config_map_v1.proxy["b"].data))' in message


def test_uses_a_splat_when_the_object_may_be_absent() -> None:
    name = f"var.create ? {_NAME.replace('proxy', 'proxy[0]')} : var.existing"
    owner = _owner(body="count = var.create ? 1 : 0\n data = { a = var.text }")
    [message] = _messages(owner + _workload(_VOLUME.replace(_NAME, name)))
    assert "sha256(jsonencode(kubernetes_config_map_v1.proxy[*].data))" in message


def test_follows_the_revision_of_write_only_content() -> None:
    pod = _env("secret_ref", "kubernetes_secret_v1.proxy.metadata[0].name")
    revision = "annotations = { c = tostring(kubernetes_secret_v1.proxy.data_wo_revision) }"
    unversioned = _owner("kubernetes_secret_v1", body="data_wo = { a = var.text }")
    [message] = _messages(unversioned + _workload(pod, annotations=revision))
    assert message.endswith("also set data_wo_revision on it and raise it with each edit")
    shared = _owner("kubernetes_secret_v1", body="data_wo = { a = var.text }\n data_wo_revision = local.revision")
    values = 'locals {\n revision = "3"\n}\n'
    assert _messages(shared + values + _workload(pod, annotations=revision)) == []
    assert _messages(shared + values + _workload(pod, annotations="annotations = { c = local.revision }")) == []
    derived = shared.replace("local.revision", "parseint(substr(local.versions, 0, 8), 16)")
    versions = "locals {\n versions = sha256(jsonencode(data.vault_secret.proxy.version))\n}\n"
    assert _messages(derived + versions + _workload(pod, annotations="annotations = { c = local.versions }")) == []


def test_reports_a_dynamic_block_that_uses_only_the_keys(subtests: pytest.Subtests) -> None:
    for source in ("var.settings", "local.settings", "kubernetes_config_map_v1.proxy.data"):
        reference = f"value_from {{\n config_map_key_ref {{\n name = {_NAME}\n key = env.key\n }}\n }}"
        dynamic = f'dynamic "env" {{\n for_each = {source}\n content {{\n name = env.key\n {reference}\n }}\n }}'
        owner = _owner(body="data = var.settings") + "locals {\n settings = var.settings\n}\n"
        with subtests.test(source=source):
            assert len(_messages(owner + _workload(f"container {{\n {dynamic}\n }}\n"))) == 1
            by_value = dynamic.replace(reference, "value = env.value")
            assert _messages(owner + _workload(f"container {{\n {by_value}\n }}\n" + _VOLUME)) == []


def test_reports_values_outside_the_hash(subtests: pytest.Subtests) -> None:
    owner = _owner(body='data = { LEVEL = "info", ENVIRONMENT = var.environment }')
    build = 'triggers = {\n a = filesha256("Dockerfile")\n b = var.environment\n }'
    for annotations, more in (
        ('annotations = { a = sha256(file("other.conf")), "example.com/environment" = var.environment }', ""),
        ("", f'resource "null_resource" "build" {{\n {build}\n}}\n'),
        ('annotations = { "reloader.stakater.com/auto" = "false" }', ""),
        ("annotations = { c = kubernetes_config_map_v1.proxy.metadata[0].generation }", ""),
    ):
        with subtests.test(annotations=annotations):
            assert len(_messages(owner + _workload(annotations=annotations) + more)) == 1


def test_reports_hash_like_values_that_are_not_triggers(subtests: pytest.Subtests) -> None:
    for value in (
        "var.admin_password_hash",
        "var.annotation_service_url",
        '"logs-${random_id.bucket.hex}"',
        "data.archive_file.code.output_path",
    ):
        pod = f'container {{\n env {{\n name = "VALUE"\n value = {value}\n }}\n }}\n' + _VOLUME
        with subtests.test(value=value):
            assert len(_messages(_owner() + _workload(pod))) == 1


def test_accepts_one_hash_for_each_item(subtests: pytest.Subtests) -> None:
    owner = _owner(body="data = { for k, v in local.files : k => v.body }")
    files = "locals {\n files = { a = { body = var.text } }\n}\n"
    for annotations, count in (
        ('{ for k, v in local.files : "checksum/${k}" => sha256(v.body) }', 0),
        ('{ c = join("-", [for k, v in local.files : md5(v.body)]) }', 0),
        ('{ c = "${join("-", [for v in local.files : md5(v.body)])}" }', 0),
        ('{ for k, v in local.files : "checksum/${k}" => sha256(k) }', 1),
        ('{ for k, v in local.others : "checksum/${k}" => sha256(v.body) }', 1),
    ):
        with subtests.test(annotations=annotations):
            assert len(_messages(owner + files + _workload(annotations=f"annotations = {annotations}"))) == count


def test_accepts_a_hash_of_the_keys_when_the_content_is_the_keys() -> None:
    names = 'join(",", keys(var.tenants))'
    owner = _owner(body=f"data = {{ a = {names} }}")
    assert _messages(owner + _workload(annotations=f"annotations = {{ c = sha256({names}) }}")) == []
    assert _messages(owner + _workload(annotations="annotations = { c = sha256(jsonencode(var.tenants)) }")) == []
    values = _owner(body="data = var.tenants")
    assert len(_messages(values + _workload(annotations=f"annotations = {{ c = sha256({names}) }}"))) == 1


def test_suggests_a_different_key_for_each_object() -> None:
    first, second = (_VOLUME.replace("proxy", f"proxy[var.{name}]") for name in ("first", "second"))
    messages = _messages(_owner(body="for_each = var.apps\n data = { a = each.value }") + _workload(first + second))
    long = "kubernetes_config_map_v1." + "long_" * 15
    pod = _VOLUME.replace("kubernetes_config_map_v1.proxy", f"{long}a")
    pod += _VOLUME.replace("kubernetes_config_map_v1.proxy", f"{long}b")
    owners = "".join(
        _owner(name=f'"{end}"').replace('_v1" "proxy"', f'_v1" "{"long_" * 15}{end}"') for end in ("a", "b")
    )
    messages += _messages(owners + _workload(pod))
    keys = {message.split('"checksum/', 1)[1].split('"', 1)[0] for message in messages}
    assert len(keys) == len(messages) == 4


def test_accepts_a_version_of_the_source() -> None:
    owner = _owner(body="data = { a = data.vault_secret.proxy.secret_data }")
    version = "annotations = { v = data.vault_secret.proxy.version }"
    assert _messages(owner + _workload(annotations=version)) == []
    assert len(_messages(owner + _workload(annotations=version.replace("proxy", "other")))) == 1
    pod = "container {\n env {\n value = data.vault_secret.proxy.version\n }\n }\n" + _VOLUME
    assert len(_messages(owner + _workload(pod))) == 1
    keyed = owner.replace("proxy.secret_data", 'proxy["db"].secret_data')
    assert _messages(keyed + _workload(annotations=version.replace("proxy", 'proxy["db"]'))) == []
    assert len(_messages(keyed + _workload(annotations=version.replace("proxy", 'proxy["redis"]')))) == 1


def test_suggests_code_that_works_when_the_instance_is_optional() -> None:
    each = _NAME.replace("proxy", "proxy[volume.value]")
    dynamic = (
        f'dynamic "volume" {{\n for_each = var.names\n content {{\n config_map {{\n name = {each}\n }}\n }}\n }}\n'
    )
    [message] = _messages(_owner(body="for_each = var.apps\n data = { a = each.value }") + _workload(dynamic))
    every = "{ for key, item in kubernetes_config_map_v1.proxy : key => item.data }"
    assert f'"checksum/config-map-proxy" = sha256(jsonencode({every})) to' in message
    first = dynamic.replace("[volume.value]", "[0]")
    [message] = _messages(_owner(body="count = var.create ? 1 : 0\n data = { a = var.text }") + _workload(first))
    assert "sha256(jsonencode(kubernetes_config_map_v1.proxy[*].data))" in message


def test_names_the_computed_fields_of_a_manifest() -> None:
    [message] = _messages(_owner() + _manifest())
    fields = '["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"]'
    assert message.endswith(f"; also set computed_fields = {fields}")


def test_suggests_a_valid_annotation_key() -> None:
    label = f"{'long_' * 15}name"
    source = (_owner() + _workload()).replace("kubernetes_config_map_v1.proxy", f"kubernetes_config_map_v1.{label}")
    source = source.replace('"kubernetes_config_map_v1" "proxy"', f'"kubernetes_config_map_v1" "{label}"')
    [message] = _messages(source)
    key = message.split('"checksum/', 1)[1].split('"', 1)[0]
    assert len(key) <= 63
    assert key[-1].isalnum()


def test_reads_text_with_unbalanced_brackets(subtests: pytest.Subtests) -> None:
    for owner in (
        _owner(body='data = {\n "a" = trimspace(<<-EOT\n # signing keys (rotated monthly\n EOT\n )\n }'),
        _owner(body='data = { a = format("max length (%s", var.unit) }'),
        _owner(body='data = { a = join(",", keys(var.units[")"])) }'),
    ):
        with subtests.test(owner=owner):
            assert len(_messages(owner + _workload())) == 1
    assert _messages(_owner() + _workload(_VOLUME.replace(_NAME, "(<<EOT\n proxy\nEOT\n)"))) == []


def test_accepts_a_certificate_secret() -> None:
    body = 'type = "kubernetes.io/tls"\n data = { "tls.crt" = var.cert }'
    pod = _env("secret_ref", "kubernetes_secret_v1.proxy.metadata[0].name")
    assert _messages(_owner("kubernetes_secret_v1", body=body) + _workload(pod)) == []


def test_finds_the_object_in_another_file_of_the_module() -> None:
    main, config = Path("edge/main.tf"), Path("edge/config.tf")
    sources = {main: _workload(), config: _owner()}
    rule = RequireConfigChecksum(session=TerraformSession(sources))
    assert [diagnostic.path for path, source in sources.items() for diagnostic in rule.check(path, source)] == [main]


def test_skips_a_module_with_an_override() -> None:
    main = Path("edge/main.tf")
    sources = {main: _owner() + _workload(), Path("edge/override.tf"): ""}
    assert RequireConfigChecksum(session=TerraformSession(sources)).check(main, sources[main]) == []


_FIRST_START = '"/docker-entrypoint-initdb.d"'


def _volume(source: str = f"config_map {{\n name = {_NAME}\n }}", *, name: str = '"init"') -> str:
    return f"volume {{\n name = {name}\n {source}\n }}\n"


def _mount(path: str, *, name: str = '"init"', container: str = "container") -> str:
    return f"{container} {{\n volume_mount {{\n name = {name}\n mount_path = {path}\n }}\n }}\n"


def _dynamic(kind: str, block: str) -> str:
    return block.replace(f"{kind} {{", f'dynamic "{kind}" {{\n for_each = var.all\n content {{') + "}\n"


def _mounted_manifest(*mounts: str, volume: str = f"configMap = {{ name = {_NAME} }}") -> str:
    containers = ", ".join(f'{{ name = "init", volumeMounts = [{{ {mount} }}] }}' for mount in mounts)
    return _manifest().replace(
        f'volumes = [{{ name = "config", configMap = {{ name = {_NAME} }} }}]',
        f'containers = [{containers}], volumes = [{{ name = "init", {volume} }}]',
    )


def test_accepts_scripts_that_run_only_on_first_start(subtests: pytest.Subtests) -> None:
    projected = f"projected {{\n sources {{\n config_map {{\n name = {_NAME}\n }}\n }}\n }}"
    for workload in (
        _workload(_volume() + _mount(_FIRST_START)),
        _workload(_volume() + _mount('"/docker-entrypoint-initdb.d/"')),
        _workload(_volume() + _mount('"/docker-entrypoint-initdb.d/${var.file}"')),
        _workload(_volume() + _mount(_FIRST_START) + _mount('"/docker-entrypoint-initdb.d/a.sql"')),
        _workload(_volume() + _mount(_FIRST_START) + _mount('"/data"', name='"data"')),
        _workload(_volume(projected) + _mount(_FIRST_START)),
        _workload(_dynamic("volume", _volume()) + _mount(_FIRST_START)),
        _workload(_volume(name="var.volume") + _mount(_FIRST_START, name="var.volume")),
        _mounted_manifest('name = "init", mountPath = "/docker-entrypoint-initdb.d"'),
        _mounted_manifest(
            'name = "init", mountPath = "/docker-entrypoint-initdb.d"',
            'name = "data", mountPath = "/data"',
            volume=f"projected = {{ sources = [{{ configMap = {{ name = {_NAME} }} }}] }}",
        ),
    ):
        with subtests.test(workload=workload):
            assert _messages(_owner() + workload) == []


def test_accepts_a_secret_that_runs_only_on_first_start() -> None:
    name = "kubernetes_secret_v1.proxy.metadata[0].name"
    owner = _owner("kubernetes_secret_v1")
    typed = _workload(_volume(f"secret {{\n secret_name = {name}\n }}") + _mount(_FIRST_START))
    manifest = _mounted_manifest(
        'name = "init", mountPath = "/docker-entrypoint-initdb.d"', volume=f"secret = {{ secretName = {name} }}"
    )
    assert _messages(owner + typed + manifest) == []


def test_reports_scripts_that_are_also_read_elsewhere(subtests: pytest.Subtests) -> None:
    first = 'name = "init", mountPath = "/docker-entrypoint-initdb.d"'
    for workload in (
        _workload(_volume() + _mount('"/etc/mysql/conf.d"')),
        _workload(_volume() + _mount('"/docker-entrypoint-initdb.d.old"')),
        _workload(_volume() + _mount("var.path")),
        _workload(_volume() + _mount(_FIRST_START, name='"other"')),
        _workload(_volume() + _mount(_FIRST_START) + _mount('"/etc/app"', container="init_container")),
        _workload(_volume() + _mount(_FIRST_START) + _dynamic("volume_mount", _mount('"/etc/app"'))),
        _workload(_volume() + _mount(_FIRST_START) + _mount('"/etc/app"', name="var.volume")),
        _workload(
            _volume(name="var.volume") + _mount(_FIRST_START, name="var.volume") + _mount('"/etc/app"', name='"config"')
        ),
        _workload(_volume() + _mount(_FIRST_START) + _env("config_map_ref")),
        _mounted_manifest(first, 'name = "init", mountPath = "/etc/app"'),
        _mounted_manifest('name = "init", mountPath = "/etc/app"'),
        _mounted_manifest(f"{first} }}], envFrom = [{{ configMapRef = {{ name = {_NAME} }}"),
    ):
        with subtests.test(workload=workload):
            assert len(_messages(_owner() + workload)) == 1
