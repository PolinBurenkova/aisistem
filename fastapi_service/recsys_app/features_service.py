"""Service for outputting online recommendations (item-to-item similarity).

Adapted from the reference implementation:
* artefacts are read from CSV instead of Parquet (pyarrow is not available offline);
* an unknown item returns empty lists (the reference already handled `KeyError`, the behaviour
  is now covered by an explicit test);
* the number of loaded items is exposed via `/stats` for monitoring.
"""
from __future__ import annotations

import sys
import time

from . import constants
from .core import SimilarItems
from .mini_http import Router, param, serve

# Loading similarity data on start-up
similar_items_store = SimilarItems().load(constants.RECS_DIR)
print(f"[features] loaded item-to-item similarity for {len(similar_items_store):,} items")

router = Router(title="features")


@router.get("/healthy")
def healthy(params: dict) -> dict:
    """Displays status message."""
    return {"status": "healthy"}


@router.post("/similar_items")
def similar_items(params: dict) -> dict:
    """Generates online recommendations (similar items) for a source item."""
    item_id = param(params, "item_id")
    k = param(params, "k", default=10)
    return similar_items_store.get(item_id, k)


@router.get("/stats")
def stats(params: dict) -> dict:
    """Size of the similarity table."""
    return {"items_with_similar": len(similar_items_store)}


def main() -> None:
    """Runs the service standalone."""
    port = constants.FEATURES_SERVICE_PORT
    print(f"features service on http://127.0.0.1:{port}")
    serve(router, "0.0.0.0", port)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
