from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import sys

from app.streams import (
    _fit_samples,
    _sqlite_samples,
    average_metric,
    compress_paused_time,
    derive_grade,
)


def test_fit_stream_supports_power_and_cadence_when_recorded(monkeypatch):
    start = datetime(2026, 9, 27, 12, tzinfo=timezone.utc)
    records = [
        SimpleNamespace(fields={"timestamp": start, "heart_rate": 140.0,
                                "power": 210, "cadence": 84, "speed": 36.0,
                                "altitude": 220, "temperature": 20,
                                "position_lat": 30.2528884448,
                                "position_long": -97.7631877083}),
        SimpleNamespace(fields={"timestamp": start + timedelta(seconds=1),
                                "heart_rate": None, "power": 0, "cadence": None,
                                "speed": 0}),
    ]
    monkeypatch.setitem(sys.modules, "fitfile", SimpleNamespace(
        File=lambda path: SimpleNamespace(record=records)
    ))
    samples = _fit_samples(Path("unused.fit"), start, 10)
    assert samples[0] == {"t": 0, "hr": 140.0, "power": 210.0,
                          "speed_mps": 10.0, "cadence": 84.0,
                          "altitude_m": 220.0, "temperature_c": 20.0,
                          "latitude": 30.252888, "longitude": -97.763188}
    assert samples[1] == {"t": 1, "power": 0.0, "speed_mps": 0.0}
    assert average_metric(samples, "power") == 105
    assert average_metric(samples, "cadence") == 84


def test_sqlite_stream_converts_statute_units_and_omits_missing_metrics(tmp_path):
    import sqlite3

    path = tmp_path / "activities.db"
    with sqlite3.connect(path) as db:
        db.execute("create table activity_records (activity_id text, timestamp text, hr integer, speed real, distance real, cadence integer, altitude real, temperature real)")
        db.execute("insert into activity_records values (?, ?, ?, ?, ?, ?, ?, ?)",
                   ("ride", "2026-09-27 07:00:01", 150, 20.0, 1.0, None, 328.084, 68.0))
    samples = _sqlite_samples(path, "ride", datetime(2026, 9, 27, 7, tzinfo=timezone(timedelta(hours=-5))),
                              100, False, "America/Chicago")
    assert samples == [{"t": 1, "hr": 150.0, "speed_mps": 8.941,
                        "distance_m": 1609.3, "altitude_m": 100.0, "temperature_c": 20.0}]
    assert average_metric(samples, "cadence") is None


def test_derived_grade_uses_distance_window_and_skips_stops():
    samples = []
    for distance in range(0, 1001, 25):
        altitude = 100 + 0.04 * distance if distance <= 500 else 120 - 0.03 * (distance - 500)
        samples.append({"t": distance // 5, "distance_m": distance,
                        "altitude_m": altitude, "speed_mps": 5})
    samples.append({"t": 201, "distance_m": 250, "altitude_m": 110,
                    "speed_mps": 0})
    samples[8]["grade_pct"] = 4.2  # Keep a value recorded directly by Garmin.

    derive_grade(samples)

    assert samples[8]["grade_pct"] == 4.2
    assert samples[12]["grade_pct"] == 4.0
    assert samples[32]["grade_pct"] == -3.0
    assert "grade_pct" not in samples[-1]


def test_fit_distance_is_converted_to_meters_for_grade(monkeypatch):
    start = datetime(2026, 9, 27, 12, tzinfo=timezone.utc)
    records = [SimpleNamespace(fields={
        "timestamp": start + timedelta(seconds=index * 10),
        "distance": index * 0.1,  # GarminDB's FIT parser returns kilometers.
        "altitude": 100 + index * 4,
        "speed": 18,
    }) for index in range(3)]
    monkeypatch.setitem(sys.modules, "fitfile", SimpleNamespace(
        File=lambda path: SimpleNamespace(record=records)
    ))

    samples = _fit_samples(Path("unused.fit"), start, 30)

    assert [sample["distance_m"] for sample in samples] == [0.0, 100.0, 200.0]
    assert [sample["grade_pct"] for sample in samples] == [4.0, 4.0, 4.0]


def test_recording_pause_is_removed_from_sample_timeline():
    samples = [
        {"t": 0, "hr": 130},
        {"t": 1, "hr": 131},
        {"t": 2584, "hr": 140},
        {"t": 2585, "hr": 141},
    ]

    result = compress_paused_time(samples, elapsed_time_s=2585, moving_time_s=3)

    assert [sample["t"] for sample in result] == [0, 1, 2, 3]


def test_stopped_samples_are_not_removed_without_a_recording_gap():
    samples = [{"t": second, "speed_mps": 0} for second in range(11)]

    result = compress_paused_time(samples, elapsed_time_s=10, moving_time_s=2)

    assert [sample["t"] for sample in result] == list(range(11))
