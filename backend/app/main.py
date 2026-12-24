"""FastAPI application factory and ASGI entry point."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Route

from backend.app.api.routes import router as api_router
from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import ApplicationError
from backend.app.core.logging import configure_logging
from backend.app.core.public_guard import ModelBudget, PublicGuard
from backend.app.db.session import DatabaseManager
from backend.app.mcp.commerce import CommerceTools, tool_definitions
from backend.app.mcp.gateway import MCPGateway

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the application without connecting external services."""
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        logger.info("Application starting service=twiggy-genie")

        application.state.db = None

        try:
            if app_settings.database_url is not None:
                if app_settings.app_env != "testing":
                    application.state.db = DatabaseManager(app_settings)
                    logger.info("Database manager initialized")

            async with gateway.run():
                yield

        finally:
            if application.state.db is not None:
                application.state.db.dispose()
                application.state.db = None
                logger.info("Database connection pool disposed")

            logger.info("Application shutting down service=twiggy-genie")

    application = FastAPI(
        title=app_settings.app_name,
        version=app_settings.app_version,
        description="Safety-first food commerce API.",
        lifespan=lifespan,
        # Keep debug tracebacks out of HTTP responses in every environment.
        debug=False,
    )
    application.state.settings = app_settings
    commerce = CommerceTools(
        app_settings, lambda: getattr(application.state, "db", None)
    )
    gateway = MCPGateway(
        authenticate=commerce.authenticate,
        dispatch=commerce.dispatch,
        tools=tool_definitions(),
        allowed_hosts=app_settings.mcp_allowed_hosts,
        allowed_origins=app_settings.mcp_allowed_origins,
        enabled=app_settings.mcp_enabled,
        version=app_settings.app_version,
    )

    application.state.public_model_budget = None
    if app_settings.app_env == "production":
        application.state.public_model_budget = ModelBudget(
            app_settings.public_model_calls_per_minute,
            app_settings.public_model_calls_per_day,
        )
        # CORS must wrap the guard so browsers can read its 429/413 responses.
        application.add_middleware(PublicGuard)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "MCP-Protocol-Version",
            "Mcp-Session-Id",
        ],
    )

    @application.exception_handler(ApplicationError)
    async def application_error_handler(
        _: Request, exc: ApplicationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
            headers=exc.headers,
        )

    @application.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        _: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "Request failed"
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": "http_error", "message": detail}},
            headers=exc.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def request_validation_error_handler(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = [
            {
                "location": list(error["loc"]),
                "message": error["msg"],
                "type": error["type"],
            }
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed.",
                    "details": details,
                }
            },
        )

    @application.exception_handler(Exception)
    async def unexpected_error_handler(_: Request, exc: Exception) -> JSONResponse:
        # Exception text and frames may contain user data or secrets.
        logger.error("Unhandled application error type=%s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected error occurred.",
                }
            },
        )

    application.include_router(api_router)
    # Exact ASGI route; no REST catch-all and no redirect to a trailing slash.
    application.router.routes.append(Route("/mcp", endpoint=gateway))
    return application


app = create_app()
