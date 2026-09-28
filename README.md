# Cadence

A private cycling log with a Python API, a React frontend, Supabase Auth and Postgres, and a local GarminDB ingestion worker.

## Architecture

```text
Garmin device → Garmin Connect → GarminDB (local scheduled pull)
                                   ↓
                            GarminDB SQLite
                                   ↓
                         Python sync worker → Supabase Postgres
                                                      ↑
React + Vite → Supabase Auth → FastAPI (validates token) ─┘
```

The worker is assigned to one Supabase Auth user ID through `GARMIN_OWNER_USER_ID`. It reads the Garmin login from GarminDB's local config after GarminDB signs in. Only the server-side worker can write account bindings and workouts. Browser and API reads use the user's Supabase token and Postgres row-level security. Garmin credentials stay on the machine running GarminDB.

GarminDB is an unofficial Garmin Connect integration. It polls; Garmin activities become available after the device syncs to Garmin Connect and the next worker run completes. The official Garmin Activity API has push support, but its developer program currently requires approval and is aimed at business use. Strava is an optional later adapter if a Strava subscription and API app are available.

## Run the app

Requires Python 3.12+ and Node 22.12+. This machine's frontend is set up with Node 24.19 (`frontend/.nvmrc`).

```bash
cd backend
python3.13 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/uvicorn app.main:app --reload --port 8000
```

In a second terminal:

```bash
cd frontend
nvm use
npm install
npm run dev
```

Open http://localhost:5173. The frontend's Vite proxy forwards `/api` to FastAPI on port 8000. The Supabase migration and local environment files are already set up for the new project; `backend/.env` holds server keys and `frontend/.env.local` holds only public values. Never copy the service role key into the frontend.

## Connect GarminDB

1. Create your account in the app and confirm the email. Copy the **account ID** from the Garmin status card.
2. Put that UUID in `GARMIN_OWNER_USER_ID` in `backend/.env`.
3. Install GarminDB into the backend environment: `.venv/bin/pip install -e '.[garmin]'`.
4. Copy [GarminDB's sample config](https://github.com/tcgoetz/GarminDB/blob/master/garmindb/GarminConnectConfig.json.example) to `~/.GarminDb/GarminConnectConfig.json`, fill in your Garmin login locally, and set its `settings.metric` value accurately. Keep that file private. Set `GARMIN_TIMEZONE` in `backend/.env` to the timezone your GarminDB activity times use.
5. From `backend`, run `.venv/bin/python -m app.sync` once. This downloads recent Garmin activities and copies their summaries and recorded metric samples to Supabase. For a full history, first run GarminDB's documented `garmindb_cli.py --all --download --import --analyze`, then `.venv/bin/python -m app.sync --skip-download`. Set `GARMIN_FIT_DIR` if GarminDB stores the original FIT files outside the default archive path.
6. After a successful manual sync, set `GARMIN_SYNC_INTERVAL_HOURS` in `backend/.env` (12 by default), then run `.venv/bin/python -m app.install_schedule` to install or update a macOS LaunchAgent. It checks at that interval while you are logged in. See `backend/logs/` for output.

The worker upserts on the Garmin activity ID, so rerunning it does not create duplicate workouts. It reads timestamped heart rate, power, speed, cadence, elevation, distance, and temperature from GarminDB's local FIT archive, falling back to SQLite records where needed. When Garmin does not record grade, the worker estimates it from altitude over a centered 100 m distance window. Workout summaries and available samples are stored in Supabase under the linked user account. The detail page overlays selected metrics on one timeline and shows only metrics recorded on that workout; power and cadence will appear automatically when a future ride includes them. FIT files remain in GarminDB's local archive.

## Verify

```bash
cd backend
.venv/bin/pytest
cd ../frontend
npm run build
```

Supabase project: https://supabase.com/dashboard/project/pooufandxpcgiafkvyij

## Sources

- [GarminDB usage and data model](https://github.com/tcgoetz/GarminDB)
- [GarminDB activity table](https://github.com/tcgoetz/GarminDB/blob/master/garmindb/garmindb/activities_db.py)
- [Garmin Connect Activity API](https://developer.garmin.com/gc-developer-program/activity-api/)
- [Strava API getting started](https://developers.strava.com/docs/getting-started/)
