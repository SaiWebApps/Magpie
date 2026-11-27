// ==UserScript==
// @name         Magpie
// @namespace    com.magpie.stash
// @version      2.10.0
// @description  One-click YouTube audio/video stash via local server
// @match        https://www.youtube.com/*
// @match        https://youtube.com/*
// @grant        GM_xmlhttpRequest
// @connect      127.0.0.1
// @run-at       document-idle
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

  const FORMATS = { mp3: 'Audio (MP3)', mp4: 'Video (MP4)' };
  function getFormat(key) { try { return localStorage.getItem(key || 'magpie-format') || 'mp3'; } catch (e) { return 'mp3'; } }
  function setFormat(fmt, key) { try { localStorage.setItem(key || 'magpie-format', fmt); } catch (e) {} }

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
    attachErrorTip(el);
    return el;
  }

  // The line under the video: what happened, the reason in plain words, and
  // the buttons that help. tone is 'ok', 'warn' or 'error'.
  function showStashed(message, opts = {}) {
    const el = ensureStatusEl();
    el.replaceChildren();
    el.title = '';
    el._error = '';
    hideErrorTip();

    const tone = opts.tone || (opts.failed ? 'error' : 'ok');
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
    const divider = btn.querySelector('.magpie-divider');
    const chev = btn.querySelector('.magpie-chevron');
    const main = btn.querySelector('.magpie-main');
    if (span) span.textContent = text;
    const isDefault = text === (btn._defaultLabel || BASE_LABEL);
    // A stuck failure keeps the format dropdown reachable, so the next attempt
    // can use a different format without waiting for the label to reset.
    const showChevron = isDefault || !!opts.keepChevron;
    if (svg) svg.style.display = isDefault ? '' : 'none';
    if (divider) divider.style.display = showChevron ? '' : 'none';
    if (chev) chev.style.display = showChevron ? '' : 'none';
    if (main) main.style.paddingRight = showChevron ? '12px' : '16px';
    btn._disabled = !!opts.disabled;
    btn.style.opacity = opts.disabled ? '0.85' : '1';
    btn.style.cursor = opts.disabled ? 'wait' : 'pointer';
    if (opts.color) btn.style.background = opts.color;
  }

  function flash(btn, text, color, ms = 2500) {
    setLabel(btn, text, { color });
    setTimeout(() => setLabel(btn, btn._defaultLabel || BASE_LABEL, { color: 'rgba(255,255,255,0.1)' }), ms);
  }

  // ---- Error tooltip --------------------------------------------------------
  //
  // A native title= tooltip waits about a second before appearing and is easy
  // to miss, so an error can look as if it was never shown. This one shows on
  // the first hover with no delay.

  const TIP_ID = 'magpie-error-tip';

  function hideErrorTip() {
    const tip = document.getElementById(TIP_ID);
    if (tip) tip.remove();
  }

  function showErrorTip(anchor, text) {
    hideErrorTip();
    if (!text || !anchor || !anchor.isConnected) return;

    const tip = document.createElement('div');
    tip.id = TIP_ID;
    tip.textContent = String(text);
    tip.style.cssText = `
      position: fixed;
      top: 0;
      left: 0;
      max-width: 460px;
      background: #1c1c1c;
      color: rgba(255,255,255,0.92);
      border: 1px solid rgba(255,255,255,0.16);
      border-left: 3px solid #f87171;
      border-radius: 8px;
      padding: 10px 12px;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12px;
      line-height: 1.55;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
      z-index: 2147483647;
      box-shadow: 0 8px 24px rgba(0,0,0,0.55);
      pointer-events: none;
    `;
    document.body.appendChild(tip);

    // Measure first, then place, so a tall error near the bottom of the window
    // flips above the button instead of running off screen.
    const a = anchor.getBoundingClientRect();
    const t = tip.getBoundingClientRect();
    let top = a.bottom + 8;
    if (top + t.height > window.innerHeight - 8) top = a.top - t.height - 8;
    let left = a.left;
    if (left + t.width > window.innerWidth - 8) left = window.innerWidth - t.width - 8;
    tip.style.top = Math.max(8, top) + 'px';
    tip.style.left = Math.max(8, left) + 'px';
    return tip;
  }

  function attachErrorTip(el) {
    el.addEventListener('mouseenter', () => {
      if (el._error) showErrorTip(el, el._error);
    });
    el.addEventListener('mouseleave', hideErrorTip);
  }

  // Failures stay put. A message that clears itself after a few seconds takes
  // the reason with it, so the button holds the failed state until the next
  // stash and keeps the full error one hover away.
  function setFailure(btn, text, detail, color = '#7a2a2a') {
    setLabel(btn, text, { color, keepChevron: true });
    btn._failed = true;
    btn._error = detail ? String(detail) : '';
    btn.title = btn._error;  // fallback if the custom tip fails to mount
    if (detail) console.error('[Magpie]', detail);
  }

  function clearFailure(btn) {
    btn._failed = false;
    btn._error = '';
    btn.title = '';
    hideErrorTip();
  }

  // Backup outcomes that keep the button out of ✅: the file saved locally,
  // but iBroadcast does not have it. The server sends the reason with each.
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
      const last = btn._last;
      if (last) stashViaServer(btn, last.url, last.name, last.format, last.playlist, last.folder);
    } };
  }

  // The buttons for a failure the server explained with an action.
  function actionsFor(btn, action) {
    if (action === 'connect_ibroadcast') return [connectAction()];
    if (action === 'retry') return [retryAction(btn)];
    if (action === 'pick_folder') return [{ label: 'Choose a Folder', primary: true, run: function () {
      const chev = btn.querySelector('.magpie-chevron');
      if (chev) showFormatPopover(btn, chev, btn._formatKey);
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
  // (see reattach). folder is a library folder chosen in the menu for this
  // one stash, or null for the default.
  // How long to wait for Magpie to answer before saying it isn't running.
  const STARTING_WAIT_MS = 30000;

  function magpieNotRunning(btn) {
    setFailure(btn, '⚠️ Magpie isn\'t running', '');
    showStashed('Magpie isn\'t running.', { tone: 'error',
      detail: 'Open the Magpie app (it lives in the menu bar), then try again.', actions: [retryAction(btn)] });
  }

  function stashViaServer(btn, url, name, format, playlist, folder, retried, waitedSince) {
    clearFailure(btn);
    btn._folder = null;  // a folder choice covers one stash only
    btn._last = { url: url, name: name, format: format, playlist: playlist, folder: folder };
    setLabel(btn, '⌛ Starting…', { disabled: true, color: '#3f3f3f' });
    LOG('sending stash request to local server', { url, name, folder });

    fetchToken(function (token) {
      if (!token) {
        // Magpie may be starting up: wait for it rather than failing at once.
        const since = waitedSince || Date.now();
        if (Date.now() - since < STARTING_WAIT_MS) {
          setLabel(btn, '⌛ Starting Magpie…', { disabled: true, color: '#3f3f3f' });
          setTimeout(function () { stashViaServer(btn, url, name, format, playlist, folder, retried, since); }, 2000);
          return;
        }
        LOG('no auth token available');
        magpieNotRunning(btn);
        return;
      }

      GM_xmlhttpRequest({
        method: 'POST',
        url: SERVER + '/jobs',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': 'Bearer ' + token
        },
        data: JSON.stringify({ url: url, name: name, format: format, playlist: !!playlist, folder: folder || undefined }),
        onload: function (response) {
          // A restarted server has a new token; fetch it and try once more.
          if (response.status === 401 && !retried) {
            cachedToken = null;
            stashViaServer(btn, url, name, format, playlist, folder, true);
            return;
          }
          let job = null;
          try { job = JSON.parse(response.responseText); } catch (e) {}
          if (response.status !== 202 || !job || !job.id) {
            LOG('could not create job:', response.status, response.responseText);
            const explained = job && job.action && job.error;
            setFailure(btn, '⚠️ Not saved', '');
            showStashed(explained ? job.error : 'Magpie couldn\'t start this download.', { tone: 'error',
              actions: explained ? actionsFor(btn, job.action) : [retryAction(btn)] });
            return;
          }
          LOG('job created:', job.id);
          watchJob(btn, job.id, playlist);
        },
        onerror: function () {
          LOG('request error: Magpie did not answer');
          cachedToken = null;
          stashViaServer(btn, url, name, format, playlist, folder, retried, waitedSince || Date.now());
        }
      });
    });
  }

  function stopWatching(btn) {
    if (btn && btn._watch) {
      btn._watch.abort();
      btn._watch = null;
    }
  }

  // Follow one job's progress on btn until its done message. A job that has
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
          // Downloading has finished by this point, so drop the "12/12 — "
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
        // A result from an earlier visit says when it happened, and leaves the
        // button ready for a new stash.
        const when = earlierAt ? 'At ' + new Date(earlierAt * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) + ': ' : '';
        const warning = msg.ok && BACKUP_WARNINGS[msg.backup_status];
        if (warning) {
          // The file saved fine, but iBroadcast doesn't have it yet.
          LOG('saved, but not in iBroadcast:', msg.path, msg.backup_status);
          const actions = msg.backup_status === 'no_login' ? [connectAction(), stopBackupsAction()]
            : msg.backup_action === 'connect_ibroadcast' ? [connectAction()] : [];
          const detail = msg.backup_status === 'failed' && msg.backup_action === 'retry'
            ? msg.backup_error + ' You can upload it again from the Sync view in Magpie.' : msg.backup_error;
          if (earlierAt) setLabel(btn, btn._defaultLabel || BASE_LABEL, { color: 'rgba(255,255,255,0.1)' });
          else setLabel(btn, warning, { color: '#2a6a2a', keepChevron: true });
          showStashed(when + msg.message + '.', { tone: 'warn', detail: detail, actions: actions });
        } else if (msg.ok) {
          LOG('saved:', msg.path);
          if (earlierAt) setLabel(btn, btn._defaultLabel || BASE_LABEL, { color: 'rgba(255,255,255,0.1)' });
          else setLabel(btn, msg.partial ? '⚠️ Partly saved' : '✅ Saved', { color: msg.partial ? '#7a5a1a' : '#2a6a2a', keepChevron: true });
          showStashed(when + msg.message + '.', { tone: msg.partial ? 'warn' : 'ok',
            actions: msg.partial ? [retryAction(btn)] : [] });
        } else {
          LOG('server error:', msg.error);
          if (earlierAt) setLabel(btn, btn._defaultLabel || BASE_LABEL, { color: 'rgba(255,255,255,0.1)' });
          else setFailure(btn, '⚠️ Not saved', '');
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
              setFailure(btn, '⚠️ Not saved', '');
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
          btn._last = { url: job.url, name: job.name, format: job.format, playlist: job.playlist, folder: job.folder };
          const finished = job.state === 'done' || job.state === 'failed';
          watchJob(btn, job.id, job.playlist, finished ? job.updated_at : null);
        }
      });
    });
  }

  // ---- Library folders ------------------------------------------------------
  //
  // The folders a stash can save into, as GET /folders lists them. The list
  // is fetched each time a menu opens, so a folder added in the app shows up
  // straight away; lastFolders keeps the latest copy for the prompt text.

  let lastFolders = null;

  function fetchFolders(callback, retried) {
    fetchToken(function (token) {
      if (!token) { callback(null); return; }
      GM_xmlhttpRequest({
        method: 'GET',
        url: SERVER + '/folders',
        headers: { 'Authorization': 'Bearer ' + token },
        onload: function (response) {
          if (response.status === 401 && !retried) {
            cachedToken = null;
            fetchFolders(callback, true);
            return;
          }
          let data = null;
          try { data = JSON.parse(response.responseText); } catch (e) {}
          if (response.status !== 200 || !data || !Array.isArray(data.folders)) {
            LOG('could not list folders:', response.status);
            callback(null);
            return;
          }
          lastFolders = data.folders;
          callback(lastFolders);
        },
        onerror: function () { callback(null); }
      });
    });
  }

  function defaultFolder(folders, format) {
    const key = format === 'mp4' ? 'video_default' : 'audio_default';
    return (folders || []).find((f) => f[key]) || null;
  }

  // " to Music" for the prompt, naming where this stash will be saved.
  function destinationText(btn, format) {
    const folders = lastFolders || [];
    const chosen = btn._folder && folders.find((f) => f.path === btn._folder);
    const target = chosen || defaultFolder(folders, format);
    return target ? ' to ' + target.name : '';
  }

  // ---- Format popover -------------------------------------------------------

  function showFormatPopover(btn, anchor, formatKey) {
    const existing = document.getElementById('magpie-format-popover');
    if (existing) { existing.remove(); return; }

    const rect = anchor.getBoundingClientRect();
    const popover = document.createElement('div');
    popover.id = 'magpie-format-popover';
    popover.style.cssText = `
      position: fixed;
      top: ${rect.bottom + 4}px;
      left: ${rect.left + rect.width / 2}px;
      transform: translateX(-50%);
      background: #282828;
      border: 1px solid rgba(255,255,255,0.15);
      border-radius: 8px;
      padding: 4px 0;
      z-index: 2147483647;
      box-shadow: 0 4px 16px rgba(0,0,0,0.4);
      font-family: "Roboto", "Arial", sans-serif;
      font-size: 14px;
      min-width: 140px;
    `;

    const current = getFormat(formatKey);

    for (const [fmt, label] of Object.entries(FORMATS)) {
      const item = document.createElement('div');
      item.textContent = (fmt === current ? '✓ ' : '\u2003') + label;
      item.style.cssText = `
        padding: 8px 16px;
        color: ${fmt === current ? '#3ea6ff' : 'rgba(255,255,255,0.85)'};
        cursor: pointer;
        white-space: nowrap;
      `;
      item.addEventListener('mouseenter', () => { item.style.background = 'rgba(255,255,255,0.1)'; });
      item.addEventListener('mouseleave', () => { item.style.background = 'transparent'; });
      item.addEventListener('click', () => {
        setFormat(fmt, formatKey);
        popover.remove();
        LOG('format set to', fmt);
      });
      popover.appendChild(item);
    }

    // Save to: the library folders, with this format's default marked. The
    // section uses the format items' hover shading and current-choice colour.
    fetchFolders(function (folders) {
      if (!folders || !folders.length || !popover.isConnected) return;
      const def = defaultFolder(folders, current);
      const chosen = btn._folder || (def && def.path);

      const divider = document.createElement('div');
      divider.style.cssText = 'border-top: 1px solid rgba(255,255,255,0.12); margin: 4px 0;';
      const label = document.createElement('div');
      label.textContent = 'Save to';
      label.style.cssText = 'padding: 8px 16px 2px; font-size: 12px; color: rgba(255,255,255,0.5);';
      popover.appendChild(divider);
      popover.appendChild(label);

      for (const folder of folders) {
        const item = document.createElement('div');
        const isDefault = def && folder.path === def.path;
        item.textContent = (folder.path === chosen ? '✓ ' : '\u2003') + folder.name + (isDefault ? ' (usual folder)' : '') +
          (folder.exists ? '' : ' (can\'t be found)');
        item.title = folder.exists ? folder.display : 'Magpie can\'t find this folder. Fix it in the Magpie app.';
        item.style.cssText = `
          padding: 8px 16px;
          color: ${!folder.exists ? 'rgba(255,255,255,0.35)' : folder.path === chosen ? '#3ea6ff' : 'rgba(255,255,255,0.85)'};
          cursor: ${folder.exists ? 'pointer' : 'default'};
          white-space: nowrap;
        `;
        if (folder.exists) {
          item.addEventListener('mouseenter', () => { item.style.background = 'rgba(255,255,255,0.1)'; });
          item.addEventListener('mouseleave', () => { item.style.background = 'transparent'; });
          item.addEventListener('click', () => {
            btn._folder = isDefault ? null : folder.path;
            popover.remove();
            LOG('next stash saves to', folder.path);
          });
        }
        popover.appendChild(item);
      }
    });

    document.body.appendChild(popover);

    const dismiss = (e) => {
      if (!popover.contains(e.target) && !anchor.contains(e.target)) {
        popover.remove();
        document.removeEventListener('click', dismiss, true);
      }
    };
    setTimeout(() => document.addEventListener('click', dismiss, true), 0);
  }

  // ---- Duplicate check + resolution dialog ---------------------------------

  function checkDupe(token, name, format, folder, callback) {
    GM_xmlhttpRequest({
      method: 'POST',
      url: SERVER + '/check-dupe',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': 'Bearer ' + token
      },
      data: JSON.stringify({ name: name, format: format, folder: folder || undefined }),
      onload: function (response) {
        try {
          var data = JSON.parse(response.responseText);
          callback(data);
        } catch (e) {
          callback({ duplicate: false });
        }
      },
      onerror: function () {
        callback({ duplicate: false });
      }
    });
  }

  const DUPE_DIALOG_ID = 'magpie-dupe-dialog';

  function showDupeDialog(name, foundIn, folderName, onOverwrite, onRename, onCancel) {
    var old = document.getElementById(DUPE_DIALOG_ID);
    if (old) old.remove();

    var here = foundIn.indexOf('local') !== -1, there = foundIn.indexOf('ibroadcast') !== -1;
    var where = here && there ? 'in ' + folderName + ' on this Mac and in iBroadcast'
      : here ? 'in ' + folderName + ' on this Mac' : 'in iBroadcast';

    var overlay = document.createElement('div');
    overlay.id = DUPE_DIALOG_ID;
    overlay.style.cssText =
      'position:fixed;inset:0;background:rgba(0,0,0,0.55);z-index:2147483647;' +
      'display:flex;align-items:center;justify-content:center;';

    var box = document.createElement('div');
    box.style.cssText =
      'background:#1e1e1e;border:1px solid rgba(255,255,255,0.15);border-radius:14px;' +
      'padding:24px 28px 20px;max-width:420px;width:90%;color:rgba(255,255,255,0.9);' +
      'font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",sans-serif;' +
      'font-size:14px;line-height:1.5;box-shadow:0 12px 40px rgba(0,0,0,0.6);';

    var title = document.createElement('div');
    title.textContent = 'You already have this song';
    title.style.cssText = 'font-size:16px;font-weight:600;margin-bottom:8px;';

    var msg = document.createElement('div');
    msg.style.cssText = 'color:rgba(255,255,255,0.7);margin-bottom:20px;word-break:break-word;';
    function bold(text) {
      var b = document.createElement('b');
      b.style.color = 'rgba(255,255,255,0.9)';
      b.textContent = text;
      return b;
    }
    // Built from nodes rather than innerHTML: YouTube enforces Trusted Types,
    // which rejects every innerHTML assignment made by a script.
    msg.append(bold(name), ' is already ' + where + '. ',
      here ? 'Replace swaps the copy on this Mac for this one.'
           : 'Stashing it again saves it on this Mac and uploads a second copy to iBroadcast.');

    var btnRow = document.createElement('div');
    btnRow.style.cssText = 'display:flex;gap:8px;justify-content:flex-end;';

    function makeBtn(label, bg, fg) {
      var b = document.createElement('button');
      b.textContent = label;
      b.style.cssText =
        'padding:8px 16px;border:none;border-radius:8px;font-size:13px;font-weight:500;' +
        'cursor:pointer;font-family:inherit;background:' + bg + ';color:' + fg + ';';
      b.addEventListener('mouseenter', function () { b.style.opacity = '0.85'; });
      b.addEventListener('mouseleave', function () { b.style.opacity = '1'; });
      return b;
    }

    var cancelBtn = makeBtn('Cancel', 'rgba(255,255,255,0.1)', 'rgba(255,255,255,0.8)');
    var renameBtn = makeBtn('Use Another Name', 'rgba(255,255,255,0.1)', '#3ea6ff');
    var overwriteBtn = makeBtn(here ? 'Replace' : 'Stash Anyway', here ? '#b33' : 'rgba(255,255,255,0.18)', '#fff');

    function dismiss() { overlay.remove(); }

    cancelBtn.addEventListener('click', function () { dismiss(); onCancel(); });
    renameBtn.addEventListener('click', function () { dismiss(); onRename(); });
    overwriteBtn.addEventListener('click', function () { dismiss(); onOverwrite(); });

    overlay.addEventListener('click', function (e) {
      if (e.target === overlay) { dismiss(); onCancel(); }
    });

    btnRow.appendChild(cancelBtn);
    btnRow.appendChild(renameBtn);
    btnRow.appendChild(overwriteBtn);
    box.appendChild(title);
    box.appendChild(msg);
    box.appendChild(btnRow);
    overlay.appendChild(box);
    document.body.appendChild(overlay);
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
      padding: 0 12px 0 16px;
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

    const divider = document.createElement('div');
    divider.className = 'magpie-divider';
    divider.style.cssText = 'width: 1px; height: 16px; background: rgba(255,255,255,0.2); flex-shrink: 0;';

    const chevron = document.createElement('div');
    chevron.className = 'magpie-chevron';
    chevron.style.cssText = `
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 0 10px;
      height: 100%;
      cursor: pointer;
    `;

    const chevSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    chevSvg.setAttribute('viewBox', '0 0 24 24');
    chevSvg.setAttribute('width', '16');
    chevSvg.setAttribute('height', '16');
    chevSvg.style.cssText = 'fill: currentColor; pointer-events: none;';
    const chevPath = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    chevPath.setAttribute('d', 'M7 10l5 5 5-5z');
    chevSvg.appendChild(chevPath);
    chevron.appendChild(chevSvg);

    wrap.appendChild(main);
    wrap.appendChild(divider);
    wrap.appendChild(chevron);

    main.addEventListener('mouseenter', () => {
      if (!wrap._disabled) main.style.background = 'rgba(255,255,255,0.1)';
    });
    main.addEventListener('mouseleave', () => {
      main.style.background = 'transparent';
    });

    chevron.addEventListener('mouseenter', () => {
      if (!wrap._disabled) chevron.style.background = 'rgba(255,255,255,0.1)';
    });
    chevron.addEventListener('mouseleave', () => {
      chevron.style.background = 'transparent';
    });

    main.addEventListener('click', () => {
      if (wrap._disabled) return;
      const existing = document.getElementById('magpie-format-popover');
      if (existing) existing.remove();
      const format = getFormat(wrap._formatKey);
      const ext = '.' + format;
      const url = window.location.href;
      const rawTitle = document.title.replace(/ - YouTube$/, '').trim();
      const safeDefault = rawTitle.replace(/[\/\\:*?"<>|]/g, '').trim();
      const folder = wrap._folder || null;

      function promptAndStash(defaultName) {
        const filename = window.prompt('Save' + destinationText(wrap, format) + ' as:\n(Tip: “Album_Song title” files it under that album.)', defaultName);
        if (!filename) return;
        const cleaned = filename.trim();
        if (!cleaned) return;

        fetchToken(function (token) {
          if (!token) {
            stashViaServer(wrap, url, cleaned, format, false, folder);
            return;
          }
          checkDupe(token, cleaned, format, folder, function (result) {
            if (!result.duplicate) {
              stashViaServer(wrap, url, cleaned, format, false, folder);
              return;
            }
            showDupeDialog(cleaned, result.found_in, destinationText(wrap, format).slice(4) || 'your folder',
              function () { stashViaServer(wrap, url, cleaned, format, false, folder); },
              function () { promptAndStash(cleaned); },
              function () {}
            );
          });
        });
      }

      promptAndStash(safeDefault);
    });

    chevron.addEventListener('click', (e) => {
      e.stopPropagation();
      if (wrap._disabled) return;
      showFormatPopover(wrap, chevron, wrap._formatKey);
    });

    wrap._formatKey = 'magpie-format';
    wrap._defaultLabel = BASE_LABEL;
    attachErrorTip(wrap);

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
      padding: 0 10px 0 12px;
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

    const divider = document.createElement('div');
    divider.className = 'magpie-divider';
    divider.style.cssText = 'width: 1px; height: 14px; background: rgba(255,255,255,0.2); flex-shrink: 0;';

    const chevron = document.createElement('div');
    chevron.className = 'magpie-chevron';
    chevron.style.cssText = `
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 0 8px;
      height: 100%;
      cursor: pointer;
    `;

    const chevSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    chevSvg.setAttribute('viewBox', '0 0 24 24');
    chevSvg.setAttribute('width', '14');
    chevSvg.setAttribute('height', '14');
    chevSvg.style.cssText = 'fill: currentColor; pointer-events: none;';
    const chevPath = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    chevPath.setAttribute('d', 'M7 10l5 5 5-5z');
    chevSvg.appendChild(chevPath);
    chevron.appendChild(chevSvg);

    wrap.appendChild(main);
    wrap.appendChild(divider);
    wrap.appendChild(chevron);

    main.addEventListener('mouseenter', () => {
      if (!wrap._disabled) main.style.background = 'rgba(255,255,255,0.1)';
    });
    main.addEventListener('mouseleave', () => {
      main.style.background = 'transparent';
    });

    chevron.addEventListener('mouseenter', () => {
      if (!wrap._disabled) chevron.style.background = 'rgba(255,255,255,0.1)';
    });
    chevron.addEventListener('mouseleave', () => {
      chevron.style.background = 'transparent';
    });

    main.addEventListener('click', () => {
      if (wrap._disabled) return;
      const existing = document.getElementById('magpie-format-popover');
      if (existing) existing.remove();
      const params = new URLSearchParams(window.location.search);
      const listId = params.get('list');
      if (!listId) {
        flash(wrap, '⚠️ Open a playlist first', '#7a2a2a', 3000);
        return;
      }
      const playlistUrl = 'https://www.youtube.com/playlist?list=' + listId;
      const panel = document.querySelector('ytd-playlist-panel-renderer');
      const titleEl = panel && (panel.querySelector('#title') || panel.querySelector('h3'));
      const playlistTitle = (titleEl && titleEl.textContent.trim()) || 'playlist';
      const safeTitle = playlistTitle.replace(/[\/\\:*?"<>|]/g, '').trim();
      const format = getFormat(wrap._formatKey);
      const ext = '.' + format;
      const folder = wrap._folder || null;
      const folderName = window.prompt('Save this playlist' + destinationText(wrap, format) + ', in a new folder named:', safeTitle);
      if (!folderName) return;
      const cleaned = folderName.trim();
      if (!cleaned) return;
      stashViaServer(wrap, playlistUrl, cleaned, format, true, folder);
    });

    chevron.addEventListener('click', (e) => {
      e.stopPropagation();
      if (wrap._disabled) return;
      showFormatPopover(wrap, chevron, wrap._formatKey);
    });

    wrap._formatKey = 'magpie-playlist-format';
    wrap._defaultLabel = 'Stash Playlist';
    attachErrorTip(wrap);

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
  //
  // Strategy A: inside ytd-menu-renderer, before the overflow "..." button.
  // Strategy B: sibling of #actions in its parent flex row.
  // Strategy C: after #subscribe-button inside #owner.
  // Strategy D: append to #owner.

  function tryStrategies() {
    const strategies = [
      // A — inside ytd-menu-renderer, before the "..." overflow button
      //     (between Save and hamburger)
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
      // B — sibling of #actions, inserted right after it in the row
      function () {
        const actions =
          document.querySelector('ytd-watch-metadata #actions') ||
          document.querySelector('#actions');
        if (!actions || !actions.parentNode) return null;
        const row = actions.parentNode;
        if (row === document.body || row === document.documentElement) return null;
        return { insert: (btn) => actions.insertAdjacentElement('afterend', btn), label: 'after #actions in row' };
      },
      // C — after subscribe button
      function () {
        const sub =
          document.querySelector('#owner #subscribe-button') ||
          document.querySelector('#owner ytd-subscribe-button-renderer');
        if (!sub) return null;
        return { insert: (btn) => sub.insertAdjacentElement('afterend', btn), label: 'after #subscribe-button' };
      },
      // D — append to #owner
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
      const popover = document.getElementById('magpie-format-popover');
      if (popover) popover.remove();
      document.querySelectorAll('.' + PLAYLIST_CLASS).forEach((b) => { stopWatching(b); b.remove(); });
      hideErrorTip();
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
  fetchFolders(function () {});  // so the first prompt can name its folder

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
