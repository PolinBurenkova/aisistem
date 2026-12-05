"""Minimal HTTP router used by the local (Docker-free) deployment of the service.

The production deployment of the repository is built on FastAPI + uvicorn.  Neither package can
be installed in the offline lab environment (no PyPI access), so the *same* handlers are mounted
on top of the Python standard library `http.server`.  The routing surface (`router.get`,
`router.post`, JSON responses, query parameters) is intentionally FastAPI-like: switching back to
`uvicorn` only requires the thin adapter in `fastapi_adapter.py`.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class BadRequest(Exception):
    """Raised when a query parameter is missing or has a wrong type."""


class RawText:
    """Response payload that is sent verbatim (used for Prometheus metrics)."""

    def __init__(self, text: str, content_type: str = "text/plain; version=0.0.4; charset=utf-8"):
        self.text = text
        self.content_type = content_type


def param(params: dict, name: str, cast=int, default=None):
    """Extracts and type-casts a query/body parameter."""
    if name not in params or params[name] in ("", None):
        if default is not None:
            return default
        raise BadRequest(f"missing parameter: {name}")
    value = params[name]
    try:
        return cast(value)
    except (TypeError, ValueError) as exc:
        raise BadRequest(f"parameter '{name}' has a wrong type: {value!r}") from exc


class Router:
    """Tiny request router: `@router.get('/path')` / `@router.post('/path')`."""

    def __init__(self, title: str = "service") -> None:
        self.title = title
        self.routes: dict[tuple[str, str], callable] = {}

    def _register(self, method: str, path: str):
        def decorator(func):
            self.routes[(method, path)] = func
            return func

        return decorator

    def get(self, path: str):
        return self._register("GET", path)

    def post(self, path: str):
        return self._register("POST", path)

    def dispatch(self, method: str, path: str, params: dict) -> dict:
        handler = self.routes.get((method, path))
        if handler is None:
            raise KeyError(f"{method} {path} not found")
        return handler(params)


class _Handler(BaseHTTPRequestHandler):
    server_version = "recsys-stdlib/1.0"

    def log_message(self, fmt, *args):  # keep the console clean, uvicorn-style
        return

    def _read_params(self) -> dict:
        query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
        params = {key: values[-1] for key, values in query.items()}
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return params
        raw = self.rfile.read(length).decode("utf-8")
        content_type = (self.headers.get("Content-Type") or "").lower()
        if "application/x-www-form-urlencoded" in content_type:
            form = parse_qs(raw, keep_blank_values=True)
            params.update({key: values[-1] for key, values in form.items()})
            return params
        try:
            body = json.loads(raw or "{}")
        except json.JSONDecodeError:
            body = {}
        if isinstance(body, dict):
            params.update({k: v for k, v in body.items() if not isinstance(v, (dict, list))})
        return params

    def _respond(self, status: int, payload) -> None:
        if isinstance(payload, RawText):
            data = payload.text.encode("utf-8")
            content_type = payload.content_type
        else:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            content_type = "application/json; charset=utf-8"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, method: str) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            params = self._read_params()
            payload = self.server.router.dispatch(method, path, params)
            self._respond(200, payload)
        except KeyError:
            self._respond(404, {"detail": "not found"})
        except BadRequest as exc:
            self._respond(422, {"detail": str(exc)})
        except Exception as exc:  # noqa: BLE001 - the service must answer, never crash
            self._respond(500, {"detail": f"internal error: {exc}"})

    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")


class ServiceServer(ThreadingHTTPServer):
    """Threaded HTTP server holding a router."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], router: Router) -> None:
        self.router = router
        super().__init__(address, _Handler)


def serve(router: Router, host: str, port: int) -> ServiceServer:
    """Starts a server in a background thread and returns it."""
    server = ServiceServer((host, port), router)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server
