"""Stable paragraph segmentation for grounding-ready storage."""

from __future__ import annotations

import re

_BLANK_LINE_SPLIT_RE = re.compile(r"\n\s*\n+")
_INLINE_WS_RE = re.compile(r"[ \t]+")


def split_paragraphs(text: str) -> list[str]:
    """Split article text into clean, non-empty paragraphs with stable ordering.

    Uses blank-line boundaries when present; otherwise falls back to non-empty
    line boundaries (such as single-newline extracted text from HTML).
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []

    raw_blocks = _BLANK_LINE_SPLIT_RE.split(normalized)
    if len(raw_blocks) == 1 and "\n" in normalized:
        raw_blocks = normalized.split("\n")

    paragraphs: list[str] = []
    for block in raw_blocks:
        # Collapse intra-paragraph line breaks and extra horizontal spaces.
        collapsed = _INLINE_WS_RE.sub(" ", " ".join(line.strip() for line in block.splitlines())).strip()
        if collapsed:
            paragraphs.append(collapsed)

    return paragraphs
