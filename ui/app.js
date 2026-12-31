(function () {
  'use strict';
  var EMPTY = 'لسه مفيش جودات. الصق رابط وابدأ الفحص.';
  var seen = -1;
  var serverUrl = '';
  var previousDone = 0;
  var jobsByFormat = Object.create(null);
  var allJobs = [];
  var inputTimer = 0;
  var currentScreen = 'download';
  var $ = function (id) { return document.getElementById(id); };

  function reportError(message) {
    fetch('/api/js-error', { method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ message: String(message) }) }).catch(function () {});
  }
  window.onerror = function (message, source, line) { reportError(message + ' @' + line); };
  window.onunhandledrejection = function (event) { reportError(event.reason); };

  function setStatus(text, bad) {
    $('status').textContent = text || '';
    $('status').classList.toggle('bad', !!bad);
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
    node.className = className;
    if (parent) { parent.appendChild(node); }
    return node;
  }
  function setText(node, value) {
    value = String(value == null ? '' : value);
    if (node.textContent !== value) { node.textContent = value; }
  }
  function jobKey(url, id) { return String(url || '') + '\u0000' + String(id || ''); }
  function jobFor(url, id) { return jobsByFormat[jobKey(url, id)] || null; }

  function rowNode(row) {
    var item = element('div', 'item');
    item.setAttribute('data-id', row.id);
    var text = element('div', 'text', item);
    element('div', 'title', text);
    element('div', 'meta', text);
    var go = element('button', 'go', item);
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
            $('video').textContent = '';
            $('audio').textContent = '';
            $('formats-area').classList.add('hidden');
            $('title-strip').classList.add('hidden');
            updateUrl('').then(function () {
              showScreen('downloads', true);
              setText($('downloads-feedback'), 'بدأ التنزيل واتضاف لقائمة التنزيلات.');
              refreshDownloads();
            });
          } else {
            setStatus(result.error || 'مقدرتش أبدأ التنزيل.', true);
          }
          refreshAll();
        });
      }
    });
    var cancel = element('button', 'cancel-go', item);
    cancel.type = 'button';
    cancel.textContent = '×';
    cancel.setAttribute('aria-label', 'إلغاء التحميل');
    cancel.addEventListener('click', function () {
      var jobId = item.getAttribute('data-job-id');
      if (!jobId) { return; }
      cancel.textContent = '…';
      post('/api/jobs/cancel', {id: jobId}).then(function (data) {
        cancel.textContent = '×';
        if (data.accepted === false) { setStatus(data.error || 'مقدرش ألغي العملية دلوقتي', true); }
        refreshAll();
      });
    });
    return item;
  }

  function paintRow(item, row, url) {
    var job = jobFor(url, row.id);
    var labels = {
      active: ['go hot', Math.round(row.percent) + '%'],
      paused: ['go bad', 'استكمال'], done: ['go ok', 'تم'],
      failed: ['go bad', 'تاني'], cancelled: ['go hot', 'تحميل'],
      queued: ['go hot', 'في الانتظار'], idle: ['go hot', 'تحميل']
    };
    var look = labels[row.state] || labels.idle;
    item.className = 'item ' + row.state;
    item.setAttribute('data-state', row.state);
    item.setAttribute('data-job-id', job ? job.id : (row.job_id || ''));
    item.style.setProperty('--progress', (row.state === 'active' || row.state === 'paused' ?
      Math.max(0, Math.min(100, row.percent)) : 0) + '%');
    setText(item.querySelector('.title'), row.label);
    setText(item.querySelector('.meta'), row.recommended ? row.meta + ' · الأنسب' : row.meta);
    var go = item.querySelector('.go');
    setText(go, look[1]);
    go.className = look[0];
    go.disabled = row.state === 'done';
    var cancel = item.querySelector('.cancel-go');
    cancel.classList.toggle('hidden', !job || ['done','failed','cancelled','paused'].indexOf(row.state) >= 0);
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
      paintRow(item, row, url);
      if (box.children[index] !== item) { box.insertBefore(item, box.children[index] || null); }
    });
    Object.keys(existing).forEach(function (id) { box.removeChild(existing[id]); });
    if (!rows.length) { element('div', 'empty', box).textContent = EMPTY; }
    setText(counter, rows.length);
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

  var JOB_STATES = {running: 'شغال', queued: 'في الانتظار', paused: 'متوقف',
    failed: 'فشل', cancelled: 'ملغي', done: 'تم'};
  var JOB_ORDER = {running: 0, queued: 1, paused: 2, failed: 3, cancelled: 4};

  function jobNode() {
    var item = element('div', 'item');
    var text = element('div', 'text', item);
    element('div', 'title', text);
    element('div', 'meta', text);
    var go = element('button', 'go hot', item);
    go.type = 'button';
    go.addEventListener('click', function () {
      var id = item.getAttribute('data-job');
      var state = item.getAttribute('data-state');
      if (!id) { return; }
      if (state === 'paused') { post('/api/jobs/resume', {id: id}).then(refreshAll); }
      else if (state === 'running' || state === 'queued') { post('/api/jobs/pause', {id: id}).then(refreshAll); }
    });
    var cancel = element('button', 'cancel-go', item);
    cancel.type = 'button';
    cancel.textContent = '×';
    cancel.setAttribute('aria-label', 'إلغاء التحميل');
    cancel.addEventListener('click', function () {
      var id = item.getAttribute('data-job');
      if (!id) { return; }
      cancel.textContent = '…';
      post('/api/jobs/cancel', {id: id}).then(function () { cancel.textContent = '×'; refreshAll(); });
    });
    return item;
  }

  function paintJob(item, job) {
    var percent = Math.max(0, Math.min(100, Math.round(Number(job.percent) || 0)));
    var live = job.state === 'running' || job.state === 'paused';
    item.className = 'item ' + job.state;
    item.setAttribute('data-state', job.state);
    item.setAttribute('data-job', job.id);
    setText(item.querySelector('.title'), job.title || 'نازل');
    var bits = [JOB_STATES[job.state] || job.state];
    if (live || job.state === 'queued') { bits.push(percent + '%'); }
    if (job.bytes) { bits.push(formatSize(job.bytes)); }
    if (live && job.speed) { bits.push(formatSize(job.speed) + '/ث'); }
    if (job.state === 'failed' && job.error) { bits.push(String(job.error)); }
    setText(item.querySelector('.meta'), bits.join(' · '));
    var go = item.querySelector('.go');
    setText(go, job.state === 'paused' ? 'استكمال' :
      (job.state === 'running' || job.state === 'queued' ? 'إيقاف' : '—'));
    go.disabled = !(job.state === 'paused' || job.state === 'running' || job.state === 'queued');
    item.querySelector('.cancel-go').classList.toggle('hidden', go.disabled);
    item.style.setProperty('--progress', (live ? percent : 0) + '%');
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
    if (!rows.length) { element('div', 'empty', box).textContent = 'مفيش تحميل شغال.'; }
    setText($('count-jobs'), rows.length);
  }

  function refreshJobs(url) {
    return fetch('/api/jobs', {cache:'no-store'}).then(function (r) { return r.json(); }).then(function (data) {
      jobsByFormat = Object.create(null);
      (data.jobs || []).forEach(function (job) {
        var key = jobKey(job.url, job.format_id);
        if (!jobsByFormat[key] || jobsByFormat[key].updated_at <= job.updated_at) { jobsByFormat[key] = job; }
      });
      allJobs = data.jobs || [];
      renderJobs();
    }).catch(function () {});
  }

  function formatSize(bytes) {
    if (!bytes) { return 'حجم غير متاح'; }
    var units = ['بايت','ك.بايت','م.بايت','ج.بايت']; var value = bytes; var index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
    return value.toFixed(index ? 1 : 0) + ' ' + units[index];
  }

  function refreshDownloads() {
    return fetch('/api/downloads', {cache:'no-store'}).then(function (r) {
      if (!r.ok) { throw new Error('downloads ' + r.status); }
      return r.json();
    }).then(function (data) {
      var box = $('downloads-list');
      var oldFeedback = Object.create(null);
      Array.prototype.forEach.call(box.children, function (child) {
        var oldId = child.getAttribute('data-id');
        var oldMessage = child.querySelector('.row-feedback');
        if (oldId && oldMessage) { oldFeedback[oldId] = oldMessage.textContent; }
      });
      box.textContent = '';
      var rows = data.downloads || [];
      setText($('count-downloads'), rows.length);
      if (!rows.length) { element('div', 'empty', box).textContent = 'لسه مفيش ملفات محفوظة.'; return; }
      rows.forEach(function (record) {
        var item = element('div', 'download-entry' + (record.missing ? ' missing' : ''), box);
        item.setAttribute('data-id', record.id);
        var info = element('div', 'download-info', item);
        var title = element('strong', '', info); setText(title, record.file_name || record.title || 'ملف');
        var meta = element('small', '', info); setText(meta, formatSize(record.size) + (record.missing ? ' · الملف غير موجود' : ''));
        var actions = element('div', 'download-actions', item);
        var feedback = element('div', 'row-feedback', item); feedback.setAttribute('aria-live','polite');
        setText(feedback, oldFeedback[record.id] || '');
        function action(button, path, successText) {
          button.addEventListener('click', function () {
            button.disabled = true;
            post(path, {id: record.id}).then(function (result) {
              button.disabled = false;
              var ok = path.indexOf('/open') >= 0 ? result.opened :
                       path.indexOf('/share') >= 0 ? result.shared : result.deleted;
              var message = ok ? successText : (result.error || 'العملية ماكملتش.');
              if (path.indexOf('/open') >= 0 && result.shared) { message = 'مفيش مشغل مناسب؛ فتحت قائمة المشاركة.'; }
              refreshDownloads().then(function () {
                var target = Array.prototype.find.call($('downloads-list').children, function (entry) {
                  return entry.getAttribute('data-id') === record.id;
                });
                if (target && target.querySelector('.row-feedback')) { setText(target.querySelector('.row-feedback'), message); }
                if (path.indexOf('/delete') >= 0) { setText($('downloads-feedback'), message); }
              });
            });
          });
        }
        var hasUri = !!record.uri || !!record.path;
        var open = element('button', '', actions); open.textContent = 'فتح'; open.disabled = !!record.missing || !hasUri;
        open.addEventListener('click', function () { openPlayer(record); });
        var share = element('button', '', actions); share.textContent = 'مشاركة'; share.disabled = !!record.missing || !hasUri;
        action(share, '/api/downloads/share', 'قائمة المشاركة مفتوحة.');
        var remove = element('button', 'delete', actions); remove.textContent = 'حذف';
        var confirmRow = element('div', 'confirm-row hidden', item);
        var keepLabel = document.createElement('label');
        var keepBox = document.createElement('input'); keepBox.type = 'checkbox'; keepBox.checked = true;
        keepLabel.appendChild(keepBox);
        keepLabel.appendChild(document.createTextNode(' امسح الملف من الجهاز كمان'));
        if (record.missing) {
          keepBox.checked = false;
          keepBox.disabled = true;
          keepLabel.lastChild.textContent = ' الملف مش موجود؛ هيتشال السجل بس';
        }
        confirmRow.appendChild(keepLabel);
        var armed = false;
        function disarm() {
          armed = false;
          armedDelete = null;
          remove.textContent = 'حذف';
          confirmRow.classList.add('hidden');
        }
        if (armedDelete && armedDelete.id === record.id) {
          armed = true;
          remove.textContent = 'متأكد؟';
          confirmRow.classList.remove('hidden');
          keepBox.checked = armedDelete.keep;
        }
        keepBox.addEventListener('change', function () {
          if (armedDelete) { armedDelete.keep = keepBox.checked; }
        });
        remove.addEventListener('click', function () {
          if (!armed) {
            armed = true;
            armedDelete = {id: record.id, keep: keepBox.checked};
            remove.textContent = 'متأكد؟';
            confirmRow.classList.remove('hidden');
            window.setTimeout(function () { if (armed) { disarm(); } }, 15000);
            return;
          }
          remove.disabled = true;
          post('/api/downloads/delete', {id: record.id, keep_file: !keepBox.checked}).then(function (result) {
            remove.disabled = false;
            disarm();
            var message = result.deleted
              ? (keepBox.checked ? 'تم حذف الملف وسجله.' : 'تم حذف السجل، والملف سايب على الجهاز.')
              : (result.error || 'الحذف ماكملش.');
            refreshDownloads().then(function () { setText($('downloads-feedback'), message); });
          });
        });
      });
    }).catch(function () { setText($('count-downloads'), '—'); });
  }

  var playerRecord = null;
  var armedDelete = null;

  function openPlayer(record) {
    playerRecord = record;
    setText($('player-title'), record.file_name || record.title || 'ملف');
    setText($('player-meta'), formatSize(record.size));
    setText($('player-feedback'), '');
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
    Array.prototype.forEach.call(document.querySelectorAll('.nav-item'), function (button) {
      var active = button.getAttribute('data-screen') === name;
      button.classList.toggle('active', active);
      if (active) { button.setAttribute('aria-current','page'); } else { button.removeAttribute('aria-current'); }
    });
    if (push) { history.pushState({screen:name}, '', '#' + name); }
    if (name === 'downloads') { refreshDownloads(); }
    if (name === 'settings') { refreshSettings(); }
  }
  Array.prototype.forEach.call(document.querySelectorAll('.nav-item'), function (button) {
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
  $('cookie-save').addEventListener('click', function () {
    post('/api/cookies', {text:$('cookie-text').value}).then(function (result) {
      setText($('settings-feedback'), result.saved ? 'تم حفظ الكوكيز على الجهاز.' : (result.error || 'مقدرتش أحفظ الكوكيز.'));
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
    }).catch(function () { setText($('settings-feedback'), 'تعذر قراءة الإعدادات.'); });
  }
  $('settings-save').addEventListener('click', function () {
    post('/api/settings', {max_workers:Number($('max-workers').value), download_folder:$('download-folder').value}).then(function (data) {
      setText($('settings-feedback'), data.saved ? 'تم حفظ الإعدادات.' : (data.error || 'مقدرتش أحفظ الإعدادات.'));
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
