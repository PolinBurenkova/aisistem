"""Main application: gateway that combines offline and online recommendations.

Improvements over the reference implementation
---------------------------------------------
1. **Fallbacks.** If the offline service is unavailable, the gateway answers from a local cache of
   the top-popular table and reports `degraded: true`; if the events/features services are down,
   only offline recommendations are returned.  The reference code raised an exception and the
   request failed with HTTP 500.
2. **Weighted blending.** Online (session-based) recommendations are interleaved with offline ones
   in a 2:1 ratio, items from the current session are filtered out and duplicates are removed.
3. **Lightweight metrics.** Counters are exported in the Prometheus text format (`/metrics`) so the
   monitoring part of the reference project stays meaningful without extra containers.
4. **Framework independence.** The same handlers are mounted on the stdlib HTTP server
   (`run_local.py`) and, when FastAPI is installed, on uvicorn (`fastapi_adapter.py`).
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

from . import constants
from .mini_http import RawText, Router, param, serve


def _http(base_url: str, port: int, path: str, params: dict, method: str = "POST") -> dict | None:
    """Calls an internal service; returns None when it is unreachable."""
    url = f"{base_url}:{port}{path}"
    data = None
    headers = {"Accept": "application/json"}
    if method == "GET":
        url = f"{url}?{urllib.parse.urlencode(params)}"
    else:
        data = urllib.parse.urlencode(params).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=constants.INTERNAL_TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None


def dedup(ids: list[int]) -> list[int]:
    """Removes duplicates preserving the order."""
    seen = set()
    result = []
    for item in ids:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


class Gateway:
    """Aggregates the offline / events / features services."""

    def __init__(self) -> None:
        self.default_recs: list[int] = self._load_default_recs()
        self.counters: Counter = Counter()

    @staticmethod
    def _load_default_recs() -> list[int]:
        """Local copy of the top-popular table, used when the offline service is down."""
        try:
            import csv

            with open(constants.DEFAULT_RECS_PATH, encoding="utf-8") as fd:
                rows = sorted(
                    (int(row["rank"]), int(row["item_id"])) for row in csv.DictReader(fd)
                )
            return [item for _, item in rows[:100]]
        except Exception:  # noqa: BLE001 - the gateway must still start
            return []

    def _bump(self, name: str) -> None:
        self.counters[name] += 1

    # ------------------------------------------------------------------ health
    def healthy(self) -> dict:
        checks = {
            "offline": _http(constants.OFFLINE_URL, constants.RECS_OFFLINE_SERVICE_PORT,
                             "/healthy", {}, method="GET"),
            "events": _http(constants.EVENTS_URL, constants.EVENTS_SERVICE_PORT,
                            "/healthy", {}, method="GET"),
            "features": _http(constants.FEATURES_URL, constants.FEATURES_SERVICE_PORT,
                              "/healthy", {}, method="GET"),
        }
        status = "healthy" if all(checks.values()) else "degraded"
        return {"status": status, "services": {k: bool(v) for k, v in checks.items()}}

    # ------------------------------------------------------------------ offline
    def offline(self, user_id: int, k: int) -> tuple[list[int], str, bool]:
        response = _http(constants.OFFLINE_URL, constants.RECS_OFFLINE_SERVICE_PORT,
                         "/get_recs", {"user_id": user_id, "k": k})
        if response is None:
            self._bump("fallback_offline")
            return self.default_recs[:k], "default_cache", True
        return response["recs"], response["source"], False

    # ------------------------------------------------------------------ online
    def online(self, user_id: int, k: int, num_events: int = 3) -> tuple[list[int], int, bool]:
        history = _http(constants.EVENTS_URL, constants.EVENTS_SERVICE_PORT,
                        "/get", {"user_id": user_id, "k": num_events})
        if history is None:
            self._bump("fallback_events")
            return [], 0, True
        events = history.get("events", [])
        if not events:
            return [], 0, False

        combined: list[tuple[int, float]] = []
        for item_id in events:
            similar = _http(constants.FEATURES_URL, constants.FEATURES_SERVICE_PORT,
                            "/similar_items", {"item_id": item_id, "k": k})
            if similar is None:
                self._bump("fallback_features")
                continue
            combined.extend(zip(similar.get("itemid_2", []), similar.get("score", [])))

        combined.sort(key=lambda pair: pair[1], reverse=True)
        items = [item for item, _ in combined]
        # Do not recommend what the user has just interacted with.
        items = [item for item in dedup(items) if item not in set(events)]
        return items[:k], len(events), False

    # ------------------------------------------------------------------ blended
    def blended(self, user_id: int, k: int) -> dict:
        offline_recs, source, degraded_offline = self.offline(user_id, k)
        online_recs, n_events, degraded_online = self.online(user_id, k)

        if not online_recs:
            return {
                "recs": offline_recs[:k],
                "source": source,
                "online_events": n_events,
                "degraded": degraded_offline or degraded_online,
            }

        blended: list[int] = []
        i_online = i_offline = 0
        while len(blended) < k and (i_online < len(online_recs) or i_offline < len(offline_recs)):
            for _ in range(2):  # 2 online : 1 offline
                if i_online < len(online_recs):
                    blended.append(online_recs[i_online])
                    i_online += 1
            if i_offline < len(offline_recs):
                blended.append(offline_recs[i_offline])
                i_offline += 1

        return {
            "recs": dedup(blended)[:k],
            "source": "blended",
            "online_events": n_events,
            "degraded": degraded_offline or degraded_online,
        }

    # ------------------------------------------------------------------ metrics
    def metrics(self) -> str:
        lines = ["# HELP recsys_gateway_requests_total Number of gateway requests",
                 "# TYPE recsys_gateway_requests_total counter"]
        for name, value in sorted(self.counters.items()):
            lines.append(f'recsys_gateway_requests_total{{kind="{name}"}} {value}')
        return "\n".join(lines) + "\n"


gateway = Gateway()
router = Router(title="recommendations_main")


@router.get("/healthy")
def healthy(params: dict) -> dict:
    """Verifies connections to all internal services."""
    return gateway.healthy()


@router.get("/stats")
def stats(params: dict) -> dict:
    """Offline service statistics (personal/default request counters)."""
    response = _http(constants.OFFLINE_URL, constants.RECS_OFFLINE_SERVICE_PORT,
                     "/get_stats", {}, method="GET")
    if response is None:
        return {"request_personal_count": 0, "request_default_count": 0, "degraded": True}
    return response


@router.post("/recommendations_offline")
def recommendations_offline(params: dict) -> dict:
    """Displays k offline recommendations."""
    user_id = param(params, "user_id")
    k = param(params, "k", default=5)
    gateway._bump("offline")
    recs, source, degraded = gateway.offline(user_id, k)
    return {"recs": recs, "source": source, "degraded": degraded}


@router.post("/recommendations_online")
def recommendations_online(params: dict) -> dict:
    """Displays k online recommendations based on the last online events."""
    user_id = param(params, "user_id")
    k = param(params, "k", default=5)
    num_events = param(params, "num_events", default=3)
    gateway._bump("online")
    recs, n_events, degraded = gateway.online(user_id, k, num_events)
    return {"recs": recs, "online_events": n_events, "degraded": degraded}


@router.post("/recommendations")
def recommendations(params: dict) -> dict:
    """Blends online and offline recommendations."""
    user_id = param(params, "user_id")
    k = param(params, "k", default=5)
    gateway._bump("blended")
    return gateway.blended(user_id, k)


@router.get("/metrics")
def metrics(params: dict):
    """Gateway counters in the Prometheus text exposition format."""
    return RawText(gateway.metrics())


def main() -> None:
    """Runs the gateway standalone."""
    port = constants.MAIN_APP_PORT
    print(f"main application on http://127.0.0.1:{port}")
    serve(router, "0.0.0.0", port)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
