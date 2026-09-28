from datetime import date

from app.supabase import workout_local_date


def test_ftp_lookup_uses_workout_local_date():
    assert workout_local_date("2026-09-22T02:00:00+00:00", "America/Chicago") == date(2026, 9, 21)
    assert workout_local_date("2026-09-22T14:00:00+00:00", "America/Chicago") == date(2026, 9, 22)
