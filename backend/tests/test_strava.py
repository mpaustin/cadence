from app.strava import heart_rate_zone_snapshot, normalize_streams


def test_normalize_streams_uses_cadence_sample_schema_and_derives_grade():
    samples = normalize_streams({
        "time": {"data": [0, 10, 20]},
        "distance": {"data": [0, 50, 100]},
        "heartrate": {"data": [120, 125, 130]},
        "watts": {"data": [100, 150, 200]},
        "altitude": {"data": [10, 12.5, 15]},
        "latlng": {"data": [[30.1, -97.1], [30.2, -97.2], [30.3, -97.3]]},
        "velocity_smooth": {"data": [5, 5, 5]},
    })

    assert samples[1]["t"] == 10
    assert samples[1]["hr"] == 125
    assert samples[1]["power"] == 150
    assert samples[1]["altitude_m"] == 12.5
    assert samples[1]["latitude"] == 30.2
    assert samples[1]["longitude"] == -97.2
    assert samples[1]["grade_pct"] == 5.0


def test_heart_rate_zone_snapshot_calculates_time_in_each_strava_band():
    snapshot = heart_rate_zone_snapshot(
        {"heart_rate": {"custom_zones": True, "zones": [
            {"min": 0, "max": 119}, {"min": 120, "max": 149},
            {"min": 150, "max": -1},
        ]}},
        [{"t": 0, "hr": 100}, {"t": 10, "hr": 130},
         {"t": 30, "hr": 160}, {"t": 60, "hr": 160}],
    )

    assert snapshot is not None
    assert snapshot["training_method"] == "STRAVA_CUSTOM"
    assert [zone["time_s"] for zone in snapshot["zones"]] == [10.0, 20.0, 30.0]
    assert snapshot["zones"][-1]["max_bpm"] is None
