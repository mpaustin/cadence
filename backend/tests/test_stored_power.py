"""Opt-in parity against the actual Postgres calculation, using browser TS.

Run with RUN_SUPABASE_POWER_TESTS=1 and SUPABASE_ACCESS_TOKEN. No existing
workouts/settings are modified. Mutation tests create isolated rows and roll back.
"""
import json
import os
from pathlib import Path
import subprocess

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_SUPABASE_POWER_TESTS") != "1",
    reason="requires explicit integration-test opt-in and Supabase management token",
)


def query(sql):
    response = httpx.post(
        "https://api.supabase.com/v1/projects/pooufandxpcgiafkvyij/database/query",
        headers={"Authorization": f"Bearer {os.environ['SUPABASE_ACCESS_TOKEN']}"},
        json={"query": sql}, timeout=180,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_sql_matches_browser_fixtures():
    weights = {"rider_weight_kg": 93, "bike_weight_kg": 11.8}
    measured = [{"t": t, "power": 244} for t in range(3600)]
    road = [{"t": t, "speed_mps": (t % 18) / 2, "grade_pct": (t % 13) - 6} for t in range(180)]
    fixtures = [
        ([], weights, 244, None),
        ([{"t": 0, "power": 244}], weights, 244, None),
        (measured, weights, 244, 244),
        (road, weights, 244, None),
        (road, None, 244, None),
        (road, weights, None, None),
        (road, weights, 0, None),
        (road, {"rider_weight_kg": -1, "bike_weight_kg": 10}, 244, None),
        ([{"t": 0, "power": 0}, {"t": 1, "speed_mps": 9, "grade_pct": 5}], weights, 244, None),
        ([{"t": 0}, {"t": 1, "power": -1}, {"t": 2, "power": 300}], weights, 244, None),
        ([{"t": 0, "power": 100}, {"t": 100, "power": 200}], weights, 244, None),
        ([{"t": 0, "power": 100}, {"t": 0}, {"t": -1}, {"t": 1, "power": 300}, {"t": 32}, {"t": 33}], weights, 244, None),
        ([{"t": 0, "speed_mps": 0}, {"t": 1, "speed_mps": 0}], weights, 244, None),
        ([{"t": t, "speed_mps": 8} for t in range(10)], weights, 244, None),
        ([{"t": t, "speed_mps": 8, "grade_pct": 31} for t in range(10)], weights, 244, None),
        ([{"t": t, "estimated_power_w": t % 3 * 100} for t in range(31)], weights, 244, None),
        ([{"t": t * 10, "speed_mps": t, "grade_pct": -5} for t in range(12)], weights, 244, None),
        (road, weights, 244, 100),
        ([{"t": 0, "power": "NaN", "speed_mps": 8, "grade_pct": 0}, {"t": 1, "power": "100", "speed_mps": 8, "grade_pct": 0}], weights, 244, None),
        ([{"t": t, "speed_mps": "NaN", "grade_pct": 0} for t in range(5)], weights, 244, None),
    ]
    script = """import {browserPower} from './frontend/tests/storedPowerBaseline.mjs';
let input='';for await(const chunk of process.stdin)input+=chunk;
console.log(JSON.stringify(JSON.parse(input).map(args=>browserPower(...args))));"""
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--input-type=module", "-e", script],
        input=json.dumps(fixtures), text=True, capture_output=True, cwd=ROOT, check=True,
    )
    expected = json.loads(result.stdout)
    values = []
    for index, (samples, settings, ftp, summary) in enumerate(fixtures):
        args = ["$samples$" + json.dumps(samples) + "$samples$::jsonb"]
        args.extend("null" if v is None else str(v) for v in (
            ftp, settings["rider_weight_kg"] if settings else None,
            settings["bike_weight_kg"] if settings else None, summary,
        ))
        values.append(f"({index}, public.calculate_stored_power({','.join(args)}))")
    actual = query("select * from (values " + ",".join(values) + ") v(i,result) order by i")
    assert [r["result"] for r in actual] == expected


def test_all_mutation_paths_recompute_without_changing_snapshots():
    sql = (ROOT / "backend/tests/stored_power_mutations.sql").read_text()
    assert query(sql) == [{"result": "recomputation checks passed"}]


def test_list_and_weekly_endpoints_return_database_cache():
    from fastapi.testclient import TestClient
    from app.main import app, authenticated_user
    from app.settings import get_settings

    user = query("select user_id from public.workouts order by started_at desc limit 1")[0]["user_id"]
    settings = get_settings()
    # Exercise both real endpoint/query paths. Auth itself is overridden locally;
    # the service token stays server-side and is never placed in a browser.
    app.dependency_overrides[authenticated_user] = lambda: (settings.supabase_service_role_key, user)
    try:
        with TestClient(app) as client:
            listed = client.get("/api/workouts?page=1")
            weekly = client.get("/api/weekly-effort-source?weeks=12")
        assert listed.status_code == weekly.status_code == 200
        assert listed.json()["page_size"] == 20
        assert len(listed.json()["items"]) <= 20
        expected = {r["id"]: r for r in query("""select id,power_load,power_load_estimated,
            avg_estimated_power_w,power_calculation_version from public.workouts""")}
        for response in (listed, weekly):
            for row in response.json()["items"]:
                assert {k: row[k] for k in expected[row["id"]]} == expected[row["id"]]
                assert row["power_calculation_version"] == 1
    finally:
        app.dependency_overrides.pop(authenticated_user, None)
