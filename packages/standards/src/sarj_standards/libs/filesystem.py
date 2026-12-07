from __future__ import annotations

from pathlib import Path


_READ_CHUNK_BYTES = 64 * 1024


def is_link_like(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def read_prefix(path: Path, limit: int) -> bytes:
    content = bytearray()
    with path.open("rb") as stream:
        while len(content) < limit:
            chunk = stream.read(min(_READ_CHUNK_BYTES, limit - len(content)))
            if not chunk:
                break
            content.extend(chunk)
    return bytes(content)


def contained_path(value: str, root: Path) -> str:
    path = Path(value)
    resolved = (path if path.is_absolute() else root / path).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:  # sarj-noqa: SARJ585 -- Reject boundary paths without printing absolute private roots.
        msg = "analysis path is outside the repository root"
        raise ValueError(msg) from exc
    return str(resolved)
