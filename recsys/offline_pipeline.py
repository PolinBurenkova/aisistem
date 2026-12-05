"""End-to-end offline pipeline of the e-commerce recommendation prototype.

Stages
------
1. load the local raw data and build the item catalogue (category / parent / availability / price);
2. clean the event log, map events to implicit ratings and split it **by time** into
   train / labels / eval;
3. baseline: top popular items by `addtocart` count;
4. main model: implicit ALS + item-to-item cosine similarity built from the item factors;
5. ranking stage: logistic regression on top of ALS candidates (features:
   als_score, i2i similarity, popularity, category affinity, price, availability, ...);
6. evaluation: Precision@10, Recall@10, NDCG@10 and Coverage@10 on the untouched holdout;
7. saving artefacts consumed by the FastAPI/stdlib service.

Run from the repository root:
    python recsys/offline_pipeline.py
"""
from __future__ import annotations

import argparse
import json
import os
import time

import numpy as np
import pandas as pd

from recsys_lib.als import ImplicitALS
from recsys_lib.metrics import evaluate
from recsys_lib.preprocessing import (
    build_catalogue,
    ground_truth,
    load_raw,
    prepare_events,
    temporal_split,
)
from recsys_lib.ranker import FeatureBuilder, LogisticRanker

TOP_K = 10
N_CANDIDATES_ALS = 100
N_CANDIDATES_POPULAR = 40
N_RECS_PER_USER = 100


def build_popular(train: pd.DataFrame, catalogue: pd.DataFrame, n_top: int = 100) -> pd.DataFrame:
    """Top-n most frequently added-to-cart items of the training period."""
    counts = train[train["event"] == "addtocart"]["item_idx"].value_counts()
    views = train[train["event"] == "view"]["item_idx"].value_counts()
    popular = pd.DataFrame({"item_idx": counts.index, "items_selected": counts.to_numpy()})
    popular["views"] = popular["item_idx"].map(views).fillna(0).astype(int)
    popular["score"] = popular["items_selected"] / popular["items_selected"].max()
    popular = popular.head(n_top).reset_index(drop=True)
    popular["rank"] = np.arange(1, len(popular) + 1)
    popular = popular.merge(
        catalogue[["item_idx", "item_id", "category_id", "parent_id", "available", "price"]],
        on="item_idx",
        how="left",
    )
    return popular


def generate_candidates(
    model: ImplicitALS,
    users: list[int],
    popular_items: np.ndarray,
    n_als: int = N_CANDIDATES_ALS,
) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """Generates ALS candidates, padded with popular items (so the ranker can re-rank them)."""
    candidates = {}
    for user in users:
        items, scores = model.recommend(user, n=n_als)
        pad = np.setdiff1d(popular_items, items, assume_unique=False)[:N_CANDIDATES_POPULAR]
        items = np.concatenate([items, pad])
        scores = np.concatenate([scores, np.zeros(len(pad))])
        candidates[user] = (items, scores)
    return candidates


def rank_candidates(
    candidates: dict[int, tuple[np.ndarray, np.ndarray]],
    builder: FeatureBuilder,
    ranker: LogisticRanker,
) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """Scores candidate lists with the ranking model, returns (items, probabilities)."""
    ranked = {}
    for user, (items, scores) in candidates.items():
        lo, hi = float(scores.min()), float(scores.max())
        X = builder.transform(user, items, scores, als_min=lo, als_max=hi)
        proba = ranker.predict_proba(X)
        order = np.argsort(-proba)
        ranked[user] = (items[order], proba[order])
    return ranked


def top_by_score(candidates: dict[int, tuple[np.ndarray, np.ndarray]], k: int) -> dict[int, list[int]]:
    """Ranks candidates by the raw ALS score (used as an ablation)."""
    return {
        user: items[np.argsort(-scores)][:k].tolist()
        for user, (items, scores) in candidates.items()
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Offline pipeline of the recommendation system")
    parser.add_argument("--raw-dir", default=os.path.join("data", "raw"))
    parser.add_argument("--recs-dir", default=os.path.join("fastapi_service", "recommendations"))
    parser.add_argument("--artifacts-dir", default=os.path.join("recsys", "artifacts"))
    parser.add_argument("--factors", type=int, default=24)
    parser.add_argument("--iterations", type=int, default=10)
    args = parser.parse_args()

    os.makedirs(args.recs_dir, exist_ok=True)
    os.makedirs(os.path.join(args.artifacts_dir), exist_ok=True)
    started = time.time()

    # ---------------------------------------------------------------- 1. data
    frames = load_raw(args.raw_dir)
    catalogue = build_catalogue(frames)
    events, user_ids, item_ids = prepare_events(frames["events"])

    # Align the catalogue with the encoded item index space (some items may be filtered out).
    catalogue = catalogue[catalogue["item_id"].isin(item_ids)].copy()
    catalogue["item_idx"] = np.searchsorted(item_ids, catalogue["item_id"].to_numpy())
    catalogue = catalogue.sort_values("item_idx").reset_index(drop=True)
    cat_arrays = {
        "category_id": catalogue["category_id"].to_numpy(),
        "parent_id": catalogue["parent_id"].to_numpy(),
        "price": catalogue["price"].to_numpy(),
        "available": catalogue["available"].to_numpy(),
    }

    train, labels, holdout, train_end, labels_end = temporal_split(events)

    n_users, n_items = len(user_ids), len(item_ids)
    print(f"Users: {n_users:,} | Items: {n_items:,} | Events: {len(events):,}")
    print(f"Train: {len(train):,} | Labels: {len(labels):,} | Eval: {len(holdout):,}")
    print(f"Temporal split: train < {train_end} | labels < {labels_end}")

    # ---------------------------------------------------------------- 2. baseline
    popular = build_popular(train, catalogue)
    popular_items = popular["item_idx"].to_numpy()
    default_recs = popular["item_id"].tolist()

    # ---------------------------------------------------------------- 3. ALS on train
    print("\n[1/3] Fitting ALS on the training period ...")
    als_train = ImplicitALS(n_factors=args.factors, n_iter=args.iterations)
    als_train.fit(
        train["user_idx"].to_numpy(),
        train["item_idx"].to_numpy(),
        train["rating"].to_numpy(),
        n_users,
        n_items,
    )

    # ---------------------------------------------------------------- 4. ranking dataset
    print("[2/3] Building the supervised ranking dataset on the labels period ...")
    label_users = sorted(set(labels["user_idx"]) & set(range(n_users)))
    label_candidates = generate_candidates(als_train, label_users, popular_items)
    label_gt = ground_truth(labels)

    sim_train = als_train.item_similarity()
    builder = FeatureBuilder(
        n_users=n_users,
        n_items=n_items,
        catalogue=cat_arrays,
        similarity=sim_train,
    ).fit_history(train)

    X_parts, y_parts = [], []
    for user, (items, scores) in label_candidates.items():
        lo, hi = float(scores.min()), float(scores.max())
        X_parts.append(builder.transform(user, items, scores, als_min=lo, als_max=hi))
        y_parts.append(np.array([1 if item in label_gt.get(user, set()) else 0 for item in items]))
    X_train = np.vstack(X_parts)
    y_train = np.concatenate(y_parts)
    print(f"Ranking dataset: {X_train.shape[0]:,} rows x {X_train.shape[1]} features, "
          f"positive rate = {y_train.mean():.4f}")

    ranker = LogisticRanker().fit(X_train, y_train)
    print("Top-5 features:", list(ranker.feature_importance())[:5])

    # ---------------------------------------------------------------- 5. inference model
    print("[3/3] Refitting ALS on train + labels and generating final recommendations ...")
    inference = pd.concat([train, labels], ignore_index=True)
    als_inference = ImplicitALS(n_factors=args.factors, n_iter=args.iterations)
    als_inference.fit(
        inference["user_idx"].to_numpy(),
        inference["item_idx"].to_numpy(),
        inference["rating"].to_numpy(),
        n_users,
        n_items,
    )

    builder_inference = FeatureBuilder(
        n_users=n_users,
        n_items=n_items,
        catalogue=cat_arrays,
        similarity=als_inference.item_similarity(),
    ).fit_history(inference)

    warm_users = sorted(set(holdout["user_idx"]) & set(inference["user_idx"]))
    cold_users = sorted(set(holdout["user_idx"]) - set(inference["user_idx"]))
    eval_candidates = generate_candidates(als_inference, warm_users, popular_items)

    als_ranked = top_by_score(eval_candidates, N_RECS_PER_USER)
    cb_ranked = rank_candidates(eval_candidates, builder_inference, ranker)

    # ---------------------------------------------------------------- 6. evaluation
    gt = ground_truth(holdout)
    relevant = {u: gt[u] for u in warm_users if gt.get(u)}
    print(f"Holdout users: {len(gt):,} | warm users with positives: {len(relevant):,} | "
          f"cold users: {len(cold_users):,}")

    popularity_preds = {u: default_recs[:N_RECS_PER_USER] for u in warm_users}
    als_preds = {u: [int(item_ids[i]) for i in items] for u, items in als_ranked.items()}
    cb_preds = {u: [int(item_ids[i]) for i in items] for u, (items, _) in cb_ranked.items()}
    cb_scores = {u: scores for u, (_, scores) in cb_ranked.items()}

    results = {
        "Popularity baseline": evaluate(popularity_preds, _map_gt(gt, item_ids), n_items, TOP_K),
        "ALS + popularity candidates": evaluate(als_preds, _map_gt(gt, item_ids), n_items, TOP_K),
        "ALS + i2i + ranker (two-stage)": evaluate(cb_preds, _map_gt(gt, item_ids), n_items, TOP_K),
    }

    print("\n=== Metrics on the holdout (top-10) ===")
    for name, metric in results.items():
        print(f"{name:34s} P@10={metric['precision_at_10']:.4f}  "
              f"R@10={metric['recall_at_10']:.4f}  NDCG@10={metric['ndcg_at_10']:.4f}  "
              f"Coverage@10={metric['coverage_at_10']:.4f}")

    # ---------------------------------------------------------------- 7. artefacts
    _save_recs(
        popular, default_recs, args.recs_dir, personal=cb_preds, scores=cb_scores,
        catalogue=catalogue, item_ids=item_ids, user_ids=user_ids,
    )
    als_inference.save(os.path.join(args.recs_dir, "als_factors.npz"))
    ranker.save(os.path.join(args.recs_dir, "ranker.json"))

    # Item-to-item similarity table used by the online (features) service.
    rows_i, cols_i, values_i = als_inference.similar_items(n_top=20)
    similar_items = pd.DataFrame(
        {
            "id": np.arange(1, len(rows_i) + 1),
            "rec_id": np.arange(1, len(rows_i) + 1),
            "itemid_1": item_ids[rows_i],
            "itemid_2": item_ids[cols_i],
            "score": values_i.round(6),
        }
    )
    similar_items.to_csv(os.path.join(args.recs_dir, "similar_items.csv"), index=False)
    print(f"Similar-items table: {len(similar_items):,} rows for {len(np.unique(rows_i)):,} items")

    np.save(os.path.join(args.recs_dir, "item_ids.npy"), item_ids)
    np.save(os.path.join(args.recs_dir, "user_ids.npy"), user_ids)

    summary = {
        "dataset": {
            "users": int(n_users),
            "items": int(n_items),
            "events": int(len(events)),
            "train_events": int(len(train)),
            "labels_events": int(len(labels)),
            "eval_events": int(len(holdout)),
            "train_end": str(train_end),
            "labels_end": str(labels_end),
            "cold_holdout_users": len(cold_users),
        },
        "params": {
            "als_factors": args.factors,
            "als_iterations": args.iterations,
            "als_alpha": 40.0,
            "als_reg": 0.08,
            "top_k": TOP_K,
            "candidates_per_user": N_CANDIDATES_ALS + N_CANDIDATES_POPULAR,
            "ranker": "logistic regression (numpy)",
        },
        "metrics": results,
        "ranker_importance": ranker.feature_importance(),
        "evaluated_users": len(relevant),
        "elapsed_sec": round(time.time() - started, 1),
    }
    with open(os.path.join(args.artifacts_dir, "metrics.json"), "w", encoding="utf-8") as fd:
        json.dump(summary, fd, indent=2, ensure_ascii=False)

    comparison = pd.DataFrame(results).T.reset_index().rename(columns={"index": "model"})
    comparison.to_csv(os.path.join(args.artifacts_dir, "model_comparison.csv"), index=False,
                      encoding="utf-8")
    print(f"\nArtefacts saved to {args.recs_dir}")
    print(f"Metrics saved to {os.path.join(args.artifacts_dir, 'metrics.json')}")
    print(f"Total time: {time.time() - started:.1f} s")


def _map_gt(gt: dict[int, set[int]], item_ids: np.ndarray) -> dict[int, set[int]]:
    """Translates holdout ground truth from encoded indices to original item ids."""
    return {user: {int(item_ids[i]) for i in items} for user, items in gt.items()}


def _save_recs(
    popular: pd.DataFrame,
    default_recs: list[int],
    recs_dir: str,
    personal: dict[int, list[int]],
    scores: dict[int, np.ndarray],
    catalogue: pd.DataFrame,
    item_ids: np.ndarray,
    user_ids: np.ndarray,
) -> None:
    """Writes the recommendation tables consumed by the web service."""
    default = pd.DataFrame(
        {
            "id": np.arange(1, len(default_recs) + 1),
            "item_id": default_recs,
            "items_selected": popular["items_selected"].to_numpy(),
            "score": popular["score"].to_numpy(),
            "rank": np.arange(1, len(default_recs) + 1),
        }
    )
    default.to_csv(os.path.join(recs_dir, "default_recs.csv"), index=False)

    rows = []
    for user, items in personal.items():
        proba = scores[user]
        for rank, (item, score) in enumerate(zip(items[:N_RECS_PER_USER], proba), start=1):
            rows.append((int(user_ids[user]), int(item), rank, round(float(score), 6)))
    pd.DataFrame(rows, columns=["user_id", "item_id", "rank", "cb_score"]).to_csv(
        os.path.join(recs_dir, "personal_recs.csv"), index=False
    )

    catalogue_out = catalogue[["item_id", "category_id", "parent_id", "available", "price"]]
    catalogue_out.to_csv(os.path.join(recs_dir, "catalog.csv"), index=False)


if __name__ == "__main__":
    main()
