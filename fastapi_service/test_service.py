"""Integration tests of the recommendation service (stdlib only, no `requests`).

The script starts the whole contour in-process (main / offline / events / features), sends real
HTTP requests and logs every request-response pair to `test_service.log`.

Covered scenarios (required by the lab):
    1. standard request  -> known user with rich history receives personal recommendations;
    2. cold start        -> unknown user receives the top-popular fallback;
    3. dynamic context   -> a new online event changes the answer of the service;
    4. edge cases        -> unknown item, invalid parameter types, missing parameters;
    5. degradation       -> offline service is down, the gateway falls back to the local cache.

Usage (from the repository root):
    python fastapi_service/test_service.py -v
"""
from __future__ import annotations

import csv
import json
import logging
import os
import sys
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from recsys_app import constants  # noqa: E402
from recsys_app.events_service import router as events_router  # noqa: E402
from recsys_app.features_service import router as features_router  # noqa: E402
from recsys_app.mini_http import serve  # noqa: E402
from recsys_app.recs_offline_service import router as offline_router  # noqa: E402
from recsys_app.recommendations_service import router as main_router  # noqa: E402

LOG_PATH = os.getenv(
    "RECSYS_TEST_LOG",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_service.log"),
)
HOST = "http://127.0.0.1"

logger = logging.getLogger("unittest_logger")
logger.setLevel(logging.INFO)
handler = logging.FileHandler(LOG_PATH, mode="w", encoding="utf-8")
handler.setFormatter(logging.Formatter("%(asctime)s: %(levelname)-8s %(message)s"))
logger.addHandler(handler)
logger.addHandler(logging.StreamHandler(sys.stdout))


def call(method: str, port: int, path: str, params: dict | None = None) -> tuple[int, dict, float]:
    """Sends an HTTP request and returns (status_code, payload, elapsed_ms)."""
    params = params or {}
    url = f"{HOST}:{port}{path}"
    headers = {"Accept": "application/json"}
    data = None
    if method == "GET":
        url = f"{url}?{urllib.parse.urlencode(params)}"
    else:
        data = urllib.parse.urlencode(params).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status, raw = response.status, response.read().decode("utf-8")
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:  # the /metrics endpoint answers with plain text
                payload = {"text": raw}
    except urllib.error.HTTPError as exc:
        status, payload = exc.code, json.loads(exc.read().decode("utf-8") or "{}")
    elapsed = (time.perf_counter() - started) * 1000
    logger.info(">>> %s %s params=%s", method, url, params)
    logger.info("<<< status=%s elapsed=%.1f ms payload=%s", status, elapsed,
                json.dumps(payload, ensure_ascii=False)[:400])
    return status, payload, elapsed


def read_ids(filename: str, column: str, limit: int = 10) -> list[int]:
    """Reads a column of an artefact CSV without pandas."""
    path = os.path.join(constants.RECS_DIR, filename)
    with open(path, encoding="utf-8") as fd:
        reader = csv.DictReader(fd)
        return [int(row[column]) for _, row in zip(range(limit), reader)]


class TestRecommendationsService(unittest.TestCase):
    """Integration tests of the recommendation contour."""

    external = False

    @classmethod
    def setUpClass(cls) -> None:
        """Starts all services once for the whole test session (unless they run in Docker)."""
        cls.servers = []
        if cls.external:
            status, payload, _ = call("GET", constants.MAIN_APP_PORT, "/healthy")
            if status != 200 or payload.get("status") != "healthy":
                raise RuntimeError(f"external services are not healthy: {payload}")
            logger.info("External services detected, skipping in-process startup")
        else:
            # A clean online history keeps the scenarios reproducible.
            cls.servers = [
                serve(main_router, "0.0.0.0", constants.MAIN_APP_PORT),
                serve(offline_router, "0.0.0.0", constants.RECS_OFFLINE_SERVICE_PORT),
                serve(events_router, "0.0.0.0", constants.EVENTS_SERVICE_PORT),
                serve(features_router, "0.0.0.0", constants.FEATURES_SERVICE_PORT),
            ]
            from recsys_app.events_service import event_store

            event_store._events.clear()
        time.sleep(0.2)
        cls.known_user = read_ids("personal_recs.csv", "user_id", limit=1)[0]
        cls.default_recs = read_ids("default_recs.csv", "item_id", limit=10)
        cls.catalogue = set(read_ids("catalog.csv", "item_id", limit=10_000))
        cls.similar_item, cls.similar_candidates = cls._pick_item_with_similar()
        cls.dynamic_user = 555001 if not cls.external else 555000 + int(time.time()) % 40000
        logger.info("Test session: known_user=%s, default_item=%s, similar_item=%s, dynamic_user=%s",
                    cls.known_user, cls.default_recs[0], cls.similar_item, cls.dynamic_user)

    @classmethod
    def _pick_item_with_similar(cls) -> tuple[int, list[int]]:
        """Picks an item that has at least one similar neighbour."""
        path = os.path.join(constants.RECS_DIR, "similar_items.csv")
        with open(path, encoding="utf-8") as fd:
            rows = list(csv.DictReader(fd))
        source = int(rows[0]["itemid_1"])
        targets = [int(row["itemid_2"]) for row in rows if int(row["itemid_1"]) == source]
        return source, targets[:5]

    @classmethod
    def tearDownClass(cls) -> None:
        for server in cls.servers:
            server.shutdown()

    # ------------------------------------------------------------------ 1. health
    def test_01_healthcheck(self) -> None:
        """All four services answer and report a healthy status."""
        logger.info("-" * 69)
        logger.info('Test 1: "Healthcheck status"')
        for port in (constants.MAIN_APP_PORT, constants.RECS_OFFLINE_SERVICE_PORT,
                     constants.EVENTS_SERVICE_PORT, constants.FEATURES_SERVICE_PORT):
            status, payload, _ = call("GET", port, "/healthy")
            self.assertEqual(status, 200)
            self.assertEqual(payload["status"], "healthy")

        status, payload, _ = call("GET", constants.MAIN_APP_PORT, "/healthy")
        self.assertTrue(all(payload["services"].values()), payload)
        logger.info("Test 1 PASS")

    # ------------------------------------------------------------------ 2. standard
    def test_02_standard_request(self) -> None:
        """Known user with a rich history receives 10 personal recommendations."""
        logger.info("-" * 69)
        logger.info('Test 2: "Standard request (known user)"')
        status, payload, _ = call(
            "POST", constants.MAIN_APP_PORT, "/recommendations",
            {"user_id": self.known_user, "k": 10},
        )
        self.assertEqual(status, 200)
        recs = payload["recs"]
        self.assertEqual(len(recs), 10)
        self.assertEqual(len(set(recs)), 10, "recommendations must be unique")
        self.assertTrue(set(recs).issubset(self.catalogue))
        self.assertIn(payload["source"], {"personal", "blended"})
        self.assertFalse(payload["degraded"])

        # The offline endpoint must return the same personal list.
        status, offline, _ = call(
            "POST", constants.RECS_OFFLINE_SERVICE_PORT, "/get_recs",
            {"user_id": self.known_user, "k": 10},
        )
        self.assertEqual(status, 200)
        self.assertEqual(offline["source"], "personal")
        self.assertEqual(recs[:10], offline["recs"][:10])
        logger.info("Test 2 PASS")

    # ------------------------------------------------------------------ 3. cold start
    def test_03_cold_start(self) -> None:
        """Unknown user receives the top-popular fallback (cold start)."""
        logger.info("-" * 69)
        logger.info('Test 3: "Cold start (unknown user)"')
        unknown_user = 987654321
        status, offline, _ = call(
            "POST", constants.RECS_OFFLINE_SERVICE_PORT, "/get_recs",
            {"user_id": unknown_user, "k": 10},
        )
        self.assertEqual(status, 200)
        self.assertEqual(offline["source"], "default")
        self.assertEqual(offline["recs"], self.default_recs)

        status, payload, _ = call(
            "POST", constants.MAIN_APP_PORT, "/recommendations",
            {"user_id": unknown_user, "k": 10},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["recs"], self.default_recs)
        self.assertEqual(payload["source"], "default")
        logger.info("Test 3 PASS")

    # ------------------------------------------------------------------ 4. edge cases
    def test_04_edge_cases(self) -> None:
        """Unknown item and invalid parameters are handled without a server error."""
        logger.info("-" * 69)
        logger.info('Test 4: "Edge cases (unknown item / invalid input)"')
        status, payload, _ = call(
            "POST", constants.FEATURES_SERVICE_PORT, "/similar_items",
            {"item_id": 999999, "k": 5},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"itemid_2": [], "score": []})

        status, payload, _ = call(
            "POST", constants.MAIN_APP_PORT, "/recommendations",
            {"user_id": self.known_user, "k": "ten"},
        )
        self.assertEqual(status, 422)
        self.assertIn("wrong type", payload["detail"])

        status, payload, _ = call(
            "POST", constants.MAIN_APP_PORT, "/recommendations_offline", {"k": 5},
        )
        self.assertEqual(status, 422)
        self.assertIn("missing parameter", payload["detail"])
        logger.info("Test 4 PASS")

    # ------------------------------------------------------------------ 5. dynamic context
    def test_05_dynamic_context(self) -> None:
        """A new online event changes the recommendations of the service."""
        logger.info("-" * 69)
        logger.info('Test 5: "Dynamic context (online event changes the answer)"')
        user = self.dynamic_user
        status, offline, _ = call(
            "POST", constants.MAIN_APP_PORT, "/recommendations",
            {"user_id": user, "k": 10},
        )
        self.assertEqual(status, 200)
        self.assertEqual(offline["source"], "default")  # no personal recs and no events yet

        status, _, _ = call(
            "POST", constants.EVENTS_SERVICE_PORT, "/put",
            {"user_id": user, "item_id": self.similar_item},
        )
        self.assertEqual(status, 200)

        status, online, _ = call(
            "POST", constants.MAIN_APP_PORT, "/recommendations_online",
            {"user_id": user, "k": 10},
        )
        self.assertEqual(status, 200)
        self.assertGreater(len(online["recs"]), 0)
        self.assertNotIn(self.similar_item, online["recs"])
        self.assertTrue(set(online["recs"]).issubset(self.catalogue))

        status, blended, _ = call(
            "POST", constants.MAIN_APP_PORT, "/recommendations",
            {"user_id": user, "k": 10},
        )
        self.assertEqual(status, 200)
        self.assertEqual(blended["source"], "blended")
        self.assertNotEqual(blended["recs"], offline["recs"])
        self.assertEqual(blended["online_events"], 1)

        # A second, different event must change the online part once again.
        second_item = self.similar_candidates[-1] if self.similar_candidates else self.similar_item
        call("POST", constants.EVENTS_SERVICE_PORT, "/put",
             {"user_id": user, "item_id": second_item})
        status, online_2, _ = call(
            "POST", constants.MAIN_APP_PORT, "/recommendations_online",
            {"user_id": user, "k": 10},
        )
        self.assertEqual(status, 200)
        self.assertNotIn(second_item, online_2["recs"])
        self.assertNotEqual(online["recs"][:3], online_2["recs"][:3])
        logger.info("Test 5 PASS")

    # ------------------------------------------------------------------ 6. stats
    def test_06_stats_and_metrics(self) -> None:
        """Counters of the offline service and the gateway are updated."""
        logger.info("-" * 69)
        logger.info('Test 6: "Stats and metrics"')
        status, payload, _ = call("GET", constants.MAIN_APP_PORT, "/stats")
        self.assertEqual(status, 200)
        self.assertGreater(payload["request_personal_count"], 0)
        self.assertGreater(payload["request_default_count"], 0)

        status, payload, _ = call("GET", constants.MAIN_APP_PORT, "/metrics")
        self.assertEqual(status, 200)
        self.assertIn("recsys_gateway_requests_total", payload["text"])
        logger.info("Test 6 PASS")

    # ------------------------------------------------------------------ 7. degradation
    def test_07_fallback_when_offline_down(self) -> None:
        """If the offline service is down, the gateway answers from the local cache."""
        logger.info("-" * 69)
        logger.info('Test 7: "Fallback (offline service is down)"')
        if self.external:
            self.skipTest("in --external mode stop the offline container: docker compose stop "
                          "offline-service, then POST /recommendations_offline")
        original_port = constants.RECS_OFFLINE_SERVICE_PORT
        constants.RECS_OFFLINE_SERVICE_PORT = 8099  # nothing is listening here
        try:
            status, payload, _ = call(
                "POST", constants.MAIN_APP_PORT, "/recommendations_offline",
                {"user_id": self.known_user, "k": 10},
            )
        finally:
            constants.RECS_OFFLINE_SERVICE_PORT = original_port

        self.assertEqual(status, 200)
        self.assertTrue(payload["degraded"])
        self.assertEqual(payload["source"], "default_cache")
        self.assertEqual(payload["recs"], self.default_recs)
        logger.info("Test 7 PASS")


def run(external: bool = False) -> None:
    """Runs the suite; `external=True` targets services that are already running (Docker)."""
    TestRecommendationsService.external = external
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestRecommendationsService)
    runner = unittest.TextTestRunner(verbosity=2)
    started = time.perf_counter()
    result = runner.run(suite)
    logger.info("TOTAL: %.1f s (%s mode)", time.perf_counter() - started,
                "external" if external else "in-process")
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Integration tests of the recommendation service")
    parser.add_argument("--external", action="store_true",
                        help="test services that are already running (e.g. in Docker)")
    args, _ = parser.parse_known_args()
    run(external=args.external)
