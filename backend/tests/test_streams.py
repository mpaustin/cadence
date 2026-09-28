from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import sys

from app.streams import _fit_samples, _sqlite_samples, average_metric


def test_fit_stream_supports_power_and_cadence_when_recorded(monkeypatch):
    start = datetime(2026, 9, 27, 12, tzinfo=timezone.utc)
    records = [
        SimpleNamespace(fields={"timestamp": start, "heart_rate": 140.0,
                                "power": 210, "cadence": 84, "speed": 36.0,
                                "altitude": 220, "temperature": 20}),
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
                          "altitude_m": 220.0, "temperature_c": 20.0}
    assert samples[1] == {"t": 1, "power": 0.0, "speed_mps": 0.0}
    assert average_metric(samples, "power") == 105
    assert average_metric(samples, "cadence") == 84


def test_sqlite_stream_converts_statute_units_and_omits_missing_metrics(tmp_path):
    import sqlite3

    path = tmp_path / "activities.db"
    with sqlite3.connect(path) as db:
        db.execute("create table activity_records (activity_id text, timestamp text, hr integer, speed real, cadence integer, altitude real, temperature real)")
        db.execute("insert into activity_records values (?, ?, ?, ?, ?, ?, ?)",
                   ("ride", "2026-09-27 07:00:01", 150, 20.0, None, 328.084, 68.0))
    samples = _sqlite_samples(path, "ride", datetime(2026, 9, 27, 7, tzinfo=timezone(timedelta(hours=-5))),
                              100, False, "America/Chicago")
    assert samples == [{"t": 1, "hr": 150.0, "speed_mps": 8.941,
                        "altitude_m": 100.0, "temperature_c": 20.0}]
    assert average_metric(samples, "cadence") is None
