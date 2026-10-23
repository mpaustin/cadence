"""Run GarminDB, then copy its activity summaries to Supabase.

GarminDB is an optional, local dependency. Its credentials stay in its own
~/.GarminDb configuration, never in the browser or Supabase database.
"""

import argparse
import json
import logging
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .settings import Settings, get_settings
from .strava import sync_account as sync_strava_account
from .streams import average_metric, read_samples
from .supabase import SupabaseGateway

logger = logging.getLogger(__name__)


def fetch_heart_rate_zones(settings: Settings) -> list[dict]:
    """Read the current Garmin zone configuration through GarminDB's session."""
    from garmindb import GarminConnectConfigManager
    from garmindb.garmin_connect_auth_adapter import GarminConnectAuthAdapter

    config_dir = str(Path(settings.garmin_config_path).expanduser().parent)
    client = GarminConnectAuthAdapter(GarminConnectConfigManager(config_dir))
    client.login()
    return client.client.get_heart_rate_zones()


def read_heart_rate_zone_times(fit_dir: Path, activity_id: str) -> list[float | None]:
    """Read Garmin's time-in-zone totals from the downloaded activity summary."""
    path = fit_dir / f"activity_{activity_id}.json"
    if not path.is_file():
        return [None] * 5
    summary = json.loads(path.read_text())
    return [summary.get(f"hrTimeInZone_{zone}") for zone in range(1, 6)]


def heart_rate_zone_snapshot(
    configurations: list[dict], zone_times: list[float | None], activity_type: str,
) -> dict | None:
    """Build the immutable zone configuration and totals stored with a workout."""
    if not configurations:
        return None
    requested_sport = "CYCLING" if activity_type.lower() == "cycling" else activity_type.upper()
    config = next(
        (item for item in configurations if item.get("sport", "").upper() == requested_sport),
        None,
    ) or next(
        (item for item in configurations if item.get("sport", "").upper() == "DEFAULT"),
        configurations[0],
    )
    floors = [config.get(f"zone{zone}Floor") for zone in range(1, 6)]
    if any(floor is None for floor in floors):
        return None
    zones = []
    for index, floor in enumerate(floors):
        next_floor = floors[index + 1] if index + 1 < len(floors) else None
        time_value = zone_times[index] if index < len(zone_times) else None
        zones.append({
            "zone": index + 1,
            "min_bpm": int(floor),
            "max_bpm": int(next_floor) - 1 if next_floor is not None else None,
            "time_s": round(float(time_value), 3) if time_value is not None else None,
        })
    return {
        "training_method": config.get("trainingMethod") or "UNKNOWN",
        "sport": config.get("sport") or "DEFAULT",
        "max_heart_rate_bpm": config.get("maxHeartRateUsed"),
        "resting_heart_rate_bpm": config.get("restingHeartRateUsed"),
        "lactate_threshold_heart_rate_bpm": config.get("lactateThresholdHeartRateUsed"),
        "zones": zones,
    }


def seconds(value: str | None) -> int | None:
    if value is None:
        return None
    hour, minute, second = value.split(":")
    return round(int(hour) * 3600 + int(minute) * 60 + float(second))


def normalize(row: sqlite3.Row, *, metric: bool, timezone_name: str, user_id: str, account_id: str) -> dict:
    local = datetime.fromisoformat(row["start_time"])
    if local.tzinfo is None:
        local = local.replace(tzinfo=ZoneInfo(timezone_name))
    distance = row["distance"]
    ascent = row["ascent"]
    avg_speed = row["avg_speed"]
    return {
        "user_id": user_id,
        "garmin_account_id": account_id,
        "garmin_activity_id": str(row["activity_id"]),
        "started_at": local.isoformat(),
        "name": row["name"] or "Untitled workout",
        "activity_type": row["sport"] or row["type"] or "other",
        "distance_m": round(distance * (1000 if metric else 1609.344), 2) if distance is not None else None,
        "moving_time_s": seconds(row["moving_time"]),
        "elapsed_time_s": seconds(row["elapsed_time"]),
        "elevation_gain_m": round(ascent * (1 if metric else 0.3048), 2) if ascent is not None else None,
        "avg_heart_rate_bpm": row["avg_hr"],
        "max_heart_rate_bpm": row["max_hr"],
        "avg_cadence_rpm": row["avg_cadence"],
        "avg_speed_mps": round(avg_speed * (1 / 3.6 if metric else 0.44704), 3) if avg_speed is not None else None,
        "calories": row["calories"],
        "avg_power_w": None,  # Filled from FIT records when available.
    }


def read_activities(path: Path) -> list[sqlite3.Row]:
    if not path.is_file():
        raise FileNotFoundError(f"GarminDB activities database not found: {path}")
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(
            """select activity_id, name, type, sport, start_time, distance,
                      moving_time, elapsed_time, ascent, avg_hr, max_hr,
                      avg_cadence, avg_speed, calories
               from activities where start_time is not null
               order by start_time desc"""
        ).fetchall()


def sync(settings: Settings, *, skip_download: bool = False) -> int:
    if not settings.garmin_owner_user_id:
        raise ValueError("Set GARMIN_OWNER_USER_ID to the account ID shown in the app")
    config_path = Path(settings.garmin_config_path).expanduser()
    config = json.loads(config_path.read_text())
    garmin_login = config["credentials"]["user"].strip().lower()
    if not garmin_login:
        raise ValueError("GarminDB config has no Garmin login")
    if not skip_download:
        subprocess.run(
            [settings.garmin_cli, "--activities", "--download", "--import", "--latest"],
            check=True, timeout=1800,
        )
    gateway = SupabaseGateway(settings)
    account_id = gateway.upsert_account(settings.garmin_owner_user_id, garmin_login)
    try:
        zone_configurations = fetch_heart_rate_zones(settings)
    except Exception:
        logger.exception("Could not retrieve Garmin heart-rate-zone configuration")
        zone_configurations = []
    metric = bool(config.get("settings", {}).get("metric", False))
    rows = []
    streams_by_activity = {}
    zone_snapshots_by_activity = {}
    db_path = Path(settings.garmin_db_path).expanduser()
    fit_dir = Path(settings.garmin_fit_dir).expanduser()
    for source in read_activities(db_path):
        workout = normalize(source, metric=metric, timezone_name=settings.garmin_timezone,
                            user_id=settings.garmin_owner_user_id, account_id=account_id)
        activity_id = workout["garmin_activity_id"]
        try:
            samples = read_samples(
                activity_id=activity_id, started_at=workout["started_at"],
                elapsed_time_s=workout["elapsed_time_s"],
                moving_time_s=workout["moving_time_s"], fit_dir=fit_dir,
                db_path=db_path, metric=metric, timezone_name=settings.garmin_timezone,
            )
        except (OSError, sqlite3.Error, ValueError):
            logger.exception("Could not read metric samples for activity %s", activity_id)
            samples = []
        power = average_metric(samples, "power")
        cadence = average_metric(samples, "cadence")
        if power is not None:
            workout["avg_power_w"] = round(power)
        if cadence is not None and workout["avg_cadence_rpm"] is None:
            workout["avg_cadence_rpm"] = round(cadence, 1)
        rows.append(workout)
        if samples:
            streams_by_activity[activity_id] = samples
        snapshot = heart_rate_zone_snapshot(
            zone_configurations,
            read_heart_rate_zone_times(fit_dir, activity_id),
            workout["activity_type"],
        )
        if snapshot:
            zone_snapshots_by_activity[activity_id] = snapshot

    workout_ids = gateway.upsert_workouts(rows)
    gateway.upsert_streams([
        {"workout_id": workout_ids[activity_id],
         "user_id": settings.garmin_owner_user_id, "samples": samples}
        for activity_id, samples in streams_by_activity.items()
    ])
    gateway.insert_heart_rate_zone_snapshots([
        {"workout_id": workout_ids[activity_id],
         "user_id": settings.garmin_owner_user_id, **snapshot}
        for activity_id, snapshot in zone_snapshots_by_activity.items()
    ])
    gateway.mark_synced(account_id)
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync GarminDB activities into Supabase")
    parser.add_argument("--skip-download", action="store_true", help="Import an existing GarminDB SQLite file")
    args = parser.parse_args()
    settings = get_settings()
    gateway = SupabaseGateway(settings)
    request = gateway.claim_pending_sync_request(settings.garmin_owner_user_id)
    try:
        count = sync(settings, skip_download=args.skip_download)
        if settings.strava_client_id and settings.strava_client_secret:
            gateway = SupabaseGateway(settings)
            strava_account = gateway.strava_account(
                settings.supabase_service_role_key,
                settings.garmin_owner_user_id,
            )
            if strava_account:
                count += sync_strava_account(
                    settings,
                    gateway,
                    settings.supabase_service_role_key,
                    settings.garmin_owner_user_id,
                )
    except Exception as exc:
        if request:
            try:
                gateway.finish_sync_request(request["id"], error=str(exc)[:1000])
            except Exception:
                logger.exception("Could not mark Garmin refresh request as failed")
        raise
    if request:
        gateway.finish_sync_request(request["id"], workouts_processed=count)
    print(f"Synced {count} workouts")


if __name__ == "__main__":
    main()
