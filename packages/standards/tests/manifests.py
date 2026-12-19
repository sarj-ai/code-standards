from sarj_standards.libs.adoption.manifest import Manifest


def make_manifest(version: str) -> Manifest:
    return Manifest(version=version, configs=(), python_dest=".", typescript_dest=".")
