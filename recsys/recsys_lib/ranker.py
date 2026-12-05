"""Two-stage ranking: candidate features + logistic-regression ranker.

The reference solution trains a CatBoost classifier on top of ALS candidates with the features
`als_score`, `category_id`, `parent_id`, `available`.  CatBoost is not installable in the offline
environment, therefore the ranking stage is implemented as a NumPy logistic regression over an
extended feature set.  The interface (`fit`, `predict_proba`) is kept compatible so the
gradient-boosting implementation can be plugged back in without touching the pipeline.
"""
from __future__ import annotations

import json

import numpy as np

FEATURES = [
    "als_score",
    "als_rank_pct",
    "i2i_max",
    "i2i_mean_top3",
    "i2i_last",
    "item_carts",
    "item_views",
    "item_ctr",
    "category_affinity",
    "parent_affinity",
    "price_z",
    "available",
    "user_activity",
    "popularity_rank",
]


class FeatureBuilder:
    """Builds the supervised ranking matrix from a user history slice."""

    def __init__(
        self,
        n_users: int,
        n_items: int,
        catalogue: dict[str, np.ndarray],
        similarity: np.ndarray,
    ) -> None:
        self.n_users = n_users
        self.n_items = n_items
        # Real catalogues use very large category ids (2053013552326770905 in REES46), so the
        # categories are factorised into a compact 0..K-1 index space before bincount/affinity.
        _, self.category = np.unique(catalogue["category_id"], return_inverse=True)
        _, self.parent = np.unique(catalogue["parent_id"], return_inverse=True)
        self.n_categories = int(self.category.max()) + 1
        self.n_parents = int(self.parent.max()) + 1
        self.price = catalogue["price"]
        self.available = catalogue["available"]
        self.similarity = similarity
        self.price_mean = float(self.price.mean())
        self.price_std = float(self.price.std() or 1.0)

    def fit_history(self, events) -> "FeatureBuilder":
        """Pre-computes item statistics and per-user category affinity from a history slice."""
        self.item_views = np.zeros(self.n_items)
        self.item_carts = np.zeros(self.n_items)
        views = events[events["event"] == "view"]["item_idx"].to_numpy()
        carts = events[events["event"] == "addtocart"]["item_idx"].to_numpy()
        np.add.at(self.item_views, views, 1)
        np.add.at(self.item_carts, carts, 1)

        order = np.argsort(-(self.item_carts + 0.1 * self.item_views))
        ranks = np.empty(self.n_items)
        ranks[order] = np.arange(self.n_items)
        self.popularity_rank = 1.0 - ranks / max(self.n_items - 1, 1)

        self.user_items: dict[int, np.ndarray] = {}
        self.user_last: dict[int, int] = {}
        self.user_activity = np.zeros(self.n_users)
        self.category_affinity = {}
        self.parent_affinity = {}

        for user, group in events.groupby("user_idx"):
            items = group["item_idx"].to_numpy()
            weights = group["rating"].to_numpy()
            self.user_items[int(user)] = np.unique(items)
            self.user_last[int(user)] = int(items[-1])
            self.user_activity[int(user)] = len(group)
            cat_weights = np.bincount(self.category[items], weights=weights,
                                      minlength=self.n_categories)
            par_weights = np.bincount(self.parent[items], weights=weights,
                                      minlength=self.n_parents)
            self.category_affinity[int(user)] = cat_weights / max(cat_weights.sum(), 1e-9)
            self.parent_affinity[int(user)] = par_weights / max(par_weights.sum(), 1e-9)
        return self

    def transform(
        self,
        user: int,
        items: np.ndarray,
        als_scores: np.ndarray,
        als_min: float = 0.0,
        als_max: float = 1.0,
    ) -> np.ndarray:
        """Returns the (len(items), n_features) matrix for one user."""
        items = np.asarray(items, dtype=int)
        history = self.user_items.get(user, np.array([], dtype=int))

        if history.size:
            sims = self.similarity[np.ix_(history, items)]
            i2i_max = sims.max(axis=0)
            top3 = np.sort(sims, axis=0)[-3:]
            i2i_mean = top3.mean(axis=0)
        else:
            i2i_max = np.zeros(len(items))
            i2i_mean = np.zeros(len(items))

        last = self.user_last.get(user, -1)
        i2i_last = self.similarity[last, items] if last >= 0 else np.zeros(len(items))

        # Percentile of the candidate inside the user's own ALS ranking (0 = best).
        order = np.argsort(-als_scores)
        rank_pct = np.empty(len(items))
        rank_pct[order] = np.arange(len(items)) / max(len(items) - 1, 1)

        cat_aff = self.category_affinity.get(user, np.zeros(self.n_categories))
        par_aff = self.parent_affinity.get(user, np.zeros(self.n_parents))
        scale = max(als_max - als_min, 1e-9)

        return np.column_stack(
            [
                (als_scores - als_min) / scale,
                rank_pct,
                i2i_max,
                i2i_mean,
                i2i_last,
                np.log1p(self.item_carts[items]),
                np.log1p(self.item_views[items]),
                self.item_carts[items] / (self.item_views[items] + 1.0),
                cat_aff[self.category[items]],
                par_aff[self.parent[items]],
                (self.price[items] - self.price_mean) / self.price_std,
                self.available[items].astype(float),
                np.log1p(self.user_activity[user]) * np.ones(len(items)),
                self.popularity_rank[items],
            ]
        )


class LogisticRanker:
    """L2-regularised logistic regression trained with full-batch gradient descent."""

    def __init__(self, n_iter: int = 600, lr: float = 0.35, l2: float = 1e-4) -> None:
        self.n_iter = n_iter
        self.lr = lr
        self.l2 = l2
        self.weights: np.ndarray | None = None
        self.bias = 0.0
        self.mean: np.ndarray | None = None
        self.std: np.ndarray | None = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> "LogisticRanker":
        """Fits the model; the positive class is over-weighted to fight the label imbalance."""
        self.mean = X.mean(axis=0)
        self.std = X.std(axis=0)
        self.std[self.std < 1e-9] = 1.0
        Xs = (X - self.mean) / self.std

        w = np.zeros(Xs.shape[1])
        b = 0.0
        pos_weight = max((len(y) - y.sum()) / max(y.sum(), 1.0), 1.0) * 0.35
        sample_weight = np.where(y == 1, pos_weight, 1.0)

        for _ in range(self.n_iter):
            z = Xs @ w + b
            p = 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))
            error = (p - y) * sample_weight
            grad_w = Xs.T @ error / len(y) + self.l2 * w
            grad_b = error.mean()
            w -= self.lr * grad_w
            b -= self.lr * grad_b

        self.weights = w
        self.bias = b
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        """Returns the probability of the positive (`addtocart`) class."""
        Xs = (X - self.mean) / self.std
        z = Xs @ self.weights + self.bias
        return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))

    def feature_importance(self) -> dict[str, float]:
        """Absolute standardised weights, sorted descending."""
        pairs = sorted(zip(FEATURES, np.abs(self.weights)), key=lambda kv: -kv[1])
        return {name: round(float(value), 4) for name, value in pairs}

    def save(self, path: str) -> None:
        """Persists the model as JSON (no pickle dependency)."""
        payload = {
            "features": FEATURES,
            "weights": self.weights.tolist(),
            "bias": float(self.bias),
            "mean": self.mean.tolist(),
            "std": self.std.tolist(),
            "importance": self.feature_importance(),
        }
        with open(path, "w", encoding="utf-8") as fd:
            json.dump(payload, fd, indent=2)

    @classmethod
    def load(cls, path: str) -> "LogisticRanker":
        """Restores the model from JSON."""
        with open(path, encoding="utf-8") as fd:
            payload = json.load(fd)
        model = cls()
        model.weights = np.array(payload["weights"])
        model.bias = payload["bias"]
        model.mean = np.array(payload["mean"])
        model.std = np.array(payload["std"])
        return model
