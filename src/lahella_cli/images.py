"""Checking local pictures before they are uploaded."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

# The formats the website's own upload form accepts, by their first bytes.
_SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
)

MAX_SIZE = 5 * 1024 * 1024


@dataclass
class PendingImage:
    """A local picture that is not on the server yet."""

    path: Path
    sha256: str


def image_type(path: Path) -> str | None:
    """Return the MIME type of a supported picture, judging by its content."""
    with open(path, "rb") as f:
        head = f.read(16)
    return next((mime for magic, mime in _SIGNATURES if head.startswith(magic)), None)


def pending_image(event: dict, base_dir: Path) -> PendingImage | None:
    """
    Return the picture that an event needs uploaded, if any.

    Raises ValueError if image.path does not lead to a supported picture
    (uploaded files may become public, so nothing else is ever sent) or if the
    picture is too large to upload.
    """
    image = event.get("image") or {}
    if not image.get("path"):
        return None
    path = base_dir / image["path"]
    if not path.is_file():
        raise ValueError(f"image not found: {path}")
    if not image_type(path):
        raise ValueError(f"not a JPEG, PNG or TIFF picture: {path}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if image.get("id") and image.get("sha256") == digest:
        return None
    if path.stat().st_size > MAX_SIZE:
        raise ValueError(f"image is larger than {MAX_SIZE // 1024**2} MB: {path}")
    return PendingImage(path, digest)
