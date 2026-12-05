"""FastAPI/uvicorn adapter for the production deployment.

The local run (`run_local.py`) mounts the same routers on the standard library HTTP server because
FastAPI/uvicorn cannot be installed in the offline lab environment.  When the packages are
available (Docker images of the reference project already contain them), the very same business
logic is served by uvicorn:

    uvicorn recsys_app.fastapi_adapter:main_app       --port 8000
    uvicorn recsys_app.fastapi_adapter:offline_app    --port 8001
    uvicorn recsys_app.fastapi_adapter:events_app     --port 8002
    uvicorn recsys_app.fastapi_adapter:features_app   --port 8003

The adapter is a thin translation layer: request -> `dict` of parameters -> `Router.dispatch`,
so no endpoint is duplicated and both deployments are guaranteed to behave identically.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from . import constants
from .events_service import router as events_router
from .features_service import router as features_router
from .mini_http import BadRequest, Router
from .recs_offline_service import router as offline_router
from .recommendations_service import router as main_router


def make_app(router: Router, title: str) -> FastAPI:
    """Wraps a stdlib router into a FastAPI application."""
    app = FastAPI(title=title)

    async def _params(request: Request) -> dict:
        params = dict(request.query_params)
        if request.method == "POST":
            try:
                body = await request.json()
            except Exception:  # noqa: BLE001 - an empty/invalid body is not an error
                body = {}
            if isinstance(body, dict):
                params.update({k: v for k, v in body.items() if not isinstance(v, (dict, list))})
        return params

    def _dispatch(method: str, path: str, params: dict) -> JSONResponse:
        try:
            return JSONResponse(router.dispatch(method, path, params))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="not found") from exc
        except BadRequest as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - the service must answer, never crash
            raise HTTPException(status_code=500, detail=f"internal error: {exc}") from exc

    @app.get("/{path:path}")
    async def get_endpoint(path: str, request: Request):  # noqa: ANN201
        return _dispatch("GET", "/" + path, await _params(request))

    @app.post("/{path:path}")
    async def post_endpoint(path: str, request: Request):  # noqa: ANN201
        return _dispatch("POST", "/" + path, await _params(request))

    return app


main_app = make_app(main_router, "recommendations_main")
offline_app = make_app(offline_router, "recommendations_offline")
events_app = make_app(events_router, "events")
features_app = make_app(features_router, "features")

__all__ = ["main_app", "offline_app", "events_app", "features_app", "make_app"]
