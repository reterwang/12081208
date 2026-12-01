"""Resolve explicit, scoped image references without fetching message URLs or paths."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import warnings

from .contracts import IntegrationUnavailable


class ScopedImageResolver:
    """Read bounded, static PNG/JPEG evidence from a trusted scope directory."""

    def __init__(self, root, scope: str, *, max_images: int = 4, max_bytes: int = 3 * 1024 * 1024,
                 max_pixels: int = 16_000_000):
        if (not isinstance(scope, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", scope)
                or scope.endswith(".") or scope.split(".")[0].upper() in {
                    "CON", "PRN", "AUX", "NUL", *(f"COM{number}" for number in range(1, 10)),
                    *(f"LPT{number}" for number in range(1, 10)),
                }):
            raise ValueError("image scope must be a safe directory name")
        if not os.fspath(root) or any(type(limit) is not int or limit < 1 for limit in (max_images, max_bytes, max_pixels)):
            raise ValueError("image root and positive integer limits are required")
        self.root = Path(os.path.abspath(root))
        self.scope_root = self.root / scope
        self.max_images, self.max_bytes, self.max_pixels = max_images, max_bytes, max_pixels

    def resolve(self, messages: list[dict]) -> list[dict]:
        """Return adjacent source labels and image blocks, with per-image byte/pixel limits."""
        images = []
        for message in messages:
            if not isinstance(message, dict) or not isinstance(message.get("media", []), list):
                raise IntegrationUnavailable("message media contract is invalid")
            for descriptor in message.get("media", []):
                message_id = message.get("message_id")
                if not isinstance(message_id, str) or not 1 <= len(message_id) <= 1000:
                    raise IntegrationUnavailable("image requires its source message identity")
                if (not isinstance(descriptor, dict) or set(descriptor) != {"type", "reference", "mime_type"}
                        or descriptor["type"] != "image" or not isinstance(descriptor["mime_type"], str)
                        or descriptor["mime_type"] not in {"image/png", "image/jpeg"}):
                    raise IntegrationUnavailable("image descriptor contract is unsupported")
                reference = descriptor["reference"]
                match = re.fullmatch(r"sha256:([0-9a-fA-F]{64})", reference) if isinstance(reference, str) else None
                if match is None:
                    raise IntegrationUnavailable("image reference must be a SHA-256 identity")
                images.append((message_id, match.group(1).lower(), descriptor["mime_type"]))
                if len(images) > self.max_images:
                    raise IntegrationUnavailable("image count exceeds the batch limit")
        parts = []
        for message_id, digest, mime_type in images:
            extension = ".png" if mime_type == "image/png" else ".jpg"
            candidate = self.scope_root / (digest + extension)
            raw = self._read(candidate)
            if hashlib.sha256(raw).hexdigest() != digest:
                raise IntegrationUnavailable("image content does not match its SHA-256 identity")
            self._decode(raw, mime_type)
            parts.append({"type": "text", "text": json.dumps({"source_message_id": message_id,
                          "image_reference": "sha256:" + digest}, ensure_ascii=False)})
            parts.append({"type": "image_url", "image_url": {
                "url": "data:" + mime_type + ";base64," + base64.b64encode(raw).decode("ascii"),
            }})
        return parts

    def _checked_stat(self, candidate: Path):
        try:
            for component in (*reversed(candidate.parents), candidate):
                information = component.lstat()
                if (stat.S_ISLNK(information.st_mode)
                        or getattr(information, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
                    raise IntegrationUnavailable("image paths cannot contain links or reparse points")
            if not candidate.resolve(strict=True).is_relative_to(self.scope_root.resolve(strict=True)):
                raise IntegrationUnavailable("image path is outside its scope")
            if not stat.S_ISREG(information.st_mode):
                raise IntegrationUnavailable("image reference is not a regular file")
            return information
        except IntegrationUnavailable:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            raise IntegrationUnavailable("scoped image file is unavailable") from exc

    def _read(self, candidate: Path) -> bytes:
        information = self._checked_stat(candidate)
        if not 0 < information.st_size <= self.max_bytes:
            raise IntegrationUnavailable("image byte size exceeds its limit or is empty")
        try:
            descriptor = os.open(candidate, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(descriptor, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if not os.path.samestat(information, opened):
                    raise IntegrationUnavailable("image file changed while opening")
                raw = stream.read(self.max_bytes + 1)
                after = os.fstat(stream.fileno())
            current = self._checked_stat(candidate)
            if (not os.path.samestat(opened, current) or not os.path.samestat(opened, after)
                    or (opened.st_size, opened.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
                    or len(raw) != after.st_size):
                raise IntegrationUnavailable("image file changed while reading")
        except (OSError, ValueError) as exc:
            raise IntegrationUnavailable("scoped image could not be read") from exc
        if not 0 < len(raw) <= self.max_bytes:
            raise IntegrationUnavailable("image byte size exceeds its limit or is empty")
        return raw

    def _decode(self, raw: bytes, mime_type: str) -> None:
        try:
            from PIL import Image
        except ImportError as exc:
            raise IntegrationUnavailable("image decoder is unavailable") from exc
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw)) as image:
                    expected = "PNG" if mime_type == "image/png" else "JPEG"
                    if image.format != expected:
                        raise IntegrationUnavailable("image MIME type does not match its decoded format")
                    width, height = image.size
                    if width < 1 or height < 1 or width * height > self.max_pixels:
                        raise IntegrationUnavailable("image pixel count exceeds its limit")
                    if getattr(image, "n_frames", 1) != 1:
                        raise IntegrationUnavailable("only static images are supported")
                    image.verify()
                with Image.open(io.BytesIO(raw)) as image:
                    image.load()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise IntegrationUnavailable("image could not be decoded safely") from exc
