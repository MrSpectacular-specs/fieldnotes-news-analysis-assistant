"""Deterministic hashing utilities for extracted article text and raw HTML."""

from __future__ import annotations

import hashlib
import re

_WHITESPACE_RE = re.compile(r"[ \t]+")


def normalize_text(text: str) -> str:
    """Normalize line endings and repeated horizontal whitespace for stable hashing."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in normalized.split("\n")]
    return "\n".join(line for line in lines if line).strip()


def compute_content_hash(text: str) -> str:
    """Compute SHA-256 hex digest of normalized article text."""
    canonical = normalize_text(text)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_raw_html_hash(raw_html: str | bytes) -> str:
    """Compute SHA-256 hex digest of exact fetched HTML bytes."""
    raw_bytes = raw_html.encode("utf-8") if isinstance(raw_html, str) else raw_html
    return hashlib.sha256(raw_bytes).hexdigest()
