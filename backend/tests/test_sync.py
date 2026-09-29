import sqlite3

from app.sync import heart_rate_zone_snapshot, normalize, seconds


def test_time_and_unit_normalization():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        """select '123' as activity_id, 'Morning ride' as name,
                  'cycling' as sport, 'road_biking' as type,
                  '2026-09-27 08:30:00' as start_time,
                  10.0 as distance, '01:30:00' as moving_time,
                  '01:40:00' as elapsed_time, 100.0 as ascent,
                  145 as avg_hr, 172 as max_hr, 85 as avg_cadence,
                  12.0 as avg_speed, 620 as calories"""
    ).fetchone()
    result = normalize(row, metric=False, timezone_name="America/Chicago", user_id="user", account_id="account")
    assert result["distance_m"] == 16093.44
    assert result["elevation_gain_m"] == 30.48
    assert result["moving_time_s"] == 5400
    assert result["avg_speed_mps"] == 5.364
    assert result["max_heart_rate_bpm"] == 172
    assert result["avg_cadence_rpm"] == 85
    assert result["calories"] == 620
    assert result["started_at"] == "2026-09-27T08:30:00-05:00"
    assert seconds("00:00:00.500000") == 0


def test_heart_rate_zone_snapshot_prefers_sport_and_preserves_times():
    configurations = [
        {"trainingMethod": "HR_MAX", "sport": "DEFAULT", "zone1Floor": 90,
         "zone2Floor": 110, "zone3Floor": 130, "zone4Floor": 150,
         "zone5Floor": 170, "maxHeartRateUsed": 190},
        {"trainingMethod": "LTHR", "sport": "CYCLING", "zone1Floor": 100,
         "zone2Floor": 120, "zone3Floor": 140, "zone4Floor": 155,
         "zone5Floor": 170, "lactateThresholdHeartRateUsed": 165},
    ]
    result = heart_rate_zone_snapshot(
        configurations, [10.1234, 20, 30, 40, 50], "cycling",
    )
    assert result is not None
    assert result["sport"] == "CYCLING"
    assert result["zones"][0] == {
        "zone": 1, "min_bpm": 100, "max_bpm": 119, "time_s": 10.123,
    }
    assert result["zones"][4]["max_bpm"] is None
