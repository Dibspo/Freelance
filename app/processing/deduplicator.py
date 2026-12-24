"""Stable content fingerprinting for duplicate detection."""

import hashlib
import json
import re
import unicodedata


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip()


def content_digest(title: str, description: str) -> str:
    """Hash normalized textual content independently of its source and URL."""
    canonical = json.dumps(
        [_normalize(title).casefold(), _normalize(description).casefold()],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


__all__ = ["content_digest"]
