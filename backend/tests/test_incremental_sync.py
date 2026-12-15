import json
import plistlib
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from app import install_schedule, strava, sync
from app.settings import Settings
from app.supabase import SupabaseGateway
from app.sync_state import WorkerState


def test_installer_updates_existing_agent_to_poll_only_when_idle(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(install_schedule, "__file__", str(tmp_path / "app/install_schedule.py"))
    monkeypatch.setattr(install_schedule, "get_settings", lambda: settings)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    launchctl = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(install_schedule.subprocess, "run", launchctl)
    (tmp_path / ".env").touch()
    install_schedule.main()
    path = tmp_path / "Library/LaunchAgents/com.cadence.garmin-sync.plist"
    agent = plistlib.loads(path.read_bytes())
    assert agent["StartInterval"] == 120
    assert agent["ProgramArguments"][1:] == ["-m", "app.sync", "--scheduled"]
    assert [call.args[0][1] for call in launchctl.call_args_list] == ["print", "bootout", "bootstrap"]


@pytest.fixture
def settings(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"credentials": {"user": "fixture@example.test"}}))
    return Settings(_env_file=None, supabase_url="https://example.test",
                    supabase_publishable_key="public", supabase_service_role_key="server",
                    garmin_owner_user_id="owner", garmin_config_path=str(config),
                    garmin_fit_dir=str(tmp_path), garmin_sync_interval_minutes=5,
                    strava_client_id="client", strava_client_secret="secret")


def test_garmin_only_changes_after_successful_import(settings, tmp_path, monkeypatch):
    rows = [dict(activity_id=str(i), name="Ride", start_time="2026-12-09 12:00:00",
                 sport="cycling", distance=10, ascent=0, moving_time="00:15:00",
                 elapsed_time="00:15:00", avg_hr=140, max_hr=160, avg_cadence=85,
                 avg_speed=40, calories=200) for i in range(2)]
    samples = {"0": [{"t": 0, "power": 200}], "1": [{"t": 0, "power": 220}]}
    monkeypatch.setattr(sync, "read_activities", lambda path: rows)
    monkeypatch.setattr(sync, "read_samples", lambda **kw: samples[kw["activity_id"]])
    monkeypatch.setattr(sync, "fetch_heart_rate_zones", lambda settings: [])
    gateway = Mock()
    gateway.upsert_account.return_value = "account"
    gateway.upsert_workouts.return_value = {"0": "first", "1": "second"}
    state = WorkerState(tmp_path, settings.supabase_url, "owner")

    def run():
        return sync.sync(settings, skip_download=True, gateway=gateway, checkpoints=state.garmin)

    assert run() == 2
    state.save()
    state = WorkerState(tmp_path, settings.supabase_url, "owner")
    assert not WorkerState(tmp_path, settings.supabase_url, "other").garmin
    assert run() == 0
    gateway.upsert_workouts.assert_called_with([])
    gateway.upsert_streams.assert_called_with([])
    samples["0"][0]["hr"] = 145
    gateway.upsert_streams.side_effect = RuntimeError("write failed")
    with pytest.raises(RuntimeError):
        run()
    gateway.upsert_streams.side_effect = None
    assert run() == 1
    assert [r["workout_id"] for r in gateway.upsert_streams.call_args.args[0]] == ["first"]
    assert run() == 0
    samples["1"] = []
    assert run() == 0


def test_strava_rechecks_changed_samples_only(settings, monkeypatch):
    gateway = Mock()
    gateway.strava_account.return_value = dict(id="account", access_token="token",
                                               expires_at="2099-01-01T00:00:00Z")
    gateway.strava_candidates.return_value = []
    gateway.upsert_strava_workout.side_effect = lambda token, user, row, **kw: (
        row["strava_activity_id"], True, False)
    activities = [dict(id=i, type="Ride", start_date="2026-12-09T12:00:00Z") for i in (1, 2)]
    streams = {i: {"time": {"data": [0]}, "watts": {"data": [200]}} for i in (1, 2)}

    def get(url, **kwargs):
        if url.endswith("/zones"):
            data = {}
        elif url.endswith("/activities"):
            data = activities
        else:
            data = streams[int(url.split("/")[-2])]
        return httpx.Response(200, json=data, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    cache = {}

    def run():
        return strava.sync_account(settings, gateway, "token", "owner", checkpoints=cache)

    assert run() == 2
    gateway.strava_candidates.assert_called_once()
    gateway.reset_mock()
    assert run() == 0
    gateway.strava_candidates.assert_not_called()
    gateway.workout_detail.assert_not_called()
    gateway.upsert_user_stream.assert_not_called()
    streams[1]["heartrate"] = {"data": [140]}
    assert run() == 1
    gateway.upsert_user_stream.assert_called_once_with(
        "token", "owner", "1", [{"t": 0.0, "hr": 140, "power": 200}])
    assert run() == 0


def test_stream_upsert_does_not_echo_samples(settings):
    def respond(request):
        assert request.headers["prefer"] == "resolution=merge-duplicates,return=minimal"
        assert request.headers["authorization"] == "Bearer token"
        return httpx.Response(204)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        SupabaseGateway(settings, client=client).upsert_user_stream("token", "owner", "id", [{"t": 1}])


def test_queue_poll_is_one_small_read_and_reclaims_only_stale_requests(settings):
    active = []
    calls = []

    def respond(request):
        calls.append(request.method)
        params = request.url.params
        assert params["user_id"] == "eq.owner"
        if request.method == "GET":
            assert params["select"] == "id,status,started_at"
            return httpx.Response(200, json=active)
        assert params["status"] == "eq.running"
        assert params["started_at"] == "eq.2026-01-01T00:00:00Z"
        return httpx.Response(200, json=[{"id": "id"}])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        gateway = SupabaseGateway(settings, client=client)
        assert gateway.claim_pending_sync_request("owner") is None
        active.append(dict(id="id", status="running", started_at=datetime.now(timezone.utc).isoformat()))
        assert gateway.claim_pending_sync_request("owner") is None
        active[0]["started_at"] = "2026-01-01T00:00:00Z"
        assert gateway.claim_pending_sync_request("owner") == {"id": "id"}
        assert calls == ["GET", "GET", "GET", "PATCH"]


def test_legacy_interval_cannot_trigger_frequent_imports_and_refresh_bypasses_wait(
        settings, tmp_path, monkeypatch):
    state = WorkerState(tmp_path, settings.supabase_url, "owner")
    state.last_scheduled = time.time() - 3601
    gateway = Mock()
    gateway.claim_pending_sync_request.return_value = None
    garmin = Mock(return_value=2)
    linked = Mock(return_value=1)
    monkeypatch.setattr(sync, "sync", garmin)
    monkeypatch.setattr(sync, "sync_strava_account", linked)

    def tick():
        return sync.run_worker(settings, gateway, state, scheduled=True)

    assert tick() is None
    garmin.assert_not_called()
    gateway.claim_pending_sync_request.return_value = {"id": "request"}
    assert tick() == 2
    gateway.finish_sync_request.assert_called_once_with("request", workouts_processed=2)
    linked.assert_not_called()
    gateway.claim_pending_sync_request.return_value = None
    state.last_scheduled -= 86400
    assert tick() == 3
    linked.assert_called_once()
    state = WorkerState(tmp_path, settings.supabase_url, "owner")
    assert tick() is None
    assert garmin.call_count == 2
    state.last_scheduled -= 86400
    garmin.side_effect = RuntimeError("provider down")
    with pytest.raises(RuntimeError):
        tick()
    assert tick() is None
