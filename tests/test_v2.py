"""Desktop checks for the two quality lists, the page and the yt-dlp format selection."""
import functools, http.server, os, socketserver, sys, tempfile, threading, urllib.request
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
check("no merge rows without merging", all(r["kind"] != "merge" for r in rows), ids)
check("video list first, audio list second",
      [r["kind"] for r in rows] == ["video", "audio"], [r["kind"] for r in rows])
check("audio list keeps only the m4a track",
      [r["id"] for r in rows if r["kind"] == "audio"] == ["140"], ids)
check("progressive video labelled with sound", rows[0]["short"].endswith("مع صوت"), rows[0]["short"])

rows = main.build_rows(YT, True)
by_id = {r["id"]: r for r in rows}
check("1080p split video offered as a merge row", by_id.get("137", {}).get("kind") == "merge")
check("1080p row pairs the m4a track", by_id.get("137", {}).get("audio_id") == "140")
check("1080p row adds both sizes", by_id.get("137", {}).get("size") == 54_000_000,
      by_id.get("137", {}).get("size"))
check("1080p label says merge", "دمج" in by_id["137"]["short"], by_id["137"]["short"])
check("vp9 split video still hidden", "313" not in by_id)
check("drm format hidden", "drm1" not in by_id)
check("empty format hidden", "233" not in by_id)
check("video list is the mp4 rows",
      [r["id"] for r in rows if r["kind"] in ("video", "merge")] == ["137", "18"],
      [r["id"] for r in rows if r["kind"] in ("video", "merge")])
check("audio list keeps only the m4a track",
      [r["id"] for r in rows if r["kind"] == "audio"] == ["140"],
      [r["id"] for r in rows if r["kind"] == "audio"])
check("opus track stays out of the audio list", "251" not in by_id)

no_aac = [f for f in YT if f["format_id"] != "140"]
rows = main.build_rows(no_aac, True)
check("no aac audio means no split video",
      [r["id"] for r in rows if r["kind"] in ("video", "merge")] == ["18"],
      [r["id"] for r in rows])
check("audio falls back to the opus track when there is no m4a",
      [r["id"] for r in rows if r["kind"] == "audio"] == ["251"],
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
      all(r["size"] > 0 for r in full if r["id"] in ("137", "18", "140")),
      [(r["id"], r["size"]) for r in full])

# ---- the state the page reads ----
main.STATE["rows"] = full
snap = main.snapshot()
check("state splits into video and audio",
      [r["id"] for r in snap["video"]] == ["137", "18"]
      and [r["id"] for r in snap["audio"]] == ["140"],
      (snap["video"], snap["audio"]))
check("each row is id, label, meta, state, percent",
      all(set(r) == {"id", "label", "meta", "state", "percent"}
          for r in snap["video"] + snap["audio"]),
      (snap["video"] + snap["audio"])[:1])
check("rows start idle at zero",
      all(r["state"] == "idle" and r["percent"] == 0 for r in snap["video"] + snap["audio"]))
check("row ids are unique across both lists",
      len({r["id"] for r in snap["video"] + snap["audio"]})
      == len(snap["video"]) + len(snap["audio"]))

# ---- the page the server hands out ----
port, servers = main.start_servers()
request = urllib.request.Request("http://127.0.0.1:%d/" % port,
                                 headers={"Cookie": "howwhy=" + main.TOKEN})
page = urllib.request.urlopen(request, timeout=20).read()
want = (Path(main.APP_DIR) / "ui" / "index.html").read_bytes()
check("serves ui/index.html", page == want, "%d vs %d bytes" % (len(page), len(want)))
check("page has both lists", b'id="video"' in page and b'id="audio"' in page)
for server in servers:
    server.shutdown()

# ---- the journal the service rebuilds from ----
journal_home = Path(tempfile.mkdtemp())
main.app_files_dir = lambda: journal_home
main.journal({"event": "scan", "url": "https://example.com/v", "title": "تجربة",
              "rows": [dict(r) for r in full], "status": "العنوان: تجربة"})
main.journal({"event": "row", "id": "18", "state": "done", "percent": 100})
main.journal({"event": "row", "id": "137", "state": "active", "percent": 40})
check("the journal is written to disk", main.journal_path().is_file())
check("replay reads the journal", main.replay_journal() is True)
replayed = {r["id"]: r for r in main.STATE["rows"]}
check("replay keeps a finished row", replayed["18"]["state"] == "done", replayed.get("18"))
check("replay turns a cut download into failed",
      replayed["137"]["state"] == "failed", replayed.get("137"))
check("replay is not busy", main.STATE["busy"] is False, main.STATE["busy"])
check("replay says the download was cut", "اتقطع" in main.STATE["status"], main.STATE["status"])
replayed_state = main.snapshot()
check("replay feeds both lists",
      [r["id"] for r in replayed_state["video"]] == ["137", "18"]
      and [r["id"] for r in replayed_state["audio"]] == ["140"],
      ([r["id"] for r in replayed_state["video"]],
       [r["id"] for r in replayed_state["audio"]]))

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
