from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from .activity_matching import activities_match
from .heart_rate_zones import recover_zone_times
from .settings import Settings


class SupabaseError(RuntimeError):
    pass


def workout_local_date(started_at: str, timezone_name: str) -> date:
    timestamp = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
    return timestamp.astimezone(ZoneInfo(timezone_name)).date()


class SupabaseGateway:
    def __init__(self, settings: Settings, *, client: httpx.Client | None = None):
        self.http = client or httpx
        self.settings = settings
        self.base = settings.supabase_url.rstrip("/")
        self._garmin_stream_starts: dict[str, tuple[str, str]] = {}
        self._garmin_preserve_streams: set[str] = set()

    def _headers(self, token: str, *, count: bool = False, write: bool = False) -> dict[str, str]:
        headers = {"apikey": self.settings.supabase_publishable_key, "Authorization": f"Bearer {token}"}
        if count:
            headers["Prefer"] = "count=exact"
        if write:
            headers = {
                "apikey": self.settings.supabase_service_role_key,
                "Authorization": f"Bearer {self.settings.supabase_service_role_key}",
                "Prefer": "resolution=merge-duplicates,return=representation",
            }
        return headers

    def _user_write_headers(self, token: str, *, minimal: bool = False) -> dict[str, str]:
        headers = self._headers(token)
        headers["Prefer"] = "resolution=merge-duplicates,return=" + ("minimal" if minimal else "representation")
        return headers

    def user_id_for_token(self, token: str) -> str | None:
        try:
            response = self.http.get(f"{self.base}/auth/v1/user", headers=self._headers(token), timeout=10)
        except httpx.HTTPError as exc:
            raise SupabaseError("Supabase Auth is unavailable") from exc
        if response.status_code != 200:
            return None
        return response.json().get("id")

    def list_workouts(self, token: str, user_id: str, page: int, page_size: int = 20) -> tuple[list[dict[str, Any]], int]:
        params = {
            "select": "id,started_at,name,activity_type,distance_m,moving_time_s,elevation_gain_m,avg_heart_rate_bpm,avg_power_w,power_load,power_load_estimated,avg_estimated_power_w,power_calculation_version",
            "user_id": f"eq.{user_id}",
            "order": "started_at.desc",
            "limit": str(page_size),
            "offset": str((page - 1) * page_size),
        }
        try:
            response = self.http.get(f"{self.base}/rest/v1/workouts", params=params, headers=self._headers(token, count=True), timeout=15)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load workouts") from exc
        total = response.headers.get("content-range", "*/0").split("/")[-1]
        return response.json(), int(total) if total.isdigit() else 0

    def list_workouts_since(self, token: str, user_id: str,
                            started_at: str, limit: int = 200) -> list[dict[str, Any]]:
        params = {
            "select": "id,started_at,name,activity_type,distance_m,moving_time_s,elevation_gain_m,avg_heart_rate_bpm,avg_power_w,power_load,power_load_estimated,avg_estimated_power_w,power_calculation_version",
            "user_id": f"eq.{user_id}",
            "started_at": f"gte.{started_at}",
            "order": "started_at.desc",
            "limit": str(limit),
        }
        try:
            response = self.http.get(
                f"{self.base}/rest/v1/workouts", params=params,
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load weekly effort workouts") from exc
        return response.json()

    def list_ftp_records(self, token: str, user_id: str) -> list[dict[str, Any]]:
        try:
            response = self.http.get(
                f"{self.base}/rest/v1/ftp_records",
                params={"select": "effective_date,ftp_watts,recorded_at",
                        "user_id": f"eq.{user_id}", "order": "effective_date.desc"},
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load FTP history") from exc
        return response.json()

    def ftp_record_on(self, token: str, user_id: str, day: date) -> dict[str, Any] | None:
        try:
            response = self.http.get(
                f"{self.base}/rest/v1/ftp_records",
                params={"select": "effective_date,ftp_watts", "user_id": f"eq.{user_id}",
                        "effective_date": f"lte.{day.isoformat()}",
                        "order": "effective_date.desc", "limit": "1"},
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load workout FTP") from exc
        rows = response.json()
        return rows[0] if rows else None

    def upsert_ftp_record(self, token: str, user_id: str,
                          effective_date: date, ftp_watts: int) -> dict[str, Any]:
        headers = self._headers(token)
        headers["Prefer"] = "resolution=merge-duplicates,return=representation"
        try:
            response = self.http.post(
                f"{self.base}/rest/v1/ftp_records",
                params={"on_conflict": "user_id,effective_date"},
                json={"user_id": user_id, "effective_date": effective_date.isoformat(),
                      "ftp_watts": ftp_watts},
                headers=headers, timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not save FTP record") from exc
        return response.json()[0]

    def power_profile(self, token: str, user_id: str) -> dict[str, Any] | None:
        try:
            response = self.http.get(
                f"{self.base}/rest/v1/power_estimation_profiles",
                params={"select": "rider_weight_kg,bike_weight_kg,updated_at",
                        "user_id": f"eq.{user_id}", "limit": "1"},
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load power estimate settings") from exc
        rows = response.json()
        return rows[0] if rows else None

    def upsert_power_profile(self, token: str, user_id: str,
                             rider_weight_kg: float, bike_weight_kg: float) -> dict[str, Any]:
        headers = self._headers(token)
        headers["Prefer"] = "resolution=merge-duplicates,return=representation"
        try:
            response = self.http.post(
                f"{self.base}/rest/v1/power_estimation_profiles",
                params={"on_conflict": "user_id"},
                json={"user_id": user_id, "rider_weight_kg": rider_weight_kg,
                      "bike_weight_kg": bike_weight_kg,
                      "updated_at": datetime.now(timezone.utc).isoformat()},
                headers=headers, timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not save power estimate settings") from exc
        return response.json()[0]

    def power_settings_for_workout(self, token: str, user_id: str,
                                   workout_id: str) -> dict[str, Any] | None:
        try:
            response = self.http.get(
                f"{self.base}/rest/v1/workout_power_settings",
                params={"select": "rider_weight_kg,bike_weight_kg,updated_at",
                        "workout_id": f"eq.{workout_id}", "user_id": f"eq.{user_id}",
                        "limit": "1"},
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load workout power settings") from exc
        rows = response.json()
        return rows[0] if rows else None

    def save_workout_power_settings(self, token: str, workout_id: str,
                                    rider_weight_kg: float, bike_weight_kg: float,
                                    use_for_future: bool) -> dict[str, Any]:
        try:
            response = self.http.post(
                f"{self.base}/rest/v1/rpc/save_workout_power_settings",
                json={"p_workout_id": workout_id,
                      "p_rider_weight_kg": rider_weight_kg,
                      "p_bike_weight_kg": bike_weight_kg,
                      "p_use_for_future": use_for_future},
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not save workout power settings") from exc
        result = response.json()
        return result[0] if isinstance(result, list) else result

    def workout_detail(self, token: str, user_id: str, workout_id: str) -> dict[str, Any] | None:
        try:
            workout_response = self.http.get(
                f"{self.base}/rest/v1/workouts",
                params={
                    "select": "id,started_at,name,activity_type,distance_m,moving_time_s,elapsed_time_s,elevation_gain_m,avg_heart_rate_bpm,max_heart_rate_bpm,avg_power_w,avg_cadence_rpm,avg_speed_mps,calories",
                    "id": f"eq.{workout_id}", "user_id": f"eq.{user_id}", "limit": "1",
                },
                headers=self._headers(token), timeout=15,
            )
            workout_response.raise_for_status()
            workouts = workout_response.json()
            if not workouts:
                return None
            stream_response = self.http.get(
                f"{self.base}/rest/v1/workout_streams",
                params={"select": "samples", "workout_id": f"eq.{workout_id}",
                        "user_id": f"eq.{user_id}", "limit": "1"},
                headers=self._headers(token), timeout=30,
            )
            stream_response.raise_for_status()
            zones_response = self.http.get(
                f"{self.base}/rest/v1/workout_heart_rate_zones",
                params={"select": "training_method,sport,max_heart_rate_bpm,resting_heart_rate_bpm,lactate_threshold_heart_rate_bpm,zones,captured_at",
                        "workout_id": f"eq.{workout_id}", "user_id": f"eq.{user_id}",
                        "limit": "1"},
                headers=self._headers(token), timeout=15,
            )
            zones_response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load workout details") from exc
        streams = stream_response.json()
        heart_rate_zones = zones_response.json()
        workout = workouts[0]
        local_date = workout_local_date(workout["started_at"], self.settings.garmin_timezone)
        ftp = self.ftp_record_on(token, user_id, local_date)
        power_settings = self.power_settings_for_workout(token, user_id, workout_id)
        samples = streams[0]["samples"] if streams else []
        snapshot = recover_zone_times(heart_rate_zones[0] if heart_rate_zones else None, samples)
        return {"workout": workout, "samples": samples,
                "ftp": ftp, "power_settings": power_settings,
                "heart_rate_zones": snapshot}

    def connection_for_user(self, token: str, user_id: str) -> dict[str, Any] | None:
        try:
            response = self.http.get(
                f"{self.base}/rest/v1/garmin_accounts",
                params={"select": "garmin_login,last_synced_at", "user_id": f"eq.{user_id}", "limit": "1"},
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load Garmin connection") from exc
        rows = response.json()
        return rows[0] if rows else None

    def strava_account(self, token: str, user_id: str,
                       *, include_tokens: bool = False) -> dict[str, Any] | None:
        fields = "id,athlete_id,athlete_name,expires_at,last_synced_at"
        if include_tokens:
            fields += ",access_token,refresh_token"
        try:
            response = self.http.get(
                f"{self.base}/rest/v1/strava_accounts",
                params={"select": fields, "user_id": f"eq.{user_id}", "limit": "1"},
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load Strava connection") from exc
        rows = response.json()
        return rows[0] if rows else None

    def upsert_strava_account(self, token: str, user_id: str,
                              oauth: dict[str, Any]) -> dict[str, Any]:
        athlete = oauth.get("athlete") or {}
        athlete_name = " ".join(
            part for part in [athlete.get("firstname"), athlete.get("lastname")] if part
        ) or None
        payload = {
            "user_id": user_id,
            "athlete_id": athlete["id"],
            "athlete_name": athlete_name,
            "access_token": oauth["access_token"],
            "refresh_token": oauth["refresh_token"],
            "expires_at": datetime.fromtimestamp(oauth["expires_at"], timezone.utc).isoformat(),
        }
        try:
            response = self.http.post(
                f"{self.base}/rest/v1/strava_accounts",
                params={"on_conflict": "user_id"}, json=payload,
                headers=self._user_write_headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not save Strava connection") from exc
        return response.json()[0]

    def update_strava_tokens(self, token: str, account_id: str,
                             oauth: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "access_token": oauth["access_token"],
            "refresh_token": oauth["refresh_token"],
            "expires_at": datetime.fromtimestamp(oauth["expires_at"], timezone.utc).isoformat(),
        }
        try:
            response = self.http.patch(
                f"{self.base}/rest/v1/strava_accounts",
                params={"id": f"eq.{account_id}"}, json=payload,
                headers=self._user_write_headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not refresh Strava connection") from exc
        return response.json()[0]

    def strava_candidates(self, token: str, user_id: str) -> list[dict[str, Any]]:
        # A companion can start arbitrarily earlier than the ride. Paginate
        # candidates instead of limiting matching to starts within ten minutes.
        candidates = []
        try:
            offset = 0
            while True:
                response = self.http.get(
                    f"{self.base}/rest/v1/workouts",
                    params={
                        "select": "id,started_at,moving_time_s,elapsed_time_s,distance_m,garmin_activity_id,strava_activity_id",
                        "user_id": f"eq.{user_id}",
                        "order": "started_at.desc,id.asc",
                        "limit": "1000", "offset": str(offset),
                    },
                    headers=self._headers(token), timeout=15,
                )
                response.raise_for_status()
                batch = response.json()
                candidates.extend(batch)
                if len(batch) < 1000:
                    break
                offset += len(batch)
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not match Strava activity") from exc
        return candidates

    def upsert_strava_workout(self, token: str, user_id: str,
                              workout: dict[str, Any], *, require_match: bool = False,
                              candidates: list[dict[str, Any]] | None = None,
                              ) -> tuple[str | None, bool, bool]:
        if candidates is None:
            candidates = self.strava_candidates(token, user_id)
        # Always prefer identity over an overlapping, separate class.
        match = next((candidate for candidate in candidates
                      if candidate.get("strava_activity_id") == workout["strava_activity_id"]), None)
        if match is None:
            match = next((candidate for candidate in candidates
                          if activities_match(candidate, workout, self.settings.garmin_timezone)), None)
        if match is None and require_match:
            return None, False, False
        try:
            if match:
                if match.get("garmin_activity_id") and not match.get("strava_activity_id"):
                    link = {"strava_account_id": workout["strava_account_id"],
                            "strava_activity_id": workout["strava_activity_id"]}
                    response = self.http.patch(
                        f"{self.base}/rest/v1/workouts",
                        params={"id": f"eq.{match['id']}", "user_id": f"eq.{user_id}"},
                        json=link, headers=self._user_write_headers(token, minimal=True), timeout=15,
                    )
                    response.raise_for_status()
                    match.update(link)
                return match["id"], False, True
            response = self.http.post(
                f"{self.base}/rest/v1/workouts",
                params={"on_conflict": "strava_account_id,strava_activity_id", "select": "id"},
                json=workout, headers=self._user_write_headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not store Strava activity") from exc
        workout_id = response.json()[0]["id"]
        candidates.append({**workout, "id": workout_id})
        return workout_id, True, False

    def rename_workout(self, token: str, user_id: str, workout_id: str,
                       name: str) -> dict[str, Any] | None:
        headers = self._headers(token)
        headers["Prefer"] = "return=representation"
        try:
            response = self.http.patch(
                f"{self.base}/rest/v1/workouts",
                params={"id": f"eq.{workout_id}", "user_id": f"eq.{user_id}", "select": "id,name"},
                json={"name": name, "custom_name": name}, headers=headers, timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not save workout name") from exc
        rows = response.json()
        return rows[0] if rows else None

    def update_user_workout(self, token: str, user_id: str, workout_id: str,
                            values: dict[str, Any]) -> None:
        try:
            response = self.http.patch(
                f"{self.base}/rest/v1/workouts",
                params={"id": f"eq.{workout_id}", "user_id": f"eq.{user_id}"},
                json=values, headers=self._user_write_headers(token, minimal=True), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not merge overlapping Strava activities") from exc

    def upsert_user_stream(self, token: str, user_id: str,
                           workout_id: str, samples: list[dict[str, Any]]) -> None:
        try:
            response = self.http.post(
                f"{self.base}/rest/v1/workout_streams",
                params={"on_conflict": "workout_id"},
                json={"workout_id": workout_id, "user_id": user_id, "samples": samples},
                headers=self._user_write_headers(token, minimal=True), timeout=30,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not store Strava activity samples") from exc

    def insert_user_heart_rate_zone_snapshot(
        self, token: str, user_id: str, workout_id: str, snapshot: dict[str, Any],
    ) -> None:
        headers = self._user_write_headers(token)
        headers["Prefer"] = "resolution=ignore-duplicates,return=minimal"
        try:
            response = self.http.post(
                f"{self.base}/rest/v1/workout_heart_rate_zones",
                params={"on_conflict": "workout_id"},
                json={"workout_id": workout_id, "user_id": user_id, **snapshot},
                headers=headers, timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not store Strava heart-rate zones") from exc

    def mark_strava_synced(self, token: str, account_id: str) -> None:
        try:
            response = self.http.patch(
                f"{self.base}/rest/v1/strava_accounts",
                params={"id": f"eq.{account_id}"},
                json={"last_synced_at": datetime.now(timezone.utc).isoformat()},
                headers=self._user_write_headers(token, minimal=True), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not update Strava sync status") from exc

    def request_sync(self, token: str, user_id: str) -> dict[str, Any]:
        headers = self._headers(token)
        headers["Prefer"] = "return=representation"
        response = self.http.post(
            f"{self.base}/rest/v1/sync_requests",
            json={"user_id": user_id}, headers=headers, timeout=15,
        )
        if response.status_code == 409:
            active = self.active_sync_request(token, user_id)
            if active:
                return active
        try:
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not request a Garmin refresh") from exc
        return response.json()[0]

    def active_sync_request(self, token: str, user_id: str) -> dict[str, Any] | None:
        try:
            response = self.http.get(
                f"{self.base}/rest/v1/sync_requests",
                params={
                    "select": "id,status,requested_at,started_at,completed_at,workouts_processed,error",
                    "user_id": f"eq.{user_id}",
                    "status": "in.(pending,running)",
                    "order": "requested_at.desc",
                    "limit": "1",
                },
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load Garmin refresh status") from exc
        rows = response.json()
        return rows[0] if rows else None

    def sync_request(self, token: str, user_id: str, request_id: str) -> dict[str, Any] | None:
        try:
            response = self.http.get(
                f"{self.base}/rest/v1/sync_requests",
                params={
                    "select": "id,status,requested_at,started_at,completed_at,workouts_processed,error",
                    "id": f"eq.{request_id}", "user_id": f"eq.{user_id}", "limit": "1",
                },
                headers=self._headers(token), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not load Garmin refresh status") from exc
        rows = response.json()
        return rows[0] if rows else None

    def claim_pending_sync_request(self, user_id: str) -> dict[str, Any] | None:
        headers = self._headers("", write=True)
        try:
            # The unique active-request index bounds this to one small row.
            pending_response = self.http.get(
                f"{self.base}/rest/v1/sync_requests",
                params={"select": "id,status,started_at", "user_id": f"eq.{user_id}",
                        "status": "in.(pending,running)", "limit": "1"},
                headers=headers, timeout=15,
            )
            pending_response.raise_for_status()
            pending = pending_response.json()
            if not pending:
                return None
            request = pending[0]
            filters = {"id": f"eq.{request['id']}", "user_id": f"eq.{user_id}",
                       "status": f"eq.{request['status']}", "select": "id"}
            now = datetime.now(timezone.utc)
            if request["status"] == "running":
                started = datetime.fromisoformat(request["started_at"].replace("Z", "+00:00"))
                if started >= now - timedelta(hours=1):
                    return None
                # Only reclaim the stale lease we saw, never a newer worker's.
                filters["started_at"] = f"eq.{request['started_at']}"
            response = self.http.patch(
                f"{self.base}/rest/v1/sync_requests", params=filters,
                json={"status": "running", "started_at": now.isoformat()},
                headers=headers, timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not start the requested Garmin refresh") from exc
        rows = response.json()
        return rows[0] if rows else None

    def finish_sync_request(self, request_id: str, *, workouts_processed: int | None = None,
                            error: str | None = None) -> None:
        update = {
            "status": "failed" if error else "completed",
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "workouts_processed": workouts_processed,
            "error": error,
        }
        try:
            response = self.http.patch(
                f"{self.base}/rest/v1/sync_requests",
                params={"id": f"eq.{request_id}"}, json=update,
                headers=self._headers("", write=True), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not finish the requested Garmin refresh") from exc

    def upsert_account(self, user_id: str, garmin_login: str) -> str:
        try:
            existing = self.http.get(
                f"{self.base}/rest/v1/garmin_accounts",
                params={"select": "id,garmin_login", "user_id": f"eq.{user_id}", "limit": "1"},
                headers=self._headers("", write=True), timeout=15,
            )
            existing.raise_for_status()
            rows = existing.json()
            if rows:
                if rows[0]["garmin_login"] != garmin_login:
                    raise SupabaseError("This app user is already bound to a different Garmin login")
                return rows[0]["id"]
            response = self.http.post(
                f"{self.base}/rest/v1/garmin_accounts",
                params={"on_conflict": "user_id"},
                json={"user_id": user_id, "garmin_login": garmin_login},
                headers=self._headers("", write=True), timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not bind Garmin account") from exc
        return response.json()[0]["id"]

    def upsert_workouts(self, rows: list[dict[str, Any]]) -> dict[str, str]:
        """Match Garmin arriving after Strava as well as the reverse order."""
        ids = {}
        pending = []
        candidates: dict[str, list[dict[str, Any]]] = {}
        headers = self._headers("", write=True)
        for row in rows:
            user = row["user_id"]
            if user not in candidates:
                candidates[user] = []
                offset = 0
                while True:
                    response = self.http.get(
                        f"{self.base}/rest/v1/workouts",
                        params={"select": "*", "user_id": f"eq.{user}",
                                "order": "started_at.desc,id.asc", "limit": "1000", "offset": str(offset)},
                        headers=headers, timeout=30,
                    )
                    try:
                        response.raise_for_status()
                    except httpx.HTTPError as exc:
                        raise SupabaseError("Could not match Garmin activities") from exc
                    batch = response.json()
                    candidates[user].extend(batch)
                    if len(batch) < 1000:
                        break
                    offset += len(batch)
            match = next((w for w in candidates[user]
                          if w.get("garmin_account_id") == row["garmin_account_id"]
                          and w.get("garmin_activity_id") == row["garmin_activity_id"]), None)
            if match is None:
                matches = [w for w in candidates[user]
                           if w.get("strava_activity_id") and not w.get("garmin_activity_id")
                           and w.get("distance_m") and row.get("distance_m")
                           and activities_match(w, row, self.settings.garmin_timezone)]
                # Never choose arbitrarily between plausible separate rides.
                match = matches[0] if len(matches) == 1 else None
            if match is None:
                pending.append(row)
                continue
            # Preserve the established timeline and populated summaries. Stream
            # ingestion fills missing metrics without replacing recorded power.
            patch = {
                key: (match.get(key) if match.get("strava_activity_id") and match.get(key) is not None
                      else value if value is not None else match.get(key))
                for key, value in row.items()
            }
            patch["started_at"] = match["started_at"]
            patch.update(garmin_account_id=row["garmin_account_id"],
                         garmin_activity_id=row["garmin_activity_id"])
            self._garmin_stream_starts[match["id"]] = (row["started_at"], match["started_at"])
            if match.get("strava_activity_id"):
                self._garmin_preserve_streams.add(match["id"])
            try:
                response = self.http.patch(
                    f"{self.base}/rest/v1/workouts",
                    params={"id": f"eq.{match['id']}", "user_id": f"eq.{user}"},
                    json=patch, headers={**headers, "Prefer": "return=minimal"}, timeout=30,
                )
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise SupabaseError("Could not link Garmin activity") from exc
            ids[row["garmin_activity_id"]] = match["id"]
            match.update(patch)
        for start in range(0, len(pending), 100):
            try:
                response = self.http.post(
                    f"{self.base}/rest/v1/workouts",
                    params={"on_conflict": "garmin_account_id,garmin_activity_id",
                            "select": "id,garmin_activity_id"},
                    json=pending[start:start + 100],
                    headers=self._headers("", write=True), timeout=30,
                )
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise SupabaseError("Could not store workouts") from exc
            ids.update({row["garmin_activity_id"]: row["id"] for row in response.json()})
        return ids

    def upsert_streams(self, rows: list[dict[str, Any]]) -> None:
        # Local import avoids the Strava gateway/module import cycle.
        from .strava import merge_overlapping_samples

        for row in rows:
            headers = self._headers("", write=True)
            headers["Prefer"] = "resolution=merge-duplicates,return=minimal"
            try:
                samples = row["samples"]
                if row["workout_id"] in self._garmin_preserve_streams:
                    previous = self.http.get(
                        f"{self.base}/rest/v1/workout_streams",
                        params={"select": "samples", "workout_id": f"eq.{row['workout_id']}",
                                "user_id": f"eq.{row['user_id']}", "limit": "1"},
                        headers=headers, timeout=30,
                    )
                    previous.raise_for_status()
                    prior = previous.json()
                    source_start, canonical_start = self._garmin_stream_starts[row["workout_id"]]
                    samples = merge_overlapping_samples(
                        prior[0]["samples"] if prior else [], canonical_start,
                        samples, source_start,
                    )
                response = self.http.post(
                    f"{self.base}/rest/v1/workout_streams",
                    params={"on_conflict": "workout_id"}, json={**row, "samples": samples},
                    headers=headers, timeout=30,
                )
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise SupabaseError("Could not store workout samples") from exc

    def insert_heart_rate_zone_snapshots(self, rows: list[dict[str, Any]]) -> None:
        """Insert zone snapshots once; later syncs must preserve workout history."""
        for start in range(0, len(rows), 100):
            headers = self._headers("", write=True)
            headers["Prefer"] = "resolution=ignore-duplicates,return=minimal"
            try:
                response = self.http.post(
                    f"{self.base}/rest/v1/workout_heart_rate_zones",
                    params={"on_conflict": "workout_id"}, json=rows[start:start + 100],
                    headers=headers, timeout=30,
                )
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise SupabaseError("Could not store heart-rate-zone snapshots") from exc

    def mark_synced(self, account_id: str) -> None:
        from datetime import datetime, timezone

        try:
            response = self.http.patch(
                f"{self.base}/rest/v1/garmin_accounts",
                params={"id": f"eq.{account_id}"},
                json={"last_synced_at": datetime.now(timezone.utc).isoformat()},
                headers={**self._headers("", write=True), "Prefer": "return=minimal"}, timeout=15,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SupabaseError("Could not update sync status") from exc
