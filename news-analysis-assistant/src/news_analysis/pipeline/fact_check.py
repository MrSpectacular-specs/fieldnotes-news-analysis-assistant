"""Evidence lookup against published fact checks; verdict matching is human-reviewed."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from typing import Any

import httpx
from sqlalchemy.orm import Session

from news_analysis.db.models import Article

FACT_CHECK_SEARCH_URL = "https://factchecktools.googleapis.com/v1alpha1/claims:search"


def _rating_bucket(value: str) -> str:
    rating = re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()
    false_ratings = {"false", "mostly false", "pants on fire", "fake", "incorrect", "fabricated"}
    true_ratings = {"true", "mostly true", "accurate", "correct"}
    mixed_ratings = {"mixed", "half true", "partly true", "partially true", "misleading", "needs context", "out of context"}
    if rating in false_ratings:
        return "false"
    if rating in true_ratings:
        return "true"
    if rating in mixed_ratings:
        return "mixed"
    return "unknown"


def article_claim_metrics(checked_claims: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute a verdict share only from human-confirmed, clearly rated claim matches."""
    false_count = true_count = mixed_count = confirmed_count = 0
    for item in checked_claims:
        buckets = [
            _rating_bucket(str(review.get("rating", "")))
            for review in item.get("reviews", [])
            if review.get("match_status") == "confirmed"
        ]
        buckets = [bucket for bucket in buckets if bucket != "unknown"]
        if not buckets:
            continue
        confirmed_count += 1
        if "mixed" in buckets or ("false" in buckets and "true" in buckets):
            mixed_count += 1
        elif all(bucket == "false" for bucket in buckets):
            false_count += 1
        elif all(bucket == "true" for bucket in buckets):
            true_count += 1
        else:
            mixed_count += 1
    rated_count = false_count + true_count
    return {
        "false_percentage": round(false_count * 100 / rated_count, 1) if rated_count else None,
        "false_claim_count": false_count,
        "true_claim_count": true_count,
        "mixed_claim_count": mixed_count,
        "rated_claim_count": rated_count,
        "confirmed_claim_count": confirmed_count,
        "pending_review_count": sum(
            1 for item in checked_claims
            if any(review.get("match_status") == "pending" for review in item.get("reviews", []))
        ),
    }


def scan_article_claims(
    db: Session,
    article: Article,
    api_key: str,
    *,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Search published fact checks for each saved claim and persist review candidates."""
    own_client = http_client is None
    client = http_client or httpx.Client(timeout=15.0)
    checked_at = datetime.now(timezone.utc)
    checked_claims: list[dict[str, Any]] = []
    try:
        for claim in article.claims:
            item: dict[str, Any] = {
                "claim_id": claim.id,
                "claim_text": claim.claim_text,
                "paragraph_index": claim.paragraph_index,
                "quote": claim.quote,
                "reviews": [],
                "error": None,
            }
            try:
                response = client.get(
                    FACT_CHECK_SEARCH_URL,
                    params={"key": api_key, "query": claim.claim_text, "pageSize": 5},
                )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise ValueError("Fact-check service returned an invalid response body.")
                seen_urls: set[str] = set()
                for match in payload.get("claims", []):
                    matched_claim_text = str(match.get("text", "")).strip()
                    for review in match.get("claimReview", []):
                        review_url = str(review.get("url", "")).strip()
                        if not review_url or review_url in seen_urls:
                            continue
                        seen_urls.add(review_url)
                        publisher = review.get("publisher") or {}
                        item["reviews"].append({
                            "review_claim_text": matched_claim_text,
                            "publisher": str(publisher.get("name", "Unknown publisher")),
                            "review_url": review_url,
                            "review_title": str(review.get("title", "Fact check")),
                            "review_date": review.get("reviewDate"),
                            "rating": str(review.get("textualRating", "Unspecified")),
                            "match_status": "pending",
                        })
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                item["error"] = f"Fact-check search failed ({type(exc).__name__})."
            checked_claims.append(item)
    finally:
        if own_client:
            client.close()

    article.fact_check_json = json.dumps(checked_claims, ensure_ascii=False)
    article.fact_check_checked_at = checked_at
    db.add(article)
    db.commit()
    return serialize_article_fact_checks(article)


def serialize_article_fact_checks(article: Article) -> dict[str, Any]:
    claims = json.loads(article.fact_check_json) if article.fact_check_json else [
        {
            "claim_id": claim.id,
            "claim_text": claim.claim_text,
            "paragraph_index": claim.paragraph_index,
            "quote": claim.quote,
            "reviews": [],
            "error": None,
        }
        for claim in article.claims
    ]
    return {
        "article_id": article.id,
        "title": article.title or article.url or f"Article {article.id}",
        "outlet_name": article.outlet.name if article.outlet else None,
        "checked_at": article.fact_check_checked_at,
        "status": "not_checked" if article.fact_check_checked_at is None else (
            "error" if claims and all(item.get("error") for item in claims) else "checked"
        ),
        "claims": claims,
        **article_claim_metrics(claims),
    }
