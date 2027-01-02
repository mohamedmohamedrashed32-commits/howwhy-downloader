(function () {
  'use strict';
  var params = new URLSearchParams(location.search);
  var shared = params.get('u') || '';
  var sessionId = '';
  var done = false;
  var timer = 0;
  var $ = function (id) { return document.getElementById(id); };

  function close() { location.href = 'nazel://close'; }
  function openDownloads() { location.href = 'nazel://open?screen=downloads'; }
  function post(path, body) {
    return fetch(path, { method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify(body || {}) }).then(function (r) {
      if (!r.ok) { throw new Error('HTTP ' + r.status); }
      return r.json();
    });
  }
  function size(bytes) {
    if (!bytes) { return 'الحجم غير معروف'; }
    var units = ['بايت', 'ك.بايت', 'م.بايت', 'ج.بايت'], value = bytes, index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
    return value.toFixed(index ? 1 : 0) + ' ' + units[index];
  }
  function duration(seconds) {
    seconds = Math.round(seconds || 0);
    if (!seconds) { return ''; }
    var m = Math.floor(seconds / 60), s = seconds % 60;
    return (m ? m + ' د ' : '') + (s ? s + ' ث' : '');
  }
  function notice(text, ok, action, actionText) {
    var box = document.createElement('div');
    box.className = 'notice' + (ok ? ' ok' : '');
    box.textContent = text;
    if (action) {
      var button = document.createElement('button');
      button.textContent = actionText;
      button.addEventListener('click', action);
      box.appendChild(button);
    }
    return box;
  }
  function card(row, recommended, longVideo) {
    var item = document.createElement('div');
    item.className = 'q' + (recommended ? ' recommended' : '');
    var text = document.createElement('div');
    text.className = 'label';
    text.textContent = row.label;
    var meta = document.createElement('div');
    meta.className = 'meta';
    meta.textContent = (row.meta || '') + (recommended ? '  ·  ' + 'الأنسب' : '');
    text.appendChild(meta);
    item.appendChild(text);
    var pick = document.createElement('button');
    pick.className = 'pick';
    pick.textContent = 'تحميل';
    pick.addEventListener('click', function () {
      if (done) { return; }
      done = true;
      pick.textContent = '...';
      post('/api/share/pick', {id: sessionId, row: row.id}).then(function (result) {
        if (result.accepted) { close(); return; }
        done = false;
        pick.textContent = 'تحميل';
        if (result.existing) {
          var box = notice('الملف ده موجود عندك بالفعل.', true, openDownloads, 'افتح شاشة التنزيلات');
          item.parentNode.insertBefore(box, item.nextSibling);
          return;
        }
        var warn = notice(result.error || 'مقدرتش أبدأ التحميل.', false);
        item.parentNode.insertBefore(warn, item.nextSibling);
      }).catch(function () {
        done = false;
        pick.textContent = 'تحميل';
        var warn = notice('مقدرتش أوصل للتطبيق. جرّب تاني.', false);
        item.parentNode.insertBefore(warn, item.nextSibling);
      });
    });
    item.appendChild(pick);
    if (longVideo) { item.classList.add('warn'); }
    return item;
  }
  function render(session) {
    var body = $('body');
    body.textContent = '';
    if (session.title) { $('title').textContent = session.title; }
    var bits = [];
    if (session.duration) { bits.push(duration(session.duration)); }
    if (session.url) { bits.push(session.url.replace(/^https?:\/\//, '').slice(0, 42)); }
    $('sub').textContent = bits.join(' · ');
    if (session.thumbnail) { $('thumb').src = session.thumbnail; $('thumb').classList.remove('hidden'); }

    if (session.status === 'failed') {
      body.appendChild(notice(session.error || 'مقدرتش أفحص الرابط ده.', false, start, 'حاول تاني'));
      return;
    }
    if (session.status !== 'ready') { return; }
    var videos = session.video || [], audios = session.audio || [];
    var hasRecommended = videos.some(function (row) { return !!row.recommended; });
    var longVideo = (session.duration || 0) > 1800;
    if (longVideo && videos.length) {
      var big = notice('الفيديو أطول من ٣٠ دقيقة. الحجم المتوقع للجودة الأعلى: ' +
        size(videos[0].size), false);
      body.appendChild(big);
    }
    if (videos.length) {
      var vh = document.createElement('h3');
      vh.textContent = 'فيديو';
      body.appendChild(vh);
      videos.forEach(function (row, index) {
        body.appendChild(card(row, !!row.recommended || (!hasRecommended && index === 0), longVideo));
      });
    }
    if (audios.length) {
      var ah = document.createElement('h3');
      ah.textContent = 'صوت';
      body.appendChild(ah);
      audios.forEach(function (row) { body.appendChild(card(row, false, false)); });
    }
    if (!videos.length && !audios.length) {
      body.appendChild(notice('مفيش جودات متاحة للرابط ده.', false));
    }
  }
  var pollFailures = 0;
  var MAX_POLL_FAILURES = 10;
  function poll() {
    if (!sessionId) { return; }
    fetch('/api/share?id=' + encodeURIComponent(sessionId), {cache:'no-store'})
      .then(function (r) { return r.json(); })
      .then(function (session) {
        pollFailures = 0;
        if (session.error && !session.status) {
          $('body').textContent = '';
          $('body').appendChild(notice(session.error, false));
          return;
        }
        render(session);
        if (session.status === 'scanning') { timer = window.setTimeout(poll, 400); }
      })
      .catch(function () {
        // One failed request is not the end: the service may be a moment away
        // from answering, and a scan can take seconds.
        pollFailures += 1;
        if (pollFailures <= MAX_POLL_FAILURES) {
          timer = window.setTimeout(poll, 500);
          return;
        }
        $('body').textContent = '';
        $('body').appendChild(notice('مقدرتش أوصل للتطبيق.', false,
          function () {
            pollFailures = 0;
            $('body').textContent = '';
            poll();
          }, 'حاول تاني'));
      });
  }
  function failed(text) {
    $('body').textContent = '';
    $('body').appendChild(notice(text, false, start, 'حاول تاني'));
  }
  function start() {
    window.clearTimeout(timer);
    sessionId = '';
    done = false;
    pollFailures = 0;
    $('body').textContent = '';
    $('body').appendChild(notice('بيجيب الجودات...', true));
    post('/api/share/start', {url: shared}).then(function (session) {
      sessionId = session.id || '';
      if (!sessionId) { failed(session.error || 'مقدرتش أبدأ الفحص.'); return; }
      poll();
    }).catch(function () { failed('مقدرتش أوصل للتطبيق. جرّب تاني.'); });
  }
  $('close').addEventListener('click', close);
  if (!shared) {
    $('body').textContent = '';
    $('body').appendChild(notice('مفيش رابط في المشاركة دي.', false));
  } else {
    start();
  }
})();
