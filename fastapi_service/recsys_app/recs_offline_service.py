"""Service for outputting offline recommendations (personal and top-popular).

Adapted from the reference implementation:
* artefacts are read from CSV instead of Parquet;
* the "default" (top-popular) fallback is returned whenever a user is absent from the personal
  table — this is the documented cold-start behaviour of the service;
* `/get_stats` keeps the same counters that the gateway exports to monitoring.
"""
from __future__ import annotations

import sys
import time

from . import constants
from .core import Recommender
from .mini_http import Router, param, serve

# Loading recommendation tables on start-up
rec_store = Recommender().load(constants.RECS_DIR)
print(f"[offline] users with personal recs: {len(rec_store._personal):,}")

router = Router(title="recommendations_offline")


@router.get("/healthy")
def healthy(params: dict) -> dict:
    """Displays status message."""
    return {"status": "healthy"}


@router.post("/get_recs")
def recommendations(params: dict) -> dict:
    """Generates offline recommendations for a user."""
    user_id = param(params, "user_id")
    k = param(params, "k", default=10)
    recs, source = rec_store.get(user_id, k)
    return {"recs": recs, "source": source}


@router.get("/get_stats")
def get_stats(params: dict) -> dict:
    """Displays service statistics."""
    return rec_store.stats


def main() -> None:
    """Runs the service standalone."""
    port = constants.RECS_OFFLINE_SERVICE_PORT
    print(f"offline recommendations service on http://127.0.0.1:{port}")
    serve(router, "0.0.0.0", port)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
