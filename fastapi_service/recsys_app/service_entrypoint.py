"""Container entrypoint: starts one recommendation service.

The image is intentionally dependency-free: if FastAPI/uvicorn are absent (no PyPI access in the
lab environment) the same routers are served by the standard-library HTTP server; when the
optional requirements are installed, the identical handlers are served by uvicorn.

Select the service with the `SERVICE` environment variable:

    SERVICE=main      gateway                 :8000
    SERVICE=offline   offline recommendations :8001
    SERVICE=events    online history          :8002
    SERVICE=features  item-to-item similarity :8003

Usage:
    python -m app.service_entrypoint
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
import time

SERVICES = {
    "main": ("recommendations_service", "MAIN_APP_PORT", "main_app"),
    "offline": ("recs_offline_service", "RECS_OFFLINE_SERVICE_PORT", "offline_app"),
    "events": ("events_service", "EVENTS_SERVICE_PORT", "events_app"),
    "features": ("features_service", "FEATURES_SERVICE_PORT", "features_app"),
}


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def main() -> None:
    kind = os.getenv("SERVICE", "main").lower()
    if kind not in SERVICES:
        print(f"Unknown SERVICE={kind!r}; expected one of {sorted(SERVICES)}", file=sys.stderr)
        sys.exit(2)

    module_name, port_attr, app_name = SERVICES[kind]
    module = importlib.import_module(f".{module_name}", package=__package__)
    from . import constants
    from .mini_http import serve

    port = int(getattr(constants, port_attr))

    if _has("fastapi") and _has("uvicorn"):
        import uvicorn

        adapter = importlib.import_module(".fastapi_adapter", package=__package__)
        print(f"[{kind}] serving with uvicorn on 0.0.0.0:{port}", flush=True)
        uvicorn.run(getattr(adapter, app_name), host="0.0.0.0", port=port, log_level="info")
        return

    print(f"[{kind}] serving with the stdlib HTTP server on 0.0.0.0:{port}", flush=True)
    serve(module.router, "0.0.0.0", port)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print(f"[{kind}] stopping", flush=True)


if __name__ == "__main__":
    main()
