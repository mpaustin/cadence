from copy import deepcopy

from app.heart_rate_zones import recover_zone_times


def test_recovers_empty_snapshot_after_complementary_hr_stream_arrives():
    snapshot = {"training_method": "STRAVA_CUSTOM", "captured_at": "2026-11-02", "zones": [
        {"zone": 1, "min_bpm": 0, "max_bpm": 129, "time_s": 0},
        {"zone": 2, "min_bpm": 129, "max_bpm": None, "time_s": 0},
    ]}
    original = deepcopy(snapshot)
    result = recover_zone_times(snapshot, [
        {"t": 0, "hr": 120}, {"t": 10, "hr": 129},
        {"t": 20, "hr": 140}, {"t": 40, "hr": 140},
    ])
    assert [zone["time_s"] for zone in result["zones"]] == [20, 20]
    assert result["captured_at"] == snapshot["captured_at"]
    assert snapshot == original


def test_preserves_existing_totals_and_does_not_invent_zone_boundaries():
    snapshot = {"zones": [{"min_bpm": 100, "max_bpm": None, "time_s": 10}]}
    assert recover_zone_times(snapshot, []) is snapshot
    assert recover_zone_times(None, [{"t": 0, "hr": 120}]) is None


def test_missing_hr_and_long_recording_gaps_do_not_inflate_totals():
    snapshot = {"zones": [{"min_bpm": 100, "max_bpm": None, "time_s": 0}]}
    result = recover_zone_times(snapshot, [
        {"t": 0}, {"t": 10, "hr": 120}, {"t": 110, "hr": 120},
    ])
    assert result["zones"][0]["time_s"] == 30
