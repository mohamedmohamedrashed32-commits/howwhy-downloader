(function () {
  'use strict';

  var EMPTY = 'لسه مفيش جودات. الصق رابط وابدأ الفحص.';
  var STATES = { idle: 1, active: 1, done: 1, failed: 1 };
  var seen = -1;        // last state version painted
  var serverUrl = '';   // last url the server reported
  var busy = false;     // last busy flag the server reported
  var flashTimer = 0;

  function $(id) { return document.getElementById(id); }

  function reportError(message) {
    fetch('/api/js-error', { method: 'POST', body: JSON.stringify({ message: String(message) }) })
      .catch(function () {});
  }
  window.onerror = function (message, source, line) { reportError(message + ' @' + line); };
  window.onunhandledrejection = function (event) { reportError(event.reason); };

  function setText(node, value) {
    if (node && node.textContent !== value) { node.textContent = value; }
  }

  function nudge(node) {
    if (!node) { return; }
    node.classList.remove('shake');
    void node.offsetWidth;          // restart the animation
    node.classList.add('shake');
  }

  // The server's status line stays the server's; anything the page has to say
  // on its own goes here and fades out, so it can never look like server truth.
  function flash(text, warn) {
    var node = $('feedback');
    node.textContent = text;
    node.className = 'feedback' + (warn ? ' warn' : '');
    clearTimeout(flashTimer);
    flashTimer = setTimeout(function () {
      node.className = 'feedback hidden';
      node.textContent = '';
    }, 3600);
  }

  function clearFlash() {
    clearTimeout(flashTimer);
    var node = $('feedback');
    node.className = 'feedback hidden';
    node.textContent = '';
  }

  function post(path, payload) {
    return fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {})
    }).then(function (response) {
      if (!response.ok) { throw new Error('status ' + response.status); }
      return response.json().catch(function () { return {}; });
    }).catch(function () {
      flash('الطلب ماوصلش، جرّب تاني', true);
      return null;
    });
  }

  function element(tag, className, parent) {
    var node = document.createElement(tag);
    node.className = className;
    if (parent) { parent.appendChild(node); }
    return node;
  }

  function rowNode(id) {
    var item = element('div', 'item');
    item.setAttribute('data-id', id);
    element('span', 'fill', item).setAttribute('aria-hidden', 'true');
    var text = element('div', 'text', item);
    element('div', 'title', text);
    element('div', 'meta', text);
    var go = element('button', 'go', item);
    go.type = 'button';
    element('span', 'ico', go).setAttribute('aria-hidden', 'true');
    element('span', 'label', go);
    go.addEventListener('click', function () { download(id); });
    return item;
  }

  function percentOf(row) {
    var value = Number(row.percent);
    if (!isFinite(value)) { return 0; }
    return Math.max(0, Math.min(100, Math.round(value)));
  }

  function paintRow(item, row, blocked) {
    var state = STATES[row.state] ? row.state : 'idle';
    var percent = percentOf(row);
    var go = item.querySelector('.go');
    var label = go.querySelector('.label');
    item.className = 'item ' + state;
    setText(item.querySelector('.title'), row.label || '');
    setText(item.querySelector('.meta'), row.meta || '');
    item.querySelector('.fill').style.width = (state === 'active' ? percent : 0) + '%';
    go.querySelector('.ico').classList.toggle('hidden', state === 'active');
    setText(label, state === 'active' ? percent + '%'
      : state === 'done' ? 'تم'
      : state === 'failed' ? 'تاني'
      : 'تحميل');
    go.setAttribute('dir', state === 'active' ? 'ltr' : 'auto');
    go.setAttribute('aria-disabled', blocked ? 'true' : 'false');
    go.setAttribute('aria-label', (row.label || '') + ' — ' + label.textContent);
  }

  // Nodes are updated in place: rebuilding the list would swallow taps.
  function renderList(box, rows, counter, blocked) {
    var existing = {};
    Array.prototype.slice.call(box.children).forEach(function (child) {
      var id = child.getAttribute('data-id');
      if (id === null) { box.removeChild(child); } else { existing[id] = child; }
    });
    rows.forEach(function (row, index) {
      var item = existing[row.id] || rowNode(row.id);
      delete existing[row.id];
      paintRow(item, row, blocked);
      if (box.children[index] !== item) { box.insertBefore(item, box.children[index] || null); }
    });
    Object.keys(existing).forEach(function (id) { box.removeChild(existing[id]); });
    if (!rows.length) { element('div', 'empty', box).textContent = EMPTY; }
    setText(counter, String(rows.length));
  }

  function renderBusy(next) {
    var scan = $('scan');
    scan.setAttribute('aria-disabled', next ? 'true' : 'false');
    setText($('scan-label'), next ? 'جاري التنفيذ…' : 'فحص الرابط');
    $('scan-spin').classList.toggle('hidden', !next);
  }

  function render(next) {
    if (next.version === seen) { return; }   // nothing moved: keep the page still
    seen = next.version;
    busy = !!next.busy;

    var status = next.status || '';
    setText($('status-text'), status);
    $('status').className = 'status'
      + (next.status_bad ? ' bad' : (next.busy ? ' busy' : ''))
      + (status ? '' : ' hidden');

    var progress = Math.max(0, Math.min(100, Math.round(Number(next.progress) || 0)));
    $('bar').style.width = progress + '%';
    setText($('pct'), progress + '%');

    setText($('cookie-status'), next.cookie_status || '');
    $('cookie-dot').classList.toggle('hidden', !(Number(next.cookie_count) > 0));

    var title = (next.title || '').trim();
    $('title-strip').classList.toggle('hidden', !title);
    setText($('media-title'), title);

    renderBusy(busy);
    if (next.url !== serverUrl) {
      serverUrl = next.url;
      if (next.url) { $('url').value = next.url; }
    }
    renderList($('video'), next.video || [], $('count-video'), busy);
    renderList($('audio'), next.audio || [], $('count-audio'), busy);
  }

  function scan() {
    var input = $('url');
    clearFlash();
    if (!input.value.trim()) {
      flash('حط رابط الأول عشان أفحصه', true);
      nudge($('input-card'));
      input.focus();
      return;
    }
    if (busy) {
      flash('في عملية شغالة دلوقتي، استنى تخلص الأول', true);
      nudge($('input-card'));
      return;
    }
    post('/api/scan', { url: input.value }).then(function (result) {
      if (result && result.accepted === false) {
        flash('مش قادر أبدأ الفحص دلوقتي، جرّب تاني', true);
        nudge($('input-card'));
      }
    });
  }

  function download(id) {
    clearFlash();
    if (busy) {
      flash('في عملية شغالة دلوقتي، استنى تخلص الأول', true);
      return;
    }
    post('/api/download', { id: id }).then(function (result) {
      if (result && result.accepted === false) {
        flash('مش قادر أبدأ التحميل ده دلوقتي، جرّب تاني', true);
      }
    });
  }

  function toggleCookies(open) {
    var card = $('cookies');
    if (open === undefined) { open = !card.classList.contains('open'); }
    card.classList.toggle('open', open);
    $('cookie-toggle').setAttribute('aria-expanded', String(open));
    $('cookie-head').setAttribute('aria-expanded', String(open));
    if (open) {
      try { card.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); } catch (error) { card.scrollIntoView(); }
    }
  }

  $('scan').addEventListener('click', scan);
  $('url').addEventListener('keydown', function (event) { if (event.key === 'Enter') { scan(); } });
  $('url').addEventListener('focus', function () { if (this.value) { this.select(); } });
  $('url-clear').addEventListener('click', function () {
    var input = $('url');
    input.value = '';
    input.focus();
  });
  $('cookie-toggle').addEventListener('click', function () { toggleCookies(); });
  $('cookie-head').addEventListener('click', function () { toggleCookies(); });

  $('cookie-save').addEventListener('click', function () {
    var box = $('cookie-text');
    clearFlash();
    if (!box.value.trim()) {
      flash('الصق محتوى ملف الكوكيز الأول', true);
      nudge($('cookies'));
      return;
    }
    post('/api/cookies', { text: box.value }).then(function (result) {
      if (!result) { return; }
      if (result.saved) {
        box.value = '';
        flash('الكوكيز اتحفظت');
      } else {
        flash('مقدرتش أحفظ الكوكيز، اتأكد إن المحتوى منسوخ صح', true);
      }
    });
  });

  $('cookie-clear').addEventListener('click', function () {
    clearFlash();
    $('cookie-text').value = '';
    post('/api/cookies/clear').then(function (result) {
      if (!result) { return; }
      if (result.cleared) { flash('الكوكيز اتمسحت'); }
      else { flash('مقدرتش أمسح الكوكيز، جرّب تاني', true); }
    });
  });

  // Long poll: the server answers as soon as its version differs from ours.
  function pull() {
    fetch('/api/wait?since=' + seen + '&timeout=20', { cache: 'no-store' })
      .then(function (response) {
        if (!response.ok) { throw new Error('status ' + response.status); }
        return response.json();
      })
      .then(function (next) {
        $('offline').classList.add('hidden');
        render(next);
        setTimeout(pull, 50);
      })
      .catch(function () {
        $('offline').classList.remove('hidden');
        seen = -1;
        setTimeout(pull, 1000);
      });
  }

  pull();
})();
