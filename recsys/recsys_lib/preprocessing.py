"""Preprocessing and temporal splitting of the e-commerce event log.

The transformations follow the reference notebook (`recsys/recommendation_system.ipynb`):

* raw column names are renamed to `user_id` / `item_id` / `transaction_id`;
* rare users and rare items are filtered out to reduce the sparsity of the user-item matrix;
* `transaction` events are dropped: a purchased item must not be recommended again;
* events are mapped to an implicit rating (`view` -> 0.1, `addtocart` -> 1.0);
* the split is **temporal** and three-way:

      |------------------ train ------------------|-- labels --|-- eval --|
      t0                                       t1           t2          t3

  `train` is used for the ALS model and for the popularity baseline, `labels` is used to build
  the supervised ranking dataset (candidates + binary target), and `eval` is the untouched
  holdout that is used only for the final metric computation.
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

RATINGS = {"view": 0.1, "addtocart": 1.0}
MIN_USER_EVENTS = 8
MIN_ITEM_EVENTS = 12


def load_raw(raw_dir: str = os.path.join("data", "raw")) -> dict[str, pd.DataFrame]:
    """Loads the raw csv files of the case."""
    frames = {}
    for name in ("events", "category_tree", "item_properties_part1", "item_properties_part2"):
        frames[name] = pd.read_csv(os.path.join(raw_dir, f"{name}.csv"))
    return frames


def build_catalogue(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Builds the item catalogue: category, parent category, availability, price.

    Both item-property parts are concatenated, duplicates are resolved by the latest timestamp
    (the same "time-aware dedup" as in the reference EDA), then the category tree is joined.
    """
    props = pd.concat(
        [frames["item_properties_part1"], frames["item_properties_part2"]],
        ignore_index=True,
    )
    props["timestamp"] = props["timestamp"].astype("int64")
    props["value"] = props["value"].astype("string")

    category = (
        props.query("property == 'categoryid'")
        .sort_values(["itemid", "timestamp"])
        .drop_duplicates(subset=["itemid"], keep="last")
        .assign(category_id=lambda df: df["value"].astype("int64"))
        [["itemid", "category_id"]]
    )
    available = (
        props.query("property == 'available'")
        .sort_values(["itemid", "timestamp"])
        .drop_duplicates(subset=["itemid"], keep="last")
        .assign(available=lambda df: df["value"].astype("int64"))
        [["itemid", "available"]]
    )

    catalogue = (
        category.merge(available, on="itemid", how="left")
        .merge(frames["category_tree"], left_on="category_id", right_on="categoryid", how="left")
        .rename(columns={"itemid": "item_id", "parentid": "parent_id"})
        .drop(columns=["categoryid"])
    )
    # Root categories have no parent: 0 is a valid "no parent" bucket for bincount-based features.
    catalogue["parent_id"] = catalogue["parent_id"].fillna(0).astype("int64")
    catalogue["available"] = catalogue["available"].fillna(1).astype("int64")

    # Price is present in the real REES46 log (`price` property).  For datasets without it
    # (the synthetic fallback generator) a deterministic surrogate is produced instead, so the
    # ranking model always has a numeric item-level feature.
    price_props = (
        props.query("property == 'price'")
        .assign(price=lambda df: pd.to_numeric(df["value"], errors="coerce"))
        .groupby("itemid")["price"]
        .median()
    )
    catalogue["price"] = catalogue["item_id"].map(price_props)
    if catalogue["price"].isna().all():
        catalogue["price"] = np.round(
            1200.0
            * np.exp(0.8 * np.log1p(catalogue["category_id"].to_numpy() % 7))
            * (1.0 + 0.15 * (catalogue["category_id"].to_numpy() % 5)),
            2,
        )
    else:
        catalogue["price"] = catalogue["price"].fillna(catalogue["price"].median())
    return catalogue.drop_duplicates(subset=["item_id"]).reset_index(drop=True)


def prepare_events(
    events: pd.DataFrame,
    min_user_events: int = MIN_USER_EVENTS,
    min_item_events: int = MIN_ITEM_EVENTS,
) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    """Cleans the event log and encodes user/item identifiers.

    Returns the prepared frame plus the sorted arrays of original identifiers that are used as
    the inverse encoders by the service.
    """
    events = events.rename(columns={"visitorid": "user_id", "itemid": "item_id",
                                    "transactionid": "transaction_id"})
    events["executed_at"] = pd.to_datetime(events["timestamp"], unit="ms")

    # Drop events of rare users/items (keeps the matrix dense enough for a local experiment).
    user_counts = events.groupby("user_id")["event"].count()
    item_counts = events.groupby("item_id")["event"].count()
    events = events[events["user_id"].isin(user_counts[user_counts >= min_user_events].index)]
    events = events[events["item_id"].isin(item_counts[item_counts >= min_item_events].index)]

    # Purchased items should not be recommended again.
    events = events[events["event"] != "transaction"].copy()
    events["rating"] = events["event"].map(RATINGS).astype("float32")

    user_ids = np.sort(events["user_id"].unique())
    item_ids = np.sort(events["item_id"].unique())
    events["user_idx"] = np.searchsorted(user_ids, events["user_id"].to_numpy())
    events["item_idx"] = np.searchsorted(item_ids, events["item_id"].to_numpy())

    return events.reset_index(drop=True), user_ids, item_ids


def temporal_split(
    events: pd.DataFrame,
    train_share: float = 0.70,
    labels_share: float = 0.15,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.Timestamp, pd.Timestamp]:
    """Splits events into train / labels / eval by time (no future leakage)."""
    ordered = events.sort_values("executed_at").reset_index(drop=True)
    n = len(ordered)
    train_end = ordered["executed_at"].iloc[int(n * train_share)]
    labels_end = ordered["executed_at"].iloc[int(n * (train_share + labels_share))]

    train = ordered[ordered["executed_at"] < train_end].copy()
    labels = ordered[(ordered["executed_at"] >= train_end) & (ordered["executed_at"] < labels_end)].copy()
    holdout = ordered[ordered["executed_at"] >= labels_end].copy()
    return train, labels, holdout, train_end, labels_end


def ground_truth(events: pd.DataFrame) -> dict[int, set[int]]:
    """Returns `{user_idx: {item_idx, ...}}` of target (`addtocart`) interactions."""
    target = events[events["event"] == "addtocart"]
    return target.groupby("user_idx")["item_idx"].agg(set).to_dict()


def seen_items(events: pd.DataFrame) -> dict[int, set[int]]:
    """Returns `{user_idx: {item_idx, ...}}` of all interactions (used for fallbacks)."""
    return events.groupby("user_idx")["item_idx"].agg(set).to_dict()
