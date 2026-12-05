"""Configuration of the recommendation services.

Hosts and ports default to `127.0.0.1` so that the whole contour can be started without Docker
(`python fastapi_service/run_local.py`).  Inside `docker compose` the same variables are overridden
with the container names, exactly like in the reference deployment.
"""
import os

# ---------------------------------------------------------------- inter-container endpoints
MAIN_URL = os.getenv("MAIN_URL", "http://127.0.0.1")
OFFLINE_URL = os.getenv("OFFLINE_URL", "http://127.0.0.1")
EVENTS_URL = os.getenv("EVENTS_URL", "http://127.0.0.1")
FEATURES_URL = os.getenv("FEATURES_URL", "http://127.0.0.1")

# URL used by the tests / clients
HOST_URL = os.getenv("HOST_URL", "http://127.0.0.1")

# ---------------------------------------------------------------- ports
MAIN_APP_PORT = int(os.getenv("MAIN_APP_PORT", "8000"))
RECS_OFFLINE_SERVICE_PORT = int(os.getenv("RECS_OFFLINE_SERVICE_PORT", "8001"))
EVENTS_SERVICE_PORT = int(os.getenv("EVENTS_SERVICE_PORT", "8002"))
FEATURES_SERVICE_PORT = int(os.getenv("FEATURES_SERVICE_PORT", "8003"))

# ---------------------------------------------------------------- artefacts
SERVICE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECS_DIR = os.getenv("RECS_DIR", os.path.join(SERVICE_DIR, "recommendations"))

PERSONAL_RECS_PATH = os.path.join(RECS_DIR, "personal_recs.csv")
DEFAULT_RECS_PATH = os.path.join(RECS_DIR, "default_recs.csv")
ONLINE_RECS_PATH = os.path.join(RECS_DIR, "similar_items.csv")
CATALOG_PATH = os.path.join(RECS_DIR, "catalog.csv")

# Online history is persisted between restarts (JSONL, one event per line).
EVENTS_STORE_PATH = os.getenv(
    "EVENTS_STORE_PATH", os.path.join(SERVICE_DIR, "events_store.jsonl")
)

# HTTP timeout (seconds) for the internal calls of the gateway
INTERNAL_TIMEOUT = float(os.getenv("INTERNAL_TIMEOUT", "2.0"))
