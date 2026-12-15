"""Dashboard regression using fixture API responses; never mutates Supabase.

Build/serve the frontend, then run with Python + Playwright installed:
CADENCE_TEST_URL=http://127.0.0.1:4173 python frontend/tests/storedPower.browser.py
"""
import base64
from datetime import datetime, timezone
import json
import os
import re
import time
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright


def main():
    origin = os.environ.get("CADENCE_TEST_URL", "http://127.0.0.1:4173")
    now = datetime.now(timezone.utc).isoformat()
    base = dict(started_at=now, activity_type="cycling", distance_m=1000,
                moving_time_s=120, elevation_gain_m=10, avg_heart_rate_bpm=None,
                avg_power_w=None, power_calculation_version=1,
                avg_estimated_power_w=None, power_load_estimated=False)
    rows = [
        dict(base, id="cached", name="Stored estimate", power_load=40.2,
             power_load_estimated=True, avg_estimated_power_w=180),
        dict(base, id="null", name="Calculated null", power_load=None),
        dict(base, id="legacy", name="Measured ride", power_load=0.1),
    ]
    state = {"legacy": False, "details": [], "posts": 0, "sync": []}

    def respond(route):
        path = urlparse(route.request.url).path
        if path == "/api/workouts":
            items = [dict(r) for r in rows]
            if state["legacy"]:
                items[2].update(power_calculation_version=None, power_load=None)
            payload = dict(items=items, total=3, page=1, page_size=20)
        elif path == "/api/weekly-effort-source":
            items = [dict(r) for r in rows]
            if state["legacy"]:
                items[2].update(power_calculation_version=None, power_load=None)
            payload = dict(items=items, weeks=12, started_at=now)
        elif path.startswith("/api/workouts/"):
            state["details"].append(path)
            payload = dict(samples=[], power_settings=None, ftp=None)
        elif path == "/api/ftp":
            if route.request.method == "POST":
                state["posts"] += 1
                rows[0]["power_load"] = 50.2
                state["legacy"] = False
                payload = dict(effective_date=now[:10], ftp_watts=250)
            else:
                payload = dict(items=[])
        elif path in ("/api/garmin-connection", "/api/strava-connection"):
            payload = dict(connected=True, account={})
        elif path == "/api/strava/sync":
            state["sync"].append("strava")
            payload = dict(workouts_processed=0)
        elif path == "/api/sync-requests":
            state["sync"].append("queue")
            payload = dict(id="request", status="pending", error=None)
        elif path == "/api/sync-requests/request":
            state["sync"].append("poll")
            rows[0]["power_load"] = 55.2
            payload = dict(id="request", status="completed", error=None)
        elif path == "/api/me":
            payload = dict(user_id="00000000-0000-0000-0000-000000000001")
        else:
            raise AssertionError(f"Unexpected API request: {path}")
        route.fulfill(json=payload)

    expiry = int(time.time()) + 3600
    encode = lambda obj: base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    # Fixture token is accepted only by mocked endpoints; never sent to Supabase.
    token = encode(dict(alg="HS256", typ="JWT")) + "." + encode(dict(exp=expiry, sub="fixture")) + ".fixture"
    session = dict(access_token=token, refresh_token="fixture", expires_at=expiry,
                   expires_in=3600, token_type="bearer", user=dict(id="fixture", email="fixture@example.test"))
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH", "/usr/bin/chromium"), args=["--no-sandbox"])
        context = browser.new_context(timezone_id="America/Chicago")
        context.add_init_script("localStorage.setItem('sb-pooufandxpcgiafkvyij-auth-token'," + json.dumps(json.dumps(session)) + ");")
        page = context.new_page()
        page.route("**/api/**", respond)
        page.route("https://*.supabase.co/**", lambda route: route.abort())
        page.goto(origin)
        current = page.locator(".weekly-effort-node").last
        expect(current).to_have_attribute("aria-label", re.compile(r"40\.3% power load"))
        expect(page.locator(".workout-row").first).to_contain_text("180 W")
        assert state["details"] == []
        page.reload()
        expect(current).to_have_attribute("aria-label", re.compile(r"40\.3% power load"))
        assert state["details"] == [], "Reload fetched cached streams"
        state["legacy"] = True
        page.reload()
        expect(current).to_have_attribute("aria-label", re.compile(r"40\.2% power load"))
        assert state["details"] == []
        page.locator(".ftp-trigger").click()
        page.get_by_label("FTP (watts)").fill("250")
        page.get_by_role("button", name="Save FTP").click()
        expect(current).to_have_attribute("aria-label", re.compile(r"50\.3% power load"))
        assert state["posts"] == 1
        assert state["details"] == [], "FTP save fetched cached streams"
        refresh = page.locator(".sync-trigger")
        refresh.click()
        expect(refresh).to_be_disabled()
        expect(current).to_have_attribute("aria-label", re.compile(r"55\.3% power load"), timeout=15000)
        assert state["sync"] == ["strava", "queue", "poll"]
        assert state["details"] == [], "Refresh fetched workout streams"
        # Mobile table still renders all rows with its existing layout.
        page.set_viewport_size(dict(width=390, height=844))
        expect(page.locator(".workout-row")).to_have_count(3)
        browser.close()
    print("Passed: stored/null caches, reload, legacy rows, FTP, manual sync, mobile rows")


if __name__ == "__main__":
    main()
