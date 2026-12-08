"""Settings parsing tests, focused on ALLOWED_ORIGINS env forms."""

from app.core.config import Settings


def test_allowed_origins_plain_url_from_env(monkeypatch):
    # The form docker-compose.yml and split deployments set. This used to
    # crash Settings() at import: pydantic-settings JSON-decodes env values
    # for list fields.
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://safegrid.vercel.app")
    assert Settings(_env_file=None).allowed_origins == ["https://safegrid.vercel.app"]


def test_allowed_origins_comma_separated_from_env(monkeypatch):
    # The form documented in backend/.env.example.
    monkeypatch.setenv(
        "ALLOWED_ORIGINS", "https://a.example.org, https://b.example.org"
    )
    assert Settings(_env_file=None).allowed_origins == [
        "https://a.example.org",
        "https://b.example.org",
    ]


def test_allowed_origins_json_list_from_env(monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", '["https://a.example.org"]')
    assert Settings(_env_file=None).allowed_origins == ["https://a.example.org"]


def test_allowed_origins_default(monkeypatch):
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    assert Settings(_env_file=None).allowed_origins == ["http://localhost:5173"]
