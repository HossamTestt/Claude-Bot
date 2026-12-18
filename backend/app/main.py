"""FastAPI application entrypoint."""
from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.agents.supervisor import Supervisor
from app.api.routes import router
from app.config import Settings, get_settings
from app.logging_setup import configure_logging
from app.services import Services, build_services

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, services: Services | None = None, run_loops: bool | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    settings.validate_for_startup()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc = services or build_services(settings)
        supervisor = Supervisor(svc)
        app.state.services = svc
        app.state.supervisor = supervisor
        if not await svc.db.ping():
            raise RuntimeError("database unreachable at startup")
        await supervisor.start(run_loops=settings.supervisor_autostart if run_loops is None else run_loops)
        bot = None
        tg_health = svc.health.get("telegram", requires_credentials=True)
        token = settings.telegram_bot_token.get_secret_value()
        tg_health.configured = bool(token)
        tg_health.status = "UNKNOWN" if token else "UNCONFIGURED"
        if token:
            from app.integrations.telegram import TelegramBot, parse_chat_ids

            bot = TelegramBot(token, parse_chat_ids(settings.telegram_allowed_chat_ids), supervisor, tg_health,
                              allowed_user_ids=parse_chat_ids(settings.telegram_allowed_user_ids))
            supervisor.notifier = bot
            bot.start()
        app.state.telegram = bot
        try:
            yield
        finally:
            if bot is not None:
                supervisor.notifier = None
                await bot.stop()
            await supervisor.stop()
            await svc.aclose()
            await svc.db.dispose()

    app = FastAPI(title="GROK BOT Terminal API", version=__version__, lifespan=lifespan,
                  docs_url="/docs" if settings.environment != "production" else None, redoc_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_methods=["GET", "POST", "PATCH"],
                       allow_headers=["Authorization", "Content-Type"], allow_credentials=False)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]})

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        cid = uuid.uuid4().hex[:12]
        log.exception("unhandled error cid=%s", cid)
        return JSONResponse(status_code=500, content={"detail": "internal error", "correlation_id": cid})

    @app.get("/health")
    async def health(request: Request) -> dict:
        sup: Supervisor | None = getattr(request.app.state, "supervisor", None)
        db_ok = await request.app.state.services.db.ping() if sup else False
        return {"status": "ok" if db_ok else "degraded", "database": db_ok, "supervisor_running": bool(sup and sup.status()["running"]),
                "version": __version__}

    app.include_router(router)
    return app


def app_factory() -> FastAPI:  # for `uvicorn app.main:app_factory --factory`
    return create_app()
