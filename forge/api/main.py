from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import HTTPException
from fastapi.responses import RedirectResponse

from forge import __version__
from forge.api.routes import agents, coach, feedback, health, org, projects, repos, work_orders
from forge.config import get_settings
from forge.db.bootstrap import ensure_db_ready
from forge.db.session import dispose_engine
from forge.ui.routes import mount_ui


@asynccontextmanager
async def lifespan(_app: FastAPI):
    get_settings().ensure_dirs()
    await ensure_db_ready()
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Forge",
        description="Internal Software Factory harness",
        version=__version__,
        lifespan=lifespan,
    )
    app.include_router(health.router)
    app.include_router(projects.router)
    app.include_router(work_orders.router)
    app.include_router(agents.router)
    app.include_router(repos.router)
    app.include_router(feedback.reporting_router)
    app.include_router(feedback.router)
    app.include_router(feedback.themes_router)
    app.include_router(org.router)
    app.include_router(coach.router)
    mount_ui(app)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request, exc: HTTPException):
        # UI auth uses 303 with Location for unauthenticated browser sessions
        if exc.status_code == 303 and exc.headers and "Location" in exc.headers:
            return RedirectResponse(exc.headers["Location"], status_code=303)
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=exc.status_code, content=exc.detail)

    return app


app = create_app()
