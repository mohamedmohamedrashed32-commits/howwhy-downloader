"""Build the first-frame shell from the real UI, so the window is the app.

The activity shows this file before Python exists. It is the app's own markup
and styles, with the script replaced by a short booting state: the first screen
is interactive-looking immediately and tells the user the engine is coming up
instead of showing a different splash screen.

Run from the repository root:  python tools/make_boot.py
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
TARGET = ROOT / "assets" / "boot.html"

BOOTING = """<script>
(function () {
  'use strict';
  var status = document.getElementById('status');
  var dot = document.getElementById('status-dot');
  if (status) { status.textContent = 'بنجهّز التطبيق...'; }
  if (dot) { dot.className = 'nz-sdot'; }
  var scan = document.getElementById('scan');
  if (scan) { scan.disabled = true; scan.classList.add('working'); }
  var url = document.getElementById('url');
  if (url) { url.setAttribute('placeholder', 'بنجهّز التطبيق...'); }
})();
</script>"""


def build():
    page = (UI / "index.html").read_text(encoding="utf-8")
    css = (UI / "app.css").read_text(encoding="utf-8")
    page = re.sub(r'<link rel="stylesheet" href="/app\.css">',
                  "<style>\n%s\n</style>" % css, page)
    page = re.sub(r'<script src="/app\.js"></script>', BOOTING, page)
    page = page.replace('<meta name="viewport"',
                        '<meta name="nazel-shell" content="1">\n<meta name="viewport"', 1)
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(page, encoding="utf-8")
    return TARGET


if __name__ == "__main__":
    path = build()
    print("wrote %s (%d bytes)" % (path, path.stat().st_size))
    sys.exit(0)
