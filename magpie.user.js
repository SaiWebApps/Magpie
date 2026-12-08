// ==UserScript==
// @name         Magpie
// @namespace    com.magpie.stash
// @version      2.12.2
// @description  One-click YouTube audio/video stash via local server
// @match        https://www.youtube.com/*
// @match        https://youtube.com/*
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @run-at       document-idle
// @require      http://127.0.0.1:7865/stash_form.js
// @updateURL    http://127.0.0.1:7865/magpie.user.js
// @downloadURL  http://127.0.0.1:7865/magpie.user.js
// ==/UserScript==

// Install this from http://127.0.0.1:7865/magpie.user.js, not by pasting it.
// Installed that way, Tampermonkey re-reads this file from the Magpie server,
// so an edit here actually reaches the browser. Tampermonkey only applies an
// update when @version increases — bump it on every change to this file.

(function () {
  'use strict';

  const CLASS = 'magpie-stash-btn';
  const STATUS_ID = 'magpie-status';
  const PLAYLIST_CLASS = 'magpie-playlist-btn';
  const SERVER = 'http://127.0.0.1:7865';
  const LOG = (...args) => console.log('[Magpie]', ...args);

  LOG('userscript loaded on', location.href);

  try { localStorage.removeItem('magpie-format'); localStorage.removeItem('magpie-playlist-format'); } catch (e) {}

  // ---- Persistent stash-result panel ----------------------------------------

  function findStatusParent() {
    return (
      document.querySelector('ytd-watch-metadata') ||
      document.querySelector('#below') ||
      document.querySelector('#info') ||
      document.body
    );
  }

  function ensureStatusEl() {
    let el = document.getElementById(STATUS_ID);
    if (el && el.isConnected) return el;

    el = document.createElement('div');
    el.id = STATUS_ID;
    el.style.cssText = `
      margin: 12px 0 0;
      padding: 10px 14px;
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid rgba(255, 255, 255, 0.10);
      border-radius: 12px;
      color: rgba(255, 255, 255, 0.85);
      font-size: 13px;
      line-height: 1.5;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
      display: none;
      word-break: break-all;
      user-select: text;
      max-width: 720px;
    `;

    const parent = findStatusParent();
    const actions = parent.querySelector('#actions');
    if (actions && actions.parentNode === parent) {
      actions.insertAdjacentElement('afterend', el);
    } else {
      parent.appendChild(el);
    }
    return el;
  }

  function showStashed(message, opts = {}) {
    const el = ensureStatusEl();
    el.replaceChildren();

    const tone = opts.tone || 'ok';
    const mark = document.createElement('span');
    mark.textContent = tone === 'ok' ? '✓' : tone === 'busy' ? '⌛' : '⚠';
    mark.style.cssText = 'font-weight: 700; margin-right: 8px; color: ' +
      ({ ok: '#4ade80', warn: '#fbbf24', error: '#f87171', busy: 'rgba(255,255,255,0.6)' })[tone] + ';';

    const label = document.createElement('span');
    label.textContent = message || (tone === 'error' ? 'Not saved' : 'Saved');
    label.style.cssText = 'color: rgba(255,255,255,0.88); font-weight: 500;';
    el.appendChild(mark);
    el.appendChild(label);

    if (opts.detail) {
      const detail = document.createElement('div');
      detail.textContent = String(opts.detail);
      detail.style.cssText = 'color: rgba(255,255,255,0.65); margin-top: 4px; word-break: normal;';
      el.appendChild(detail);
    }

    if (opts.actions && opts.actions.length) {
      const row = document.createElement('div');
      row.style.cssText = 'display: flex; gap: 8px; margin-top: 8px;';
      for (const action of opts.actions) {
        const b = document.createElement('button');
        b.textContent = action.label;
        b.style.cssText = 'padding: 5px 12px; border: none; border-radius: 14px; font: 500 12.5px Roboto, Arial, sans-serif; ' +
          'cursor: pointer; background: ' + (action.primary ? '#3ea6ff' : 'rgba(255,255,255,0.12)') + '; color: ' +
          (action.primary ? '#0f0f0f' : '#fff') + ';';
        b.addEventListener('click', () => action.run());
        row.appendChild(b);
      }
      el.appendChild(row);
    }
    el.style.display = 'block';
  }

  // ---- Button label helpers -------------------------------------------------

  const BASE_LABEL = 'Stash';

  // Download-arrow SVG path (Material Design file_download)
  const ICON_PATH = 'M5 20h14v-2H5v2zM19 9h-4V3H9v6H5l7 7 7-7z';

  function setLabel(btn, text, opts = {}) {
    const span = btn.querySelector('.magpie-label');
    const svg = btn.querySelector('svg');
    if (span) span.textContent = text;
    const isDefault = text === (btn._defaultLabel || BASE_LABEL);
    if (svg) svg.style.display = isDefault ? '' : 'none';
    btn._disabled = !!opts.disabled;
    btn.style.opacity = opts.disabled ? '0.85' : '1';
    btn.style.cursor = opts.disabled ? 'wait' : 'pointer';
    if (opts.color) btn.style.background = opts.color;
  }

  function flash(btn, text, color, ms = 2500) {
    setLabel(btn, text, { color });
    setTimeout(() => setLabel(btn, btn._defaultLabel || BASE_LABEL, { color: 'rgba(255,255,255,0.1)' }), ms);
  }

  // Failures stay put. A message that clears itself after a few seconds takes
  // the reason with it, so the button holds the failed state until the next
  // stash.
  function setFailure(btn, text) {
    setLabel(btn, text, { color: '#7a2a2a' });
  }

  // Backup outcomes: the file saved locally,
  // but iBroadcast does not have it.
  const BACKUP_WARNINGS = {
    unconfirmed: '✅ Saved',
    failed: '✅ Saved (not backed up)',
    no_login: '✅ Saved (not backed up)'
  };

  function progressLabel(msg) {
    const phase = msg.phase;
    const pct = msg.percent;
    if (phase === 'queued') return '⌛ Waiting its turn…';
    if (phase === 'installing') {
      const count = msg.total > 1 ? ' ' + msg.current + ' of ' + msg.total : '';
      return '⌛ Setting up Magpie (first time only)' + count + '…';
    }
    if (phase === 'starting') return '⌛ Starting…';
    if (phase === 'loading') return '⌛ Reading playlist…';
    if (phase === 'downloading' && typeof pct === 'number') {
      return '⌛ Downloading ' + Math.round(pct) + '%';
    }
    if (phase === 'extracting') return '⌛ Converting…';
    if (phase === 'merging' || phase === 'fixing') return '⌛ Finishing…';
    return '⌛ Saving…';
  }

  // ---- Buttons on the status line --------------------------------------------

  function post(path, body, onDone) {
    fetchToken(function (token) {
      if (!token) { onDone(null); return; }
      GM_xmlhttpRequest({
        method: 'POST', url: SERVER + path,
        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
        data: JSON.stringify(body || {}),
        onload: function (r) { let d = null; try { d = JSON.parse(r.responseText); } catch (e) {} onDone(r.status === 200 ? d : null); },
        onerror: function () { onDone(null); }
      });
    });
  }

  function connectAction() {
    return { label: 'Connect iBroadcast…', primary: true, run: function () {
      // Open the tab now, while the click still counts, then point it at the page.
      const tab = window.open('about:blank', '_blank');
      post('/ibroadcast/connect', {}, function (state) {
        if (state && state.url && tab) tab.location.href = state.url;
        else if (tab) tab.close();
        showStashed(state && state.url ? 'Approve Magpie on the iBroadcast page that just opened.'
                                       : 'Magpie couldn\'t reach iBroadcast to connect. Check your internet connection.',
                    { tone: 'warn', detail: state && state.code ? 'If it asks for a code, enter ' + state.code + '.' : '' });
      });
    } };
  }

  function stopBackupsAction() {
    return { label: 'Don\'t Back Up', run: function () {
      post('/settings', { ibroadcast_upload: false }, function (ok) {
        showStashed(ok ? 'Backups to iBroadcast are off. You can turn them back on in Magpie\'s Settings.'
                       : 'Magpie couldn\'t change that setting. Try again in a moment.', { tone: ok ? 'ok' : 'warn' });
      });
    } };
  }

  function retryAction(btn) {
    return { label: 'Try Again', primary: true, run: function () {
      if (btn._last) stashViaServer(btn, btn._last);
    } };
  }

  function actionsFor(btn, action) {
    if (action === 'connect_ibroadcast') return [connectAction()];
    if (action === 'retry') return [retryAction(btn)];
    if (action === 'pick_folder') return [{ label: 'Choose a Folder', primary: true, run: function () {
      openForm(btn, btn._last ? btn._last.url : location.href);
    } }];
    return [];
  }

  // ---- Stash via local HTTP server ------------------------------------------

  let cachedToken = null;

  function fetchToken(callback) {
    if (cachedToken) {
      callback(cachedToken);
      return;
    }
    GM_xmlhttpRequest({
      method: 'GET',
      url: SERVER + '/token',
      onload: function (response) {
        try {
          const data = JSON.parse(response.responseText);
          cachedToken = data.token;
          callback(cachedToken);
        } catch (e) {
          LOG('failed to parse token response:', e);
          callback(null);
        }
      },
      onerror: function () {
        LOG('failed to fetch token — is the Magpie server running?');
        callback(null);
      }
    });
  }

  // A stash is a job on the server. Creating it returns at once; the button
  // then follows the job's progress. Leaving the page only stops the
  // following, never the download, and the next page load picks it back up
  // (see reattach).
  // How long to wait for Magpie to answer before saying it isn't running.
  const STARTING_WAIT_MS = 30000;

  function magpieNotRunning(btn) {
    setFailure(btn, '⚠️ Magpie isn\'t running');
    showStashed('Magpie isn\'t running.', { tone: 'error',
      detail: 'Open the Magpie app (it lives in the menu bar), then try again.', actions: [retryAction(btn)] });
  }

  // Resolves with the reply, or rejects with an Error the Stash form can show.
  function request(method, path, body, retried) {
    return new Promise(function (resolve, reject) {
      fetchToken(function (token) {
        if (!token) { reject(new Error('Magpie isn\'t running. Open the Magpie app, then try again.')); return; }
        GM_xmlhttpRequest({
          method: method, url: SERVER + path,
          headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
          data: body === undefined ? undefined : JSON.stringify(body),
          onload: function (r) {
            if (r.status === 401 && !retried) {
              cachedToken = null;
              request(method, path, body, true).then(resolve, reject);
              return;
            }
            let data = null;
            try { data = JSON.parse(r.responseText); } catch (e) {}
            if (r.status >= 200 && r.status < 300) { resolve(data); return; }
            const error = new Error(data && data.action && data.error ? data.error : 'Something went wrong in Magpie. Try again.');
            error.action = data && data.action;
            reject(error);
          },
          onerror: function () {
            cachedToken = null;
            reject(new Error('Magpie isn\'t running. Open the Magpie app, then try again.'));
          }
        });
      });
    });
  }

  function openForm(btn, url, waitedSince) {
    fetchToken(function (token) {
      if (!token) {
        const since = waitedSince || Date.now();
        if (Date.now() - since < STARTING_WAIT_MS) {
          setLabel(btn, '⌛ Starting Magpie…', { disabled: true, color: '#3f3f3f' });
          setTimeout(function () { openForm(btn, url, since); }, 2000);
          return;
        }
        magpieNotRunning(btn);
        return;
      }
      if (waitedSince) setLabel(btn, btn._defaultLabel || BASE_LABEL, { color: 'rgba(255,255,255,0.1)' });
      MagpieStashForm.open({
        request: request,
        chooseFolder: function () { return request('POST', '/choose-folder', {}).then(function (r) { return r.path; }); },
        onStashed: function (job, body) {
          btn._last = body;
          watchJob(btn, job.id, body.playlist);
        },
        onClose: function () {}
      }, { url: url });
    });
  }

  function stashViaServer(btn, body, waitedSince) {
    btn._last = body;
    setLabel(btn, '⌛ Starting…', { disabled: true, color: '#3f3f3f' });
    LOG('sending stash request to local server', body);
    request('POST', '/jobs', body).then(function (job) {
      LOG('job created:', job.id);
      watchJob(btn, job.id, body.playlist);
    }, function (error) {
      if (!cachedToken) {
        const since = waitedSince || Date.now();
        if (Date.now() - since < STARTING_WAIT_MS) {
          setLabel(btn, '⌛ Starting Magpie…', { disabled: true, color: '#3f3f3f' });
          setTimeout(function () { stashViaServer(btn, body, since); }, 2000);
          return;
        }
        magpieNotRunning(btn);
        return;
      }
      LOG('could not create job:', error.message);
      setFailure(btn, '⚠️ Not saved');
      showStashed(error.action ? error.message : 'Magpie couldn\'t start this download.', { tone: 'error',
        actions: error.action ? actionsFor(btn, error.action) : [retryAction(btn)] });
    });
  }

  function stopWatching(btn) {
    if (btn && btn._watch) {
      btn._watch.abort();
      btn._watch = null;
    }
  }

  // A job that has
  // already finished answers with just that message, so this also restores
  // the result of a stash started on an earlier visit.
  //
  // The server pushes each message as it happens (GET /jobs/<id>/events), read
  // here through Tampermonkey's stream response. Tampermonkey's ordinary text
  // response arrives only when the request completes, which for a progress feed
  // means at the very end, so stream mode is required. If the stream cannot be
  // read, delivers nothing within STREAM_FIRST_MESSAGE_MS (the server sends the
  // job's current state immediately), or ends before the job does, the button
  // falls back to asking for the job every POLL_MS.
  const STREAM_FIRST_MESSAGE_MS = 3000;
  const POLL_MS = 1000;
  // Consecutive failed polls before giving up. A server restart takes a few
  // seconds, and the job resumes after it, so a short outage is not a failure.
  const POLL_FAILURES_ALLOWED = 15;

  function watchJob(btn, jobId, playlist, earlierAt) {
    stopWatching(btn);
    // Long enough for the download plus up to 15 minutes waiting for
    // iBroadcast to list the upload.
    const limitMs = playlist ? 7200000 : 1800000;
    const startedAt = Date.now();
    const watch = {
      stopped: false,
      timer: null,
      request: null,
      abort: function () {
        this.stopped = true;
        clearTimeout(this.timer);
        if (this.request) this.request.abort();
      }
    };
    btn._watch = watch;

    let lastSeen = '';
    let failures = 0;
    let playlistInfo = '';

    function handleMsg(msg) {
      if (msg.type === 'progress') {
        if (msg.phase === 'playlist_item') {
          playlistInfo = msg.current + ' of ' + msg.total + ' — ';
          setLabel(btn, '⌛ Downloading ' + msg.current + ' of ' + msg.total, { disabled: true, color: '#3f3f3f' });
        } else if (msg.phase === 'backing_up' || msg.phase === 'confirming') {
          // Downloading has finished by this point, so drop the
          // download prefix instead of stacking two counters on the button.
          playlistInfo = '';
          const many = typeof msg.current === 'number' && msg.total > 1;
          const count = many ? ' ' + msg.current + ' of ' + msg.total : '';
          const what = msg.phase === 'confirming' ? '⌛ Waiting for iBroadcast' : '⌛ Backing up';
          setLabel(btn, what + count + '…', { disabled: true, color: '#3f3f3f' });
          if (msg.phase === 'confirming') {
            showStashed('Saved. Waiting for iBroadcast to show it; this can take a few minutes.', { tone: 'busy' });
          }
        } else {
          const label = progressLabel(msg);
          if (playlistInfo) {
            setLabel(btn, '⌛ ' + playlistInfo + label.replace(/^⌛ /, ''), { disabled: true, color: '#3f3f3f' });
          } else {
            setLabel(btn, label, { disabled: true, color: '#3f3f3f' });
          }
        }
      } else if (msg.type === 'done') {
        const when = earlierAt ? 'At ' + new Date(earlierAt * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) + ': ' : '';
        const warning = msg.ok && BACKUP_WARNINGS[msg.backup_status];
        if (warning) {
          LOG('saved, but not in iBroadcast:', msg.path, msg.backup_status);
          const actions = msg.backup_status === 'no_login' ? [connectAction(), stopBackupsAction()]
            : msg.backup_action === 'connect_ibroadcast' ? [connectAction()] : [];
          const detail = msg.backup_status === 'failed' && msg.backup_action === 'retry'
            ? msg.backup_error + ' To try again, open Magpie, click Failed on the song\'s card, then Back Up.' : msg.backup_error;
          if (earlierAt) setLabel(btn, btn._defaultLabel || BASE_LABEL, { color: 'rgba(255,255,255,0.1)' });
          else setLabel(btn, warning, { color: '#2a6a2a' });
          showStashed(when + msg.message + '.', { tone: 'warn', detail: detail, actions: actions });
        } else if (msg.ok) {
          LOG('saved:', msg.path);
          if (earlierAt) setLabel(btn, btn._defaultLabel || BASE_LABEL, { color: 'rgba(255,255,255,0.1)' });
          else setLabel(btn, msg.partial ? '⚠️ Partly saved' : '✅ Saved', { color: msg.partial ? '#7a5a1a' : '#2a6a2a' });
          showStashed(when + msg.message + '.', { tone: msg.partial ? 'warn' : 'ok',
            actions: msg.partial ? [retryAction(btn)] : [] });
        } else {
          LOG('server error:', msg.error);
          if (earlierAt) setLabel(btn, btn._defaultLabel || BASE_LABEL, { color: 'rgba(255,255,255,0.1)' });
          else setFailure(btn, '⚠️ Not saved');
          showStashed(when + (msg.error || 'Something went wrong inside Magpie.'), { tone: 'error',
            actions: earlierAt ? [] : actionsFor(btn, msg.action || 'retry') });
        }
      }
    }

    // Both the stream and the polls feed this. The same message can arrive
    // from both around a switch, so repeats are dropped.
    function deliver(msg) {
      const seen = JSON.stringify(msg);
      if (seen !== lastSeen) {
        lastSeen = seen;
        handleMsg(msg);
      }
      if (msg.type === 'done') stop();
    }

    function stop() {
      watch.stopped = true;
      clearTimeout(watch.timer);
      if (btn._watch === watch) btn._watch = null;
    }

    function timedOut() {
      return Date.now() - startedAt > limitMs;
    }

    // A slow download is never given up on: the job keeps going in Magpie,
    // so the button keeps watching and says so.
    let saidSlow = false;
    function failTimeout() {
      if (!saidSlow) {
        saidSlow = true;
        setLabel(btn, '⌛ Still working…', { disabled: true, color: '#3f3f3f' });
        showStashed('This is taking longer than usual. Magpie is still on it; this page updates when it\'s done.', { tone: 'busy' });
      }
      watch.timer = setTimeout(poll, 5000);
    }

    // ---- push: read the server's NDJSON event stream as it arrives ----

    function streamJob() {
      if (watch.stopped) return;
      fetchToken(function (token) {
        if (watch.stopped) return;
        if (!token) {
          pollJob('no token for the stream');
          return;
        }
        let switched = false;
        function fallBack(reason) {
          if (switched || watch.stopped) return;
          switched = true;
          clearTimeout(watch.timer);
          if (watch.request) watch.request.abort();
          pollJob(reason);
        }
        watch.timer = setTimeout(function () {
          fallBack('no stream message within ' + STREAM_FIRST_MESSAGE_MS + ' ms');
        }, STREAM_FIRST_MESSAGE_MS);

        watch.request = GM_xmlhttpRequest({
          method: 'GET',
          url: SERVER + '/jobs/' + encodeURIComponent(jobId) + '/events',
          headers: { 'Authorization': 'Bearer ' + token },
          responseType: 'stream',
          timeout: limitMs,
          onloadstart: async function (response) {
            const stream = response && response.response;
            if (!stream || typeof stream.getReader !== 'function') {
              fallBack('stream responses are not available');
              return;
            }
            const reader = stream.getReader();
            const decoder = new TextDecoder();
            let buffered = '';
            try {
              while (!watch.stopped && !switched) {
                const chunk = await reader.read();
                if (chunk.done) break;
                buffered += decoder.decode(chunk.value, { stream: true });
                // NDJSON: one JSON message per line.
                let end = buffered.indexOf('\n');
                while (end !== -1) {
                  const line = buffered.slice(0, end).trim();
                  buffered = buffered.slice(end + 1);
                  if (line) {
                    clearTimeout(watch.timer);
                    // A failure to draw a message is not a failure of the
                    // stream, so it must not switch the button to polling.
                    try {
                      deliver(JSON.parse(line));
                    } catch (e) {
                      LOG('could not show job message:', line, e);
                    }
                  }
                  end = buffered.indexOf('\n');
                }
              }
            } catch (e) {
              fallBack('stream read failed: ' + e);
              return;
            }
            if (!watch.stopped) fallBack('stream ended before the job did');
          },
          onerror: function () {
            fallBack('stream request failed');
          },
          ontimeout: function () {
            if (!watch.stopped) failTimeout();
          }
        });
      });
    }

    // ---- fallback: ask for the job once a second ----

    function pollJob(reason) {
      if (watch.stopped) return;
      LOG('following job', jobId, 'by polling:', reason);
      poll();
    }

    function next() {
      if (watch.stopped) return;
      if (timedOut()) {
        failTimeout();
        return;
      }
      watch.timer = setTimeout(poll, POLL_MS);
    }

    // Magpie stopped answering. The job is saved and carries on when Magpie
    // is back, so keep trying; after a while, say what to do.
    function lostContact(detail) {
      failures += 1;
      LOG('lost contact with Magpie:', detail);
      if (failures === POLL_FAILURES_ALLOWED) {
        setLabel(btn, '⌛ Reconnecting to Magpie…', { disabled: true, color: '#3f3f3f' });
        showStashed('Magpie stopped answering.', { tone: 'warn',
          detail: 'Open the Magpie app if it isn\'t running. This download picks up where it left off.' });
      }
      watch.timer = setTimeout(poll, failures < POLL_FAILURES_ALLOWED ? POLL_MS : 5000);
    }

    function poll() {
      if (watch.stopped) return;
      fetchToken(function (token) {
        if (watch.stopped) return;
        if (!token) {
          lostContact('no token (is the server running?)');
          return;
        }
        watch.request = GM_xmlhttpRequest({
          method: 'GET',
          url: SERVER + '/jobs/' + encodeURIComponent(jobId),
          headers: { 'Authorization': 'Bearer ' + token },
          onload: function (response) {
            if (watch.stopped) return;
            // A restarted server has a new token; fetch it on the next poll.
            if (response.status === 401) {
              cachedToken = null;
              lostContact('server restarted');
              return;
            }
            let job = null;
            try { job = JSON.parse(response.responseText); } catch (e) {}
            if (response.status !== 200 || !job || !job.message) {
              stop();
              LOG('job unreadable:', response.status, response.responseText);
              setFailure(btn, '⚠️ Not saved');
              showStashed('Magpie lost track of this download.', { tone: 'error',
                actions: [{ label: 'Stash Again', primary: true, run: function () { retryAction(btn).run(); } }] });
              return;
            }
            failures = 0;
            deliver(job.message);
            next();
          },
          onerror: function (response) {
            if (watch.stopped) return;
            lostContact(response && response.statusText ? response.statusText : 'connection failed');
          }
        });
      });
    }

    LOG('following job', jobId, 'by stream');
    streamJob();
  }

  // On page load, show the newest stash of this video (kind 'video') or this
  // playlist (kind 'playlist') if it is still running or finished recently.
  // Silent when there is none, or the server is down: nothing was asked yet.
  function reattach(btn, kind) {
    fetchToken(function (token) {
      if (!token) return;
      GM_xmlhttpRequest({
        method: 'GET',
        url: SERVER + '/jobs?url=' + encodeURIComponent(location.href),
        headers: { 'Authorization': 'Bearer ' + token },
        onload: function (response) {
          if (response.status !== 200 || !btn.isConnected) return;
          let found = null;
          try { found = JSON.parse(response.responseText); } catch (e) { return; }
          const job = found && found[kind];
          if (!job) return;
          LOG('reattaching', kind, 'button to job', job.id, '(' + job.state + ')');
          btn._last = { url: job.url, format: job.format, playlist: job.playlist, folder: job.folder || undefined,
            record: job.record ? job.record.fields : { title: job.name },
            entries: job.record && job.record.entries ? job.record.entries : undefined };
          const finished = job.state === 'done' || job.state === 'failed';
          watchJob(btn, job.id, job.playlist, finished ? job.updated_at : null);
        }
      });
    });
  }

  // ---- Build button ---------------------------------------------------------

  function buildButton() {
    const wrap = document.createElement('div');
    wrap.className = CLASS;
    wrap.style.cssText = `
      margin: 0 0 0 8px;
      height: 36px;
      border-radius: 18px;
      border: none;
      background: rgba(255,255,255,0.1);
      color: #fff;
      font-size: 14px;
      font-weight: 500;
      font-family: "Roboto", "Arial", sans-serif;
      transition: background 120ms ease;
      display: inline-flex !important;
      align-items: center;
      align-self: center;
      justify-content: center;
      visibility: hidden;
      opacity: 1 !important;
      position: relative;
      flex-shrink: 0;
      white-space: nowrap;
      box-sizing: border-box;
      overflow: hidden;
    `;

    const main = document.createElement('div');
    main.className = 'magpie-main';
    main.style.cssText = `
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 0 16px;
      height: 100%;
      cursor: pointer;
    `;

    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', '20');
    svg.setAttribute('height', '20');
    svg.style.cssText = 'fill: currentColor; flex-shrink: 0; pointer-events: none;';
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', ICON_PATH);
    svg.appendChild(path);

    const span = document.createElement('span');
    span.className = 'magpie-label';
    span.textContent = BASE_LABEL;

    main.appendChild(svg);
    main.appendChild(span);
    wrap.appendChild(main);

    main.addEventListener('mouseenter', () => {
      if (!wrap._disabled) main.style.background = 'rgba(255,255,255,0.1)';
    });
    main.addEventListener('mouseleave', () => {
      main.style.background = 'transparent';
    });

    main.addEventListener('click', () => {
      if (wrap._disabled) return;
      const id = new URLSearchParams(location.search).get('v');
      openForm(wrap, id ? 'https://www.youtube.com/watch?v=' + id : location.href);
    });

    wrap._defaultLabel = BASE_LABEL;

    return wrap;
  }

  // ---- Playlist button ------------------------------------------------------

  function buildPlaylistButton() {
    const wrap = document.createElement('div');
    wrap.className = PLAYLIST_CLASS;
    wrap.style.cssText = `
      display: inline-flex;
      align-items: center;
      height: 32px;
      border-radius: 16px;
      background: rgba(255,255,255,0.1);
      color: #fff;
      font-size: 13px;
      font-weight: 500;
      font-family: "Roboto", "Arial", sans-serif;
      transition: background 120ms ease;
      white-space: nowrap;
      margin-left: 8px;
      box-sizing: border-box;
      user-select: none;
      flex-shrink: 0;
      overflow: hidden;
    `;

    const main = document.createElement('div');
    main.className = 'magpie-main';
    main.style.cssText = `
      display: flex;
      align-items: center;
      gap: 4px;
      padding: 0 12px;
      height: 100%;
      cursor: pointer;
    `;

    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', '16');
    svg.setAttribute('height', '16');
    svg.style.cssText = 'fill: currentColor; flex-shrink: 0; pointer-events: none;';
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', ICON_PATH);
    svg.appendChild(path);

    const span = document.createElement('span');
    span.className = 'magpie-label';
    span.textContent = 'Stash Playlist';

    main.appendChild(svg);
    main.appendChild(span);
    wrap.appendChild(main);

    main.addEventListener('mouseenter', () => {
      if (!wrap._disabled) main.style.background = 'rgba(255,255,255,0.1)';
    });
    main.addEventListener('mouseleave', () => {
      main.style.background = 'transparent';
    });

    main.addEventListener('click', () => {
      if (wrap._disabled) return;
      const listId = new URLSearchParams(window.location.search).get('list');
      if (!listId) {
        flash(wrap, '⚠️ Open a playlist first', '#7a2a2a', 3000);
        return;
      }
      openForm(wrap, 'https://www.youtube.com/playlist?list=' + listId);
    });

    wrap._defaultLabel = 'Stash Playlist';

    return wrap;
  }

  function injectPlaylistButton() {
    if (document.querySelector('.' + PLAYLIST_CLASS)) return;
    const params = new URLSearchParams(location.search);
    if (!params.get('list')) return;

    const panel = document.querySelector('ytd-playlist-panel-renderer');
    if (!panel) return;

    const controls =
      panel.querySelector('#playlist-action-menu') ||
      panel.querySelector('#top-level-buttons-computed');

    if (controls) {
      const overflow =
        controls.querySelector(':scope > yt-button-shape:last-of-type') ||
        controls.querySelector(':scope > yt-icon-button:last-of-type');
      const btn = buildPlaylistButton();
      if (overflow) {
        controls.insertBefore(btn, overflow);
      } else {
        controls.appendChild(btn);
      }
      LOG('playlist button injected into controls');
      reattach(btn, 'playlist');
      return;
    }

    const header = panel.querySelector('#header-description, #header, .header');
    if (header) {
      const btn = buildPlaylistButton();
      header.appendChild(btn);
      LOG('playlist button injected into header');
      reattach(btn, 'playlist');
    }
  }

  // ---- Injection strategies (tried in order) --------------------------------
  //
  // The action bar containers (#top-level-buttons-computed, ytd-menu-renderer,
  // #actions) all hard-clip their contents via overflow + fixed sizing.
  // If a strategy produces a clipped button, the visibility check removes it
  // and the retry loop (setInterval + MutationObserver) will try again.

  function tryStrategies() {
    const strategies = [
      function () {
        const menu =
          document.querySelector('ytd-watch-metadata ytd-menu-renderer') ||
          document.querySelector('#actions ytd-menu-renderer');
        if (!menu) return null;
        const overflow =
          menu.querySelector(':scope > yt-button-shape:last-of-type') ||
          menu.querySelector(':scope > yt-icon-button');
        if (!overflow) return null;
        return { insert: (btn) => menu.insertBefore(btn, overflow), label: 'before overflow in ytd-menu-renderer' };
      },
      function () {
        const actions =
          document.querySelector('ytd-watch-metadata #actions') ||
          document.querySelector('#actions');
        if (!actions || !actions.parentNode) return null;
        const row = actions.parentNode;
        if (row === document.body || row === document.documentElement) return null;
        return { insert: (btn) => actions.insertAdjacentElement('afterend', btn), label: 'after #actions in row' };
      },
      function () {
        const sub =
          document.querySelector('#owner #subscribe-button') ||
          document.querySelector('#owner ytd-subscribe-button-renderer');
        if (!sub) return null;
        return { insert: (btn) => sub.insertAdjacentElement('afterend', btn), label: 'after #subscribe-button' };
      },
      function () {
        const owner =
          document.querySelector('ytd-watch-metadata #owner') ||
          document.querySelector('#owner');
        if (!owner) return null;
        return { insert: (btn) => owner.appendChild(btn), label: 'appended to #owner' };
      },
    ];

    for (const strat of strategies) {
      const result = strat();
      if (result) return result;
    }
    return null;
  }

  // ---- Injection logic ------------------------------------------------------

  let lastInjectedUrl = null;

  function inject() {
    if (!location.pathname.startsWith('/watch')) return;

    if (lastInjectedUrl !== null && location.href !== lastInjectedUrl) {
      document.querySelectorAll('.' + CLASS).forEach((b) => { stopWatching(b); b.remove(); });
      const stale = document.getElementById(STATUS_ID);
      if (stale) stale.remove();
      document.querySelectorAll('.' + PLAYLIST_CLASS).forEach((b) => { stopWatching(b); b.remove(); });
    }

    injectPlaylistButton();

    if (document.querySelector('.' + CLASS)) return;

    const strategy = tryStrategies();
    if (!strategy) {
      if (!inject._loggedNoTarget || Date.now() - inject._loggedNoTarget > 5000) {
        LOG('no target yet on', location.pathname + location.search);
        inject._loggedNoTarget = Date.now();
      }
      return;
    }

    const btn = buildButton();
    strategy.insert(btn);
    lastInjectedUrl = location.href;
    LOG('button injected:', strategy.label);

    // Verify visibility after layout settles — if clipped, remove and let retry loop handle it
    requestAnimationFrame(() => { requestAnimationFrame(() => {
      if (!btn.isConnected) return;
      const r = btn.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) {
        btn.style.visibility = 'visible';
        LOG('button visible at', Math.round(r.x) + ',' + Math.round(r.y),
            Math.round(r.width) + 'x' + Math.round(r.height));
        // Only a button that stays gets reattached, so a clipped attempt
        // that is about to be removed never opens a stream.
        reattach(btn, 'video');
        return;
      }
      LOG('button clipped via', strategy.label, '— removing, will retry');
      stopWatching(btn);
      btn.remove();
    }); });
  }

  inject();
  setInterval(inject, 300);

  // YouTube fires these during SPA navigation at different stages of DOM rebuild.
  for (const evt of ['yt-navigate-finish', 'yt-page-data-updated']) {
    document.addEventListener(evt, () => {
      setTimeout(inject, 0);
      setTimeout(inject, 100);
      setTimeout(inject, 300);
      setTimeout(inject, 700);
      setTimeout(inject, 1500);
      setTimeout(inject, 3000);
    });
  }

  new MutationObserver(inject).observe(document.body, { childList: true, subtree: true });
})();
