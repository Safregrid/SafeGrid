"""
Application configuration.

Reads values from environment variables (or a .env file).
Person 1 owns this file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    app_env: str = "development"
    log_level: str = "INFO"

    # --- Frontend serving (production single-origin deployment) ----------
    # When True (the default) the app also serves the built PWA from
    # frontend/dist, so one HTTPS origin carries both the UI and /api.
    # That is what makes the app installable on Android: the phone gets
    # the page, the manifest and the service worker from the same origin
    # as the API it calls. If the directory is absent (fresh CI checkout,
    # backend-only development) serving is skipped with a warning and the
    # API behaves exactly as before. Set SERVE_FRONTEND=false to force
    # API-only mode even when a build exists.
    serve_frontend: bool = True
    # Where the built frontend lives. None -> <repo root>/frontend/dist.
    # The Docker image sets this explicitly (FRONTEND_DIST_DIR); a
    # relative value is resolved against the working directory.
    frontend_dist_dir: str | None = None

    @property
    def frontend_dist_path(self) -> Path:
        if self.frontend_dist_dir:
            path = Path(self.frontend_dist_dir).expanduser()
            return path.resolve() if path.is_absolute() else (Path.cwd() / path).resolve()
        # This file is backend/app/core/config.py, so parents[3] is the
        # repo root (core -> app -> backend -> root).
        return Path(__file__).resolve().parents[3] / "frontend" / "dist"

    usgs_feed_url: str = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary"
    open_meteo_url: str = "https://api.open-meteo.com/v1"

    # OPEN: database_url is not set until the database is chosen.
    database_url: str | None = None

    # Comma-separated string → list of strings (backend/.env.example's
    # documented form). A plain "https://..." value used to crash Settings
    # at import — pydantic-settings JSON-decodes list fields from env
    # before validators run — which is exactly the form
    # docker-compose.yml sets. NoDecode hands the raw string to the
    # validator below; accept JSON lists too, so every spelling works in
    # every deployment file.
    allowed_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _parse_allowed_origins(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                return json.loads(stripped)
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        return value

    # --- Regional risk grid (docs/RISK_MODEL.md § 4.1) ----------------------
    # The pilot region is CONFIG, not code: repointing SafeGrid at a different
    # community later must be an environment variable, never a code change.
    #
    # PILOT: Gokak (Belagavi district, Karnataka) — confirmed. The Ghataprabha
    # river runs through it, KSDMA lists it as a Very High flood-risk area, and
    # it has documented floods (2019, 2020, 2023) to validate the model against.
    grid_cell_size_deg: float = 0.1  # ~11 km = Open-Meteo's model resolution; no invented precision
    grid_region_name: str = "gokak-pilot"

    # The region is described the way a user describes where they live: a point
    # plus a radius. When both centre values are set they win over the bounding
    # box below. See app/ingestion/region.py — this is a coverage parameter
    # (what we look at), not a risk threshold.
    grid_center_lat: float | None = 16.17  # Gokak town
    grid_center_lon: float | None = 74.82
    grid_radius_km: float = 20.0

    # Fallback region, used only when grid_center_lat/lon are unset. Roughly the
    # same Gokak area, so clearing the centre does not silently move the pilot.
    grid_min_lat: float = 16.0
    grid_min_lon: float = 74.7
    grid_max_lat: float = 16.3
    grid_max_lon: float = 75.0

    grid_window_hours: int = 24  # peak-hour scoring window (P2's DEFAULT_WINDOW_HOURS)
    # Refresh cadence for the scheduled runner. Must stay BELOW P4's
    # GRID_CELL_TTL_SECONDS (3h) or every served cell reads as stale immediately.
    grid_run_minutes: int = 120
    # Whether FastAPI starts the refresh loop at startup. Disabled in tests
    # (tests/conftest.py) so a test session never makes a real Open-Meteo call.
    grid_scheduler_enabled: bool = True
    # Whether GET /api/risk scores a square on demand when none is stored.
    # Also disabled in tests, for the same reason. A public deployment must
    # rate-limit this first — see docs/API.md.
    grid_score_on_demand: bool = True

    # Demo-only seeded snapshot (app/ingestion/demo_seed.json): real scored
    # cells fetched from a non-rate-limited IP, loaded at startup ONLY into
    # an empty DB (e.g. Render free, whose filesystem wipe leaves no grid).
    # Original generated_at stamps are preserved, so staleness stays honest
    # in the UI. Off by default; the Render demo deployment sets it true.
    demo_seed_enabled: bool = False


settings = Settings()
