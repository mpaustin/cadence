from app.settings import Settings


def test_garmin_sync_interval_defaults_to_daily():
    settings = Settings(
        supabase_url="https://example.test",
        supabase_publishable_key="public",
    )

    assert settings.garmin_sync_interval_minutes == 1440
