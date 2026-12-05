"""Service for simulating new events in the online history.

Adapted from the reference implementation:
* the store is persisted to JSONL (`EVENTS_STORE_PATH`) instead of living only in RAM;
* `get` tolerates an unknown user (returns an empty list instead of raising `KeyError`);
* a `/stats` endpoint exposes the number of tracked users for monitoring.
"""
from __future__ import annotations

import sys
import time

from . import constants
from .core import EventStore
from .mini_http import Router, param, serve

# Instantiating the store (restored from disk on start-up)
event_store = EventStore(max_events_per_user=10, path=constants.EVENTS_STORE_PATH)

router = Router(title="events")


@router.get("/healthy")
def healthy(params: dict) -> dict:
    """Displays status message."""
    return {"status": "healthy"}


@router.post("/put")
def put(params: dict) -> dict:
    """Adds an event (item identifier) to the user's online history."""
    user_id = param(params, "user_id")
    item_id = param(params, "item_id")
    event_store.put(user_id, item_id)
    return {"result": "OK"}


@router.post("/get")
def get(params: dict) -> dict:
    """Retrieves the user's events from the history."""
    user_id = param(params, "user_id")
    k = param(params, "k", default=5)
    return {"events": event_store.get(user_id, k)}


@router.get("/stats")
def stats(params: dict) -> dict:
    """Number of users with an online history."""
    return {"users_with_events": len(event_store)}


def main() -> None:
    """Runs the service standalone."""
    port = constants.EVENTS_SERVICE_PORT
    print(f"events service on http://127.0.0.1:{port}")
    serve(router, "0.0.0.0", port)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
