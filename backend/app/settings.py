from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=Path(__file__).resolve().parents[1] / ".env", extra="ignore")

    supabase_url: str
    supabase_publishable_key: str
    # Required by the local Garmin ingestion worker, but not by the hosted API.
    supabase_service_role_key: str = ""
    garmin_owner_user_id: str = ""
    garmin_db_path: str = "~/HealthData/DBs/garmin_activities.db"
    garmin_fit_dir: str = "~/HealthData/FitFiles/Activities"
    garmin_config_path: str = "~/.GarminDb/GarminConnectConfig.json"
    garmin_timezone: str = "America/Chicago"
    garmin_cli: str = "garmindb_cli.py"
    garmin_sync_interval_minutes: int = Field(default=1440, ge=1)
    strava_client_id: str = ""
    strava_client_secret: str = ""

    @property
    def automatic_interval_minutes(self) -> int:
        # Existing installations often copied 5 or 60 from the old template.
        return max(1440, self.garmin_sync_interval_minutes)


@lru_cache
def get_settings() -> Settings:
    return Settings()
