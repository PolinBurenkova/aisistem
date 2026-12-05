"""Framework-agnostic core of the recommendation services.

All state is loaded once at start-up from the artefacts produced by
`recsys/offline_pipeline.py`:

    recommendations/default_recs.csv   top popular items (fallback for cold users)
    recommendations/personal_recs.csv  ranked personal recommendations
    recommendations/similar_items.csv  item-to-item similarity (online recommendations)
    recommendations/catalog.csv        item catalogue (validation / filtering)

The module intentionally uses only the Python standard library (`csv`): the Docker image then
needs no PyPI packages at all, which keeps the build reproducible in an offline environment.
The classes are shared by both deployment flavours (stdlib HTTP server and FastAPI).
"""
from __future__ import annotations

import csv
import json
import os
import threading
from collections import defaultdict

DEFAULT_RECS_FILE = "default_recs.csv"
PERSONAL_RECS_FILE = "personal_recs.csv"
SIMILAR_ITEMS_FILE = "similar_items.csv"
CATALOG_FILE = "catalog.csv"


class Catalogue:
    """Item catalogue: identifiers, categories, price and availability."""

    def __init__(self) -> None:
        self.items: dict[int, dict] = {}

    def load(self, path: str) -> "Catalogue":
        with open(path, encoding="utf-8") as fd:
            for row in csv.DictReader(fd):
                self.items[int(row["item_id"])] = {
                    "category_id": int(row["category_id"]),
                    "parent_id": int(row["parent_id"]),
                    "available": int(row["available"]),
                    "price": float(row["price"]),
                }
        return self

    def __contains__(self, item_id: int) -> bool:
        return int(item_id) in self.items

    def get(self, item_id: int) -> dict | None:
        return self.items.get(int(item_id))

    def __len__(self) -> int:
        return len(self.items)


class Recommender:
    """Serves offline recommendations: ranked personal recs or the top-popular fallback."""

    def __init__(self) -> None:
        self._personal: dict[int, list[int]] = {}
        self._default: list[int] = []
        self._stats = {"request_personal_count": 0, "request_default_count": 0}
        self._lock = threading.Lock()

    def load(self, recs_dir: str) -> "Recommender":
        grouped: dict[int, list[tuple[int, int]]] = defaultdict(list)
        with open(os.path.join(recs_dir, PERSONAL_RECS_FILE), encoding="utf-8") as fd:
            for row in csv.DictReader(fd):
                grouped[int(row["user_id"])].append((int(row["rank"]), int(row["item_id"])))
        self._personal = {
            user: [item for _, item in sorted(pairs)] for user, pairs in grouped.items()
        }

        default: list[tuple[int, int]] = []
        with open(os.path.join(recs_dir, DEFAULT_RECS_FILE), encoding="utf-8") as fd:
            for row in csv.DictReader(fd):
                default.append((int(row["rank"]), int(row["item_id"])))
        self._default = [item for _, item in sorted(default)]
        return self

    @property
    def stats(self) -> dict[str, int]:
        with self._lock:
            return dict(self._stats)

    def get(self, user_id: int, k: int = 10) -> tuple[list[int], str]:
        """Returns (recommendations, source) where source is `personal` or `default`."""
        user_id = int(user_id)
        if user_id in self._personal:
            recs = self._personal[user_id][:k]
            with self._lock:
                self._stats["request_personal_count"] += 1
            return recs, "personal"
        with self._lock:
            self._stats["request_default_count"] += 1
        return self._default[:k], "default"

    def has_user(self, user_id: int) -> bool:
        return int(user_id) in self._personal


class SimilarItems:
    """Item-to-item similarity used for online (session-based) recommendations."""

    def __init__(self) -> None:
        self._similar: dict[int, list[tuple[int, float]]] = defaultdict(list)

    def load(self, recs_dir: str, limit: int = 20) -> "SimilarItems":
        rows = []
        with open(os.path.join(recs_dir, SIMILAR_ITEMS_FILE), encoding="utf-8") as fd:
            for row in csv.DictReader(fd):
                rows.append((int(row["itemid_1"]), int(row["itemid_2"]), float(row["score"])))
        rows.sort(key=lambda r: (r[0], -r[2]))
        for item, similar, score in rows:
            if len(self._similar[item]) < limit:
                self._similar[item].append((similar, score))
        return self

    def get(self, item_id: int, k: int = 10) -> dict[str, list]:
        """Returns similar items for an item; an unknown item yields empty lists (no crash)."""
        pairs = self._similar.get(int(item_id), [])[:k]
        return {
            "itemid_2": [item for item, _ in pairs],
            "score": [round(score, 6) for _, score in pairs],
        }

    def __len__(self) -> int:
        return len(self._similar)


class EventStore:
    """Online history of user events with JSON-lines persistence.

    The reference implementation keeps the history in a plain dictionary, therefore a restart of
    the container erases every session.  Here each `put` is appended to a JSONL file and the store
    is restored on start-up, which is a small but real production improvement.
    """

    def __init__(self, max_events_per_user: int = 10, path: str | None = None) -> None:
        self.max_events_per_user = max_events_per_user
        self.path = path
        self._events: dict[int, list[int]] = defaultdict(list)
        self._lock = threading.Lock()
        if path and os.path.exists(path):
            self._restore()

    def _restore(self) -> None:
        with open(self.path, encoding="utf-8") as fd:
            for line in fd:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                self._events[int(record["user_id"])].insert(0, int(record["item_id"]))
        for user in self._events:
            self._events[user] = self._events[user][: self.max_events_per_user]

    def put(self, user_id: int, item_id: int) -> None:
        """Adds an event; the history is capped at `max_events_per_user` (most recent first)."""
        user_id, item_id = int(user_id), int(item_id)
        with self._lock:
            self._events[user_id] = ([item_id] + self._events[user_id])[: self.max_events_per_user]
        if self.path:
            with open(self.path, "a", encoding="utf-8") as fd:
                fd.write(json.dumps({"user_id": user_id, "item_id": item_id}) + "\n")

    def get(self, user_id: int, k: int = 5) -> list[int]:
        with self._lock:
            return list(self._events.get(int(user_id), []))[:k]

    def get_all(self, user_id: int) -> list[int]:
        with self._lock:
            return list(self._events.get(int(user_id), []))

    def __len__(self) -> int:
        return len(self._events)
