"""
SafeGrid FastAPI application entry point.

Person 1 owns this file.
Add routers here as subsystems are implemented.
"""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.core.config import settings
from app.db import init_db
from app.ingestion.grid_run import load_demo_seed, run_grid_from_settings

logging.basicConfig(
    level=settings.log_level, format="%(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("safegrid.grid")


# A failed run (e.g. an Open-Meteo 429 from a shared PaaS egress IP)
# retries on this cadence instead of sleeping the full grid interval:
# otherwise one transient rate-limit at startup leaves every cell empty
# until the next scheduled run, hours later.
_GRID_FAILURE_RETRY_MINUTES = 5


async def _grid_refresh_loop() -> None:
    """
    Keeps the regional grid fresh on a timer.

    Runs immediately, then sleeps. Every failure is logged and retried after
    the interval rather than killing the loop: one unreachable weather API
    must not leave every cell reading as stale until someone notices. This is
    the behaviour half of task 2 — run_grid() alone is only the capability.
    """
    sleep_minutes = settings.grid_run_minutes
    while True:
        try:
            report = await run_grid_from_settings()
        except Exception:
            sleep_minutes = _GRID_FAILURE_RETRY_MINUTES
            logger.exception(
                "grid refresh failed; retrying in %s min", sleep_minutes
            )
        else:
            sleep_minutes = settings.grid_run_minutes
            log = logger.warning if not report.complete else logger.info
            log(
                "grid refresh: %s/%s cells stored for %s (generated_at %s)",
                report.written_cells,
                report.planned_cells,
                report.region_name,
                report.generated_at,
            )
            if report.cells_below_window:
                logger.warning(
                    "%s cells returned less than %s hours of forecast",
                    report.cells_below_window,
                    settings.grid_window_hours,
                )
        await asyncio.sleep(sleep_minutes * 60)


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    # init_db() belongs here: nothing else created the tables, so a fresh
    # clone (or CI) failed on "no such table" until someone ran a test.
    init_db()

    if settings.demo_seed_enabled:
        seeded = load_demo_seed()
        if seeded:
            logger.info("demo seed: loaded %s cells into empty DB", seeded)

    task: asyncio.Task[None] | None = None
    if settings.grid_scheduler_enabled:
        # create_task, not await: startup must not block on a network call.
        task = asyncio.create_task(_grid_refresh_loop())
        logger.info(
            "grid scheduler: every %s min over region %s",
            settings.grid_run_minutes,
            settings.grid_region_name,
        )

    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title="SafeGrid API",
    description="Disaster preparedness platform — backend API",
    version="0.1.0",
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/health", tags=["meta"])
async def health() -> dict:
    """Health check endpoint. Returns 200 when the backend is running."""
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Register routers below as they are implemented.
# Example:
#   from app.api import hazards, risk_zones
#   app.include_router(hazards.router, prefix="/api")
#   app.include_router(risk_zones.router, prefix="/api")
# ---------------------------------------------------------------------------

from app.api.data import router as data_router
from app.api.hazards import router as hazards_router
from app.api.risk import router as risk_router
from app.api.risk_zones import router as risk_zones_router

app.include_router(data_router, prefix="/api")
app.include_router(hazards_router, prefix="/api")
app.include_router(risk_zones_router, prefix="/api")
app.include_router(risk_router, prefix="/api")


# ---------------------------------------------------------------------------
# Frontend serving (production single-origin deployment, docs/DEPLOY.md)
#
# Registered LAST, after every API router, so /api/*, /health and /docs
# always win. Everything else is served from the built frontend
# (frontend/dist): real files directly, unknown paths fall back to
# index.html. One HTTPS origin for UI + API is what lets Android Chrome
# install SafeGrid as a PWA and lets the service worker cache /api
# responses under the same origin it already assumes.
#
# If the build is absent (backend-only development, the backend CI job)
# nothing is registered and the API behaves exactly as before.
# ---------------------------------------------------------------------------

# First path segments that belong to the API/framework, never to the SPA.
_RESERVED_FIRST_SEGMENTS = frozenset({"api", "health", "docs", "redoc", "openapi.json"})
# Files that must be revalidated every load: the app shell entry point
# (a stale index would pin old asset hashes) and the service worker
# itself (a stale one would pin the old offline behaviour).
_NO_CACHE_FILES = frozenset({"index.html", "service-worker.js", "manifest.webmanifest"})


def _mount_frontend(app: FastAPI, dist_dir: Path) -> bool:
    """
    Serve the built frontend from ``dist_dir``; return False if unusable.

    Split out from module level so tests can mount a temporary build on a
    throwaway app instead of depending on whatever frontend/dist happens
    to contain on the developer's machine.
    """
    dist_dir = Path(dist_dir).resolve()
    index_file = dist_dir / "index.html"
    if not index_file.is_file():
        logger.warning(
            "frontend build not found at %s; serving API only "
            "(run `npm run build` in frontend/ for the single-origin deployment)",
            dist_dir,
        )
        return False

    # api_route (not get) so HEAD is allowed explicitly: static file
    # serving is expected to answer HEAD like any static host would.
    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def serve_frontend(full_path: str):
        first_segment = full_path.split("/", 1)[0]
        if first_segment in _RESERVED_FIRST_SEGMENTS:
            return JSONResponse({"detail": "Not Found"}, status_code=404)

        target = index_file
        if full_path:
            candidate = (dist_dir / full_path).resolve()
            # Refuse anything that escapes the build directory (..,
            # encoded traversal, absolute paths) — it falls back to the
            # app shell rather than leaking a file.
            if candidate.is_file() and candidate.is_relative_to(dist_dir):
                target = candidate

        if target.name in _NO_CACHE_FILES:
            cache_control = "no-cache"
        elif "/assets/" in f"/{full_path}":
            # Vite fingerprints everything under assets/, so the URL
            # changes whenever the content does.
            cache_control = "public, max-age=31536000, immutable"
        else:
            cache_control = "public, max-age=3600"
        return FileResponse(target, headers={"Cache-Control": cache_control})

    logger.info("serving frontend build from %s", dist_dir)
    return True


if settings.serve_frontend:
    _mount_frontend(app, settings.frontend_dist_path)


