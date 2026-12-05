"""Download a real e-commerce event log and convert it to the project's raw schema.

Dataset
-------
REES46 «eCommerce behavior data from multi-category store», October 2019
(the same public dataset that the reference Sprint 3 case is built on):

    Kaggle : https://www.kaggle.com/datasets/mkechinov/ecommerce-behavior-data-from-multi-category-store
    Mirror : https://huggingface.co/datasets/jin-ying-so-cute/ecommerce-user-behavior-data

Raw columns: event_time, event_type, product_id, category_id, category_code, brand, price,
user_id, user_session.  Event types are `view`, `cart`, `purchase` (the reference repository
names them `view`, `addtocart`, `transaction`).

The full October file is 3.7 GB / 42.4 M events, which is far beyond what a single-machine
prototype needs, so the script downloads only the *head* of the file with an HTTP Range request
(the file is chronological) and converts that contiguous time slice into the repository schema:

    data/raw/events.csv                   timestamp, visitorid, itemid, event, transactionid
    data/raw/item_properties_part1/2.csv  timestamp, itemid, property, value
    data/raw/category_tree.csv            categoryid, parentid

Category hierarchy is reconstructed from `category_code` (`electronics.smartphone` ->
parent `electronics`), price is taken from the log itself, availability is not present in the
dataset and is therefore set to 1 (documented limitation).

A stratified subsample keeps the experiment reproducible on a single CPU.  The cohort is selected
using only the first 70 % of the time window (the "past"), so that every retained user has a
training history and the holdout contains no cold users:

    * items with at least `--min-item-events` interactions in the past, top `--max-items`;
    * users with at least `--min-user-events` interactions in the past, top `--max-users`.

Usage
-----
    python recsys/download_real_data.py                     # ~250 MB head, 3 days, subsample
    python recsys/download_real_data.py --bytes 250000000 --days 3
    python recsys/download_real_data.py --convert-only data/source/oct2019_head.csv
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import urllib.request

import numpy as np
import pandas as pd

URL = ("https://huggingface.co/datasets/jin-ying-so-cute/ecommerce-user-behavior-data/"
       "resolve/main/cleaned-2019-Oct.csv")
DEFAULT_SOURCE = os.path.join("data", "source", "oct2019_head.csv")
RAW_DIR = os.path.join("data", "raw")

EVENT_MAP = {"view": "view", "cart": "addtocart", "purchase": "transaction"}
CHUNK = 8 * 1024 * 1024


def download_prefix(url: str, n_bytes: int, path: str, attempts: int = 3) -> str:
    """Downloads the first `n_bytes` of a remote file and truncates it to the last full line.

    The connection to the CDN is occasionally reset in restricted networks, so the request is
    retried with an exponential back-off.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    started = time.time()
    for attempt in range(1, attempts + 1):
        downloaded = 0
        request = urllib.request.Request(url, headers={"Range": f"bytes=0-{n_bytes - 1}"})
        try:
            with urllib.request.urlopen(request, timeout=180) as response, open(path, "wb") as fd:
                print(f"HTTP {response.status}, "
                      f"content-range: {response.headers.get('Content-Range')}")
                while True:
                    block = response.read(CHUNK)
                    if not block:
                        break
                    fd.write(block)
                    downloaded += len(block)
                    if downloaded % (64 * 1024 * 1024) < CHUNK:
                        print(f"  downloaded {downloaded / 1e6:.0f} MB "
                              f"({downloaded / 1e6 / max(time.time() - started, 1e-9):.1f} MB/s)")
                    if downloaded >= n_bytes:
                        break
            break
        except Exception as exc:  # noqa: BLE001 - retried below
            print(f"download attempt {attempt}/{attempts} failed: {exc}")
            if attempt == attempts:
                raise
            time.sleep(5 * attempt)

    # The last line of a byte-range prefix is almost certainly cut in the middle: drop it.
    with open(path, "r+b") as fd:
        fd.seek(0, os.SEEK_END)
        size = fd.tell()
        position = size - 1
        while position > 0:
            position -= 1
            fd.seek(position)
            if fd.read(1) == b"\n":
                break
        fd.seek(position + 1)
        fd.truncate()
    print(f"saved {path}: {os.path.getsize(path) / 1e6:.0f} MB in {time.time() - started:.0f} s")
    return path


def _read_prefix(path: str, days: int, max_rows: int = 3_000_000) -> pd.DataFrame:
    """Reads the CSV until the time window is exhausted (chunked to keep memory low)."""
    frames = []
    rows = 0
    first_time = None
    for chunk in pd.read_csv(
        path,
        chunksize=500_000,
        usecols=["event_time", "event_type", "product_id", "category_id", "category_code",
                 "brand", "price", "user_id"],
        dtype={"product_id": "int64", "category_id": "int64", "price": "float64",
               "user_id": "int64"},
    ):
        chunk["event_time"] = pd.to_datetime(chunk["event_time"], utc=True)
        if first_time is None:
            first_time = chunk["event_time"].min()
        frames.append(chunk)
        rows += len(chunk)
        if rows >= max_rows:
            break
        if chunk["event_time"].max() >= first_time + pd.Timedelta(days=days):
            break

    data = pd.concat(frames, ignore_index=True)
    end = first_time + pd.Timedelta(days=days)
    return data[data["event_time"] < end].reset_index(drop=True)


def convert(src: str, raw_dir: str, days: int, max_users: int, max_items: int,
            min_user_events: int, min_item_events: int) -> None:
    print(f"reading {src} (first {days} day(s)) ...")
    data = _read_prefix(src, days)
    data["event"] = data["event_type"].map(EVENT_MAP)
    data = data[data["event"].notna()].copy()
    print(f"events in window: {len(data):,} | "
          f"{data['event_time'].min()} .. {data['event_time'].max()}")
    print("event mix:", data["event"].value_counts(normalize=True).round(4).to_dict())

    # ------------------------------------------------------------------ item catalogue
    items = (
        data.groupby("product_id")
        .agg(
            category_id=("category_id", "last"),
            category_code=("category_code", "last"),
            brand=("brand", "last"),
            price=("price", "median"),
        )
        .reset_index()
    )

    # ------------------------------------------------------------------ category tree
    codes = items["category_code"].fillna("").astype(str)
    items["parent_code"] = codes.str.split(".").str[:2].str.join(".")
    items.loc[items["parent_code"].isin(["", "nan"]), "parent_code"] = ""
    # Root categories keep the real category id and get parent = 0.
    parents = (
        items.loc[items["parent_code"] != "", ["category_id", "parent_code"]]
        .drop_duplicates()
        .sort_values("category_id")
    )
    parent_ids = {code: index + 1 for index, code in enumerate(parents["parent_code"].unique())}
    items["parent_id"] = items["parent_code"].map(parent_ids).fillna(0).astype("int64")

    # ------------------------------------------------------------------ subsampling
    # The cohort is chosen on the first 70 % of the window ("past" data only): every kept user
    # therefore has a training history, and the holdout has no cold users.
    split_time = data["event_time"].quantile(0.7)
    past = data[data["event_time"] < split_time]

    item_counts = past["product_id"].value_counts()
    keep_items = item_counts[item_counts >= min_item_events].head(max_items).index
    user_counts = past[past["product_id"].isin(keep_items)]["user_id"].value_counts()
    keep_users = user_counts[user_counts >= min_user_events].head(max_users).index

    data = data[
        data["product_id"].isin(keep_items) & data["user_id"].isin(keep_users)
    ].copy()
    data = data.sort_values("event_time").reset_index(drop=True)

    items = items[items["product_id"].isin(keep_items)].copy()
    tree_categories = sorted(set(items["category_id"]) | set(items["parent_id"]) - {0})

    print(f"subsample: {len(data):,} events | {data['user_id'].nunique():,} users | "
          f"{data['product_id'].nunique():,} items | "
          f"{len(tree_categories):,} categories")
    print(f"period: {data['event_time'].min()} .. {data['event_time'].max()}")
    print("event mix (subsample):",
          data["event"].value_counts(normalize=True).round(4).to_dict())

    # ------------------------------------------------------------------ write raw files
    os.makedirs(raw_dir, exist_ok=True)
    # `event_time` may be datetime64[s] in pandas 3, so conversion goes through total_seconds.
    epoch = pd.Timestamp("1970-01-01", tz="UTC")
    milliseconds = ((data["event_time"] - epoch).dt.total_seconds() * 1000).round().astype("int64")
    events = pd.DataFrame(
        {
            "timestamp": milliseconds,
            "visitorid": data["user_id"].astype("int64"),
            "itemid": data["product_id"].astype("int64"),
            "event": data["event"],
            "transactionid": np.nan,
        }
    )
    events.to_csv(os.path.join(raw_dir, "events.csv"), index=False)

    start_ts = int(events["timestamp"].min())
    prop_rows = []
    for row in items.itertuples():
        prop_rows.append((start_ts, row.product_id, "categoryid", str(row.category_id)))
        prop_rows.append((start_ts, row.product_id, "available", "1"))
        if pd.notna(row.price):
            prop_rows.append((start_ts, row.product_id, "price", f"{row.price:.2f}"))
        if pd.notna(row.brand):
            prop_rows.append((start_ts, row.product_id, "brand", str(row.brand)))
    properties = pd.DataFrame(prop_rows, columns=["timestamp", "itemid", "property", "value"])
    properties = properties.sort_values(["itemid", "timestamp"]).reset_index(drop=True)
    half = len(properties) // 2
    properties.iloc[:half].to_csv(os.path.join(raw_dir, "item_properties_part1.csv"), index=False)
    properties.iloc[half:].to_csv(os.path.join(raw_dir, "item_properties_part2.csv"), index=False)

    tree = pd.DataFrame({"categoryid": tree_categories})
    tree["parentid"] = tree["categoryid"].map(
        items.drop_duplicates("category_id").set_index("category_id")["parent_id"]
    )
    tree.loc[tree["parentid"] == 0, "parentid"] = np.nan
    tree.to_csv(os.path.join(raw_dir, "category_tree.csv"), index=False)

    print(f"\nwritten to {raw_dir}:")
    for name in ("events.csv", "item_properties_part1.csv", "item_properties_part2.csv",
                 "category_tree.csv"):
        size = os.path.getsize(os.path.join(raw_dir, name)) / 1e6
        print(f"  {name:28s} {size:8.2f} MB")
    print("\nnext: python recsys/offline_pipeline.py")


def main() -> None:
    parser = argparse.ArgumentParser(description="Real e-commerce dataset -> project schema")
    parser.add_argument("--url", default=URL)
    parser.add_argument("--bytes", type=int, default=250_000_000,
                        help="how many bytes of the CSV to download (default 250 MB)")
    parser.add_argument("--source", default=DEFAULT_SOURCE)
    parser.add_argument("--raw-dir", default=RAW_DIR)
    parser.add_argument("--days", type=int, default=3, help="length of the time window")
    parser.add_argument("--max-users", type=int, default=3000)
    parser.add_argument("--max-items", type=int, default=1500)
    parser.add_argument("--min-user-events", type=int, default=8)
    parser.add_argument("--min-item-events", type=int, default=12)
    parser.add_argument("--convert-only", action="store_true")
    args = parser.parse_args()

    source = args.source
    if not args.convert_only:
        if os.path.exists(source) and os.path.getsize(source) >= args.bytes * 0.9:
            print(f"using cached {source} ({os.path.getsize(source) / 1e6:.0f} MB)")
        else:
            source = download_prefix(args.url, args.bytes, args.source)

    convert(source, args.raw_dir, args.days, args.max_users, args.max_items,
            args.min_user_events, args.min_item_events)


if __name__ == "__main__":
    sys.exit(main())
