from app.settings import Settings


def test_garmin_sync_interval_defaults_to_daily(monkeypatch):
    monkeypatch.delenv("GARMIN_SYNC_INTERVAL_MINUTES", raising=False)
    settings = Settings(
        _env_file=None,
        supabase_url="https://example.test",
        supabase_publishable_key="public",
    )

    assert settings.garmin_sync_interval_minutes == 1440
