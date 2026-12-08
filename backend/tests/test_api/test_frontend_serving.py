"""
Tests for single-origin frontend serving (docs/DEPLOY.md).

Person 1 owns this file, with app/main.py.

These mount a temporary frontend build on a throwaway app so they never
depend on the real frontend/dist being present (it is gitignored and
absent in the backend CI job).
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import _mount_frontend


@pytest.fixture()
def dist_dir(tmp_path):
    """A minimal stand-in for `npm run build` output."""
    (tmp_path / "index.html").write_text("<!doctype html><title>SafeGrid</title>")
    (tmp_path / "service-worker.js").write_text("// service worker")
    (tmp_path / "manifest.webmanifest").write_text("{}")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "index-abc123.js").write_text("console.log('safegrid')")
    (tmp_path / "secret.txt").write_text("inside the build")
    return tmp_path


@pytest.fixture()
def client(dist_dir):
    app = FastAPI()

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    assert _mount_frontend(app, dist_dir) is True
    return TestClient(app)


def test_root_serves_index(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "<title>SafeGrid</title>" in response.text


def test_head_is_answered_like_a_static_host(client):
    response = client.head("/assets/index-abc123.js")
    assert response.status_code == 200
    assert response.content == b""


def test_real_asset_is_served(client):
    response = client.get("/assets/index-abc123.js")
    assert response.status_code == 200
    assert "safegrid" in response.text


def test_unknown_path_falls_back_to_index(client):
    response = client.get("/some/client-side/path")
    assert response.status_code == 200
    assert "<title>SafeGrid</title>" in response.text


def test_api_paths_are_never_served_the_shell(client):
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_existing_api_route_still_wins(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_path_traversal_cannot_escape_the_build(client, dist_dir):
    # ../ must not reach the file sitting next to the build directory,
    # and must not fall through to serving arbitrary files either.
    outside = dist_dir.parent / "outside-secret.txt"
    outside.write_text("outside the build")
    try:
        response = client.get("/%2e%2e/outside-secret.txt")
    finally:
        outside.unlink(missing_ok=True)
    assert "outside the build" not in response.text


def test_index_and_service_worker_are_no_cache(client):
    for path in ("/", "/index.html", "/service-worker.js", "/manifest.webmanifest"):
        response = client.get(path)
        assert response.headers.get("cache-control") == "no-cache", path


def test_hashed_assets_are_immutable(client):
    response = client.get("/assets/index-abc123.js")
    assert "immutable" in response.headers.get("cache-control", "")


def test_missing_build_mounts_nothing(tmp_path):
    """API-only mode: a fresh checkout without frontend/dist must not crash."""
    app = FastAPI()
    assert _mount_frontend(app, tmp_path / "no-such-dist") is False


def test_default_dist_path_points_at_repo_frontend(monkeypatch):
    # Environment wins over init values in pydantic-settings, so clear
    # any developer shell override to exercise the built-in default.
    monkeypatch.delenv("FRONTEND_DIST_DIR", raising=False)
    settings = Settings(_env_file=None)
    # backend/app/core/config.py -> repo root parents are resolved, so the
    # default must end at the well-known location whatever the cwd is.
    assert settings.frontend_dist_path.name == "dist"
    assert settings.frontend_dist_path.parent.name == "frontend"
