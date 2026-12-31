"""FastAPI application entrypoint for Alumnx Connect AI."""

import logging
import time
from uuid import uuid4

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import router as api_router
from app.core.config import Settings, get_settings
from app.core.security import configure_logging, redact_secrets, require_admin

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        docs_url=f"{settings.api_prefix}/docs",
        openapi_url=f"{settings.api_prefix}/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Admin-Key", "X-Session-Token", "X-Request-ID"],
    )

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        request.state.request_id = request_id
        start = time.perf_counter()
        response = await call_next(request)
        latency_ms = int((time.perf_counter() - start) * 1000)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Latency-Ms"] = str(latency_ms)
        logger.info(
            "method=%s path=%s status=%d latency_ms=%d request_id=%s",
            request.method,
            request.url.path,
            response.status_code,
            latency_ms,
            request_id,
        )
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.error(
            "Unhandled error path=%s request_id=%s err=%s",
            request.url.path,
            getattr(request.state, "request_id", "unknown"),
            redact_secrets(str(exc)),
        )
        headers: dict[str, str] = {}
        origin = request.headers.get("origin")
        if origin and origin in settings.cors_origins:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error."},
            headers=headers,
        )

    @app.get(f"{settings.api_prefix}/health", tags=["system"])
    def health(cfg: Settings = Depends(get_settings)) -> dict:
        """Liveness check exposing only non-secret configuration flags."""
        return {
            "status": "ok",
            "app": cfg.app_name,
            "env": cfg.app_env,
            "llm_model": cfg.gemini_model,
            "embedding_model": cfg.gemini_embedding_model,
            "gemini_configured": bool(cfg.gemini_fde_talent_hunt_key.strip()),
            "mcp_configured": bool(cfg.alumnx_mcp_url.strip()),
        }

    app.include_router(api_router, prefix=settings.api_prefix)

    @app.get(
        f"{settings.api_prefix}/admin/ping",
        tags=["admin"],
        dependencies=[Depends(require_admin)],
    )
    def admin_ping() -> dict:
        """Protected admin verification route."""
        return {"status": "ok", "scope": "admin"}

    return app


app = create_app()
