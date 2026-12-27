"""Drive the proof app in a real Chromium: both bridge directions must work.

Runs the same main.py the device runs, on the runner's own loopback, then:
  1. waits for the page to show a tick Python pushed with no user action
  2. clicks the button and waits for Python's JSON reply
"""

import subprocess
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

PORT = 5000
URL = "http://127.0.0.1:%d/" % PORT


def wait_for_server(timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(URL, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def main():
    server = subprocess.Popen([sys.executable, "main.py"])
    try:
        if not wait_for_server():
            print("FAIL: the server never answered")
            return 1
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(URL)
            page.wait_for_function(
                "document.getElementById('ticks').textContent.includes('ticks=')",
                timeout=20000)
            pushed = page.inner_text("#ticks")
            print("PYTHON TO JAVASCRIPT PASS:", pushed)
            page.click("#ping")
            page.wait_for_function(
                "document.getElementById('reply').textContent.includes('python answered')",
                timeout=20000)
            reply = page.inner_text("#reply")
            print("JAVASCRIPT TO PYTHON PASS:", reply)
            browser.close()
        print("BRIDGE PASS")
        return 0
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == "__main__":
    sys.exit(main())
