"""The real page against the real server in Chromium, both directions."""
import importlib.util
import shutil
import threading
import unittest

from tests.support import YT_FORMATS, TempHomeTest
from nazel import server
from nazel.engine import Engine
from nazel.formats import build_rows
from nazel.state import State

HAVE_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None
CHROMIUM_EXECUTABLE = None
HAVE_CHROMIUM = False
if HAVE_PLAYWRIGHT:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as _pw:
            bundled = __import__("pathlib").Path(_pw.chromium.executable_path)
            system = shutil.which("chromium") or shutil.which("chromium-browser")
            CHROMIUM_EXECUTABLE = str(bundled) if bundled.is_file() else system
            HAVE_CHROMIUM = bool(CHROMIUM_EXECUTABLE)
    except Exception:
        HAVE_CHROMIUM = False
GO = "#video .nz-row:nth-child(1) .go"


@unittest.skipUnless(HAVE_PLAYWRIGHT and HAVE_CHROMIUM, "Playwright Chromium is not installed")
class BridgeTest(TempHomeTest):
    def test_page(self):
        from playwright.sync_api import sync_playwright

        state = State()
        state.update(rows=build_rows(YT_FORMATS, True), url="https://example.com/w",
                     status="العنوان: تجربة", progress=42)
        engine = Engine(state)
        tapped, got = [], threading.Event()
        engine.download = lambda row_id: (tapped.append(row_id), got.set()) and True
        running = server.start(engine, "t" * 32, port=0)
        self.addCleanup(running.server_close)
        self.addCleanup(running.shutdown)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=CHROMIUM_EXECUTABLE, args=["--no-proxy-server", "--proxy-bypass-list=*"])
            page = browser.new_page(viewport={"width": 850, "height": 400})
            errors, polls = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("request", lambda r: "/api/wait" in r.url and polls.append(r.url))
            try:
                page.goto(running.boot_url())
            except Exception as error:
                if "ERR_BLOCKED_BY_ADMINISTRATOR" in str(error):
                    self.skipTest("system Chromium policy blocks the loopback test server")
                raise
            page.wait_for_function("document.querySelectorAll('#video .nz-row').length === 2")
            self.assertEqual(page.inner_text("#count-audio"), "1")
            self.assertIn("تجربة", page.inner_text("#status"))
            self.assertEqual(page.evaluate("document.documentElement.dir"), "rtl")
            page.evaluate("document.fonts.ready.then(() => true)")
            self.assertTrue(page.evaluate("document.fonts.check('16px NotoKufiArabic')"))
            # Finding, 2.5.0: ui/index.html ships no #bar and no #progress-number, so the
            # top progress bar cannot be asserted here; app.js only fills it behind a
            # null guard. This flips to a failure the moment he puts the element back.
            self.assertIsNone(page.evaluate("document.getElementById('bar')"),
                              "#bar is back in the page: restore the width assertion")

            # Landscape uses a two-column app layout; the controls and lists separate.
            controls = page.locator("#screen-download > .nz-surface").first.bounding_box()
            formats = page.locator("#formats-area").bounding_box()
            self.assertNotEqual(round(controls["x"]), round(formats["x"]))
            self.assertFalse(page.locator("#cookie-text").is_visible())
            page.click('[data-screen="settings"]')
            self.assertTrue(page.locator("#cookie-text").is_visible())
            page.go_back()
            self.assertTrue(page.locator("#screen-download").is_visible())

            # A focused URL is selected as a whole for immediate replacement.
            page.locator("#url").focus()
            self.assertEqual(page.locator("#url").evaluate("e => e.selectionStart"), 0)
            self.assertEqual(page.locator("#url").evaluate("e => e.selectionEnd"), len("https://example.com/w"))

            # regression: the page never remembered the version and polled nonstop
            before = len(polls)
            page.wait_for_timeout(1500)
            self.assertLessEqual(len(polls) - before, 1)

            # Rows update in place while they are on screen.
            node = page.query_selector(GO)
            state.set_row("137", state="active", percent=37)
            page.wait_for_function("document.querySelector('%s').textContent === '37%%'" % GO)
            self.assertTrue(node.evaluate("n => n.isConnected"), "row was rebuilt")
            state.set_row("137", state="done", percent=100)
            page.wait_for_function("document.querySelector('%s').textContent === 'تم'" % GO)
            state.set_row("137", state="idle", percent=0)
            page.wait_for_function("document.querySelector('%s').textContent !== 'تم'" % GO)

            page.click(GO)
            self.assertTrue(got.wait(5))
            self.assertEqual(tapped, ["137"])

            # An accepted download hands off to the Downloads screen: the page
            # clears the url and both format lists instead of keeping the row.
            page.wait_for_function(
                "document.querySelector('#screen-downloads').classList.contains('active')")
            self.assertEqual(page.locator("#url").input_value(), "")
            self.assertEqual(page.evaluate("document.querySelectorAll('#video .nz-row').length"), 0)
            self.assertEqual(page.evaluate("document.querySelectorAll('#audio .nz-row').length"), 0)
            self.assertEqual(errors, [])
            browser.close()


if __name__ == "__main__":
    unittest.main()
