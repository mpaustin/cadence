import httpx

from app.settings import Settings
from app.supabase import SupabaseGateway


def gateway():
    return SupabaseGateway(Settings(supabase_url="https://example.test", supabase_publishable_key="public", supabase_service_role_key="server"))


def response(method, url, rows):
    return httpx.Response(200, json=rows, request=httpx.Request(method, url))


def test_zwift_garmin_arriving_after_strava_links_richer_record(monkeypatch):
    g = gateway()
    incoming = dict(user_id="owner", garmin_account_id="ga", garmin_activity_id="25092263639",
                    started_at="2026-11-15T22:06:12Z", distance_m=38917.18,
                    elapsed_time_s=4237, moving_time_s=4133, avg_power_w=None, name="Zwift")
    existing = dict(incoming, id="canonical", garmin_account_id=None, garmin_activity_id=None,
                    strava_activity_id="21003389569", distance_m=38917.2, moving_time_s=4135, avg_power_w=202)
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: response("GET", url, [existing]))
    patches = []
    def patch(url, **kwargs):
        patches.append(kwargs)
        return response("PATCH", url, [existing])
    monkeypatch.setattr(httpx, "patch", patch)
    def unexpected_insert(*args, **kwargs):
        raise AssertionError("Must link, not insert")
    monkeypatch.setattr(httpx, "post", unexpected_insert)
    assert g.upsert_workouts([incoming]) == {"25092263639": "canonical"}
    assert patches[0]["json"]["avg_power_w"] == 202
    assert patches[0]["json"]["moving_time_s"] == 4135
    assert patches[0]["json"]["garmin_activity_id"] == "25092263639"
    assert patches[0]["params"]["user_id"] == "eq.owner"
    assert g.upsert_workouts([incoming]) == {"25092263639": "canonical"}
    assert len(patches) == 2


def test_garmin_distinct_ride_still_inserts(monkeypatch):
    g = gateway()
    row = dict(user_id="owner", garmin_account_id="ga", garmin_activity_id="new",
               started_at="2026-11-15T22:06:12Z", distance_m=39000, elapsed_time_s=4200)
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: response("GET", url, []))
    posted = []
    def post(url, **kwargs):
        posted.extend(kwargs["json"])
        return response("POST", url, [dict(id="new-id", garmin_activity_id="new")])
    monkeypatch.setattr(httpx, "post", post)
    assert g.upsert_workouts([row]) == {"new": "new-id"}
    assert posted == [row]


def test_garmin_only_resync_updates_valid_summaries(monkeypatch):
    g = gateway()
    row = dict(user_id="owner", garmin_account_id="ga", garmin_activity_id="same",
               started_at="2026-11-15T22:06:12Z", distance_m=39000, avg_power_w=205)
    existing = dict(row, id="canonical", avg_power_w=200)
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: response("GET", url, [existing]))
    def patch(url, **kwargs):
        assert kwargs["json"]["avg_power_w"] == 205
        return response("PATCH", url, [existing])
    monkeypatch.setattr(httpx, "patch", patch)
    assert g.upsert_workouts([row]) == {"same": "canonical"}


def test_stream_merge_preserves_recorded_power_and_adds_aligned_garmin_metrics(monkeypatch):
    g = gateway()
    g._garmin_stream_starts["canonical"] = ("2026-11-15T22:06:13Z", "2026-11-15T22:06:12Z")
    g._garmin_preserve_streams.add("canonical")
    prior = [dict(t=0, power=200, hr=140), dict(t=1, power=210, hr=141)]
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: response("GET", url, [dict(samples=prior)]))
    def post(url, **kwargs):
        assert kwargs["json"]["samples"] == [dict(t=0, power=200, hr=140), dict(t=1, power=210, hr=141, cadence=80)]
        return response("POST", url, [])
    monkeypatch.setattr(httpx, "post", post)
    g.upsert_streams([dict(workout_id="canonical", user_id="owner", samples=[dict(t=0,hr=130,cadence=80)])])


def test_empty_garmin_stream_does_not_erase_strava_recording(monkeypatch):
    g = gateway()
    g._garmin_preserve_streams.add("canonical")
    g._garmin_stream_starts["canonical"] = ("2026-11-15T22:06:12Z", "2026-11-15T22:06:12Z")
    prior = [dict(t=0, power=200), dict(t=1,power=210)]
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: response("GET", url, [dict(samples=prior)]))
    def post(url, **kwargs):
        assert kwargs["json"]["samples"] == prior
        return response("POST", url, [])
    monkeypatch.setattr(httpx, "post", post)
    g.upsert_streams([dict(workout_id="canonical", user_id="owner", samples=[])])
