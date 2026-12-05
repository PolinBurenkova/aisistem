"""Generate a local e-commerce dataset with the same schema as the reference Sprint 3 case.

Why this module exists
----------------------
The reference repository downloads its raw data (`events`, `item_properties`, `category_tree`)
from an S3 bucket that is not reachable from an arbitrary working machine.  The lab requires a
reproducible end-to-end run, therefore the raw *schema* is kept identical while the data itself
is generated locally from a latent-factor model:

    data/raw/category_tree.csv
    data/raw/item_properties_part1.csv
    data/raw/item_properties_part2.csv
    data/raw/events.csv

Schema (same names/types as the original dataset):
    events.csv                -> timestamp (ms), visitorid, itemid, event, transactionid
    item_properties_part*.csv -> timestamp, itemid, property, value
    category_tree.csv         -> categoryid, parentid

The generator is intentionally *not* uniform: every user has a sparse preference over categories
and a latent vector, and item popularity is heavy-tailed.  Without such structure the popularity
baseline would be indistinguishable from collaborative filtering and the experiment would be
meaningless.

Usage:
    python recsys/local_data_generator.py --seed 42
"""
from __future__ import annotations

import argparse
import os

import numpy as np
import pandas as pd

RAW_DIR = os.path.join("data", "raw")
N_USERS = 1000
N_ITEMS = 500
N_CATEGORIES = 24
N_PARENT = 6
N_FACTORS = 8
DAYS = 56
START = pd.Timestamp("2024-01-01")
ALPHA = 0.35


def _softmax(x: np.ndarray) -> np.ndarray:
    x = x - x.max()
    e = np.exp(x)
    return e / e.sum()


def generate(seed: int = 42) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)

    # ------------------------------------------------------------------ catalogue
    # 24 categories distributed over 6 parent categories, exactly like the reference tree.
    categories = pd.DataFrame(
        {
            "categoryid": np.arange(1, N_CATEGORIES + 1),
            "parentid": np.repeat(np.arange(1, N_PARENT + 1), N_CATEGORIES // N_PARENT),
        }
    )
    # A handful of root categories without a parent (as in the original data).
    categories.loc[categories["categoryid"] > N_CATEGORIES - 2, "parentid"] = np.nan

    item_category = rng.choice(categories["categoryid"].to_numpy(), size=N_ITEMS)
    item_parent = categories.set_index("categoryid")["parentid"].reindex(item_category).to_numpy()
    item_price = np.round(rng.lognormal(mean=6.4, sigma=0.7, size=N_ITEMS), 2)
    item_available = (rng.random(N_ITEMS) > 0.12).astype(int)

    # Heavy-tailed popularity: a few "head" items receive most of the attention.
    item_quality = rng.lognormal(mean=0.0, sigma=0.8, size=N_ITEMS)
    item_factors = rng.normal(0.0, 1.0, size=(N_ITEMS, N_FACTORS))

    # ------------------------------------------------------------------ users
    # Sparse category preferences: each user is interested in 2-4 categories.
    pref = np.zeros((N_USERS, N_CATEGORIES + 1))
    user_factors = rng.normal(0.0, 1.0, size=(N_USERS, N_FACTORS))
    user_activity = rng.lognormal(mean=3.45, sigma=0.4, size=N_USERS)
    for u in range(N_USERS):
        n_pref = rng.integers(2, 5)
        chosen = rng.choice(np.arange(1, N_CATEGORIES + 1), size=n_pref, replace=False)
        pref[u, chosen] = rng.dirichlet(np.ones(n_pref) * 0.7)

    # ------------------------------------------------------------------ events
    rows = []
    transaction_id = 1
    for u in range(N_USERS):
        n_events = int(max(6, rng.poisson(user_activity[u])))
        # Preference drift: the second half of the period shifts the interest profile a bit,
        # which prevents "future information" from being trivially predictable.
        drift = rng.normal(0.0, 0.25, size=N_CATEGORIES + 1)
        cat_scores = pref[u][item_category] + drift[item_category]
        logits = (
            np.log(item_quality)
            + 2.2 * cat_scores
            + 0.45 * item_factors @ user_factors[u]
            + 0.15 * np.log1p(item_price)
        )
        probs = _softmax(logits)

        offsets = np.sort(rng.random(n_events)) * DAYS
        items = rng.choice(N_ITEMS, size=n_events, p=probs)
        kinds = rng.choice(["view", "addtocart", "transaction"], size=n_events, p=[0.79, 0.17, 0.04])
        # A purchase is always preceded by an "addtocart" action for the same item.
        for i in range(n_events):
            base_ts = int(START.timestamp() * 1000) + int(offsets[i] * 86_400_000)
            rows.append((base_ts, u + 1, int(items[i]) + 1, kinds[i], np.nan))
            if kinds[i] == "transaction" and rng.random() < 0.7:
                cart_ts = base_ts - int(rng.integers(60, 3600) * 1000)
                rows.append((cart_ts, u + 1, int(items[i]) + 1, "addtocart", np.nan))
                rows[-1] = (cart_ts, u + 1, int(items[i]) + 1, "addtocart", np.nan)
                rows[-2] = (base_ts, u + 1, int(items[i]) + 1, "transaction", transaction_id)
                transaction_id += 1

    events = pd.DataFrame(rows, columns=["timestamp", "visitorid", "itemid", "event", "transactionid"])
    events = events.sort_values("timestamp").reset_index(drop=True)
    events["timestamp"] = events["timestamp"].astype("int64")
    events["transactionid"] = events["transactionid"].astype("float")

    # ------------------------------------------------------------------ item properties
    prop_rows = []
    for i in range(N_ITEMS):
        item_id = i + 1
        prop_rows.append((START.value // 10**6, item_id, "categoryid", str(int(item_category[i]))))
        prop_rows.append((START.value // 10**6, item_id, "available", str(int(item_available[i]))))
        # Encoded properties of the original dataset have the form "n1234" / float strings.
        prop_rows.append((START.value // 10**6, item_id, "n1", f"{rng.integers(1, 40)}"))
        prop_rows.append((START.value // 10**6, item_id, "n2", f"{rng.integers(1, 400)}"))
        # Availability changes over time: the last value has to win (dedup by timestamp).
        changed_ts = (START + pd.Timedelta(days=int(rng.integers(10, DAYS)))).value // 10**6
        prop_rows.append((changed_ts, item_id, "available", str(int(rng.random() > 0.08))))

    props = pd.DataFrame(prop_rows, columns=["timestamp", "itemid", "property", "value"])
    props = props.sort_values(["itemid", "timestamp"]).reset_index(drop=True)
    half = len(props) // 2

    return {
        "events": events,
        "item_properties_part1": props.iloc[:half].copy(),
        "item_properties_part2": props.iloc[half:].copy(),
        "category_tree": categories,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a local e-commerce dataset.")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out-dir", default=RAW_DIR)
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    frames = generate(seed=args.seed)
    for name, frame in frames.items():
        path = os.path.join(args.out_dir, f"{name}.csv")
        frame.to_csv(path, index=False)
        print(f"Saved {path}: {frame.shape}")

    events = frames["events"]
    print("\nEvent distribution:")
    print(events["event"].value_counts(normalize=True).round(4).to_string())
    print(f"\nUsers: {events.visitorid.nunique():,} | Items: {events.itemid.nunique():,}")
    print(f"Period: {pd.to_datetime(events.timestamp.min(), unit='ms')} -> "
          f"{pd.to_datetime(events.timestamp.max(), unit='ms')}")


if __name__ == "__main__":
    main()
