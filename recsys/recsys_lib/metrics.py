"""Recommendation quality metrics: Precision@k, Recall@k, NDCG@k, Coverage@k."""
from __future__ import annotations

import math

import numpy as np


def _dcg(hits: list[int]) -> float:
    """Discounted cumulative gain for a binary relevance list."""
    return sum(1.0 / math.log2(i + 2) for i, h in enumerate(hits) if h)


def precision_at_k(recommended: list[int], relevant: set[int], k: int = 10) -> float:
    """Share of relevant items among the first k recommendations."""
    if k <= 0:
        return 0.0
    top = recommended[:k]
    return len(set(top) & set(relevant)) / k


def recall_at_k(recommended: list[int], relevant: set[int], k: int = 10) -> float:
    """Share of relevant items that were found in the first k recommendations."""
    if not relevant:
        return 0.0
    top = recommended[:k]
    return len(set(top) & set(relevant)) / len(relevant)


def ndcg_at_k(recommended: list[int], relevant: set[int], k: int = 10) -> float:
    """Normalised discounted cumulative gain (binary relevance, ideal ranking = all hits)."""
    top = recommended[:k]
    hits = [1 if item in relevant else 0 for item in top]
    ideal = [1] * min(len(relevant), k)
    idcg = _dcg(ideal)
    if idcg == 0:
        return 0.0
    return _dcg(hits) / idcg


def coverage_at_k(predictions: dict[int, list[int]], n_items: int, k: int = 10) -> float:
    """Share of the catalogue that appears at least once in the top-k of any user."""
    if n_items <= 0:
        return 0.0
    recommended = set()
    for items in predictions.values():
        recommended.update(items[:k])
    return len(recommended) / n_items


def evaluate(
    predictions: dict[int, list[int]],
    relevant: dict[int, set[int]],
    n_items: int,
    k: int = 10,
) -> dict[str, float]:
    """Aggregates the metrics over all users that have at least one holdout positive."""
    users = [u for u in predictions if relevant.get(u)]
    if not users:
        return {f"precision_at_{k}": 0.0, f"recall_at_{k}": 0.0,
                f"ndcg_at_{k}": 0.0, f"coverage_at_{k}": 0.0, "n_users": 0}

    precision = float(np.mean([precision_at_k(predictions[u], relevant[u], k) for u in users]))
    recall = float(np.mean([recall_at_k(predictions[u], relevant[u], k) for u in users]))
    ndcg = float(np.mean([ndcg_at_k(predictions[u], relevant[u], k) for u in users]))

    return {
        f"precision_at_{k}": round(precision, 5),
        f"recall_at_{k}": round(recall, 5),
        f"ndcg_at_{k}": round(ndcg, 5),
        f"coverage_at_{k}": round(coverage_at_k(predictions, n_items, k), 5),
        "n_users": len(users),
    }
