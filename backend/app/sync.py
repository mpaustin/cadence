"""Run GarminDB, then copy its activity summaries to Supabase.

GarminDB is an optional, local dependency. Its credentials stay in its own
~/.GarminDb configuration, never in the browser or Supabase database.
"""

import argparse
import json
import logging
import sqlite3
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .settings import Settings, get_settings
from .strava import sync_account as sync_strava_account
from .streams import average_metric, read_samples
from .supabase import SupabaseGateway
from .sync_state import WorkerState, fingerprint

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


def sync(settings: Settings, *, skip_download: bool = False,
         gateway: SupabaseGateway | None = None, checkpoints: dict[str, str] | None = None) -> int:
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
    gateway = gateway or SupabaseGateway(settings)
    if checkpoints is None:
        checkpoints = {}
    completed = {}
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
        key = fingerprint(account_id, activity_id)
        try:
            samples = read_samples(
                activity_id=activity_id, started_at=workout["started_at"],
                elapsed_time_s=workout["elapsed_time_s"],
                moving_time_s=workout["moving_time_s"], fit_dir=fit_dir,
                db_path=db_path, metric=metric, timezone_name=settings.garmin_timezone,
            )
        except (OSError, sqlite3.Error, ValueError):
            logger.exception("Could not read metric samples for activity %s", activity_id)
            # Do not checkpoint an unreadable stream or overwrite a prior import.
            if key in checkpoints:
                continue
            samples = []
        power = average_metric(samples, "power")
        cadence = average_metric(samples, "cadence")
        if power is not None:
            workout["avg_power_w"] = round(power)
        if cadence is not None and workout["avg_cadence_rpm"] is None:
            workout["avg_cadence_rpm"] = round(cadence, 1)
        zone_times = read_heart_rate_zone_times(fit_dir, activity_id)
        snapshot = heart_rate_zone_snapshot(zone_configurations, zone_times, workout["activity_type"])
        # Revisit a missing zone snapshot when Garmin's zone service recovers.
        digest = ("stream:" if samples else "summary:") + fingerprint(
            workout, samples, zone_times, snapshot is not None,
        )
        if checkpoints.get(key) == digest:
            continue
        if not samples and checkpoints.get(key, "").startswith("stream:"):
            # Missing local files must not degrade a previously imported workout.
            continue
        completed[key] = digest
        rows.append(workout)
        if samples:
            streams_by_activity[activity_id] = samples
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
    checkpoints.update(completed)
    return len(rows)


def run_worker(settings: Settings, gateway: SupabaseGateway, state: WorkerState,
               *, scheduled: bool, skip_download: bool = False) -> int | None:
    request = gateway.claim_pending_sync_request(settings.garmin_owner_user_id)
    now = time.time()
    due = now - state.last_scheduled >= settings.automatic_interval_minutes * 60
    if scheduled and now < state.retry_after:
        due = False
    if scheduled and not due and not request:
        return None
    try:
        if scheduled and due:
            # A provider outage shouldn't turn the queue poll into a full sync loop.
            state.retry_after = now + 3600
            state.save()
        count = sync(settings, skip_download=skip_download, gateway=gateway,
                     checkpoints=state.garmin)
        state.save()
        # The Refresh button already pulls Strava through the hosted API.
        if (not scheduled or due) and settings.strava_client_id and settings.strava_client_secret:
            token = settings.supabase_service_role_key
            owner = settings.garmin_owner_user_id
            if gateway.strava_account(token, owner):
                count += sync_strava_account(settings, gateway, token, owner,
                                             checkpoints=state.strava)
        if due:
            state.last_scheduled = time.time()
            state.retry_after = 0
        state.save()
    except Exception as exc:
        if request:
            try:
                gateway.finish_sync_request(request["id"], error=str(exc)[:1000])
            except Exception:
                logger.exception("Could not mark Garmin refresh request as failed")
        raise
    if request:
        gateway.finish_sync_request(request["id"], workouts_processed=count)
    return count


def main() -> None:
    import fcntl

    parser = argparse.ArgumentParser(description="Sync GarminDB activities into Supabase")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--skip-download", action="store_true", help="Import an existing GarminDB SQLite file")
    mode.add_argument("--scheduled", action="store_true", help="Only import if due or requested")
    parser.add_argument("--full", action="store_true", help="Reprocess sources even if unchanged")
    args = parser.parse_args()
    settings = get_settings()
    if not settings.garmin_owner_user_id or not settings.supabase_service_role_key:
        parser.error("Set GARMIN_OWNER_USER_ID and SUPABASE_SERVICE_ROLE_KEY for the worker")

    traffic = Counter()

    def measure(response: httpx.Response) -> None:
        response.read()
        traffic["requests"] += 1
        traffic["response_bytes"] += response.num_bytes_downloaded
        if response.request.url.path == "/rest/v1/workout_streams":
            traffic["stream_requests"] += 1
            traffic["stream_response_bytes"] += response.num_bytes_downloaded

    directory = Path.home() / ".cadence"
    directory.mkdir(mode=0o700, exist_ok=True)
    with (directory / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another Cadence sync is running")
            return
        state = WorkerState(directory, settings.supabase_url, settings.garmin_owner_user_id)
        if args.full:
            state.garmin.clear()
            state.strava.clear()
        with httpx.Client(event_hooks={"response": [measure]}) as client:
            gateway = SupabaseGateway(settings, client=client)
            count = run_worker(settings, gateway, state, scheduled=args.scheduled,
                               skip_download=args.skip_download)
        if count is not None:
            print(datetime.now(timezone.utc).isoformat(), f"Synced {count} workouts",
                  f"PostgREST requests={traffic['requests']} response_bytes={traffic['response_bytes']}",
                  f"stream_requests={traffic['stream_requests']}",
                  f"stream_response_bytes={traffic['stream_response_bytes']}")


if __name__ == "__main__":
    main()
