(function () {
  'use strict';
  var EMPTY = 'لسه مفيش جودات. الصق رابط وابدأ الفحص.';
  var seen = -1;       // last state version painted
  var serverUrl = '';  // last url the server reported
  var $ = function (id) { return document.getElementById(id); };

  function reportError(message) {
    fetch('/api/js-error', { method: 'POST', body: JSON.stringify({ message: String(message) }) })
      .catch(function () {});
  }
  window.onerror = function (message, source, line) { reportError(message + ' @' + line); };
  window.onunhandledrejection = function (event) { reportError(event.reason); };

  function setStatus(text, bad) {
    $('status').textContent = text || '';
    $('status').classList.toggle('bad', !!bad);
  }

  function post(path, payload) {
    return fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {})
    }).then(function (r) {
      if (!r.ok) { throw new Error('status ' + r.status); }
    }).catch(function () {
      setStatus('الطلب ماوصلش، جرّب تاني', true);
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
    var text = element('div', 'text', item);
    element('div', 'title', text);
    element('div', 'meta', text);
    element('button', 'go', item).addEventListener('click', function () {
      post('/api/download', { id: id });
    });
    return item;
  }

  function setText(node, value) {
    if (node.textContent !== value) { node.textContent = value; }
  }

  function paintRow(item, row, busy) {
    var looks = {
      active: ['go hot', Math.round(row.percent) + '%'],
      done: ['go ok', 'تم'],
      failed: ['go bad', 'تاني'],
      idle: ['go hot', 'تحميل']
    };
    var look = looks[row.state] || looks.idle;
    var go = item.querySelector('.go');
    item.className = 'item ' + row.state;
    setText(item.querySelector('.title'), row.label);
    setText(item.querySelector('.meta'), row.meta);
    setText(go, look[1]);
    go.className = look[0];
    go.disabled = busy;
  }

  // Nodes are updated in place: rebuilding the list would swallow taps.
  function renderList(box, rows, counter, busy) {
    var existing = {};
    Array.prototype.slice.call(box.children).forEach(function (child) {
      var id = child.getAttribute('data-id');
      if (id === null) { box.removeChild(child); } else { existing[id] = child; }
    });
    rows.forEach(function (row, index) {
      var item = existing[row.id] || rowNode(row.id);
      delete existing[row.id];
      paintRow(item, row, busy);
      if (box.children[index] !== item) { box.insertBefore(item, box.children[index] || null); }
    });
    Object.keys(existing).forEach(function (id) { box.removeChild(existing[id]); });
    if (!rows.length) { element('div', 'empty', box).textContent = EMPTY; }
    setText(counter, String(rows.length));
  }

  function render(next) {
    seen = next.version;
    setStatus(next.status, next.status_bad);
    $('bar').style.width = Math.max(0, Math.min(100, next.progress)) + '%';
    setText($('cookie-status'), next.cookie_status);
    $('scan').disabled = next.busy;
    if (next.url !== serverUrl) {
      serverUrl = next.url;
      if (next.url) { $('url').value = next.url; }
    }
    renderList($('video'), next.video, $('count-video'), next.busy);
    renderList($('audio'), next.audio, $('count-audio'), next.busy);
  }

  // Long poll: the server answers as soon as its version differs from ours.
  function pull() {
    fetch('/api/wait?since=' + seen + '&timeout=20', { cache: 'no-store' })
      .then(function (r) {
        if (!r.ok) { throw new Error('status ' + r.status); }
        return r.json();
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

  function scan() { post('/api/scan', { url: $('url').value }); }
  $('scan').addEventListener('click', scan);
  $('url').addEventListener('keydown', function (event) { if (event.key === 'Enter') { scan(); } });
  $('cookie-toggle').addEventListener('click', function () { $('cookie-panel').classList.toggle('hidden'); });
  $('cookie-save').addEventListener('click', function () { post('/api/cookies', { text: $('cookie-text').value }); });
  $('cookie-clear').addEventListener('click', function () {
    $('cookie-text').value = '';
    post('/api/cookies/clear');
  });
  pull();
})();
