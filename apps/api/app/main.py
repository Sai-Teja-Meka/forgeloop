"""FastAPI application factory."""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.log import configure_logging
from app.obs import bind_request_id, configure_observability, new_request_id
from app.routes.api_keys import router as api_keys_router
from app.routes.billing import router as billing_router
from app.routes.documents import router as documents_router
from app.routes.evaluate import router as evaluate_router
from app.routes.golden import router as golden_router
from app.routes.harness import router as harness_router
from app.routes.healthz import router as healthz_router
from app.routes.loop import router as loop_router
from app.routes.metrics import router as metrics_router
from app.routes.query import router as query_router
from app.routes.traces import router as traces_router
from app.routes.webhooks import router as webhooks_router
from app.routes.workspaces import router as workspaces_router
from app.settings import get_settings

REQUEST_ID_HEADER = "X-Request-Id"


def create_app() -> FastAPI:
    configure_logging()
    settings = get_settings()
    configure_observability(settings)
    app = FastAPI(title="Forgeloop API", version=__version__)

    @app.middleware("http")
    async def request_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Accept an inbound correlation id (from a gateway/client) or mint one;
        # bind it so every log line — and every arq job enqueued in this
        # request — carries it, and echo it back on the response.
        request_id = request.headers.get(REQUEST_ID_HEADER) or new_request_id()
        bind_request_id(request_id)
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER],
    )
    app.include_router(healthz_router)
    app.include_router(metrics_router)
    app.include_router(workspaces_router)
    app.include_router(harness_router)
    app.include_router(documents_router)
    app.include_router(query_router)
    app.include_router(traces_router)
    app.include_router(golden_router)
    app.include_router(evaluate_router)
    app.include_router(loop_router)
    app.include_router(api_keys_router)
    app.include_router(billing_router)
    app.include_router(webhooks_router)
    return app


app = create_app()
