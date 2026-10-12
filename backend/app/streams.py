"""Read timestamped workout metrics from GarminDB's FIT archive or SQLite records."""

import logging
import math
import sqlite3
from bisect import bisect_left
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)


def _number(value: object, digits: int = 1) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, digits) if math.isfinite(number) else None


def _sample(timestamp: datetime, start: datetime, elapsed_time_s: int | None,
            **metrics: object) -> dict | None:
    elapsed = round((timestamp - start).total_seconds())
    if elapsed < 0 or (elapsed_time_s is not None and elapsed > elapsed_time_s + 5):
        return None
    sample: dict = {"t": elapsed}
    for key, value in metrics.items():
        digits = 6 if key in {"latitude", "longitude"} else 3 if key == "speed_mps" else 1
        clean = _number(value, digits)
        if clean is not None:
            sample[key] = clean
    return sample if len(sample) > 1 else None


def derive_grade(samples: list[dict], window_m: float = 100) -> list[dict]:
    """Estimate road grade over a centered distance window when FIT omits it."""
    points = sorted(
        (sample["distance_m"], sample["altitude_m"])
        for sample in samples
        if "distance_m" in sample and "altitude_m" in sample
    )
    distances: list[float] = []
    altitudes: list[float] = []
    for distance, altitude in points:
        if not distances or distance > distances[-1]:
            distances.append(distance)
            altitudes.append(altitude)
    if len(distances) < 2:
        return samples

    def altitude_at(distance: float) -> float:
        index = bisect_left(distances, distance)
        if index == 0:
            return altitudes[0]
        if index == len(distances):
            return altitudes[-1]
        if distances[index] == distance:
            return altitudes[index]
        fraction = (distance - distances[index - 1]) / (distances[index] - distances[index - 1])
        return altitudes[index - 1] + fraction * (altitudes[index] - altitudes[index - 1])

    half_window = window_m / 2
    for sample in samples:
        if "grade_pct" in sample or "distance_m" not in sample:
            continue
        if sample.get("speed_mps", 1) < 0.5:
            continue
        distance = sample["distance_m"]
        left = max(distances[0], distance - half_window)
        right = min(distances[-1], distance + half_window)
        if right - left < 30:
            continue
        grade = round(100 * (altitude_at(right) - altitude_at(left)) / (right - left), 1)
        sample["grade_pct"] = 0.0 if grade == 0 else grade
    return samples


def compress_paused_time(
    samples: list[dict], elapsed_time_s: int | None, moving_time_s: int | None,
    minimum_gap_s: int = 5,
) -> list[dict]:
    """Remove recorded pause gaps while preserving periods with actual samples."""
    if len(samples) < 2 or elapsed_time_s is None or moving_time_s is None:
        return samples
    pause_budget = max(0, elapsed_time_s - moving_time_s)
    if pause_budget < minimum_gap_s:
        return samples

    ordered = sorted(samples, key=lambda sample: sample["t"])
    removals: dict[int, int] = {}
    for index in sorted(
        range(1, len(ordered)),
        key=lambda item: ordered[item]["t"] - ordered[item - 1]["t"],
        reverse=True,
    ):
        gap = ordered[index]["t"] - ordered[index - 1]["t"]
        if gap <= minimum_gap_s or pause_budget <= 0:
            break
        removable = min(gap - 1, pause_budget)
        if removable > 0:
            removals[index] = removable
            pause_budget -= removable

    removed = 0
    for index, sample in enumerate(ordered):
        removed += removals.get(index, 0)
        sample["t"] = max(0, sample["t"] - removed)
    return ordered


def _fit_samples(path: Path, start: datetime, elapsed_time_s: int | None) -> list[dict]:
    import fitfile  # GarminDB's optional dependency

    fit = fitfile.File(str(path))  # Defaults to metric: km/h, m, and °C.
    samples = []
    for record in fit.record:
        fields = record.fields
        timestamp = fields.get("timestamp")
        if timestamp is None:
            continue
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        speed_kph = _number(fields.get("speed"), 3)
        distance_km = _number(fields.get("distance"), 5)
        sample = _sample(
            timestamp, start, elapsed_time_s,
            hr=fields.get("heart_rate"),
            power=fields.get("power"),
            speed_mps=speed_kph / 3.6 if speed_kph is not None else None,
            distance_m=distance_km * 1000 if distance_km is not None else None,
            grade_pct=fields.get("grade"),
            cadence=fields.get("cadence"),
            altitude_m=fields.get("altitude"),
            temperature_c=fields.get("temperature"),
            latitude=fields.get("position_lat"),
            longitude=fields.get("position_long"),
        )
        if sample is not None:
            samples.append(sample)
    return derive_grade(samples)


def _sqlite_samples(path: Path, activity_id: str, start: datetime,
                    elapsed_time_s: int | None, metric: bool,
                    timezone_name: str) -> list[dict]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """select timestamp, hr, speed, distance, cadence, altitude, temperature
               from activity_records where activity_id = ? order by timestamp""",
            (activity_id,),
        ).fetchall()
    samples = []
    for row in rows:
        timestamp = datetime.fromisoformat(row["timestamp"])
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=ZoneInfo(timezone_name))
        speed = row["speed"]
        altitude = row["altitude"]
        temperature = row["temperature"]
        sample = _sample(
            timestamp, start, elapsed_time_s,
            hr=row["hr"],
            speed_mps=speed * (1 / 3.6 if metric else 0.44704) if speed is not None else None,
            distance_m=row["distance"] * (1000 if metric else 1609.344) if row["distance"] is not None else None,
            cadence=row["cadence"],
            altitude_m=altitude * (1 if metric else 0.3048) if altitude is not None else None,
            temperature_c=temperature if metric or temperature is None else (temperature - 32) * 5 / 9,
        )
        if sample is not None:
            samples.append(sample)
    return derive_grade(samples)


def read_samples(*, activity_id: str, started_at: str, elapsed_time_s: int | None,
                 moving_time_s: int | None,
                 fit_dir: Path, db_path: Path, metric: bool,
                 timezone_name: str) -> list[dict]:
    """Prefer original FIT metrics; fall back to GarminDB records when needed."""
    start = datetime.fromisoformat(started_at)
    fit_path = fit_dir / f"{activity_id.partition('_')[0]}_ACTIVITY.fit"
    if fit_path.is_file():
        try:
            samples = _fit_samples(fit_path, start, elapsed_time_s)
            if samples:
                return compress_paused_time(samples, elapsed_time_s, moving_time_s)
        except Exception:
            logger.exception("Could not read FIT records for activity %s; using SQLite", activity_id)
    samples = _sqlite_samples(db_path, activity_id, start, elapsed_time_s, metric, timezone_name)
    return compress_paused_time(samples, elapsed_time_s, moving_time_s)


def average_metric(samples: list[dict], key: str) -> float | None:
    values = [sample[key] for sample in samples if key in sample]
    return sum(values) / len(values) if values else None
