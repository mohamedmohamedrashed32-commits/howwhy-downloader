"""Desktop checks for the quality list and the yt-dlp format selection."""
import functools, http.server, os, socketserver, sys, tempfile, threading
from pathlib import Path

sys.path.insert(0, os.environ.get("APP_DIR", str(Path(__file__).resolve().parents[1])))

import main  # noqa: E402

YT = [
    {"format_id": "137", "ext": "mp4", "vcodec": "avc1.640028", "acodec": "none",
     "height": 1080, "filesize": 50_000_000},
    {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2",
     "abr": 129, "filesize": 4_000_000},
    {"format_id": "18", "ext": "mp4", "vcodec": "avc1.42001E", "acodec": "mp4a.40.2",
     "height": 360, "filesize": 9_000_000},
    {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus",
     "abr": 140, "filesize": 3_500_000},
    {"format_id": "313", "ext": "webm", "vcodec": "vp9", "acodec": "none",
     "height": 2160, "filesize": 90_000_000},
    {"format_id": "drm1", "ext": "mp4", "vcodec": "avc1.4d401f", "acodec": "none",
     "height": 720, "has_drm": True, "filesize": 20_000_000},
    {"format_id": "233", "ext": "mp4", "vcodec": "none", "acodec": "none"},
]

failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else " " + str(detail)))
    if not condition:
        failures.append(name)


rows = main.build_rows(YT, False)
ids = [r["id"] for r in rows]
check("v1-style list hides split video", ids == ["18", "140", "251"], ids)
check("v1-style list has no merge rows", all(r["kind"] != "merge" for r in rows))
check("progressive video labelled with sound", rows[0]["short"].endswith("مع صوت"), rows[0])

rows = main.build_rows(YT, True)
by_id = {r["id"]: r for r in rows}
check("android list offers 1080p split video", "137" in by_id, list(by_id))
check("1080p row is a merge row", by_id.get("137", {}).get("kind") == "merge")
check("1080p row pairs the m4a track", by_id.get("137", {}).get("audio_id") == "140")
check("1080p row adds both sizes", by_id.get("137", {}).get("size") == 54_000_000,
      by_id.get("137", {}).get("size"))
check("1080p label says merge", "دمج" in by_id["137"]["short"], by_id["137"]["short"])
check("vp9 split video still hidden", "313" not in by_id)
check("drm format hidden", "drm1" not in by_id)
check("empty format hidden", "233" not in by_id)
check("audio rows kept on android", {"140", "251"} <= set(by_id))

no_aac = [f for f in YT if f["format_id"] != "140"]
rows = main.build_rows(no_aac, True)
check("no aac audio means no split video", [r["id"] for r in rows] == ["18", "251"],
      [r["id"] for r in rows])

h264_only = [{"format_id": "299", "ext": "mp4", "vcodec": "h264", "acodec": "none",
              "height": 1080, "filesize": 10},
             {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "aac",
              "abr": 128, "filesize": 5}]
check("h264 alias accepted", main.build_rows(h264_only, True)[0]["kind"] == "merge")

full = main.build_rows(YT, True)
video_rows = [r for r in full if r["kind"] in ("video", "merge")]
check("every video row carries audio",
      all((r["kind"] == "merge" and r["audio_id"]) or r["kind"] == "video" for r in video_rows),
      [(r["id"], r["kind"], r["audio_id"]) for r in video_rows])
check("no video row is a silent stream",
      all(("مع صوت" in r["short"]) or ("دمج" in r["short"]) for r in video_rows),
      [r["short"] for r in video_rows])
check("rows carry a size when the site gives one",
      all(r["size"] > 0 for r in full if r["id"] in ("137", "18", "140", "251")),
      [(r["id"], r["size"]) for r in full])

# ---- yt-dlp format selection and file naming ----
work = Path(tempfile.mkdtemp())
(work / "v.mp4").write_bytes(os.urandom(700_000))
(work / "a.m4a").write_bytes(os.urandom(200_000))
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(work))
srv = socketserver.TCPServer(("127.0.0.1", 0), handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % srv.server_address[1]

import yt_dlp  # noqa: E402

main.app_files_dir = lambda: work
captured = {}
real_download = yt_dlp.YoutubeDL.download


def fake_download(self, urls):
    captured["format"] = self.params.get("format")
    fmt = next(self.format_selector({"formats": [
        {"format_id": "137", "url": base + "/v.mp4", "ext": "mp4",
         "vcodec": "avc1.640028", "acodec": "none"},
        {"format_id": "140", "url": base + "/a.m4a", "ext": "m4a",
         "vcodec": "none", "acodec": "mp4a.40.2"},
    ]}))
    captured["picked"] = fmt["format_id"]
    tmpl = self.params["outtmpl"]
    tmpl = tmpl.get("default") if isinstance(tmpl, dict) else tmpl
    out = Path(tmpl.replace("%(title).70s", "Test").replace("%(id)s", "tst")
               .replace("%(ext)s", fmt["ext"]))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"x" * 10)
    return 0


yt_dlp.YoutubeDL.download = fake_download
try:
    got = main._download_one(base + "/page", "137", work / "video", "فيديو", 0, 65)
finally:
    yt_dlp.YoutubeDL.download = real_download
srv.shutdown()

check("format option is a callable", callable(captured.get("format")))
check("selector returns the requested id", captured.get("picked") == "137", captured.get("picked"))
check("download produced one file", got.name.endswith("(فيديو).mp4"), got.name)
check("arabic suffix survives in the name", "فيديو" in got.name)

print("\nRESULT", "PASS" if not failures else "FAIL " + ", ".join(failures))
sys.exit(0 if not failures else 1)
