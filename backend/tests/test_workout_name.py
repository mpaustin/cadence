from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app, authenticated_user
from app.settings import Settings
from app.supabase import SupabaseError, SupabaseGateway


WORKOUT_ID = "00000000-0000-0000-0000-000000000001"


def test_gateway_updates_only_name_fields_for_authenticated_owner(monkeypatch):
    gateway = SupabaseGateway(Settings(supabase_url="https://example.test", supabase_publishable_key="public"))

    def update(url, *, params, json, headers, **kwargs):
        assert params == {"id": f"eq.{WORKOUT_ID}", "user_id": "eq.owner", "select": "id,name"}
        assert json == {"name": "Evening ride", "custom_name": "Evening ride"}
        assert headers["Authorization"] == "Bearer user-token"
        return httpx.Response(200, json=[{"id": WORKOUT_ID, "name": "Evening ride"}], request=httpx.Request("PATCH", url))

    monkeypatch.setattr(httpx, "patch", update)
    assert gateway.rename_workout("user-token", "owner", WORKOUT_ID, "Evening ride")["name"] == "Evening ride"


@pytest.fixture
def client():
    app.dependency_overrides[authenticated_user] = lambda: ("token", "owner")
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.pop(authenticated_user, None)


def test_name_endpoint_trims_and_scopes_update(client):
    with patch.object(SupabaseGateway, "rename_workout", return_value={"id": WORKOUT_ID, "name": "New title"}) as rename:
        response = client.post(f"/api/workouts/{WORKOUT_ID}/name", json={"name": "  New title  "})
    assert response.status_code == 200
    assert response.json()["name"] == "New title"
    rename.assert_called_once_with("token", "owner", WORKOUT_ID, "New title")


@pytest.mark.parametrize("name", ["", "   ", "x" * 201, None, 123])
def test_name_endpoint_rejects_invalid_names(client, name):
    with patch.object(SupabaseGateway, "rename_workout") as rename:
        assert client.post(f"/api/workouts/{WORKOUT_ID}/name", json={"name": name}).status_code == 422
        rename.assert_not_called()


def test_name_endpoint_missing_or_other_users_workout(client):
    with patch.object(SupabaseGateway, "rename_workout", return_value=None):
        assert client.post(f"/api/workouts/{WORKOUT_ID}/name", json={"name": "New title"}).status_code == 404


def test_name_endpoint_reports_save_failure(client):
    with patch.object(SupabaseGateway, "rename_workout", side_effect=SupabaseError("Could not save workout name")):
        assert client.post(f"/api/workouts/{WORKOUT_ID}/name", json={"name": "New title"}).status_code == 503


def test_name_endpoint_requires_sign_in():
    with TestClient(app) as client:
        assert client.post(f"/api/workouts/{WORKOUT_ID}/name", json={"name": "New title"}).status_code == 401
