(function () {
  'use strict';
  var EMPTY = 'لسه مفيش جودات. الصق رابط وابدأ الفحص.';
  var seen = -1;       // last state version painted
  var serverUrl = '';  // last url the server reported
  var previousDone = 0;
  var jobsByFormat = {};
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
      return r.json();
    }).then(function (data) {
      var message = '';
      if (data.accepted === false) { message = 'في عملية شغالة دلوقتي أو الاختيار مش متاح.'; }
      else if (data.saved === false) { message = 'مقدرتش أحفظ الكوكيز. راجع النص وحاول تاني.'; }
      else if (data.cleared === false) { message = 'مقدرتش أمسح الكوكيز.'; }
      else if (data.opened === false || data.deleted === false) { message = data.error || 'العملية ماكملتش.'; }
      $('feedback').textContent = message;
      if (path.indexOf('/api/jobs/') === 0) { refreshJobs(); }
      return data;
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
      var state = item.getAttribute('data-state');
      var jobId = jobsByFormat[id] ? jobsByFormat[id].id : '';
      if (this.getAttribute('aria-disabled') === 'true') { return; }
      if (state === 'active' || state === 'queued') { if (jobId) { post('/api/jobs/pause', { id: jobId }); } return; }
      if (state === 'paused' && jobId) { post('/api/jobs/resume', { id: jobId }); return; }
      if (state !== 'done') { post('/api/download', { id: id }); }
    });
    var cancel = element('button', 'cancel-go', item);
    cancel.textContent = '×';
    cancel.setAttribute('aria-label', 'إلغاء التحميل');
    cancel.addEventListener('click', function () {
      var jobId = jobsByFormat[id] ? jobsByFormat[id].id : '';
      if (jobId) { post('/api/jobs/cancel', { id: jobId }); }
    });
    return item;
  }

  function setText(node, value) {
    if (node.textContent !== value) { node.textContent = value; }
  }

  function paintRow(item, row, busy) {
    var looks = {
      active: [jobsByFormat[row.id] && jobsByFormat[row.id].phase === 'merging' ? 'go' : 'go hot', jobsByFormat[row.id] && jobsByFormat[row.id].phase === 'merging' ? 'بيدمج' : Math.round(row.percent) + '%'],
      paused: ['go bad', 'استكمال'],
      done: ['go ok', 'تم'],
      failed: ['go bad', 'تاني'],
      cancelled: ['go', 'تحميل'],
      queued: ['go hot', 'في الانتظار'],
      idle: ['go hot', 'تحميل']
    };
    var look = looks[row.state] || looks.idle;
    var go = item.querySelector('.go');
    var cancel = item.querySelector('.cancel-go');
    item.className = 'item ' + row.state;
    item.setAttribute('data-state', row.state);
    item.setAttribute('data-job-id', jobsByFormat[row.id] ? jobsByFormat[row.id].id : '');
    item.style.setProperty('--progress', (row.state === 'active' || row.state === 'paused' ? Math.max(0, Math.min(100, row.percent)) : 0) + '%');
    setText(item.querySelector('.title'), row.label);
    setText(item.querySelector('.meta'), row.meta);
    setText(go, look[1]);
    go.className = look[0];
    go.setAttribute('aria-disabled', row.state === 'done' || (busy && row.state === 'idle') || (row.state === 'active' && jobsByFormat[row.id] && jobsByFormat[row.id].phase === 'merging') ? 'true' : 'false');
    cancel.classList.toggle('hidden', !jobsByFormat[row.id] || ['done', 'failed', 'cancelled'].indexOf(row.state) >= 0);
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
    var progress = Math.max(0, Math.min(100, next.progress));
    $('bar').style.width = progress + '%';
    setText($('progress-number'), Math.round(progress) + '%');
    $('title-strip').classList.toggle('hidden', !next.title);
    setText($('media-title'), next.title || '');
    setText($('cookie-status'), next.cookie_status);
    $('scan').setAttribute('aria-disabled', next.busy ? 'true' : 'false');
    $('cookie-dot').classList.toggle('hidden', !next.cookie_count);
    if (next.url !== serverUrl) {
      serverUrl = next.url;
      if (next.url) { $('url').value = next.url; }
    }
    renderList($('video'), next.video, $('count-video'), next.busy);
    renderList($('audio'), next.audio, $('count-audio'), next.busy);
    var doneNow = next.video.concat(next.audio).filter(function (r) { return r.state === 'done'; }).length;
    if (doneNow > previousDone) { refreshDownloads(); }
    previousDone = doneNow;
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
        if (next.version !== seen) {
          return refreshJobs(next.url).then(function () { render(next); }).then(function () { setTimeout(pull, 50); });
        }
        setTimeout(pull, 50);
      })
      .catch(function () {
        $('offline').classList.remove('hidden');
        seen = -1;
        setTimeout(pull, 1000);
      });
  }


  function formatSize(bytes) {
    if (!bytes) { return 'حجم غير متاح'; }
    var units = ['B', 'KB', 'MB', 'GB'];
    var value = bytes, index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
    return value.toFixed(index ? 1 : 0) + ' ' + units[index];
  }

  function refreshJobs(url) {
    return fetch('/api/jobs', { cache: 'no-store' }).then(function (r) { return r.json(); })
      .then(function (data) {
        jobsByFormat = {};
        (data.jobs || []).forEach(function (job) { if (!url || job.url === url) { jobsByFormat[job.format_id] = job; } });
      }).catch(function () {});
  }

  function refreshDownloads() {
    fetch('/api/downloads', { cache: 'no-store' }).then(function (r) {
      if (!r.ok) { throw new Error('downloads ' + r.status); }
      return r.json();
    }).then(function (data) {
      var box = $('downloads-list');
      box.textContent = '';
      var rows = data.downloads || [];
      setText($('count-downloads'), String(rows.length));
      if (!rows.length) { element('div', 'empty', box).textContent = 'لسه مفيش ملفات محفوظة.'; return; }
      rows.forEach(function (record) {
        var item = element('div', 'download-entry' + (record.missing ? ' missing' : ''), box);
        var info = element('div', 'download-info', item);
        var title = element('strong', '', info);
        title.textContent = record.file_name || record.title || 'ملف';
        var meta = element('small', '', info);
        meta.textContent = formatSize(record.size) + (record.missing ? ' · الملف غير موجود' : '');
        var actions = element('div', 'download-actions', item);
        var open = element('button', '', actions); open.textContent = 'فتح'; open.disabled = !!record.missing;
        open.addEventListener('click', function () { post('/api/downloads/open', { id: record.id }); });
        var share = element('button', '', actions); share.textContent = 'مشاركة';
        share.addEventListener('click', function () { post('/api/downloads/share', { id: record.id }); });
        var remove = element('button', 'delete', actions); remove.textContent = 'حذف';
        remove.addEventListener('click', function () {
          post('/api/downloads/delete', { id: record.id }).then(refreshDownloads);
        });
      });
    }).catch(function () {});
  }

  function scan() { post('/api/scan', { url: $('url').value }); }
  $('scan').addEventListener('click', scan);
  $('url').addEventListener('focus', function () { this.select(); });
  $('url').addEventListener('click', function () { this.select(); });
  $('url').addEventListener('keydown', function (event) { if (event.key === 'Enter') { scan(); } });
  function toggleCookies() {
    var panel = $('cookie-panel');
    var opening = panel.classList.contains('hidden');
    panel.classList.toggle('hidden', !opening);
    $('cookies-card').classList.toggle('open', opening);
    $('cookie-heading').setAttribute('aria-expanded', opening ? 'true' : 'false');
  }
  $('cookie-toggle').addEventListener('click', toggleCookies);
  $('cookie-heading').addEventListener('click', toggleCookies);
  $('url-clear').addEventListener('click', function () { $('url').value = ''; $('url').focus(); });
  $('cookie-save').addEventListener('click', function () { post('/api/cookies', { text: $('cookie-text').value }); });
  $('cookie-clear').addEventListener('click', function () {
    $('cookie-text').value = '';
    post('/api/cookies/clear');
  });
  refreshDownloads();
  refreshJobs();
  fetch('/api/state', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (initial) {
    return refreshJobs(initial.url).then(function () { render(initial); });
  }).then(function () {
    requestAnimationFrame(function () { requestAnimationFrame(function () { post('/api/metrics', { milestone: 'first-paint' }); }); });
    pull();
  }).catch(function () {
    $('offline').classList.remove('hidden');
    pull();
  });

})();
