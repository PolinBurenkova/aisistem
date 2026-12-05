"""Starts the whole recommendation contour locally (no Docker, no FastAPI).

Four services are started in background threads on the reference ports:

    main application       http://127.0.0.1:8000
    offline recommendations http://127.0.0.1:8001
    events store            http://127.0.0.1:8002
    features (item-to-item) http://127.0.0.1:8003

Usage:
    python fastapi_service/run_local.py            # run in foreground (Ctrl+C to stop)
    python fastapi_service/run_local.py --check    # run health checks and exit
"""
from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from recsys_app import constants  # noqa: E402
from recsys_app.events_service import router as events_router  # noqa: E402
from recsys_app.features_service import router as features_router  # noqa: E402
from recsys_app.mini_http import serve  # noqa: E402
from recsys_app.recs_offline_service import router as offline_router  # noqa: E402
from recsys_app.recommendations_service import gateway, router as main_router  # noqa: E402

SERVICES = [
    ("main", main_router, constants.MAIN_APP_PORT),
    ("offline", offline_router, constants.RECS_OFFLINE_SERVICE_PORT),
    ("events", events_router, constants.EVENTS_SERVICE_PORT),
    ("features", features_router, constants.FEATURES_SERVICE_PORT),
]


def start() -> list:
    """Starts every service and returns the list of running servers."""
    servers = []
    for name, router, port in SERVICES:
        server = serve(router, "0.0.0.0", port)
        servers.append(server)
        print(f"[{name:8s}] http://127.0.0.1:{port}")
    return servers


def stop(servers: list) -> None:
    """Gracefully shuts the servers down."""
    for server in servers:
        server.shutdown()
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Local recommendation services")
    parser.add_argument("--check", action="store_true", help="run health checks and exit")
    args = parser.parse_args()

    servers = start()
    print("\nRecommendation services are up. Swagger-like docs: see README.md")
    if args.check:
        time.sleep(0.3)
        print("health:", gateway.healthy())
        print("default recs loaded:", len(gateway.default_recs))
        stop(servers)
        return

    print("Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping services ...")
        stop(servers)


if __name__ == "__main__":
    main()
