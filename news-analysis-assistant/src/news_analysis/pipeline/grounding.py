"""Code-only exact-substring grounding gate (PRD §7 & R5).

Non-negotiable rules enforced strictly in Python:
- Accept a claim only when its quote is an exact substring of the referenced
  paragraph text (`quote in paragraph_text`).
- Reject missing, out-of-range, negative, or non-integer paragraph indexes.
- Reject missing, non-string, or empty/whitespace-only quotes.
- Reject altered, case-changed, whitespace-altered, or absent quotes.
- Reject missing, non-string, or empty claim text.
- Never use an LLM, fuzzy matching, text normalization, or quote repair.
- Preserve accepted quote text verbatim, exactly as supplied.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AcceptedClaim:
    """A claim that passed the exact-substring grounding gate."""

    paragraph_index: int
    quote: str
    claim_text: str


@dataclass(frozen=True)
class RejectedClaim:
    """A candidate claim rejected by the grounding gate, with an explicit reason."""

    item_index: int
    paragraph_index: Any
    quote: Any
    claim_text: Any
    reason: str


@dataclass(frozen=True)
class GroundingResult:
    """Partitioned result of applying the grounding gate to candidate claims."""

    accepted: list[AcceptedClaim]
    rejected: list[RejectedClaim]


def ground_claims(
    raw_items: Sequence[Any],
    paragraphs_by_index: Mapping[int, str],
) -> GroundingResult:
    """Validate candidate claims strictly by exact substring matching in code."""
    accepted: list[AcceptedClaim] = []
    rejected: list[RejectedClaim] = []

    for item_index, item in enumerate(raw_items):
        if not isinstance(item, dict):
            rejected.append(
                RejectedClaim(
                    item_index=item_index,
                    paragraph_index=None,
                    quote=None,
                    claim_text=None,
                    reason="Claim item must be a JSON object.",
                )
            )
            continue

        raw_paragraph_index = item.get("paragraph_index")
        raw_quote = item.get("quote")
        raw_claim_text = item.get("claim_text")

        # Validate paragraph_index strictly (reject bool since isinstance(True, int) is True).
        if (
            "paragraph_index" not in item
            or raw_paragraph_index is None
            or isinstance(raw_paragraph_index, bool)
            or not isinstance(raw_paragraph_index, int)
        ):
            rejected.append(
                RejectedClaim(
                    item_index=item_index,
                    paragraph_index=raw_paragraph_index,
                    quote=raw_quote,
                    claim_text=raw_claim_text,
                    reason="Missing or invalid paragraph_index (must be an integer).",
                )
            )
            continue

        if raw_paragraph_index < 0 or raw_paragraph_index not in paragraphs_by_index:
            rejected.append(
                RejectedClaim(
                    item_index=item_index,
                    paragraph_index=raw_paragraph_index,
                    quote=raw_quote,
                    claim_text=raw_claim_text,
                    reason=(
                        f"Paragraph index {raw_paragraph_index} is out of range or "
                        "does not exist for this article."
                    ),
                )
            )
            continue

        # Validate claim_text strictly.
        if not isinstance(raw_claim_text, str) or not raw_claim_text.strip():
            rejected.append(
                RejectedClaim(
                    item_index=item_index,
                    paragraph_index=raw_paragraph_index,
                    quote=raw_quote,
                    claim_text=raw_claim_text,
                    reason="Missing or empty claim_text.",
                )
            )
            continue

        # Validate quote strictly without trimming, normalizing, or repairing it.
        if not isinstance(raw_quote, str) or raw_quote == "" or raw_quote.strip() == "":
            rejected.append(
                RejectedClaim(
                    item_index=item_index,
                    paragraph_index=raw_paragraph_index,
                    quote=raw_quote,
                    claim_text=raw_claim_text,
                    reason="Missing or empty quote.",
                )
            )
            continue

        paragraph_text = paragraphs_by_index[raw_paragraph_index]
        if raw_quote not in paragraph_text:
            rejected.append(
                RejectedClaim(
                    item_index=item_index,
                    paragraph_index=raw_paragraph_index,
                    quote=raw_quote,
                    claim_text=raw_claim_text,
                    reason=(
                        f"Quote is not an exact substring of paragraph {raw_paragraph_index}."
                    ),
                )
            )
            continue

        accepted.append(
            AcceptedClaim(
                paragraph_index=raw_paragraph_index,
                quote=raw_quote,
                claim_text=raw_claim_text.strip(),
            )
        )

    return GroundingResult(accepted=accepted, rejected=rejected)
