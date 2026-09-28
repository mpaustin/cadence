"""Read timestamped workout metrics from GarminDB's FIT archive or SQLite records."""

import logging
import math
import sqlite3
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
        clean = _number(value, 3 if key == "speed_mps" else 1)
        if clean is not None:
            sample[key] = clean
    return sample if len(sample) > 1 else None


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
        sample = _sample(
            timestamp, start, elapsed_time_s,
            hr=fields.get("heart_rate"),
            power=fields.get("power"),
            speed_mps=speed_kph / 3.6 if speed_kph is not None else None,
            cadence=fields.get("cadence"),
            altitude_m=fields.get("altitude"),
            temperature_c=fields.get("temperature"),
        )
        if sample is not None:
            samples.append(sample)
    return samples


def _sqlite_samples(path: Path, activity_id: str, start: datetime,
                    elapsed_time_s: int | None, metric: bool,
                    timezone_name: str) -> list[dict]:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """select timestamp, hr, speed, cadence, altitude, temperature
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
            cadence=row["cadence"],
            altitude_m=altitude * (1 if metric else 0.3048) if altitude is not None else None,
            temperature_c=temperature if metric or temperature is None else (temperature - 32) * 5 / 9,
        )
        if sample is not None:
            samples.append(sample)
    return samples


def read_samples(*, activity_id: str, started_at: str, elapsed_time_s: int | None,
                 fit_dir: Path, db_path: Path, metric: bool,
                 timezone_name: str) -> list[dict]:
    """Prefer original FIT metrics; fall back to GarminDB records when needed."""
    start = datetime.fromisoformat(started_at)
    fit_path = fit_dir / f"{activity_id.partition('_')[0]}_ACTIVITY.fit"
    if fit_path.is_file():
        try:
            samples = _fit_samples(fit_path, start, elapsed_time_s)
            if samples:
                return samples
        except Exception:
            logger.exception("Could not read FIT records for activity %s; using SQLite", activity_id)
    return _sqlite_samples(db_path, activity_id, start, elapsed_time_s, metric, timezone_name)


def average_metric(samples: list[dict], key: str) -> float | None:
    values = [sample[key] for sample in samples if key in sample]
    return sum(values) / len(values) if values else None
