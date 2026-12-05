"""Implicit-feedback ALS (Alternating Least Squares) implemented with NumPy only.

The reference solution uses `implicit.cpu.als.AlternatingLeastSquares`.  The package is a
compiled dependency that cannot be installed in the offline lab environment, so the algorithm is
re-implemented here.  The math is the classic Hu, Koren & Volinsky formulation:

    x_u = (Yᵀ C_u Y + λI)⁻¹ Yᵀ C_u p_u ,  C_u = I + α · R_u

where `R_u` is the observed implicit feedback (rating: view = 0.1, addtocart = 1.0) and `p_u` is
the binarised preference vector.  The same alternating updates are applied to the item factors.
"""
from __future__ import annotations

import numpy as np


class ImplicitALS:
    """Matrix factorisation for implicit feedback."""

    def __init__(
        self,
        n_factors: int = 24,
        n_iter: int = 10,
        reg: float = 0.08,
        alpha: float = 40.0,
        seed: int = 2049,
    ) -> None:
        self.n_factors = n_factors
        self.n_iter = n_iter
        self.reg = reg
        self.alpha = alpha
        self.seed = seed
        self.user_factors: np.ndarray | None = None
        self.item_factors: np.ndarray | None = None

    def fit(
        self,
        user_idx: np.ndarray,
        item_idx: np.ndarray,
        rating: np.ndarray,
        n_users: int,
        n_items: int,
    ) -> "ImplicitALS":
        """Fits the model on the (user, item, rating) triples."""
        rng = np.random.default_rng(self.seed)
        R = np.zeros((n_users, n_items), dtype=np.float64)
        np.add.at(R, (user_idx, item_idx), rating)
        R = np.clip(R, 0.0, 1.0)
        P = (R > 0).astype(np.float64)
        C = 1.0 + self.alpha * R

        X = rng.normal(0.0, 0.01, size=(n_users, self.n_factors))
        Y = rng.normal(0.0, 0.01, size=(n_items, self.n_factors))
        eye = np.eye(self.n_factors) * self.reg

        for _ in range(self.n_iter):
            # ---- user step (item factors fixed)
            YtY = Y.T @ Y
            for u in range(n_users):
                mask = P[u] > 0
                if not mask.any():
                    continue
                Yu = Y[mask]
                cu = C[u][mask]
                A = YtY + (Yu.T * (cu - 1.0)) @ Yu + eye
                b = Yu.T @ (cu * P[u][mask])
                X[u] = np.linalg.solve(A, b)

            # ---- item step (user factors fixed)
            XtX = X.T @ X
            for i in range(n_items):
                mask = P[:, i] > 0
                if not mask.any():
                    continue
                Xi = X[mask]
                ci = C[mask, i]
                A = XtX + (Xi.T * (ci - 1.0)) @ Xi + eye
                b = Xi.T @ (ci * P[mask, i])
                Y[i] = np.linalg.solve(A, b)

        self.user_factors = X
        self.item_factors = Y
        return self

    # ------------------------------------------------------------------ inference
    def scores(self, user: int) -> np.ndarray:
        """Returns the score vector of a user over all items."""
        return self.user_factors[user] @ self.item_factors.T

    def recommend(self, user: int, n: int = 100, exclude: set[int] | None = None) -> tuple[np.ndarray, np.ndarray]:
        """Returns top-n item indices and scores for a user."""
        scores = self.scores(user).astype(np.float64).copy()
        if exclude:
            scores[list(exclude)] = -np.inf
        n = min(n, len(scores))
        top = np.argpartition(-scores, n - 1)[:n]
        top = top[np.argsort(-scores[top])]
        keep = np.isfinite(scores[top])
        return top[keep], scores[top[keep]]

    def item_similarity(self) -> np.ndarray:
        """Cosine similarity between item factors."""
        if self.item_factors is None:
            raise RuntimeError("Model is not fitted")
        norms = np.linalg.norm(self.item_factors, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        unit = self.item_factors / norms
        return unit @ unit.T

    def similar_items(self, n_top: int = 20) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Returns (item_idx, similar_item_idx, score) triples ordered by score."""
        sim = self.item_similarity()
        np.fill_diagonal(sim, -np.inf)
        rows, cols, values = [], [], []
        n_top = min(n_top, sim.shape[1] - 1)
        for i in range(sim.shape[0]):
            idx = np.argpartition(-sim[i], n_top)[:n_top]
            idx = idx[np.argsort(-sim[i][idx])]
            for j in idx:
                if np.isfinite(sim[i, j]) and sim[i, j] > 0:
                    rows.append(i)
                    cols.append(j)
                    values.append(float(sim[i, j]))
        return np.array(rows), np.array(cols), np.array(values)

    # ------------------------------------------------------------------ persistence
    def save(self, path: str) -> None:
        """Saves the factor matrices into a single npz archive."""
        np.savez(path, user_factors=self.user_factors, item_factors=self.item_factors)

    @classmethod
    def load(cls, path: str) -> "ImplicitALS":
        """Loads factor matrices from an npz archive."""
        data = np.load(path if path.endswith(".npz") else path + ".npz")
        model = cls()
        model.user_factors = data["user_factors"]
        model.item_factors = data["item_factors"]
        return model
