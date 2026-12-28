"""Build the static preview of the app's page: same markup, same styles.

    python tools/make_preview.py > docs/preview.html

The page served by the app polls /api/* for its state. The published preview has
no backend, so this replaces that script with a small demo one that fills the two
lists with fixed rows and animates a per-row download. Everything else - markup,
classes, CSS, fonts - is the file the app serves.
"""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "ui" / "index.html"

VIDEO = [
    ("v1080", "1080p", "MP4 · H.264 + AAC · 80.5 م.بايت"),
    ("v720", "720p", "MP4 · H.264 + AAC · 28.5 م.بايت"),
    ("v480", "480p", "MP4 · H.264 + AAC · 14.1 م.بايت"),
    ("v360", "360p", "MP4 · H.264 + AAC · 8.2 م.بايت"),
]
AUDIO = [
    ("a160", "160 kbps", "M4A · AAC · 4.6 م.بايت"),
    ("a129", "129 kbps", "M4A · AAC · 3.8 م.بايت"),
    ("a96", "96 kbps", "M4A · AAC · 2.8 م.بايت"),
    ("a48", "48 kbps", "M4A · AAC · 1.4 م.بايت"),
]

DEMO = """
<script>
(function () {
  function rows(list) {
    return list.map(function (row) {
      return '<div class="item" data-id="' + row[0] + '">' +
             '<div class="text"><div class="title">' + row[1] + '</div>' +
             '<div class="meta">' + row[2] + '</div></div>' +
             '<button class="go hot">تحميل</button></div>';
    }).join('');
  }
  var video = __VIDEO__;
  var audio = __AUDIO__;
  var videoBox = document.getElementById('video');
  var audioBox = document.getElementById('audio');
  videoBox.innerHTML = rows(video);
  audioBox.innerHTML = rows(audio);
  document.getElementById('formats-area').classList.remove('hidden');
  document.getElementById('video-card').classList.remove('hidden');
  document.getElementById('audio-card').classList.remove('hidden');
  document.getElementById('count-video').textContent = String(video.length);
  document.getElementById('count-audio').textContent = String(audio.length);
  document.getElementById('url').value = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ';
  document.getElementById('status').textContent = 'اتعرف على 8 جودات. اختار من القايمتين.';
  Array.prototype.forEach.call(document.querySelectorAll('.nav-item'), function (button) {
    button.addEventListener('click', function () {
      var name = button.getAttribute('data-screen');
      Array.prototype.forEach.call(document.querySelectorAll('.screen'), function (screen) {
        screen.classList.toggle('active', screen.id === 'screen-' + name);
      });
      Array.prototype.forEach.call(document.querySelectorAll('.nav-item'), function (nav) {
        nav.classList.toggle('active', nav === button);
      });
    });
  });
  var bar = document.getElementById('bar');
  var status = document.getElementById('status');
  function wire(box) {
    Array.prototype.forEach.call(box.querySelectorAll('.item'), function (item) {
      var go = item.querySelector('.go');
      go.addEventListener('click', function () {
        if (go.disabled) { return; }
        var title = item.querySelector('.title').textContent;
        var percent = 1;
        item.classList.add('active');
        go.className = 'go hot';
        go.disabled = true;
        go.textContent = '1%';
        status.textContent = 'بيتحمل: ' + title;
        var timer = setInterval(function () {
          percent = Math.min(100, percent + 4);
          go.textContent = Math.round(percent) + '%';
          bar.style.width = percent + '%';
          if (percent >= 100) {
            clearInterval(timer);
            item.classList.remove('active');
            item.classList.add('done');
            go.className = 'go ok';
            go.textContent = 'تم';
            status.textContent = 'تم التحميل في: Downloads/Nazel/Video';
          }
        }, 240);
      });
    });
  }
  wire(videoBox);
  wire(audioBox);
})();
</script>
"""


def main():
    page = PAGE.read_text(encoding="utf-8")
    css = (ROOT / "ui" / "app.css").read_text(encoding="utf-8")
    css = css.replace("url('/static/", "url('../ui/fonts/")
    demo = DEMO.replace("__VIDEO__", json.dumps(VIDEO, ensure_ascii=False))
    demo = demo.replace("__AUDIO__", json.dumps(AUDIO, ensure_ascii=False))
    for old, new in (('<link rel="stylesheet" href="/app.css">', "<style>\n%s</style>" % css),
                     ('<script src="/app.js"></script>', demo.strip())):
        assert old in page, old
        page = page.replace(old, new)
    print(page, end="")


if __name__ == "__main__":
    main()
