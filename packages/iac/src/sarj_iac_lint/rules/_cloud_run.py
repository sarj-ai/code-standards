import re
from typing import TYPE_CHECKING, Final

from sarj_iac_lint._hcl import comma_parts, tokens


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_iac_lint._hcl import Block


_NAME = re.compile(r"[a-z_]+")


SERVICE_EXAMPLE_START: Final = (
    'resource "google_cloud_run_v2_service" "api" {\n'
    '  name     = "api"\n  location = var.region\n\n'
    "  template {\n"
    "    max_instance_request_concurrency = var.concurrency\n"
    "    timeout                          = var.timeout\n\n"
    "    containers {\n      image = var.image\n"
)


def ignored_settings(resource: Block) -> Iterator[tuple[str, ...]]:
    lifecycle = resource.child("lifecycle")
    ignore = lifecycle.attribute("ignore_changes") if lifecycle is not None else None
    if ignore is None:
        return
    for entry in comma_parts(tokens(ignore.value.strip().removeprefix("[").removesuffix("]"))):
        if names := _NAME.findall(" ".join(entry)):
            yield tuple(names)
