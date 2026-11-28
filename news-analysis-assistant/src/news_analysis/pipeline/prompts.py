"""Versioned prompt templates for Step 1 summarization."""

from __future__ import annotations

import json
from collections.abc import Sequence

SUMMARY_PROMPT_VERSION = "summary-v1"
CLAIM_EXTRACTION_PROMPT_VERSION = "claims-v1"
CLAIM_CLASSIFICATION_PROMPT_VERSION = "claim-classification-v1"
EVENT_COMPARISON_PROMPT_VERSION = "event-comparison-v1"

_SYSTEM_PROMPT = (
    "You are a factual news analyst. Summarize the provided article in exactly "
    "3 concise bullet points. Each bullet MUST be 25 words or fewer and MUST rely "
    "exclusively on facts explicitly stated in the article text. Do not invent "
    "facts, numbers, names, or interpretations. Respond with valid JSON only in "
    'the format: {"bullets": ["bullet 1", "bullet 2", "bullet 3"]}.'
)

_CLAIM_EXTRACTION_SYSTEM_PROMPT = (
    "You are a factual news analyst extracting verifiable claims from numbered "
    "article paragraphs. Respond with a valid JSON list only. Each item in the "
    'JSON list MUST be an object with exactly these keys: "paragraph_index" '
    '(integer matching a provided paragraph index), "quote" (an exact verbatim '
    "substring copied character-for-character from that paragraph with zero "
    'edits), and "claim_text" (a concise factual claim supported by that quote). '
    "Do not paraphrase quotes, do not invent facts, and do not return markdown "
    "or commentary outside the JSON list."
)

_CLAIM_CLASSIFICATION_SYSTEM_PROMPT = (
    "You are a factual news analyst classifying the sourcing quality of verified "
    "claims based strictly on each claim's verified verbatim quote and claim text. "
    "Assign exactly one of these three labels to every claim:\n"
    '- "sourced": the verified quote contains a named person or identifiable '
    "document as the source.\n"
    '- "partially sourced": the quote contains attribution, but not to a named '
    "person or identifiable document.\n"
    '- "unsourced": the quote contains no attribution.\n'
    "Do not alter quotes, claim text, or paragraph indexes. Respond with a valid "
    "JSON list only, where every item is an object with keys "
    '"claim_id" (integer) and "source_flag" ("sourced", "partially sourced", or '
    '"unsourced").'
)

_EVENT_COMPARISON_SYSTEM_PROMPT = (
    "You are comparing coverage of one news event using only the supplied "
    "paragraph-grounded claims. Do not add facts, infer truth, score bias, or use "
    "outside knowledge. Return JSON only with keys agreements, differences, "
    "open_questions, and coverage_gaps. Every agreement and difference must cite at least two distinct "
    "canonical articles. Copy article_id, paragraph_index, and quote exactly from "
    "the input. Agreement means the claims report the same material fact; a "
    "difference means they report incompatible details or materially different "
    "emphasis. Coverage gaps are tentative: identify only topics reported by at "
    "least one source and article IDs with no matching grounded claim in the "
    "supplied claim ledger. Never say an article omitted a fact from its full "
    "text. Every item needs a statement or topic and citations; coverage gaps also "
    "need an integer array unmentioned_article_ids. Open questions must be genuine "
    "questions that remain unresolved by the supplied claims, each with exact "
    "supporting citations. Do not invent or alter quotes."
)


def build_summary_prompt(article_text: str, *, title: str | None = None) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) for three-bullet factual summarization."""
    header = f"Title: {title.strip()}\n\n" if title and title.strip() else ""
    user_prompt = (
        f"{header}"
        "Article text:\n"
        f"{article_text.strip()}\n\n"
        "Return JSON with exactly 3 bullets, each at most 25 words, using only facts "
        "present in the article text."
    )
    return _SYSTEM_PROMPT, user_prompt


def build_claim_extraction_prompt(
    paragraphs: Sequence[tuple[int, str]],
    *,
    title: str | None = None,
) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) requesting a JSON list of grounded claims."""
    header = f"Title: {title.strip()}\n\n" if title and title.strip() else ""
    numbered = "\n".join(f"[{index}] {text}" for index, text in paragraphs)
    user_prompt = (
        f"{header}"
        "Numbered paragraphs:\n"
        f"{numbered}\n\n"
        "Return a JSON list of claims. Each element must include:\n"
        '- "paragraph_index": integer index of the source paragraph\n'
        '- "quote": exact verbatim substring from that paragraph\n'
        '- "claim_text": concise factual statement supported by the quote'
    )
    return _CLAIM_EXTRACTION_SYSTEM_PROMPT, user_prompt


def build_claim_classification_prompt(
    claims: Sequence[tuple[int, int, str, str]],
    *,
    title: str | None = None,
) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) requesting JSON sourcing classifications.

    Each tuple in `claims` is `(claim_id, paragraph_index, quote, claim_text)`.
    """
    header = f"Title: {title.strip()}\n\n" if title and title.strip() else ""
    payload_items = [
        {
            "claim_id": claim_id,
            "paragraph_index": paragraph_index,
            "quote": quote,
            "claim_text": claim_text,
        }
        for claim_id, paragraph_index, quote, claim_text in claims
    ]
    items_json = json.dumps(payload_items, ensure_ascii=False, indent=2)
    user_prompt = (
        f"{header}"
        "Verified claims to classify:\n"
        f"{items_json}\n\n"
        'Return a JSON list of objects with "claim_id" and "source_flag" '
        'using only: "sourced", "partially sourced", or "unsourced".'
    )
    return _CLAIM_CLASSIFICATION_SYSTEM_PROMPT, user_prompt


def build_event_comparison_prompt(event_label: str, claims: Sequence[dict]) -> tuple[str, str]:
    """Build a comparison prompt from claims that have already passed grounding."""
    payload = json.dumps(
        {"event": event_label, "grounded_claims": list(claims)},
        ensure_ascii=False,
        indent=2,
    )
    user_prompt = (
        "Compare the supplied claims from this event. Identify supported "
        "agreements, differences, and tentative topics with no matching claim in "
        "some member articles. Use only the exact supplied citation tuples. Return "
        "a JSON object with arrays agreements, differences, and open_questions "
        "(items have statement or question and citations) and coverage_gaps (each item has topic, "
        "citations, and unmentioned_article_ids).\n\n"
        f"Input:\n{payload}"
    )
    return _EVENT_COMPARISON_SYSTEM_PROMPT, user_prompt
