"""Read-only session recovery checks against a built frontend.

CADENCE_TEST_URL=http://127.0.0.1:4173 python frontend/tests/sessionRecovery.browser.py
Requires Python Playwright and Chromium. No real credentials or API writes.
"""
import os
import time

from playwright.sync_api import expect, sync_playwright


ORIGIN = os.environ.get("CADENCE_TEST_URL", "http://127.0.0.1:4173")
SESSION_SETUP = """
const originalFetch = window.fetch.bind(window);
window.fetch = (input, options) => {
  const url = typeof input === 'string' ? input : input.url;
  if (url?.includes('pooufandxpcgiafkvyij.supabase.co/auth/v1/'))
    return new Promise(() => {});
  return originalFetch(input, options);
};
window.stallTestSession = () => {
  sessionStorage.setItem('test:stall-session','true');
  const exp = Math.floor(Date.now()/1000) + 45;
  const encode = value => btoa(JSON.stringify(value)).replaceAll('=','').replaceAll('+','-').replaceAll('/','_');
  const token = encode({alg:'HS256',typ:'JWT'}) + '.' + encode({exp,sub:'fixture'}) + '.fixture';
  localStorage.setItem('sb-pooufandxpcgiafkvyij-auth-token', JSON.stringify({
    access_token:token,refresh_token:'fixture',expires_at:exp,expires_in:45,
    token_type:'bearer',user:{id:'fixture',email:'fixture@example.test'}
  }));
};
if (sessionStorage.getItem('test:stall-session') === 'true') window.stallTestSession();
"""


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.environ.get("CHROMIUM_PATH", "/usr/bin/chromium"),
            args=["--no-sandbox"],
            proxy={"server": os.environ["HTTPS_PROXY"]}
            if ORIGIN.startswith("https://") and os.environ.get("HTTPS_PROXY")
            else None,
        )

        def open_context(stalled=False):
            context = browser.new_context()
            setup = SESSION_SETUP
            if stalled:
                setup += "window.stallTestSession();"
            context.add_init_script(setup)
            page = context.new_page()
            documents = []
            timings = {"requests": [], "responses": []}
            def record_navigation(request):
                if request.is_navigation_request():
                    documents.append(request.url)
                    timings["requests"].append(time.monotonic())
            page.on("request", record_navigation)
            page.on("response", lambda r: timings["responses"].append(time.monotonic()) if r.request.is_navigation_request() else None)
            # The fetch fixture holds refreshes open; abort any unexpected calls.
            page.route("https://*.supabase.co/**", lambda route: route.abort())
            return context, page, documents, timings

        # Healthy sessions (including signed-out visitors) must not reload.
        context, page, documents, timings = open_context()
        page.goto(ORIGIN)
        expect(page.get_by_role("button", name="Sign in", exact=True)).to_be_visible()
        page.wait_for_timeout(2300)
        assert len(documents) == 1, documents
        context.close()

        # A stalled refresh reloads promptly, then offers a bounded retry screen.
        context, page, documents, timings = open_context(stalled=True)
        page.goto(ORIGIN + "/?keep=1#anchor")
        page.wait_for_url("**_cadence_refresh=**", timeout=5000, wait_until="commit")
        # Measure reload initiation after receiving the initial document, not
        # CDN delivery or the replacement document's full load time.
        startup_delay = timings["requests"][1] - timings["responses"][0]
        assert startup_delay < 3.5, startup_delay
        assert "keep=1" in page.url and page.url.endswith("#anchor")
        expect(page.get_by_role("heading", name="Cadence couldn’t open")).to_be_visible(timeout=5000)
        page.wait_for_timeout(500)
        assert len(documents) == 2, documents
        context.close()

        # Returning to an already loaded desktop tab uses the same fast path.
        context, page, documents, timings = open_context()
        page.goto(ORIGIN)
        expect(page.get_by_role("button", name="Sign in", exact=True)).to_be_visible()
        started = time.monotonic()
        page.evaluate("""() => {
          window.stallTestSession();
          window.dispatchEvent(new Event('pageshow'));
          document.dispatchEvent(new Event('visibilitychange'));
        }""")
        page.wait_for_url("**_cadence_refresh=**", timeout=5000, wait_until="commit")
        resume_delay = timings["requests"][1] - started
        assert resume_delay < 3.5, resume_delay
        expect(page.get_by_role("heading", name="Cadence couldn’t open")).to_be_visible(timeout=5000)
        assert len(documents) == 2, documents
        # Clearing the URL marker cannot bypass the tab's cooldown.
        page.evaluate("""() => {
          history.replaceState(null,'','/');
          window.dispatchEvent(new Event('cadence:session-stalled'));
        }""")
        page.wait_for_timeout(500)
        assert len(documents) == 2, documents
        context.close()
        browser.close()
    print(f"Passed: healthy startup, stalled startup ({startup_delay:.2f}s) and resume ({resume_delay:.2f}s), query/hash preservation, no reload loop")


if __name__ == "__main__":
    main()
