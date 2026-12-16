"""Strava OAuth and activity ingestion."""

from bisect import bisect_left
from datetime import datetime, timedelta, timezone
import logging
from typing import Any
from urllib.parse import urlencode

import httpx

from .settings import Settings
from .streams import compress_paused_time, derive_grade
from .supabase import SupabaseGateway
from .sync_state import fingerprint, hosted_strava_cache

logger = logging.getLogger(__name__)

STRAVA_API = "https://www.strava.com/api/v3"
STRAVA_OAUTH = "https://www.strava.com/oauth"


class StravaError(RuntimeError):
    pass


def _strava_app_credentials(settings: Settings) -> tuple[str, str]:
    # Dashboard copy/paste can leave a trailing newline on an otherwise valid value.
    client_id = settings.strava_client_id.strip()
    client_secret = settings.strava_client_secret.strip()
    if not client_id or not client_secret:
        raise StravaError("Strava is not configured yet")
    return client_id, client_secret


def authorization_url(settings: Settings, redirect_uri: str, state: str) -> str:
    client_id, _ = _strava_app_credentials(settings)
    query = urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "approval_prompt": "auto",
        "scope": "read,activity:read_all,profile:read_all",
        "state": state,
    })
    return f"{STRAVA_OAUTH}/authorize?{query}"


def _oauth_exchange_error(response: httpx.Response) -> str:
    # Only interpret known fields. Never expose or log Strava's raw response,
    # the incoming authorization code, or the app's credentials.
    status = response.status_code
    if status == 429:
        return "Strava is rate limiting authorization. Try reconnecting later."
    if status >= 500:
        return "Strava's authorization service returned an error. Try reconnecting later."
    try:
        payload = response.json()
    except ValueError:
        return f"Strava token exchange returned a non-JSON response (HTTP {status})."
    if isinstance(payload, dict):
        if payload.get("error") == "invalid_client":
            return "Strava rejected Cadence’s app credentials. Check the production Strava client ID and secret."
        if payload.get("error") == "unauthorized_client":
            return "Strava reports that the app is not allowed to exchange this authorization code."
        if payload.get("error") == "invalid_grant":
            return "Strava rejected the authorization code. Start a fresh connection with Reconnect Strava."
        errors = payload.get("errors")
        if isinstance(errors, list):
            fields = {
                entry["field"] for entry in errors
                if isinstance(entry, dict)
                and isinstance(entry.get("field"), str)
                and entry.get("code") in ("invalid", "missing")
            }
            if fields.intersection({"client_id", "client_secret"}):
                return "Strava rejected Cadence’s app credentials. Check the production Strava client ID and secret."
            if any(isinstance(entry, dict) and entry.get("resource") == "Application" for entry in errors):
                return f"Strava reports an application error during token exchange (HTTP {status})."
            if "code" in fields or any(
                isinstance(entry, dict)
                and entry.get("resource") == "AuthorizationCode"
                and entry.get("code") in ("invalid", "missing")
                for entry in errors
            ):
                return "Strava rejected the authorization code. Start a fresh connection with Reconnect Strava."
    return f"Strava could not authorize this account (HTTP {status})."


def exchange_code(settings: Settings, code: str) -> dict[str, Any]:
    client_id, client_secret = _strava_app_credentials(settings)
    try:
        response = httpx.post(
            f"{STRAVA_OAUTH}/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "grant_type": "authorization_code",
            },
            timeout=20,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        message = _oauth_exchange_error(exc.response)
        logger.warning(
            "Strava authorization exchange failed (HTTP %d, trimmed_config=%s): %s",
            exc.response.status_code,
            client_id != settings.strava_client_id or client_secret != settings.strava_client_secret,
            message,
        )
        raise StravaError(message) from exc
    except httpx.TimeoutException as exc:
        logger.warning("Strava authorization exchange timed out")
        raise StravaError("Strava authorization timed out. Try reconnecting later.") from exc
    except httpx.RequestError as exc:
        logger.warning("Strava authorization exchange could not reach Strava")
        raise StravaError("Cadence could not reach Strava to finish authorization. Try reconnecting later.") from exc
    return response.json()


def refresh_access_token(settings: Settings, refresh_token: str) -> dict[str, Any]:
    client_id, client_secret = _strava_app_credentials(settings)
    try:
        response = httpx.post(
            f"{STRAVA_OAUTH}/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=20,
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise StravaError("Strava needs to be reconnected") from exc
    return response.json()


def _metric(samples: list[dict[str, Any]], key: str) -> list[float]:
    return [float(sample[key]) for sample in samples if sample.get(key) is not None]


def normalize_streams(streams: dict[str, Any]) -> list[dict[str, Any]]:
    stream_data = {
        key: value.get("data", []) for key, value in streams.items()
        if isinstance(value, dict)
    }
    count = max((len(values) for values in stream_data.values()), default=0)
    samples = []
    for index in range(count):
        def value(key: str) -> Any:
            values = stream_data.get(key, [])
            return values[index] if index < len(values) else None

        latlng = value("latlng")
        sample = {
            "t": round(float(value("time") or 0), 3),
            "distance_m": value("distance"),
            "hr": value("heartrate"),
            "power": value("watts"),
            "cadence": value("cadence"),
            "speed_mps": value("velocity_smooth"),
            "altitude_m": value("altitude"),
            "temperature_c": value("temp"),
            "latitude": latlng[0] if latlng else None,
            "longitude": latlng[1] if latlng else None,
        }
        samples.append({key: item for key, item in sample.items() if item is not None})
    return derive_grade(samples)


def merge_overlapping_samples(
    primary: list[dict[str, Any]],
    primary_started_at: str,
    secondary: list[dict[str, Any]],
    secondary_started_at: str,
    duration_s: float | None = None,
) -> list[dict[str, Any]]:
    """Merge complementary streams after aligning their activity start times."""
    primary_start = datetime.fromisoformat(primary_started_at.replace("Z", "+00:00"))
    secondary_start = datetime.fromisoformat(secondary_started_at.replace("Z", "+00:00"))
    offset_s = (secondary_start - primary_start).total_seconds()
    merged = [dict(sample) for sample in primary]
    merged.sort(key=lambda sample: float(sample.get("t", 0)))
    times = [float(sample.get("t", 0)) for sample in merged]

    for sample in secondary:
        target_time = float(sample.get("t", 0)) + offset_s
        if target_time < 0 or (duration_s is not None and target_time > duration_s):
            continue
        index = bisect_left(times, target_time)
        nearby = [candidate for candidate in (index - 1, index) if 0 <= candidate < len(times)]
        nearest = min(nearby, key=lambda candidate: abs(times[candidate] - target_time), default=None)
        if nearest is None or abs(times[nearest] - target_time) > 1.5:
            merged.insert(index, {"t": round(target_time, 3)})
            times.insert(index, target_time)
            nearest = index
        for key, value in sample.items():
            if key != "t" and value is not None and merged[nearest].get(key) is None:
                merged[nearest][key] = value
    return merged


def workout_richness(workout: dict[str, Any]) -> int:
    name = str(workout.get("name") or "").strip().lower()
    return sum((
        4 if (workout.get("distance_m") or 0) > 0 else 0,
        4 if workout.get("avg_power_w") is not None else 0,
        2 if workout.get("avg_cadence_rpm") is not None else 0,
        1 if (workout.get("avg_speed_mps") or 0) > 0 else 0,
        2 if name and name not in {"peloton", "ride", "virtual ride"} else 0,
    ))


def stream_richness(samples: list[dict[str, Any]]) -> int:
    keys = {key for sample in samples for key, value in sample.items() if value is not None}
    return sum(
        weight for key, weight in {
            "power": 6, "hr": 5, "cadence": 4, "latitude": 3,
            "longitude": 3, "altitude_m": 2, "temperature_c": 2,
            "distance_m": 1, "speed_mps": 1, "grade_pct": 1,
        }.items() if key in keys
    )


def activity_richness(activity: dict[str, Any]) -> int:
    return workout_richness({
        "name": activity.get("name"),
        "distance_m": activity.get("distance"),
        "avg_power_w": (
            activity.get("average_watts") if activity.get("device_watts") is True else None
        ),
        "avg_cadence_rpm": activity.get("average_cadence"),
        "avg_speed_mps": activity.get("average_speed"),
    })


def actual_average_power(activity: dict[str, Any], powers: list[float]) -> int | None:
    if powers:
        return round(sum(powers) / len(powers))
    if activity.get("device_watts") is True and activity.get("average_watts") is not None:
        return round(activity["average_watts"])
    return None


def merged_workout_patch(
    existing: dict[str, Any], incoming: dict[str, Any], samples: list[dict[str, Any]],
    canonical: dict[str, Any] | None = None,
) -> dict[str, Any]:
    richer = canonical or (
        incoming if workout_richness(incoming) > workout_richness(existing) else existing
    )
    other = existing if richer is incoming else incoming
    fields = (
        "started_at", "name", "activity_type", "distance_m", "moving_time_s",
        "elapsed_time_s", "elevation_gain_m", "avg_heart_rate_bpm",
        "max_heart_rate_bpm", "avg_power_w", "avg_cadence_rpm",
        "avg_speed_mps", "calories",
    )
    patch = {
        key: richer.get(key) if richer.get(key) is not None else other.get(key)
        for key in fields
    }
    if workout_richness(other) > workout_richness(richer) and other.get("name"):
        patch["name"] = other["name"]
    heart_rates = _metric(samples, "hr")
    if heart_rates:
        patch["avg_heart_rate_bpm"] = round(sum(heart_rates) / len(heart_rates))
        patch["max_heart_rate_bpm"] = round(max(heart_rates))
    return patch


def heart_rate_zone_snapshot(zones_response: dict[str, Any],
                             samples: list[dict[str, Any]]) -> dict[str, Any] | None:
    configuration = zones_response.get("heart_rate") or {}
    bands = configuration.get("zones") or []
    if not bands:
        return None
    totals = [0.0] * len(bands)
    for index, sample in enumerate(samples[:-1]):
        heart_rate = sample.get("hr")
        if heart_rate is None:
            continue
        duration = max(0, min(30, samples[index + 1]["t"] - sample["t"]))
        for zone_index, band in enumerate(bands):
            maximum = band.get("max")
            if heart_rate >= band.get("min", 0) and (maximum in (None, -1) or heart_rate <= maximum):
                totals[zone_index] += duration
                break
    zones = []
    for index, band in enumerate(bands):
        maximum = band.get("max")
        zones.append({
            "zone": index + 1,
            "min_bpm": int(band["min"]),
            "max_bpm": int(maximum) if maximum not in (None, -1) else None,
            "time_s": round(totals[index], 3),
        })
    final_maximum = zones[-1]["max_bpm"]
    return {
        "training_method": "STRAVA_CUSTOM" if configuration.get("custom_zones") else "STRAVA_DEFAULT",
        "sport": "CYCLING",
        "max_heart_rate_bpm": final_maximum,
        "resting_heart_rate_bpm": None,
        "lactate_threshold_heart_rate_bpm": None,
        "zones": zones,
    }


def sync_account(settings: Settings, gateway: SupabaseGateway, token: str,
                 user_id: str, *, days: int = 120,
                 checkpoints: dict[str, str] | None = None) -> int:
    account = gateway.strava_account(token, user_id, include_tokens=True)
    if not account:
        raise StravaError("Connect Strava before syncing")
    if checkpoints is None:
        checkpoints = hosted_strava_cache(settings.supabase_url, user_id, account["id"])
    expires_at = datetime.fromisoformat(account["expires_at"].replace("Z", "+00:00"))
    if expires_at <= datetime.now(timezone.utc) + timedelta(minutes=5):
        refreshed = refresh_access_token(settings, account["refresh_token"])
        account = gateway.update_strava_tokens(token, account["id"], refreshed)

    headers = {"Authorization": f"Bearer {account['access_token']}"}
    try:
        zone_response = httpx.get(
            f"{STRAVA_API}/athlete/zones", headers=headers, timeout=20,
        )
        zone_response.raise_for_status()
        heart_rate_zones = zone_response.json()
    except httpx.HTTPError:
        heart_rate_zones = {}
    window_start = datetime.now(timezone.utc) - timedelta(days=days)
    if account.get("last_synced_at"):
        last_synced = datetime.fromisoformat(
            account["last_synced_at"].replace("Z", "+00:00")
        )
        window_start = max(window_start, last_synced - timedelta(days=7))
    after = int(window_start.timestamp())
    activities: list[dict[str, Any]] = []
    try:
        for page in range(1, 6):
            response = httpx.get(
                f"{STRAVA_API}/athlete/activities",
                params={"after": after, "page": page, "per_page": 100},
                headers=headers, timeout=30,
            )
            response.raise_for_status()
            batch = response.json()
            activities.extend(batch)
            if len(batch) < 100:
                break
    except httpx.HTTPError as exc:
        raise StravaError("Could not load activities from Strava") from exc

    # Process the data-rich recording first so a companion heart-rate recording
    # augments it instead of being overwritten later in the same sync.
    activities.sort(key=activity_richness, reverse=True)

    imported = 0
    completed = {}
    candidates = None
    for activity in activities:
        cycling = activity.get("type") in {"Ride", "VirtualRide", "EBikeRide", "Handcycle"}
        hr_companion = (
            activity.get("type") == "Workout"
            and not activity.get("distance")
            and activity.get("has_heartrate") is True
        )
        if not cycling and not hr_companion:
            continue
        activity_id = str(activity["id"])
        key = fingerprint(account["id"], activity_id)
        stream_available = True
        try:
            response = httpx.get(
                f"{STRAVA_API}/activities/{activity_id}/streams",
                params={
                    "keys": "time,distance,latlng,altitude,velocity_smooth,heartrate,cadence,watts,temp",
                    "key_by_type": "true",
                },
                headers=headers, timeout=30,
            )
            response.raise_for_status()
            samples = normalize_streams(response.json())
        except httpx.HTTPError:
            stream_available = False
            samples = []

        samples = compress_paused_time(
            samples, activity.get("elapsed_time"), activity.get("moving_time")
        )
        heart_rates = _metric(samples, "hr")
        powers = _metric(samples, "power")
        cadences = _metric(samples, "cadence")
        workout = {
            "user_id": user_id,
            "strava_account_id": account["id"],
            "strava_activity_id": activity_id,
            "source": "strava",
            "started_at": activity["start_date"],
            "name": activity.get("name") or "Strava ride",
            "activity_type": "cycling",
            "distance_m": activity.get("distance"),
            "moving_time_s": activity.get("moving_time"),
            "elapsed_time_s": activity.get("elapsed_time"),
            "elevation_gain_m": activity.get("total_elevation_gain"),
            "avg_heart_rate_bpm": round(activity.get("average_heartrate")) if activity.get("average_heartrate") is not None else (round(sum(heart_rates) / len(heart_rates)) if heart_rates else None),
            "max_heart_rate_bpm": round(activity.get("max_heartrate")) if activity.get("max_heartrate") is not None else (round(max(heart_rates)) if heart_rates else None),
            "avg_power_w": actual_average_power(activity, powers),
            "avg_cadence_rpm": round(sum(cadences) / len(cadences), 1) if cadences else None,
            "avg_speed_mps": activity.get("average_speed"),
            "calories": activity.get("calories"),
        }
        # Compare the original source, not the merged workout. A companion
        # can change only its heart-rate samples without changing its summary.
        digest = fingerprint(workout, samples, hr_companion, bool(heart_rate_zones.get("heart_rate")))
        if checkpoints.get(key) == digest:
            completed[key] = digest
            continue
        if not stream_available and key in checkpoints:
            # Retry incomplete provider responses without replacing a good import.
            completed[key] = checkpoints[key]
            continue
        if candidates is None:
            candidates = gateway.strava_candidates(token, user_id)
        workout_id, store_details, duplicate = gateway.upsert_strava_workout(
            token, user_id, workout, require_match=hr_companion, candidates=candidates,
        )
        if workout_id is None:
            continue
        samples_for_zones = samples
        if duplicate:
            detail = gateway.workout_detail(token, user_id, workout_id)
            if detail:
                existing_workout = detail["workout"]
                incoming_score = stream_richness(samples)
                existing_score = stream_richness(detail["samples"])
                incoming_is_richer = incoming_score > existing_score or (
                    incoming_score == existing_score
                    and workout_richness(workout) > workout_richness(existing_workout)
                )
                canonical = workout if incoming_is_richer else existing_workout
                canonical_samples = samples if incoming_is_richer else detail["samples"]
                complementary_samples = detail["samples"] if incoming_is_richer else samples
                complementary_workout = existing_workout if incoming_is_richer else workout
                if not complementary_workout.get("distance_m"):
                    complementary_samples = [
                        {key: value for key, value in sample.items() if key != "speed_mps"}
                        for sample in complementary_samples
                    ]
                merged = merge_overlapping_samples(
                    canonical_samples,
                    canonical["started_at"],
                    complementary_samples,
                    complementary_workout["started_at"],
                    canonical.get("moving_time_s") or canonical.get("elapsed_time_s"),
                )
                patch = merged_workout_patch(existing_workout, workout, merged, canonical)
                if any(existing_workout.get(k) != v for k, v in patch.items()):
                    gateway.update_user_workout(token, user_id, workout_id, patch)
                    next(row for row in candidates if row["id"] == workout_id).update(patch)
                if merged != detail["samples"]:
                    gateway.upsert_user_stream(token, user_id, workout_id, merged)
                samples_for_zones = merged
            else:
                continue
        if samples and store_details:
            gateway.upsert_user_stream(token, user_id, workout_id, samples)
        zone_snapshot = heart_rate_zone_snapshot(heart_rate_zones, samples_for_zones)
        if zone_snapshot and (store_details or duplicate):
            gateway.insert_user_heart_rate_zone_snapshot(
                token, user_id, workout_id, zone_snapshot,
            )
        imported += 1
        if stream_available:
            completed[key] = digest
    gateway.mark_strava_synced(token, account["id"])
    # Only retain activities in the overlap window, after all writes succeeded.
    checkpoints.clear()
    checkpoints.update(completed)
    return imported
