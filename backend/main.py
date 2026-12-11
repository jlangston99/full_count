"""
FILE GUIDE — web application entry point
========================================
What this file does:
    Builds the FastAPI web server that powers the game. It wires up database
    startup, API routes, static files (logos, images), and optionally serves
    the React frontend.

Who calls it:
    Uvicorn or another ASGI server imports `app` from here when you start the
    backend. The lifespan hook runs once at startup before any requests arrive.

Key concepts:
    - FastAPI: the Python web framework that exposes REST endpoints.
    - Lifespan: startup/shutdown hooks (here: create DB tables, seed data).
    - Routers: separate modules under `backend/routers/` that define API paths.
    - SPA fallback: if a built frontend exists, unknown URLs serve index.html.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import get_settings
from backend.database import dispose_active_engine, init_db
from backend.runtime_diagnostics import build_health_payload, note_request
from backend.seed import ensure_seeded
from backend.routers import almanac, awards, calendar, club_rankings, commissioner, free_agency, gac, games, geography, hof, leagues, logo_management, logos, nations, news, offseason, parks, players, qualifiers, records, relegation, regions, review, schedule_view, season, sim, stats, storylines, teams, tournaments, transactions, world, yearly_report
from backend import world_io


# --- Section: Application settings ---

settings = get_settings()


# --- Section: Startup and shutdown ---

@asynccontextmanager
async def lifespan(_: FastAPI):
    """Run one-time setup when the server starts, before accepting requests."""
    import os

    def _safe_recover_jobs() -> None:
        try:
            from backend.sim.jobs import recover_stale_simulation_jobs

            recover_stale_simulation_jobs()
        except Exception:
            # Never block API startup on job-recovery edge cases (e.g. Windows pid checks).
            pass

    # Pytest uses an isolated DB URL and skips the multi-save bootstrap.
    if os.environ.get("OOTP_SKIP_WORLD_BOOTSTRAP") == "1":
        init_db()
        ensure_seeded()
        _safe_recover_jobs()
    else:
        # Folders, built-in templates, legacy import, activate last save (or unbound stub).
        world_io.bootstrap_world_system()
        if world_io.has_active_world():
            _safe_recover_jobs()
    try:
        yield
    finally:
        # Release SQLite file locks so .sim files can be deleted after shutdown (Windows).
        try:
            dispose_active_engine()
        except Exception:
            pass

# --- Section: App factory ---

def create_app() -> FastAPI:
    """Build and configure the FastAPI application (routes, middleware, static files)."""
    app = FastAPI(title=settings.app_name, lifespan=lifespan)

    # Plain: allow the browser frontend (any origin) to call the API during development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(Exception)
    async def unhandled_exception_json(_request: Request, exc: Exception) -> JSONResponse:
        """Return JSON for unexpected errors so the SPA does not see HTML 500 bodies."""
        return JSONResponse(
            status_code=500,
            content={"detail": str(exc) or exc.__class__.__name__},
        )

    @app.middleware("http")
    async def mark_dirty_on_mutations(request, call_next):
        """Mark the active world dirty after successful mutating API calls."""
        path = request.url.path
        # SIM-463: note in-flight request immediately so mid-sim health shows last activity.
        try:
            note_request(request.method, path, status_code=None)
        except Exception:
            pass
        response = await call_next(request)
        try:
            note_request(request.method, path, getattr(response, "status_code", None))
        except Exception:
            pass
        if (
            request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and path.startswith("/api/")
            and not path.startswith("/api/world")
            and not path.startswith("/api/health")
            and response.status_code < 400
            and world_io.has_active_world()
        ):
            world_io.mark_dirty()
        return response

    settings.generated_dir.mkdir(parents=True, exist_ok=True)
    settings.static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")

    @app.get("/api/health")
    def health() -> dict:
        """Liveness plus last-request / sim-worker hints for mid-sim crash triage (SIM-463)."""
        return build_health_payload()

    @app.get("/api/save")
    def save_meta() -> dict[str, str]:
        """Active save display name for lightweight clients."""
        return {"name": world_io.get_active_save_name()}

    # Plain: each router adds a group of related API endpoints
    app.include_router(leagues.router)
    app.include_router(club_rankings.router)
    app.include_router(logos.router)
    app.include_router(logo_management.router)
    app.include_router(nations.router)
    app.include_router(geography.router)
    app.include_router(regions.router)
    app.include_router(teams.router)
    app.include_router(parks.router)
    app.include_router(free_agency.router)
    app.include_router(players.router)
    app.include_router(games.router)
    app.include_router(schedule_view.router)
    app.include_router(tournaments.router)
    app.include_router(qualifiers.router)
    app.include_router(gac.router)
    app.include_router(calendar.router)
    app.include_router(sim.router)
    app.include_router(stats.router)
    app.include_router(relegation.router)
    app.include_router(season.router)
    app.include_router(news.router)
    app.include_router(almanac.router)
    app.include_router(awards.router)
    app.include_router(storylines.router)
    app.include_router(review.router)
    app.include_router(yearly_report.router)
    app.include_router(hof.router)
    app.include_router(records.router)
    app.include_router(transactions.router)
    app.include_router(offseason.router)
    app.include_router(commissioner.router)
    app.include_router(world.router)

    # --- Section: Single-page app (frontend) serving ---
    if settings.frontend_dist_dir.joinpath("index.html").exists():
        dist = settings.frontend_dist_dir
        index_file = dist / "index.html"
        # Plain: index.html must always be revalidated, otherwise browsers
        # heuristically cache it and keep loading old hashed bundles for days.
        index_headers = {"Cache-Control": "no-cache"}

        @app.get("/", include_in_schema=False)
        async def spa_index() -> FileResponse:
            """Serve the React app's home page."""
            return FileResponse(index_file, headers=index_headers)

        # Register GET+mutations on the catch-all. A GET-only `/{path}` makes Starlette
        # answer unmatched API POSTs with 405 Allow:GET (SIM-409 Restart UAT). Claiming
        # the same path for all methods lets us 404 unknown `/api/*` verbs cleanly;
        # real API routers are included above and still win on concrete paths.
        @app.api_route(
            "/{full_path:path}",
            methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            include_in_schema=False,
        )
        async def spa_fallback(request: Request, full_path: str) -> FileResponse:
            """Serve frontend assets or fall back to index.html for client-side routes."""
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found.")
            if request.method not in {"GET", "HEAD"}:
                raise HTTPException(status_code=405, detail="Method Not Allowed")
            asset = dist / full_path
            if full_path and asset.is_file():
                return FileResponse(asset)
            return FileResponse(index_file, headers=index_headers)

    return app


# Plain: module-level `app` is what uvicorn imports (e.g. backend.main:app)
app = create_app()
