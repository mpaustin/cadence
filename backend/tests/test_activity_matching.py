from app.activity_matching import activities_match


def test_matches_parallel_recordings_using_elapsed_and_moving_time():
    strava = {
        "started_at": "2026-09-24T22:36:28Z", "distance_m": 27216.6,
        "moving_time_s": 3593, "elapsed_time_s": 3979,
    }
    garmin = {
        "started_at": "2026-09-24T22:36:28Z", "distance_m": 27216.56,
        "moving_time_s": 3979, "elapsed_time_s": 3979,
    }

    assert activities_match(strava, garmin, "America/Chicago")


def test_matches_overlapping_hr_companion_without_distance():
    peloton = {
        "started_at": "2026-10-22T22:52:02Z", "distance_m": 25532.5,
        "moving_time_s": 2700, "elapsed_time_s": 2700,
    }
    heart_rate = {
        "started_at": "2026-10-22T22:51:08Z", "distance_m": 0,
        "moving_time_s": 3031, "elapsed_time_s": 3031,
    }

    assert activities_match(peloton, heart_rate, "America/Chicago")


def test_does_not_match_similar_rides_at_different_times():
    morning = {
        "started_at": "2026-10-22T13:00:00Z", "distance_m": 16000,
        "moving_time_s": 2700, "elapsed_time_s": 2800,
    }
    evening = {**morning, "started_at": "2026-10-22T23:00:00Z"}

    assert not activities_match(morning, evening, "America/Chicago")


def test_matches_ftp_companion_with_extra_time_at_both_ends():
    test = {"started_at": "2026-11-03T00:00:01Z", "distance_m": 13383.8,
            "moving_time_s": 1200, "elapsed_time_s": 1200}
    hr = {"started_at": "2026-11-02T23:59:00Z", "distance_m": 0,
          "moving_time_s": 1471, "elapsed_time_s": 1471}
    assert activities_match(test, hr, "America/Chicago")
    assert activities_match(hr, test, "America/Chicago")


def test_matches_partial_companion_across_midnight_and_large_start_offset():
    ride = {"started_at": "2026-11-03T00:30:00Z", "distance_m": 10000,
            "elapsed_time_s": 1200}
    hr = {"started_at": "2026-11-02T23:30:00Z", "distance_m": 0,
          "elapsed_time_s": 3900}
    assert activities_match(ride, hr, "UTC")


def test_does_not_match_nonoverlapping_or_touching_companion():
    ride = {"started_at": "2026-11-03T00:00:00Z", "distance_m": 10000,
            "elapsed_time_s": 1200}
    hr = {"started_at": "2026-11-02T23:50:00Z", "distance_m": 0,
          "elapsed_time_s": 600}
    assert not activities_match(ride, hr, "America/Chicago")
    assert not activities_match(ride, {**hr, "elapsed_time_s": 599}, "America/Chicago")


def test_normal_rides_still_require_similar_durations_and_distances():
    ride = {"started_at": "2026-11-03T00:00:00Z", "distance_m": 10000,
            "elapsed_time_s": 1200}
    assert not activities_match(ride, {**ride, "elapsed_time_s": 1471}, "UTC")
    assert not activities_match(ride, {**ride, "distance_m": 20000}, "UTC")
