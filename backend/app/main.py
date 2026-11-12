from datetime import date, datetime, timedelta
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from fastapi.middleware.cors import CORSMiddleware

from .settings import get_settings
from .strava import StravaError, authorization_url, exchange_code, sync_account
from .supabase import SupabaseError, SupabaseGateway

app = FastAPI(title="Cycling Assistant API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])


def authenticated_user(authorization: Annotated[str | None, Header()] = None) -> tuple[str, str]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Sign in required")
    token = authorization[7:]
    try:
        user_id = SupabaseGateway(get_settings()).user_id_for_token(token)
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not user_id:
        raise HTTPException(status_code=401, detail="Session expired")
    return token, user_id


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/me")
def me(auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict[str, str]:
    return {"user_id": auth[1]}


class FtpRecordInput(BaseModel):
    effective_date: date
    ftp_watts: int = Field(ge=1, le=2000)


class PowerProfileInput(BaseModel):
    rider_weight_kg: float = Field(ge=20, le=300)
    bike_weight_kg: float = Field(ge=3, le=80)


class WorkoutPowerSettingsInput(PowerProfileInput):
    use_for_future: bool = False


class StravaConnectInput(BaseModel):
    code: str = Field(min_length=1, max_length=500)


class WorkoutNameInput(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


@app.post("/api/workouts/{workout_id}/name")
def rename_workout(
    workout_id: UUID,
    value: WorkoutNameInput,
    auth: Annotated[tuple[str, str], Depends(authenticated_user)],
) -> dict:
    token, user_id = auth
    try:
        saved = SupabaseGateway(get_settings()).rename_workout(token, user_id, str(workout_id), value.name)
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if saved is None:
        raise HTTPException(status_code=404, detail="Workout not found")
    return saved


@app.post("/api/workouts/{workout_id}/power-settings")
def save_workout_power_settings(
    workout_id: UUID,
    settings: WorkoutPowerSettingsInput,
    auth: Annotated[tuple[str, str], Depends(authenticated_user)],
) -> dict:
    token, _ = auth
    try:
        return SupabaseGateway(get_settings()).save_workout_power_settings(
            token, str(workout_id), settings.rider_weight_kg,
            settings.bike_weight_kg, settings.use_for_future,
        )
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/power-profile")
def power_profile(auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict | None:
    token, user_id = auth
    try:
        return SupabaseGateway(get_settings()).power_profile(token, user_id)
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/power-profile")
def save_power_profile(profile: PowerProfileInput, auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict:
    token, user_id = auth
    try:
        return SupabaseGateway(get_settings()).upsert_power_profile(
            token, user_id, profile.rider_weight_kg, profile.bike_weight_kg
        )
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/ftp")
def ftp_records(auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict:
    token, user_id = auth
    try:
        records = SupabaseGateway(get_settings()).list_ftp_records(token, user_id)
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"items": records}


@app.post("/api/ftp")
def save_ftp_record(record: FtpRecordInput, auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict:
    token, user_id = auth
    try:
        return SupabaseGateway(get_settings()).upsert_ftp_record(
            token, user_id, record.effective_date, record.ftp_watts
        )
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/workouts")
def workouts(auth: Annotated[tuple[str, str], Depends(authenticated_user)], page: Annotated[int, Query(ge=1, le=10000)] = 1) -> dict:
    token, user_id = auth
    try:
        rows, total = SupabaseGateway(get_settings()).list_workouts(token, user_id, page)
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"items": rows, "total": total, "page": page, "page_size": 20}


@app.get("/api/weekly-effort-source")
def weekly_effort_source(
    auth: Annotated[tuple[str, str], Depends(authenticated_user)],
    weeks: Annotated[int, Query(ge=1, le=52)] = 12,
) -> dict:
    token, user_id = auth
    settings = get_settings()
    now = datetime.now(ZoneInfo(settings.garmin_timezone))
    current_week = (now - timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0,
    )
    started_at = current_week - timedelta(weeks=weeks - 1)
    try:
        rows = SupabaseGateway(settings).list_workouts_since(
            token, user_id, started_at.isoformat()
        )
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"items": rows, "weeks": weeks, "started_at": started_at.isoformat()}


@app.get("/api/workouts/{workout_id}")
def workout_detail(workout_id: UUID, auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict:
    token, user_id = auth
    try:
        detail = SupabaseGateway(get_settings()).workout_detail(token, user_id, str(workout_id))
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if detail is None:
        raise HTTPException(status_code=404, detail="Workout not found")
    return detail


@app.get("/api/garmin-connection")
def garmin_connection(auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict:
    token, user_id = auth
    try:
        account = SupabaseGateway(get_settings()).connection_for_user(token, user_id)
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"connected": bool(account), "account": account}


@app.get("/api/strava-connection")
def strava_connection(auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict:
    token, user_id = auth
    try:
        account = SupabaseGateway(get_settings()).strava_account(token, user_id)
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"connected": bool(account), "account": account}


@app.get("/api/strava/authorize-url")
def strava_authorize_url(
    redirect_uri: Annotated[str, Query(min_length=1, max_length=1000)],
    state: Annotated[str, Query(min_length=16, max_length=200)],
    auth: Annotated[tuple[str, str], Depends(authenticated_user)],
) -> dict[str, str]:
    del auth
    try:
        return {"url": authorization_url(get_settings(), redirect_uri, state)}
    except StravaError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/strava/connect")
def connect_strava(
    request: StravaConnectInput,
    auth: Annotated[tuple[str, str], Depends(authenticated_user)],
) -> dict:
    token, user_id = auth
    settings = get_settings()
    gateway = SupabaseGateway(settings)
    try:
        oauth = exchange_code(settings, request.code)
        gateway.upsert_strava_account(token, user_id, oauth)
        imported = sync_account(settings, gateway, token, user_id)
        account = gateway.strava_account(token, user_id)
    except (StravaError, SupabaseError, KeyError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"connected": True, "account": account, "workouts_processed": imported}


@app.post("/api/strava/sync")
def sync_strava(auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict:
    token, user_id = auth
    settings = get_settings()
    try:
        imported = sync_account(settings, SupabaseGateway(settings), token, user_id)
    except (StravaError, SupabaseError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"workouts_processed": imported}


@app.post("/api/sync-requests")
def request_garmin_sync(auth: Annotated[tuple[str, str], Depends(authenticated_user)]) -> dict:
    token, user_id = auth
    try:
        return SupabaseGateway(get_settings()).request_sync(token, user_id)
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/sync-requests/{request_id}")
def garmin_sync_status(
    request_id: UUID,
    auth: Annotated[tuple[str, str], Depends(authenticated_user)],
) -> dict:
    token, user_id = auth
    try:
        request = SupabaseGateway(get_settings()).sync_request(
            token, user_id, str(request_id)
        )
    except SupabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if request is None:
        raise HTTPException(status_code=404, detail="Refresh request not found")
    return request
