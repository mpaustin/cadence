# Cadence

A private cycling log with a Python API, a React frontend, Supabase Auth and Postgres, and a local GarminDB ingestion worker.

<img width="1323" height="621" alt="image" src="https://github.com/user-attachments/assets/0e6eb1a0-b9d5-4fc6-b43b-53a3ee6097a1" />

<img width="1230" height="876" alt="image" src="https://github.com/user-attachments/assets/7e74c991-b07a-4111-82ca-5469a4aa9ca9" />

<img width="1240" height="361" alt="image" src="https://github.com/user-attachments/assets/da6088f1-a455-4713-9787-91f36525fdde" />

<img width="1250" height="606" alt="image" src="https://github.com/user-attachments/assets/34450707-c903-4a89-8871-1d9163ac7b6e" />


## Architecture

```text
Garmin device → Garmin Connect → GarminDB ─┐
Peloton → Strava OAuth/API ────────────────┼→ Supabase Postgres
                                           ↑
React + Vite → Supabase Auth → FastAPI (validates token) ─┘
```

The worker is assigned to one Supabase Auth user ID through `GARMIN_OWNER_USER_ID`. It reads the Garmin login from GarminDB's local config after GarminDB signs in. Only the server-side worker can write Garmin account bindings and workouts. Authenticated users can add or update their own FTP records through the API; Postgres row-level security keeps those records private. Browser and API reads use the user's Supabase token and row-level security. Garmin credentials stay on the machine running GarminDB.

GarminDB is an unofficial Garmin Connect integration. It polls; Garmin activities become available after the device syncs to Garmin Connect and the next worker run completes. Strava supplies cycling workouts that Garmin did not record, including Peloton rides posted to Strava. Cadence matches simultaneous Garmin and Strava records using start time, duration, and distance, preserving the richer Garmin workout instead of creating a duplicate. The **Refresh** button pulls Strava immediately and queues an on-demand Garmin pull. The local scheduled worker checks both services daily by default while the Mac is awake and signed in.

## Duplicate imports

Garmin imports also match existing Strava rides, so the import order does not
create a second workout. Linked imports preserve recorded power and merge
complementary samples on the established timeline. Ambiguous matches are kept
separate. After updating ingestion code, pull `main` on the Mac running GarminDB;
a Vercel deployment does not update the local worker. Explicitly reconciled
duplicate records and their snapshots are retained in `workout_deduplications`
for recovery. There is no database-wide automatic deletion job.

## Connect Strava

Create a Strava API application and set its callback domain to the deployed Cadence hostname. Add `STRAVA_CLIENT_ID` and `STRAVA_CLIENT_SECRET` to both `backend/.env` and the Vercel project. Apply the Supabase migrations and redeploy. A **Connect Strava** button then appears beside Refresh. Authorization imports recent cycling activities and stores their metric streams; later Refresh actions and local scheduled runs keep the account current. Peloton should continue posting directly to Strava.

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

Open http://localhost:5173. The frontend's Vite proxy forwards `/api` to FastAPI on port 8000. The Supabase migration and local environment files are already set up for the new project; `backend/.env` holds server keys and the root `.env` holds only public frontend values and the signup flag. Copy `.env.example` to `.env` when setting up another checkout. Never copy the service role key into the root `.env`.

## Signups

`VITE_SIGNUPS_ENABLED=false` in the root `.env` hides account creation in the app and sets `auth.enable_signup` in `supabase/config.toml`. Supabase also rejects direct signup requests when this setting is disabled. To change it, update that one env var, run `supabase config push` from the repository root to apply it to the linked project, and restart the Vite dev server (or rebuild the frontend). Existing users can still sign in. Keep this flag set to `false` while the app is private.

## Deploy to Vercel

The Vercel project builds the React app from `frontend/` and runs FastAPI from `api/index.py`. Browser and API requests share one origin. Set `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY`, `VITE_SIGNUPS_ENABLED`, `SUPABASE_URL`, and `SUPABASE_PUBLISHABLE_KEY` in Vercel. The hosted API uses each signed-in user's token and Supabase row-level security; it does not receive the service-role key. GarminDB and the scheduled sync continue running locally with the service-role key in `backend/.env`, writing workouts to the same hosted Supabase project consumed by the deployed app.

Production: https://cadence-five-rho.vercel.app

## Connect GarminDB

1. Sign in with the existing Supabase account. Copy the **account ID** from the Garmin status card.
2. Put that UUID in `GARMIN_OWNER_USER_ID` in `backend/.env`.
3. Install GarminDB into the backend environment: `.venv/bin/pip install -e '.[garmin]'`.
4. Copy [GarminDB's sample config](https://github.com/tcgoetz/GarminDB/blob/master/garmindb/GarminConnectConfig.json.example) to `~/.GarminDb/GarminConnectConfig.json`, fill in your Garmin login locally, and set its `settings.metric` value accurately. Keep that file private. Set `GARMIN_TIMEZONE` in `backend/.env` to the timezone your GarminDB activity times use.
5. From `backend`, run `.venv/bin/python -m app.sync` once. This downloads recent Garmin activities and copies their summaries and recorded metric samples to Supabase. For a full history, first run GarminDB's documented `garmindb_cli.py --all --download --import --analyze`, then `.venv/bin/python -m app.sync --skip-download`. Set `GARMIN_FIT_DIR` if GarminDB stores the original FIT files outside the default archive path.
6. From `backend`, run `.venv/bin/python -m app.install_schedule` to install or update the macOS LaunchAgent. **Existing installations must rerun this command after pulling the update.** The agent runs `app.sync --scheduled` every two minutes while the Mac is awake and signed in. An idle check reads one small queue response. Automatic imports run every 1,440 minutes by default. Shorter legacy values of `GARMIN_SYNC_INTERVAL_MINUTES` are treated as 1,440. Longer intervals are honored.

**Refresh** starts Strava immediately and queues Garmin for the next check. An
offline Mac picks it up once it resumes checking. A failed automatic import
waits an hour before retrying. Manual requests can still run during that wait.

The first import builds a local record of successful source hashes in
`~/.cadence/`. Later imports compare source summaries and samples before reading
or writing remote workout data. Garmin still reads local history and Strava
still checks its overlap window for corrections and late streams. Hosted Strava
requests cache hashes per account within a warm API instance. A cold instance
may need to merge again. Run `.venv/bin/python -m app.sync --full` to bypass
local hashes after restoring data or changing import rules.

Check `backend/logs/sync.log` for timestamped PostgREST request counts and
response body bytes per import. An unchanged repeat should report
`stream_requests=0`. Idle checks, browser requests, and hosted API calls are
outside those per-import totals. Use Supabase usage for billing comparisons.

The worker upserts on the Garmin activity ID, so rerunning it does not create duplicate workouts. It reads timestamped heart rate, power, speed, cadence, elevation, distance, temperature, and GPS coordinates from GarminDB's local FIT archive, falling back to SQLite records where needed. Recorded pause gaps are removed from the sample timeline using Garmin's elapsed and moving times; stopped periods that still contain samples remain visible. When Garmin does not record grade, the worker estimates it from altitude over a centered 100 m distance window. Workout summaries and available samples are stored in Supabase under the linked user account. Each workout also receives an insert-only snapshot of Garmin's heart-rate-zone boundaries and time-in-zone totals; later profile changes cannot alter earlier rides. The detail page stacks up to three selected metrics on a shared timeline, including an explicitly labeled estimated-power option when available. Dragging across the chart isolates a segment and recalculates its average and maximum values; measured power and cadence appear automatically when a ride includes them. FIT files remain in GarminDB's local archive.

Workouts with GPS coordinates show an interactive MapLibre route over an OpenFreeMap basemap with Mapterhorn hillshade and 3D terrain. The browser requests only the map and terrain tiles needed for the visible route area. Set `VITE_MAP_STYLE_URL` and `VITE_MAP_TERRAIN_URL` to use different compatible providers. If WebGL or either provider is unavailable, the detail page retains the local route drawing as a fallback.

## FTP history and estimated power

Use the **FTP** button on the workout list to save an FTP value with its effective date. Saving a new date preserves earlier values; saving an existing date corrects that record. A workout uses the latest FTP record whose effective date is on or before the workout's date in `GARMIN_TIMEZONE`.

For rides without recorded power, the detail page offers an **Estimated power** chart option when speed and grade are available and that ride has rider and bike weights under **Ride power settings**. A new workout snapshots the current default weights when it is imported. Editing a ride changes only that ride; the optional **Use these weights for future rides** checkbox also changes the default for later imports. Existing rides keep their saved weights. The estimate uses a road-load model: gravity on the grade, rolling resistance, still-air aerodynamic drag, and acceleration, adjusted for drivetrain loss. It smooths speed and calculated watts to reduce short GPS spikes. Wind, drafting, road surface, braking, and imperfect elevation data can still cause substantial error, so these are approximate values rather than power-meter readings. FTP is displayed as a reference for a ride but does not determine the estimated curve. Estimated samples are calculated for display and are not written to the workout's recorded power stream. A ride with any recorded power uses only its measured power samples.

The **Est. avg power** workout tile averages the available estimated power samples shown by the curve, including zero-watt samples. It is omitted when the ride has measured power or no usable estimated samples.
The workout list uses this same calculation in its **Avg power** column, marking calculated values with `*`; recorded power appears without that marker. Estimated **Power load** values also use `*`. The marker does not affect column alignment; hover over it to see “Estimated”.

The dashboard reads stored power load and average estimated power from workout
summaries. Database triggers refresh these derived values when streams, workout
dates, FTP history, or workout weight snapshots change, including writes from
Garmin and Strava. Future weight defaults keep the existing snapshot behavior.
The database FTP date selection uses `America/Chicago`, matching the deployed
API's `GARMIN_TIMEZONE`; keep these aligned if changing the app timezone.
`power_calculation_version = 1` marks a completed calculation, including a valid
null result. The dashboard uses stored summaries exclusively. Missing values
show a dash until backfilled. Opening an individual workout loads its samples.

After applying `20261028000000_stored_power_load.sql`, run
`backend/.venv/bin/python backend/scripts/backfill_power.py` with `SUPABASE_URL`
and a secret `SUPABASE_ACCESS_TOKEN` available. Each workout commits separately;
rerunning resumes missing rows. Use `--all` to recompute the full history.
The script changes only derived cache columns.

## Verify

```bash
cd backend
.venv/bin/pytest
cd ../frontend
npm run build
```

Run the browser calculation tests with `node --experimental-strip-types --test
frontend/tests/*.test.mjs` from the repository root. To compare the database
implementation with browser TypeScript fixtures and exercise recomputation using
isolated fixtures that are rolled back, run from `backend`:
`RUN_SUPABASE_POWER_TESTS=1 .venv/bin/pytest tests/test_stored_power.py` with a
secret `SUPABASE_ACCESS_TOKEN`. The baseline helper in
`frontend/tests/storedPowerBaseline.mjs` also accepts a private input snapshot and
output filename with `TZ=America/Chicago` for full-history and weekly audits.
Pass an after-backfill snapshot as the third argument to verify unchanged inputs,
exact stored-value parity, and the same 12 weekly totals. Snapshots contain private
workout data; keep them outside the repository.
With Python Playwright and Chromium installed, serve the built frontend and run
`python frontend/tests/storedPower.browser.py` to check cache hits, calculated nulls,
legacy rows without detail requests, FTP refresh, and mobile rows using isolated fixture responses.

Supabase project: https://supabase.com/dashboard/project/pooufandxpcgiafkvyij

## Sources

- [GarminDB usage and data model](https://github.com/tcgoetz/GarminDB)
- [GarminDB activity table](https://github.com/tcgoetz/GarminDB/blob/master/garmindb/garmindb/activities_db.py)
- [Garmin Connect Activity API](https://developer.garmin.com/gc-developer-program/activity-api/)
- [Strava API getting started](https://developers.strava.com/docs/getting-started/)

Heart rate zone preferences are stored per user in `heart_rate_zone_preferences`.
New workout zone snapshots from Garmin and Strava apply the configured Zone 2
minimum and end Zone 1 one bpm below it. Totals are recalculated from recorded
heart rate samples using the same 30-second gap cap as zone recovery. Without
heart rate samples, totals remain unknown until samples become available.
Existing snapshots retain their saved boundaries.
