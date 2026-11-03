from app.strava import (
    activity_richness,
    actual_average_power,
    heart_rate_zone_snapshot,
    merge_overlapping_samples,
    merged_workout_patch,
    normalize_streams,
    stream_richness,
)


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


def test_merge_overlapping_samples_aligns_complementary_streams_by_start_time():
    merged = merge_overlapping_samples(
        [{"t": 0, "power": 180}, {"t": 1, "power": 190}, {"t": 2, "power": 200}],
        "2026-10-22T22:52:02Z",
        [{"t": 54, "hr": 120}, {"t": 55, "hr": 125}, {"t": 56, "hr": 130}],
        "2026-10-22T22:51:08Z",
        2,
    )

    assert merged == [
        {"t": 0, "power": 180, "hr": 120},
        {"t": 1, "power": 190, "hr": 125},
        {"t": 2, "power": 200, "hr": 130},
    ]


def test_merged_workout_patch_keeps_rich_ride_and_adds_heart_rate():
    patch = merged_workout_patch(
        {"name": "45 min Power Zone", "started_at": "2026-10-22T22:52:02Z",
         "distance_m": 25000, "moving_time_s": 2700, "avg_power_w": 204,
         "avg_cadence_rpm": 92, "avg_speed_mps": 9.4},
        {"name": "Peloton", "started_at": "2026-10-22T22:51:08Z",
         "distance_m": 0, "moving_time_s": 3031, "avg_heart_rate_bpm": 130,
         "max_heart_rate_bpm": 162},
        [{"t": 0, "power": 180, "hr": 120}, {"t": 1, "power": 200, "hr": 140}],
    )

    assert patch["name"] == "45 min Power Zone"
    assert patch["moving_time_s"] == 2700
    assert patch["avg_power_w"] == 204
    assert patch["avg_heart_rate_bpm"] == 130
    assert patch["max_heart_rate_bpm"] == 140


def test_activity_richness_prefers_peloton_class_data_over_hr_companion():
    rich = {"name": "45 min Power Zone", "distance": 25000,
            "average_watts": 204, "device_watts": True,
            "average_cadence": 92, "average_speed": 9.4}
    companion = {"name": "Peloton", "distance": 0, "average_heartrate": 130}

    assert activity_richness(rich) > activity_richness(companion)


def test_actual_average_power_rejects_strava_estimate_without_power_stream():
    assert actual_average_power(
        {"average_watts": 186.5, "device_watts": False}, []
    ) is None


def test_actual_average_power_accepts_device_or_stream_power():
    assert actual_average_power(
        {"average_watts": 204.1, "device_watts": True}, []
    ) == 204
    assert actual_average_power(
        {"average_watts": 999, "device_watts": False}, [180, 200]
    ) == 190


def test_stream_richness_prefers_full_ride_stream():
    garmin = [{"t": 0, "hr": 130, "latitude": 30, "longitude": -97,
               "altitude_m": 200, "temperature_c": 25, "speed_mps": 8}]
    strava = [{"t": 0, "hr": 130, "latitude": 30, "longitude": -97,
               "altitude_m": 200, "speed_mps": 8}]

    assert stream_richness(garmin) > stream_richness(strava)


def test_hr_companion_is_clipped_and_summary_uses_only_test_window():
    ride = {"name": "FTP test", "started_at": "2026-11-03T00:00:01Z",
            "distance_m": 13383, "moving_time_s": 1200,
            "elapsed_time_s": 1200, "avg_power_w": 303}
    hr = {"started_at": "2026-11-02T23:59:00Z", "distance_m": 0,
          "elapsed_time_s": 1471, "avg_heart_rate_bpm": 151,
          "max_heart_rate_bpm": 190}
    primary = [{"t": 0, "power": 300}, {"t": 600, "power": 303},
               {"t": 1200, "power": 310}]
    merged = merge_overlapping_samples(primary, ride["started_at"], [
        {"t": 0, "hr": 90}, {"t": 60, "hr": 100},
        {"t": 61, "hr": 140}, {"t": 661, "hr": 160},
        {"t": 1261, "hr": 168}, {"t": 1262, "hr": 190},
        {"t": 1471, "hr": 110},
    ], hr["started_at"], 1200)
    assert [sample["hr"] for sample in merged] == [140, 160, 168]
    assert [sample["power"] for sample in merged] == [300, 303, 310]
    patch = merged_workout_patch(ride, hr, merged, ride)
    assert patch["elapsed_time_s"] == 1200
    assert patch["avg_power_w"] == 303
    assert patch["avg_heart_rate_bpm"] == 156
    assert patch["max_heart_rate_bpm"] == 168
    # A later sync of the Peloton's original samples must retain merged HR.
    assert merge_overlapping_samples(merged, ride["started_at"], primary,
                                     ride["started_at"], 1200) == merged
