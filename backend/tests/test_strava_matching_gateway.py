import httpx

from app.settings import Settings
from app.supabase import SupabaseGateway


def test_matching_paginates_and_prefers_identity_over_overlap(monkeypatch):
    gateway = SupabaseGateway(Settings(supabase_url="https://example.test",
                                       supabase_publishable_key="test"))
    workout = {"strava_activity_id": "peloton", "started_at": "2026-11-03T00:00:01Z",
               "distance_m": 13000, "elapsed_time_s": 1200}
    companion = {"id": "hr", "strava_activity_id": "companion",
                 "started_at": "2026-11-02T23:59:00Z", "distance_m": 0,
                 "elapsed_time_s": 1471}
    exact = {**workout, "id": "test"}
    calls = []

    def get(url, params, **kwargs):
        calls.append(params)
        data = [companion] * 1000 if params["offset"] == "0" else [exact]
        return httpx.Response(200, json=data, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    assert gateway.upsert_strava_workout("token", "user", workout) == ("test", False, True)
    assert [call["offset"] for call in calls] == ["0", "1000"]
    assert all(call["user_id"] == "eq.user" for call in calls)


def test_unmatched_hr_only_workout_is_not_inserted(monkeypatch):
    gateway = SupabaseGateway(Settings(supabase_url="https://example.test",
                                       supabase_publishable_key="test"))
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: httpx.Response(
        200, json=[], request=httpx.Request("GET", url)))
    assert gateway.upsert_strava_workout(
        "token", "user", {"strava_activity_id": "hr"}, require_match=True,
    ) == (None, False, False)
