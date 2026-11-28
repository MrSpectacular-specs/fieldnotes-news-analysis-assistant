"""Local, deterministic article-to-event cluster suggestions."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import math
import re

from news_analysis.db.models import Article

_TOKEN = re.compile(r"(?u)\b[\w'-]{3,}\b")
_STOP_WORDS = frozenset(
    "about after again against all also although among an and any are article as at be because been before being between both but by can could did do does during each for from further had has have he her here hers him his how i if in into is it its itself just may might more most news no nor not of off on once only or other our out over own said same she should since so some such than that the their theirs them then there these they this those through to too under until up us very was we were what when where which while who why will with would you your year years monday tuesday wednesday thursday friday saturday sunday today yesterday tomorrow".split()
)


@dataclass(frozen=True)
class EventSuggestion:
    article_ids: list[int]
    suggested_label: str
    similarity: float
    shared_terms: list[str]


def _weighted_tokens(article: Article) -> Counter[str]:
    counts: Counter[str] = Counter()
    title = article.title or ""
    summary = article.summary_json or ""
    body = (article.raw_text or "")[:5000]
    for token in _TOKEN.findall(title.lower()):
        normalized = token.strip("'-")
        if len(normalized) >= 3 and normalized not in _STOP_WORDS:
            counts[normalized] += 3
    for token in _TOKEN.findall(summary.lower()):
        normalized = token.strip("'-")
        if len(normalized) >= 3 and normalized not in _STOP_WORDS:
            counts[normalized] += 2
    for token in _TOKEN.findall(body.lower()):
        normalized = token.strip("'-")
        if len(normalized) >= 3 and normalized not in _STOP_WORDS:
            counts[normalized] += 1
    return counts


def suggest_event_clusters(
    articles: list[Article], *, threshold: float = 0.22
) -> list[EventSuggestion]:
    """Return reviewable groups using TF-IDF cosine similarity, without an LLM/API call."""
    if not 0.05 <= threshold <= 0.9:
        raise ValueError("Similarity threshold must be between 0.05 and 0.9.")
    if len(articles) < 2:
        return []

    token_counts = [_weighted_tokens(article) for article in articles]
    document_frequency: Counter[str] = Counter()
    for counts in token_counts:
        document_frequency.update(counts.keys())

    total = len(articles)
    vectors: list[dict[str, float]] = []
    for counts in token_counts:
        vector = {
            token: (1.0 + math.log(count)) * (math.log((total + 1) / (df + 1)) + 1.0)
            for token, count in counts.items()
            for df in (document_frequency[token],)
        }
        norm = math.sqrt(sum(value * value for value in vector.values()))
        vectors.append({token: value / norm for token, value in vector.items()} if norm else {})

    adjacency: dict[int, dict[int, float]] = defaultdict(dict)
    for left in range(total):
        for right in range(left + 1, total):
            a, b = vectors[left], vectors[right]
            if not a or not b:
                continue
            smaller, larger = (a, b) if len(a) <= len(b) else (b, a)
            shared = smaller.keys() & larger.keys()
            if len(shared) < 2:
                continue
            similarity = sum(smaller[token] * larger[token] for token in shared)
            if similarity >= threshold:
                adjacency[left][right] = similarity
                adjacency[right][left] = similarity

    visited: set[int] = set()
    suggestions: list[EventSuggestion] = []
    for start in range(total):
        if start in visited or not adjacency.get(start):
            continue
        stack = [start]
        component: list[int] = []
        visited.add(start)
        while stack:
            current = stack.pop()
            component.append(current)
            for neighbor in adjacency[current]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    stack.append(neighbor)
        if len(component) < 2:
            continue

        member_counts = Counter(
            token for index in component for token in token_counts[index].keys()
        )
        shared_terms = [
            token for token, count in member_counts.most_common()
            if count >= max(2, math.ceil(len(component) * 0.6))
        ][:4]
        central = max(
            component,
            key=lambda index: sum(adjacency[index].get(other, 0.0) for other in component if other != index),
        )
        label = (articles[central].title or "").strip()[:255]
        if not label:
            label = " ".join(term.title() for term in shared_terms[:3]) or "Related coverage"
        edge_scores = [
            score for index in component for other, score in adjacency[index].items()
            if other in component and index < other
        ]
        suggestions.append(
            EventSuggestion(
                article_ids=sorted(articles[index].id for index in component),
                suggested_label=label,
                similarity=sum(edge_scores) / len(edge_scores) if edge_scores else 0.0,
                shared_terms=shared_terms,
            )
        )

    return sorted(suggestions, key=lambda item: (-len(item.article_ids), -item.similarity, item.article_ids))
