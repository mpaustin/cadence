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
