(function () {
  'use strict';
  var EMPTY_FORMATS = 'لسه مفيش جودات. الصق رابط وابدأ الفحص.';
  var seen = -1;
  var serverUrl = '';
  var previousDone = 0;
  var jobsByFormat = Object.create(null);
  var allJobs = [];
  var inputTimer = 0;
  var currentScreen = 'download';
  var playerRecord = null;
  var armedDelete = null;
  var $ = function (id) { return document.getElementById(id); };

  function reportError(message) {
    fetch('/api/js-error', { method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ message: String(message) }) }).catch(function () {});
  }
  window.onerror = function (message, source, line) { reportError(message + ' @' + line); };
  window.onunhandledrejection = function (event) { reportError(event.reason); };

  function setStatus(text, bad) {
    $('status').textContent = text || '';
    var dot = $('status-dot');
    if (dot) {
      dot.className = 'nz-sdot' + (bad ? ' warn' : (text ? '' : ' idle'));
    }
  }

  function post(path, payload) {
    return fetch(path, { method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify(payload || {}) }).then(function (response) {
      if (!response.ok) { throw new Error('HTTP ' + response.status); }
      return response.json();
    }).catch(function (error) {
      setStatus('الطلب ماوصلش، جرّب تاني', true);
      return { error: 'تعذر الاتصال بالتطبيق: ' + String(error.message || error) };
    });
  }

  function element(tag, className, parent) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (parent) { parent.appendChild(node); }
    return node;
  }
  function setText(node, value) {
    value = String(value == null ? '' : value);
    if (node && node.textContent !== value) { node.textContent = value; }
  }
  function svgIcon(paths, className) {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    if (className) { svg.setAttribute('class', className); }
    paths.forEach(function (d) {
      var path = document.createElementNS(ns, 'path');
      path.setAttribute('d', d);
      svg.appendChild(path);
    });
    return svg;
  }
  function jobKey(url, id) { return String(url || '') + '\u0000' + String(id || ''); }
  function jobFor(url, id) { return jobsByFormat[jobKey(url, id)] || null; }

  /* ---------- scan rows ---------- */
  function rowNode(row) {
    var item = element('div', 'nz-row');
    item.setAttribute('data-id', row.id);
    var text = element('div', 'nz-row-text', item);
    var titleLine = element('div', 'nz-row-title', text);
    element('span', '', titleLine);
    var badge = element('span', 'nz-badge hidden', titleLine);
    badge.textContent = 'الأنسب';
    element('div', 'nz-row-meta', text);
    var go = element('button', 'nz-pill solid go', item);
    go.type = 'button';
    go.addEventListener('click', function () {
      var state = item.getAttribute('data-state');
      var id = item.getAttribute('data-id');
      var jobId = item.getAttribute('data-job-id');
      if (state === 'active' || state === 'queued') {
        if (jobId) { post('/api/jobs/pause', {id: jobId}).then(refreshAll); }
      } else if (state === 'paused') {
        if (jobId) { post('/api/jobs/resume', {id: jobId}).then(refreshAll); }
      } else if (state !== 'done') {
        post('/api/download', {id: id}).then(function (result) {
          if (result.accepted) {
            window.clearTimeout(inputTimer);
            $('url').value = '';
            $('title-strip').classList.add('hidden');
            $('formats-area').classList.add('hidden');
            updateUrl('').then(function () {
              showScreen('downloads', true);
              setText($('downloads-feedback'), 'بدأ التنزيل واتضاف لقائمة الجارية.');
              refreshDownloads();
              startLive();
            });
          } else {
            setStatus(result.error || 'مقدرتش أبدأ التنزيل.', true);
          }
          refreshAll();
        });
      }
    });
    var cancel = element('button', 'nz-x-btn cancel-go', item);
    cancel.type = 'button';
    cancel.setAttribute('aria-label', 'إلغاء التحميل');
    cancel.appendChild(svgIcon(['M18 6 6 18M6 6l12 12']));
    cancel.addEventListener('click', function () {
      var jobId = item.getAttribute('data-job-id');
      if (!jobId) { return; }
      post('/api/jobs/cancel', {id: jobId}).then(function (data) {
        if (data.accepted === false) { setStatus(data.error || 'مقدرش ألغي العملية دلوقتي', true); }
        refreshAll();
      });
    });
    return item;
  }

  function paintRow(item, row) {
    var job = jobFor(serverUrl, row.id);
    var labels = {
      active: ['go', Math.round(row.percent) + '%'],
      paused: ['warn', 'استكمال'], done: ['done', 'تم'],
      failed: ['danger', 'تاني'], cancelled: ['solid', 'تحميل'],
      queued: ['solid', 'في الانتظار'], idle: ['solid', 'تحميل']
    };
    var look = labels[row.state] || labels.idle;
    item.className = 'nz-row ' + row.state;
    item.setAttribute('data-state', row.state);
    item.setAttribute('data-job-id', job ? job.id : (row.job_id || ''));
    item.style.setProperty('--p', (row.state === 'active' || row.state === 'paused' || row.state === 'queued'
      ? Math.max(0, Math.min(100, row.percent)) : 0) + '%');
    setText(item.querySelector('.nz-row-title span'), row.label);
    var badge = item.querySelector('.nz-badge');
    if (badge) { badge.classList.toggle('hidden', !row.recommended); }
    setText(item.querySelector('.nz-row-meta'), row.meta);
    var go = item.querySelector('.go');
    setText(go, look[1]);
    go.className = 'nz-pill ' + look[0] + ' go';
    go.disabled = row.state === 'done';
    var cancel = item.querySelector('.cancel-go');
    if (cancel) {
      cancel.classList.toggle('hidden', !job || ['done', 'failed', 'cancelled', 'paused'].indexOf(row.state) >= 0);
    }
  }

  function renderList(box, rows, counter, url) {
    var existing = Object.create(null);
    Array.prototype.slice.call(box.children).forEach(function (child) {
      var id = child.getAttribute('data-id');
      if (id === null) { box.removeChild(child); } else { existing[id] = child; }
    });
    rows.forEach(function (row, index) {
      var item = existing[row.id] || rowNode(row);
      delete existing[row.id];
      paintRow(item, row);
      if (box.children[index] !== item) { box.insertBefore(item, box.children[index] || null); }
    });
    Object.keys(existing).forEach(function (id) { box.removeChild(existing[id]); });
    if (!rows.length) {
      var empty = element('div', 'nz-item-empty', box);
      empty.textContent = EMPTY_FORMATS;
    }
    setText(counter, rows.length);
  }

  function hostOf(url) {
    try { return new URL(url).hostname.replace(/^www\./, ''); } catch (e) { return ''; }
  }

  function render(next) {
    seen = next.version;
    var incomingUrl = next.url || '';
    if (incomingUrl !== serverUrl) {
      serverUrl = incomingUrl;
      $('url').value = incomingUrl;
      if (incomingUrl) {
        showScreen('download', false);
        history.replaceState({screen:'download'}, '', '#download');
      }
    }
    if (next.pending_screen) { showScreen(next.pending_screen, false); }
    setStatus(next.status, next.status_bad);
    var progress = Math.max(0, Math.min(100, Number(next.progress) || 0));
    $('bar').style.width = progress + '%';
    setText($('progress-number'), Math.round(progress) + '%');
    $('title-strip').classList.toggle('hidden', !next.title);
    setText($('media-title'), next.title || '');
    setText($('media-meta'), next.title ? hostOf(next.url) : '');
    setText($('cookie-status'), next.cookie_status || '');
    $('scan').disabled = !!next.scan_running;
    $('scan').classList.toggle('working', !!next.scan_running);
    if (next.url !== $('url').value && document.activeElement !== $('url')) { $('url').value = next.url || ''; }
    var video = next.video || [], audio = next.audio || [];
    $('formats-area').classList.toggle('hidden', !video.length && !audio.length);
    $('video-card').classList.toggle('hidden', !video.length);
    $('audio-card').classList.toggle('hidden', !audio.length);
    renderList($('video'), video, $('count-video'), next.url);
    renderList($('audio'), audio, $('count-audio'), next.url);
    var doneNow = video.concat(audio).filter(function (row) { return row.state === 'done'; }).length;
    if (doneNow > previousDone) { refreshDownloads(); }
    previousDone = doneNow;
  }

  /* ---------- job rows ---------- */
  var JOB_STATES = {running: 'شغال', queued: 'في الانتظار', paused: 'متوقف',
    failed: 'فشل', cancelled: 'ملغي', done: 'تم'};
  var JOB_ORDER = {running: 0, queued: 1, paused: 2, failed: 3, cancelled: 4};

  function jobNode() {
    var item = element('div', 'nz-row');
    var text = element('div', 'nz-row-text', item);
    element('div', 'nz-row-title', text);
    element('div', 'nz-row-meta', text);
    var go = element('button', 'nz-pill solid go', item);
    go.type = 'button';
    go.addEventListener('click', function () {
      var id = item.getAttribute('data-job');
      var state = item.getAttribute('data-state');
      if (!id) { return; }
      if (state === 'paused') { post('/api/jobs/resume', {id: id}).then(refreshAll); }
      else if (state === 'failed') { post('/api/jobs/retry', {id: id}).then(refreshAll); }
      else if (state === 'running' || state === 'queued') { post('/api/jobs/pause', {id: id}).then(refreshAll); }
    });
    var cancel = element('button', 'nz-x-btn', item);
    cancel.type = 'button';
    cancel.setAttribute('aria-label', 'إلغاء التحميل');
    cancel.appendChild(svgIcon(['M18 6 6 18M6 6l12 12']));
    cancel.addEventListener('click', function () {
      var id = item.getAttribute('data-job');
      var state = item.getAttribute('data-state');
      if (!id) { return; }
      // A row that is already over is cleared; a live one is cancelled.
      if (state === 'failed' || state === 'cancelled') {
        post('/api/jobs/clear', {id: id}).then(function () { refreshAll(); });
        return;
      }
      post('/api/jobs/cancel', {id: id}).then(function () { refreshAll(); });
    });
    return item;
  }

  function paintJob(item, job) {
    var percent = Math.max(0, Math.min(100, Math.round(Number(job.percent) || 0)));
    var live = job.state === 'running' || job.state === 'paused';
    item.className = 'nz-row ' + job.state;
    item.setAttribute('data-state', job.state);
    item.setAttribute('data-job', job.id);
    item.style.setProperty('--p', live || job.state === 'queued' ? percent + '%' : '0%');
    setText(item.querySelector('.nz-row-title'), job.title || 'نازل');
    var bits = [JOB_STATES[job.state] || job.state];
    if (live || job.state === 'queued') { bits.push(percent + '%'); }
    // One number while it runs: the speed. The downloaded size sits next to it
    // looking like a second speed, so it only shows when the job is not moving.
    if (job.speed && job.state === 'running') {
      bits.push(formatSize(job.speed) + '/ث');
    } else if (job.bytes) {
      bits.push(formatSize(job.bytes));
    }
    if (job.state === 'failed' && job.error) { bits.push(String(job.error)); }
    setText(item.querySelector('.nz-row-meta'), bits.join(' · '));
    var go = item.querySelector('.go');
    var retryable = job.state === 'failed';
    setText(go, job.state === 'paused' ? 'استكمال' :
      (retryable ? 'إعادة' :
        (job.state === 'running' || job.state === 'queued' ? 'إيقاف' : '—')));
    go.className = 'nz-pill ' + (job.state === 'paused' || retryable ? 'warn' : 'solid') + ' go';
    go.disabled = !(job.state === 'paused' || retryable ||
      job.state === 'running' || job.state === 'queued');
    // A failed row offers a retry; a cancelled one offers only the clear button.
    go.classList.toggle('hidden', go.disabled);
    var cancel = item.querySelector('.nz-x-btn');
    if (cancel) {
      // A row that is over keeps the button, which clears it instead of cancelling.
      var over = job.state === 'failed' || job.state === 'cancelled';
      cancel.classList.toggle('hidden', job.state === 'done');
      cancel.setAttribute('aria-label', over ? 'مسح الصف' : 'إلغاء التحميل');
    }
  }

  function renderJobs() {
    var box = $('jobs-list');
    if (!box) { return; }
    var rows = allJobs.filter(function (job) { return job.state in JOB_ORDER; });
    rows.sort(function (a, b) {
      if (JOB_ORDER[a.state] !== JOB_ORDER[b.state]) { return JOB_ORDER[a.state] - JOB_ORDER[b.state]; }
      return (b.created_at || 0) - (a.created_at || 0);
    });
    var existing = Object.create(null);
    Array.prototype.slice.call(box.children).forEach(function (child) {
      var id = child.getAttribute('data-job');
      if (id === null) { box.removeChild(child); } else { existing[id] = child; }
    });
    rows.forEach(function (job, index) {
      var item = existing[job.id] || jobNode();
      delete existing[job.id];
      paintJob(item, job);
      if (box.children[index] !== item) { box.insertBefore(item, box.children[index] || null); }
    });
    Object.keys(existing).forEach(function (id) { box.removeChild(existing[id]); });
    // Anything past the real row count is a stale copy from an earlier render.
    while (box.children.length > rows.length) { box.removeChild(box.lastChild); }
    if (!rows.length) {
      var empty = element('div', 'nz-item-empty', box);
      empty.textContent = 'مفيش تحميل شغال.';
    }
    setText($('count-jobs'), rows.length);
  }

  /* ---------- a live download has to stay on screen ---------- */
  // The long poll below is what brings state to this page, and while a transfer runs
  // it can sit there: the emulator run on 20270102 showed the app's own /api/state at
  // version 317, progress 74, one job running, while this page still read 0% and an
  // empty running list. A short poll of its own, while something is downloading,
  // keeps the progress and the pause button where the user can reach them.
  var liveTimer = null;
  var liveQuiet = 0;

  function liveJobs() {
    return allJobs.some(function (job) {
      return job.state === 'running' || job.state === 'queued' || job.state === 'paused';
    });
  }

  function stopLive() {
    if (liveTimer) { window.clearInterval(liveTimer); liveTimer = null; }
    liveQuiet = 0;
  }

  function liveTick() {
    return fetch('/api/state', {cache: 'no-store'}).then(function (r) {
      if (!r.ok) { throw new Error('state ' + r.status); }
      return r.json();
    }).then(function (next) {
      return refreshJobs(next.url).then(function () { render(next); }).then(function () {
        if (liveJobs() || next.busy) { liveQuiet = 0; return; }
        liveQuiet += 1;
        if (liveQuiet >= 6) { stopLive(); }        // six quiet ticks: the download is over
      });
    }).catch(function () {});
  }

  function startLive() {
    if (liveTimer) { return; }
    liveQuiet = 0;
    liveTimer = window.setInterval(liveTick, 1200);
  }

  function refreshJobs(url) {
    return fetch('/api/jobs', {cache:'no-store'}).then(function (r) { return r.json(); }).then(function (data) {
      jobsByFormat = Object.create(null);
      var unique = Object.create(null);
      (data.jobs || []).forEach(function (job) {
        var key = jobKey(job.url, job.format_id);
        if (!jobsByFormat[key] || jobsByFormat[key].updated_at <= job.updated_at) { jobsByFormat[key] = job; }
        var known = unique[job.id];
        if (!known || (known.updated_at || 0) <= (job.updated_at || 0)) { unique[job.id] = job; }
      });
      allJobs = Object.keys(unique).map(function (id) { return unique[id]; });
      renderJobs();
    }).catch(function () {});
  }

  function formatDuration(seconds) {
    var total = Math.max(0, Math.round(Number(seconds) || 0));
    var minutes = Math.floor(total / 60);
    var rest = total % 60;
    if (minutes >= 60) {
      return Math.floor(minutes / 60) + ':' + ('0' + (minutes % 60)).slice(-2) + ':' + ('0' + rest).slice(-2);
    }
    return minutes + ':' + ('0' + rest).slice(-2);
  }

  function formatSize(bytes) {
    if (!bytes) { return 'حجم غير متاح'; }
    var units = ['بايت','ك.بايت','م.بايت','ج.بايت']; var value = bytes; var index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
    return value.toFixed(index ? 1 : 0) + ' ' + units[index];
  }

  /* ---------- saved files ---------- */
  function fileNode(record) {
    var row = element('div', 'nz-file-row');
    row.setAttribute('data-id', record.id);
    var top = element('div', 'nz-file-top', row);
    var thumb = element('div', 'nz-file-thumb', top);
    thumb.appendChild(record.kind === 'audio'
      ? svgIcon(['M9 18V6l11-2v12', 'M6 18a3 3 0 1 0 0-.01', 'M17 16a3 3 0 1 0 0-.01'])
      : svgIcon(['M3 5h18v14H3z', 'm10 9.5 5 2.5-5 2.5z']));
    var info = element('div', 'nz-file-info', top);
    element('strong', '', info);
    element('small', '', info);
    var actions = element('div', 'nz-file-actions', row);
    var open = element('button', 'nz-pill solid', actions); open.type = 'button'; open.textContent = 'فتح';
    var share = element('button', 'nz-pill ghost', actions); share.type = 'button'; share.textContent = 'مشاركة';
    var remove = element('button', 'nz-pill danger', actions); remove.type = 'button'; remove.textContent = 'حذف';
    var confirmRow = element('div', 'nz-confirm-bar hidden', row);
    var keepLabel = document.createElement('label');
    var keepBox = document.createElement('input'); keepBox.type = 'checkbox'; keepBox.checked = true;
    keepLabel.appendChild(keepBox);
    keepLabel.appendChild(document.createTextNode(' امسح الملف من الجهاز كمان'));
    confirmRow.appendChild(keepLabel);
    var confirmBtn = element('button', 'nz-pill danger', confirmRow);
    confirmBtn.type = 'button';
    confirmBtn.textContent = 'تأكيد';

    var hasUri = !!record.uri || !!record.path;
    open.disabled = !!record.missing || !hasUri;
    share.disabled = !!record.missing || !hasUri;
    if (record.missing) {
      keepBox.checked = false;
      keepBox.disabled = true;
      keepLabel.lastChild.textContent = ' الملف مش موجود؛ هيتشال السجل بس';
    }

    open.addEventListener('click', function () { openPlayer(record); });
    share.addEventListener('click', function () {
      post('/api/downloads/share', {id: record.id}).then(function (result) {
        setText($('downloads-feedback'), result.shared ? 'قائمة المشاركة مفتوحة.'
          : (result.error || 'مقدرتش أشارك الملف.'));
      });
    });

    function disarm() {
      armedDelete = null;
      confirmRow.classList.add('hidden');
      remove.classList.remove('hidden');
    }
    if (armedDelete && armedDelete.id === record.id) {
      confirmRow.classList.remove('hidden');
      remove.classList.add('hidden');
      keepBox.checked = armedDelete.keep;
    }
    keepBox.addEventListener('change', function () {
      if (armedDelete) { armedDelete.keep = keepBox.checked; }
    });
    remove.addEventListener('click', function () {
      armedDelete = {id: record.id, keep: keepBox.checked};
      confirmRow.classList.remove('hidden');
      remove.classList.add('hidden');
      window.setTimeout(function () {
        if (armedDelete && armedDelete.id === record.id) { disarm(); }
      }, 15000);
    });
    confirmBtn.addEventListener('click', function () {
      confirmBtn.disabled = true;
      post('/api/downloads/delete', {id: record.id, keep_file: !keepBox.checked}).then(function (result) {
        confirmBtn.disabled = false;
        disarm();
        var message = result.deleted
          ? (keepBox.checked ? 'تم حذف الملف وسجله.' : 'تم حذف السجل، والملف سايب على الجهاز.')
          : (result.error || 'الحذف ماكملش.');
        refreshDownloads().then(function () { setText($('downloads-feedback'), message); });
      });
    });
    return row;
  }

  function paintFile(row, record) {
    row.className = 'nz-file-row' + (record.missing ? ' missing' : '');
    setText(row.querySelector('.nz-file-info strong'), record.file_name || record.title || 'ملف');
    setText(row.querySelector('.nz-file-info small'),
      formatSize(record.size) + (record.missing ? ' · الملف غير موجود' : ''));
  }

  function refreshDownloads() {
    return fetch('/api/downloads', {cache:'no-store'}).then(function (r) {
      if (!r.ok) { throw new Error('downloads ' + r.status); }
      return r.json();
    }).then(function (data) {
      var box = $('downloads-list');
      var rows = data.downloads || [];
      setText($('count-downloads'), rows.length);
      var existing = Object.create(null);
      Array.prototype.slice.call(box.children).forEach(function (child) {
        var id = child.getAttribute('data-id');
        if (id === null) { box.removeChild(child); } else { existing[id] = child; }
      });
      rows.forEach(function (record, index) {
        var item = existing[record.id];
        delete existing[record.id];
        if (!item) { item = fileNode(record); }
        paintFile(item, record);
        if (box.children[index] !== item) { box.insertBefore(item, box.children[index] || null); }
      });
      Object.keys(existing).forEach(function (id) { box.removeChild(existing[id]); });
      while (box.children.length > rows.length) { box.removeChild(box.lastChild); }
      if (!rows.length) {
        var empty = element('div', 'nz-item-empty', box);
        empty.textContent = 'لسه مفيش ملفات محفوظة.';
      }
    }).catch(function () { setText($('count-downloads'), '—'); });
  }

  /* ---------- player ---------- */
  function openPlayer(record) {
    playerRecord = record;
    // The platform player is the one that plays; the page's own video element is
    // only the fallback for a file the platform reports it cannot decode.
    post('/api/downloads/play', {id: record.id}).then(function (result) {
      if (result.played || result.opened_external) { return; }
      showInPagePlayer(record, result.error || '');
    }).catch(function () { showInPagePlayer(record, ''); });
  }

  function showInPagePlayer(record, note) {
    setText($('player-title'), record.file_name || record.title || 'ملف');
    setText($('player-meta'), formatSize(record.size));
    setText($('player-feedback'), note);
    var video = $('player');
    video.src = '/api/media?id=' + encodeURIComponent(record.id);
    showScreen('player', true);
    var started = video.play();
    if (started && started.catch) { started.catch(function () {}); }
  }

  function openExternal() {
    if (!playerRecord) { return; }
    post('/api/downloads/open', {id: playerRecord.id}).then(function (result) {
      if (!result.opened && !result.shared) {
        setText($('player-feedback'), result.error || 'مقدرتش أفتح الملف بمشغل خارجي.');
      }
    });
  }

  $('player-back').addEventListener('click', function () { history.back(); });
  $('player-external').addEventListener('click', openExternal);
  $('player').addEventListener('error', function () {
    if (!playerRecord) { return; }
    setText($('player-feedback'), 'المشغل الداخلي مش قادر يفتح الملف ده. بيفتحه بمشغل خارجي...');
    openExternal();
  });

  function refreshAll() {
    return refreshJobs(serverUrl).then(function () {
      return fetch('/api/state', {cache:'no-store'}).then(function (r) { return r.json(); });
    }).then(function (state) { render(state); return refreshDownloads(); }).catch(function () {});
  }

  function scan() {
    post('/api/scan', {url: $('url').value}).then(function (result) {
      if (result.accepted === false) { setStatus(result.error || 'الرابط غير صالح أو الفحص مش متاح دلوقتي', true); }
      refreshAll();
    });
  }
  function updateUrl(value) {
    return post('/api/url', {url: value}).then(function (result) {
      if (result.accepted === false && result.error) { setStatus(result.error, true); }
      return refreshAll();
    });
  }

  function showScreen(name, push) {
    if (['download','downloads','settings','player'].indexOf(name) < 0) { name = 'download'; }
    currentScreen = name;
    ['download','downloads','settings','player'].forEach(function (screen) {
      $('screen-' + screen).classList.toggle('active', screen === name);
    });
    Array.prototype.forEach.call(document.querySelectorAll('.nz-nav-btn'), function (button) {
      var active = button.getAttribute('data-screen') === name;
      button.classList.toggle('active', active);
      if (active) { button.setAttribute('aria-current','page'); } else { button.removeAttribute('aria-current'); }
    });
    if (push) { history.pushState({screen:name}, '', '#' + name); }
    if (name === 'downloads') { refreshDownloads(); startLive(); }
    if (name === 'settings') { refreshSettings(); }
  }
  Array.prototype.forEach.call(document.querySelectorAll('.nz-nav-btn'), function (button) {
    button.addEventListener('click', function () { showScreen(button.getAttribute('data-screen'), true); });
  });
  window.addEventListener('popstate', function (event) {
    showScreen(event.state && event.state.screen ? event.state.screen : 'download', false);
  });
  history.replaceState({screen:'download'}, '', '#download');

  $('scan').addEventListener('click', scan);
  $('url').addEventListener('focus', function () { this.select(); });
  $('url').addEventListener('click', function () { this.select(); });
  $('url').addEventListener('input', function () {
    var value = this.value;
    window.clearTimeout(inputTimer);
    if (!value.trim()) { updateUrl(''); return; }
    inputTimer = window.setTimeout(function () { updateUrl(value); }, 400);
  });
  $('url').addEventListener('keydown', function (event) { if (event.key === 'Enter') { window.clearTimeout(inputTimer); scan(); } });
  $('url-clear').addEventListener('click', function () {
    window.clearTimeout(inputTimer); $('url').value = ''; updateUrl(''); $('url').focus();
  });
  /* ---------- search ---------- */
  function searchResults(items) {
    var box = $('search-results');
    box.innerHTML = '';
    if (!items || !items.length) {
      box.classList.add('hidden');
      setText($('feedback'), 'مفيش نتايج. جرّب كلمة تانية.');
      return;
    }
    items.forEach(function (item) {
      var button = document.createElement('button');
      button.className = 'nz-search-item';
      var meta = document.createElement('span');
      meta.className = 'nz-search-meta';
      var title = document.createElement('strong');
      title.textContent = item.title;
      var sub = document.createElement('small');
      sub.textContent = [item.channel, item.duration ? formatDuration(item.duration) : '']
        .filter(Boolean).join(' · ');
      meta.appendChild(title); meta.appendChild(sub);
      button.appendChild(meta);
      button.addEventListener('click', function () {
        $('url').value = item.url;
        box.classList.add('hidden');
        setText($('feedback'), '');
        // updateUrl posts the link, and the server starts the scan for it: calling
        // scan() here as well ran a second one, and whichever finished last was
        // what the user saw - sometimes an error from a scan that lost the race.
        updateUrl(item.url);
      });
      box.appendChild(button);
    });
    box.classList.remove('hidden');
    setText($('feedback'), '');
  }

  function runSearch() {
    var query = $('search').value.trim();
    if (!query) { return; }
    setText($('feedback'), 'بيدوّر...');
    post('/api/search', {query: query}).then(function (data) {
      if (data.error) { setText($('feedback'), data.error); return; }
      searchResults(data.results);
    }).catch(function () { setText($('feedback'), 'البحث ماردّش. جرّب تاني.'); });
  }

  $('search-go').addEventListener('click', runSearch);
  $('search').addEventListener('keydown', function (event) {
    if (event.key === 'Enter') { event.preventDefault(); runSearch(); }
  });

  $('cookie-save').addEventListener('click', function () {
    post('/api/cookies', {text:$('cookie-text').value}).then(function (result) {
      setText($('settings-feedback'), result.saved ? 'تم حفظ الكوكيز على الجهاز.' : (result.error || 'مقدرتش أحفظ الكوكيز.'));
      // The box holds a login: it does not stay on the screen after saving.
      if (result.saved) { $('cookie-text').value = ''; }
      refreshAll();
    });
  });
  $('cookie-clear').addEventListener('click', function () {
    $('cookie-text').value = '';
    post('/api/cookies/clear').then(function (result) {
      setText($('settings-feedback'), result.cleared ? 'تم مسح الكوكيز.' : (result.error || 'مقدرتش أمسح الكوكيز.'));
      refreshAll();
    });
  });

  function refreshSettings() {
    fetch('/api/settings', {cache:'no-store'}).then(function (r) { return r.json(); }).then(function (data) {
      $('max-workers').value = String(data.max_workers || 2);
      $('download-folder').value = data.download_folder || 'Nazel';
      $('default-quality').value = data.default_quality || 'best';
      $('wifi-only').checked = !!data.wifi_only;
      setText($('engine-version'), data.ytdlp_version ? 'yt-dlp ' + data.ytdlp_version : '');
    }).catch(function () { setText($('settings-feedback'), 'تعذر قراءة الإعدادات.'); });
  }
  function showReport(text) {
    if (!text) { return false; }
    $('log-report').textContent = text;
    $('log-report').hidden = false;
    $('log-copy').hidden = false;
    return true;
  }

  $('log-share').addEventListener('click', function () {
    setText($('log-feedback'), 'بنجهّز الملف...');
    post('/api/logs').then(function (data) {
      var shown = showReport(data.report);
      setText($('log-feedback'), data.shared
        ? 'الملف جاهز: اختار التطبيق اللي هتبعته بيه.'
        : (shown ? (data.error || 'مقدرتش أشارك الملف.') + ' السجل تحت، انسخه أو صوّره.'
                 : (data.error || 'مقدرتش أجهز الملف.')));
    }).catch(function () { setText($('log-feedback'), 'مقدرتش أجهز الملف.'); });
  });

  $('log-copy').addEventListener('click', function () {
    var text = $('log-report').textContent || '';
    function done(ok) {
      setText($('log-feedback'), ok ? 'اتنسخ السجل.' : 'اختار النص وانسخه بإيدك.');
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { done(true); },
                                              function () { done(false); });
      return;
    }
    var range = document.createRange();
    range.selectNodeContents($('log-report'));
    var selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    done(false);
  });

  $('settings-save').addEventListener('click', function () {
    post('/api/settings', {max_workers:Number($('max-workers').value),
      download_folder:$('download-folder').value,
      default_quality:$('default-quality').value,
      wifi_only:$('wifi-only').checked}).then(function (data) {
      setText($('settings-feedback'), data.saved ? 'تم حفظ الإعدادات.' : (data.error || 'مقدرتش أحفظ الإعدادات.'));
      if (data.saved) { refreshSettings(); }
    });
  });

  $('log-clear').addEventListener('click', function () {
    post('/api/maintenance/clear').then(function (data) {
      setText($('log-feedback'), data.cleared
        ? 'اتمسح السجل والملفات المؤقتة.'
        : 'مقدرتش أمسح الملفات.');
      $('log-report').hidden = true;
      $('log-copy').hidden = true;
    });
  });

  function pull() {
    fetch('/api/wait?since=' + seen + '&timeout=20', {cache:'no-store'}).then(function (r) {
      if (!r.ok) { throw new Error('state ' + r.status); }
      return r.json();
    }).then(function (next) {
      $('offline').classList.add('hidden');
      if (next.version !== seen) {
        return refreshJobs(next.url).then(function () { render(next); }).then(function () { window.setTimeout(pull, 60); });
      }
      window.setTimeout(pull, 60);
    }).catch(function () {
      $('offline').classList.remove('hidden'); seen = -1; window.setTimeout(pull, 1000);
    });
  }

  refreshDownloads();
  refreshJobs().then(function () {
    return fetch('/api/state', {cache:'no-store'}).then(function (r) { return r.json(); });
  }).then(function (initial) {
    return refreshJobs(initial.url).then(function () { render(initial); });
  }).then(function () {
    requestAnimationFrame(function () { requestAnimationFrame(function () { post('/api/metrics', {milestone:'first-paint'}); }); });
    pull();
  }).catch(function () { $('offline').classList.remove('hidden'); pull(); });
})();
