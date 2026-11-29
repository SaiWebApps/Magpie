// It builds its DOM by hand inside a
// shadow root: YouTube rejects innerHTML (Trusted Types), and its styles must
// not reach the form.
//
// host: request(method, path, body) -> Promise of the reply, rejecting with an
//       Error whose message can be shown; chooseFolder() -> Promise of a path
//       or null; onStashed(job, body); onClose().

(function () {
  'use strict';

  const FIELDS = [['title', 'Title'], ['artist', 'Artist'], ['album', 'Album'], ['track', 'Track']];
  const LABEL = Object.fromEntries(FIELDS);

  const CSS = `
    :host { all: initial; }
    * { box-sizing: border-box; }
    .overlay { position: fixed; inset: 0; z-index: 2147483646; display: flex; align-items: center; justify-content: center;
      background: rgba(0,0,0,.45); font: 13px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      color: var(--fg); --fg: #f2f2f2; --dim: rgba(255,255,255,.55); --bg: #242426; --field: rgba(255,255,255,.08);
      --line: rgba(255,255,255,.12); --hover: rgba(255,255,255,.1); --accent: #0a84ff; --danger: #ff453a; }
    @media (prefers-color-scheme: light) {
      .overlay { --fg: #1d1d1f; --dim: rgba(0,0,0,.5); --bg: #f5f5f7; --field: rgba(0,0,0,.06);
        --line: rgba(0,0,0,.12); --hover: rgba(0,0,0,.07); }
    }
    .sheet { width: 520px; max-width: calc(100vw - 32px); max-height: calc(100vh - 48px); overflow: auto;
      background: var(--bg); border: 1px solid var(--line); border-radius: 14px; padding: 18px;
      box-shadow: 0 20px 60px rgba(0,0,0,.45); }
    input { font: inherit; color: var(--fg); background: var(--field); border: 1px solid transparent; border-radius: 7px;
      padding: 6px 9px; width: 100%; outline: none; }
    input:focus { border-color: var(--accent); }
    input.big { font-size: 15px; padding: 9px 11px; }
    button { font: inherit; color: var(--fg); background: var(--field); border: none; border-radius: 7px; padding: 6px 12px; cursor: pointer; }
    button:hover:not(:disabled) { background: var(--hover); }
    button:disabled { opacity: .45; cursor: default; }
    button.primary { background: var(--accent); color: #fff; }
    button.danger { background: var(--danger); color: #fff; }
    .row { display: flex; align-items: center; gap: 8px; margin-top: 12px; }
    .grid { display: grid; grid-template-columns: 64px 1fr; gap: 8px 10px; align-items: center; margin-top: 14px; }
    .grid > label { color: var(--dim); text-align: right; }
    .seg { display: inline-flex; background: var(--field); border-radius: 8px; padding: 2px; }
    .seg button { background: transparent; padding: 4px 12px; }
    .seg button.on { background: var(--bg); box-shadow: 0 1px 2px rgba(0,0,0,.25); }
    .spin { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--line); border-top-color: var(--fg);
      animation: spin .8s linear infinite; }
    @keyframes spin { to { transform: rotate(360deg); } }
    .wrap { position: relative; }
    .track { width: 80px; }
    .picker { width: 100%; display: flex; justify-content: space-between; text-align: left; }
    .chips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    .chip { display: inline-flex; align-items: center; gap: 4px; background: var(--field); border-radius: 6px; padding: 3px 4px 3px 8px; }
    .chip input { width: 4.5em; padding: 1px 4px; background: transparent; border: 1px dashed var(--line); }
    .chip button { background: transparent; padding: 0 4px; color: var(--dim); }
    .add { padding: 3px 9px; }
    .place { color: var(--dim); word-break: break-all; }
    .entries { display: grid; grid-template-columns: 28px 1fr; gap: 4px 8px; align-items: center; max-height: 240px; overflow: auto; }
    .entries .n { color: var(--dim); text-align: right; }
    .entries .place { grid-column: 2; font-size: 12px; margin-bottom: 4px; }
    .error { color: var(--danger); margin-top: 12px; }
    .buttons { display: flex; justify-content: flex-end; gap: 8px; margin-top: 18px; }
    .menu { position: absolute; z-index: 1; left: 0; top: calc(100% + 4px); min-width: 100%; background: var(--bg);
      border: 1px solid var(--line); border-radius: 8px; padding: 4px; box-shadow: 0 8px 24px rgba(0,0,0,.35); }
    .menu .item { display: flex; gap: 8px; padding: 5px 8px; border-radius: 5px; cursor: pointer; white-space: nowrap; }
    .menu .item.hi, .menu .item:hover { background: var(--hover); }
    .menu .item.off { opacity: .4; cursor: default; background: transparent; }
    .menu .ck { width: 1em; }
    .menu .grow { flex: 1; }
    .menu .n { color: var(--dim); }
    .menu hr { border: none; border-top: 1px solid var(--line); margin: 4px 2px; }
    h2 { font-size: 15px; margin: 0 0 8px; }
    p { margin: 0; color: var(--dim); }
    p b { color: var(--fg); }
  `;

  function el(tag, props, children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (key === 'text') node.textContent = value;
      else if (key === 'class') node.className = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else if (key in node) node[key] = value;
      else node.setAttribute(key, value);
    }
    for (const child of [].concat(children || [])) if (child) node.append(child);
    return node;
  }

  function isWebLink(text) {
    try { const u = new URL(text); return u.protocol === 'https:' || u.protocol === 'http:'; } catch (e) { return false; }
  }

  function isPlaylistLink(text) {
    try { const u = new URL(text); return !u.searchParams.get('v') && !!u.searchParams.get('list'); } catch (e) { return false; }
  }

  function counted(values) {
    const counts = new Map();
    for (const v of values) if (v) counts.set(v, (counts.get(v) || 0) + 1);
    return [...counts].map(([name, count]) => ({ name, count })).sort((a, b) => b.count - a.count);
  }

  function open(host, start) {
    const s = {
      url: (start && start.url) || '', format: 'mp3', playlist: false,
      title: '', artist: '', album: '', track: '', entries: [],
      typed: { title: false, artist: false, album: false, track: false },
      folder: null, folders: [], rule: [{ field: 'title' }], albumFolders: false,
      albums: [], artists: [], looking: 0, preview: { places: [], found_in: [] }, error: '', dupe: null,
    };
    let lookup = 0, previewTimer = 0, lookTimer = 0, closed = false, menu = null;

    const root = el('div');
    const shadow = root.attachShadow({ mode: 'open' });
    shadow.append(el('style', { text: CSS }));
    const overlay = el('div', { class: 'overlay', onmousedown: (e) => { if (e.target === overlay) close(); } });
    const sheet = el('div', { class: 'sheet', role: 'dialog', 'aria-label': 'Stash' });
    overlay.append(sheet);
    shadow.append(overlay);
    for (const type of ['keydown', 'keyup', 'keypress']) {
      root.addEventListener(type, (e) => {
        e.stopPropagation();
        if (type === 'keydown' && e.key === 'Escape') {
          e.preventDefault();
          if (menu) closeMenu(); else if (s.dupe) { s.dupe = null; render(); } else close();
        }
      });
    }
    document.body.append(root);

    function close() {
      if (closed) return;
      closed = true;
      clearTimeout(previewTimer);
      clearTimeout(lookTimer);
      root.remove();
      host.onClose();
    }

    const audio = () => s.format === 'mp3';
    const usualFolder = () => s.folders.find((f) => (audio() ? f.audio_default : f.video_default));
    const folderPath = () => s.folder || (usualFolder() || {}).path || '';
    const folderLabel = () => {
      const path = folderPath();
      const listed = s.folders.find((f) => f.path === path);
      return listed ? listed.name : path.slice(path.lastIndexOf('/') + 1);
    };

    function body() {
      const record = audio()
        ? { title: s.title, artist: s.artist, album: s.album, track: Number(s.track) || 0 }
        : { title: s.title };
      const out = { url: s.url.trim(), format: s.format, playlist: s.playlist, folder: s.folder || undefined, record };
      if (s.playlist) out.entries = s.entries.map((e) => ({ url: e.url, title: e.title, track: e.track }));
      return out;
    }

    function saveSetting(changes) {
      host.request('POST', '/settings', changes).catch((e) => { s.error = e.message; render(); });
    }

    function schedulePreview() {
      clearTimeout(previewTimer);
      previewTimer = setTimeout(refreshPreview, 150);
    }

    async function refreshPreview() {
      try {
        s.preview = await host.request('POST', '/stash/preview', body());
        s.error = '';
      } catch (e) {
        s.preview = { places: [], found_in: [] };
        s.error = e.message;
      }
      if (!closed) renderPlaces();
      return !s.error;
    }

    function scheduleLookup() {
      clearTimeout(lookTimer);
      lookTimer = setTimeout(lookUp, 350);
    }

    async function lookUp() {
      const url = s.url.trim();
      const mine = ++lookup;
      s.playlist = isPlaylistLink(url);
      if (!isWebLink(url)) { render(); return; }
      s.looking++;
      render();
      const fresh = () => mine === lookup && !closed;
      try {
        const quick = await host.request('POST', '/link/title', { url });
        if (fresh()) {
          if (s.playlist && !s.typed.album && quick.title) s.album = quick.title;
          if (!s.playlist && !s.typed.title && quick.title) s.title = quick.title;
          render();
          schedulePreview();
        }
        const details = await host.request('POST', '/link/details', { url });
        if (fresh() && details) {
          if (details.playlist) {
            s.entries = (details.entries || []).map((e) => ({ url: e.url, title: e.title, track: e.track }));
            if (!s.typed.album && details.title) s.album = details.title;
          } else {
            for (const key of ['title', 'artist', 'album']) if (!s.typed[key] && details[key]) s[key] = details[key];
            if (!s.typed.track && details.track) s.track = String(details.track);
          }
        }
      } catch (e) {
        if (fresh()) s.error = e.message;
      }
      s.looking--;
      if (fresh()) { render(); schedulePreview(); }
    }

    // ---- menus ----

    function closeMenu() {
      if (menu) { menu.remove(); menu = null; }
    }

    function showMenu(anchor, items) {
      closeMenu();
      menu = el('div', { class: 'menu', role: 'menu' });
      for (const item of items) {
        if (item === '-') { menu.append(el('hr')); continue; }
        menu.append(el('div', {
          class: 'item' + (item.disabled ? ' off' : ''), role: 'menuitem',
          onmousedown: (e) => e.preventDefault(),
          onclick: () => { if (item.disabled) return; closeMenu(); item.run(); },
        }, [el('span', { class: 'ck', text: item.checked ? '✓' : '' }), el('span', { class: 'grow', text: item.label })]));
      }
      anchor.parentElement.append(menu);
    }

    shadow.addEventListener('mousedown', (e) => {
      if (menu && !e.composedPath().includes(menu.parentElement)) closeMenu();
    });

    // ---- fields ----

    function textField(key, opts) {
      const input = el('input', {
        value: s[key], type: (opts && opts.type) || 'text', min: opts && opts.min, class: opts && opts.class,
        'aria-label': LABEL[key], spellcheck: false, autocomplete: 'off',
        oninput: () => { s[key] = input.value; s.typed[key] = true; schedulePreview(); if (opts && opts.suggest) suggest(); },
        onkeydown: (e) => {
          if (opts && opts.suggest && menu && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); moveHighlight(e.key === 'ArrowDown' ? 1 : -1); return; }
          if (e.key === 'Enter') {
            e.preventDefault();
            const hi = menu && menu.querySelector('.item.hi');
            if (hi) hi.click(); else submit();
          }
        },
      });
      function suggest() {
        const typed = input.value.trim().toLocaleLowerCase();
        const list = opts.suggest();
        const starts = list.filter((o) => o.name.toLocaleLowerCase().startsWith(typed));
        const inside = list.filter((o) => !o.name.toLocaleLowerCase().startsWith(typed) && o.name.toLocaleLowerCase().includes(typed));
        const shown = typed ? [...starts, ...inside].filter((o) => o.name !== input.value).slice(0, 8) : [];
        if (!shown.length) { closeMenu(); return; }
        showMenu(input, shown.map((o) => ({ label: o.name, run: () => { input.value = o.name; s[key] = o.name; s.typed[key] = true; schedulePreview(); } })));
        menu.querySelectorAll('.item').forEach((node, i) => node.append(el('span', { class: 'n', text: String(shown[i].count) })));
      }
      return el('div', { class: 'wrap' }, input);
    }

    function moveHighlight(by) {
      const items = [...menu.querySelectorAll('.item:not(.off)')];
      const at = items.findIndex((n) => n.classList.contains('hi'));
      items.forEach((n) => n.classList.remove('hi'));
      const next = items[Math.max(0, Math.min(items.length - 1, at + by))];
      if (next) next.classList.add('hi');
    }

    function folderPicker() {
      const button = el('button', { class: 'picker', type: 'button' }, [el('span', { text: folderLabel() }), el('span', { text: '⌄' })]);
      button.addEventListener('click', () => {
        if (menu) { closeMenu(); return; }
        const current = folderPath();
        const items = s.folders.map((f) => ({
          label: f.name, checked: f.path === current, disabled: !f.exists,
          run: () => { s.folder = f.path === (usualFolder() || {}).path ? null : f.path; render(); schedulePreview(); },
        }));
        if (host.chooseFolder) {
          items.push('-', { label: 'Choose Folder…', run: async () => {
            try {
              const picked = await host.chooseFolder();
              if (picked) { s.folder = picked; render(); schedulePreview(); }
            } catch (e) { s.error = e.message; render(); }
          } });
        }
        if (audio()) {
          items.push('-', { label: 'A folder for each Album', checked: s.albumFolders, run: () => {
            s.albumFolders = !s.albumFolders;
            saveSetting({ album_folders: s.albumFolders });
            render();
            schedulePreview();
          } });
        }
        showMenu(button, items);
      });
      return el('div', { class: 'wrap' }, button);
    }

    function ruleEditor() {
      const fieldsInRule = s.rule.filter((p) => p.field).length;
      const usable = audio() ? FIELDS : FIELDS.slice(0, 1);
      const saveRule = () => { saveSetting({ name_rule: s.rule }); schedulePreview(); };
      const chips = s.rule.map((part, i) => {
        const remove = el('button', {
          type: 'button', text: '✕', 'aria-label': 'Remove', disabled: part.field && fieldsInRule === 1,
          onclick: () => { s.rule.splice(i, 1); saveRule(); render(); },
        });
        if (part.field) return el('span', { class: 'chip' }, [el('span', { text: LABEL[part.field] }), remove]);
        const input = el('input', {
          value: part.text, 'aria-label': 'Text', spellcheck: false,
          oninput: () => { part.text = input.value; },
          onchange: () => { if (!input.value) s.rule.splice(i, 1); saveRule(); render(); },
          onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); input.blur(); } },
        });
        return el('span', { class: 'chip' }, [input, remove]);
      });
      const add = el('button', { class: 'add', type: 'button', text: '＋', 'aria-label': 'Add' });
      add.addEventListener('click', () => {
        if (menu) { closeMenu(); return; }
        showMenu(add, [
          ...usable.map(([field, label]) => ({ label, run: () => { s.rule.push({ field }); saveRule(); render(); } })),
          '-',
          { label: 'Text', run: () => {
            s.rule.push({ text: ' - ' });
            saveRule();
            render();
            const inputs = sheet.querySelectorAll('.chip input');
            const last = inputs[inputs.length - 1];
            if (last) { last.focus(); last.select(); }
          } },
        ]);
      });
      return el('div', { class: 'chips' }, [...chips, el('span', { class: 'wrap' }, add)]);
    }

    // ---- drawing ----

    let placeNodes = [];

    function renderPlaces() {
      placeNodes.forEach((node, i) => { node.textContent = s.preview.places[i] || ''; });
      const error = sheet.querySelector('.error');
      if (error) error.textContent = s.error;
    }

    function render() {
      if (closed) return;
      closeMenu();
      const focused = shadow.activeElement;
      const focusKey = focused && focused.getAttribute('aria-label');
      sheet.replaceChildren();
      placeNodes = [];
      if (s.dupe) { renderDupe(); return; }

      const link = el('input', {
        class: 'big', value: s.url, placeholder: 'YouTube link', 'aria-label': 'Link', spellcheck: false,
        oninput: () => { s.url = link.value; scheduleLookup(); schedulePreview(); },
        onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } },
      });
      sheet.append(link);

      const seg = el('div', { class: 'seg', role: 'radiogroup', 'aria-label': 'Format' },
        [['mp3', 'Audio'], ['mp4', 'Video']].map(([id, label]) => el('button', {
          type: 'button', text: label, class: s.format === id ? 'on' : '', 'aria-pressed': String(s.format === id),
          onclick: () => { if (s.format === id) return; s.format = id; saveSetting({ stash_format: id }); render(); schedulePreview(); },
        })));
      sheet.append(el('div', { class: 'row' }, [seg, s.looking ? el('span', { class: 'spin' }) : null]));

      const grid = el('div', { class: 'grid' });
      const line = (label, control) => { grid.append(el('label', { text: label }), control); };
      if (!s.playlist) line('Title', textField('title'));
      if (audio()) {
        line('Artist', textField('artist', { suggest: () => s.artists }));
        line('Album', textField('album', { suggest: () => s.albums }));
        if (!s.playlist) line('Track', textField('track', { type: 'number', min: 1, class: 'track' }));
      }
      if (s.playlist) {
        const list = el('div', { class: 'entries' });
        s.entries.forEach((entry) => {
          const input = el('input', {
            value: entry.title, 'aria-label': `Title ${entry.track}`, spellcheck: false,
            oninput: () => { entry.title = input.value; schedulePreview(); },
            onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } },
          });
          const place = el('span', { class: 'place' });
          placeNodes.push(place);
          list.append(el('span', { class: 'n', text: String(entry.track) }), input, place);
        });
        line('', list);
      }
      line('Save to', folderPicker());
      line('Name', ruleEditor());
      if (!s.playlist) {
        const place = el('span', { class: 'place' });
        placeNodes.push(place);
        line('', place);
      }
      sheet.append(grid);
      sheet.append(el('div', { class: 'error', text: s.error }));
      sheet.append(el('div', { class: 'buttons' }, [
        el('button', { type: 'button', text: 'Cancel', onclick: close }),
        el('button', { type: 'button', class: 'primary', text: 'Stash', disabled: !s.url.trim(), onclick: submit }),
      ]));
      renderPlaces();

      const again = focusKey && [...sheet.querySelectorAll('input')].find((n) => n.getAttribute('aria-label') === focusKey);
      if (again) {
        again.focus();
        if (again.type === 'text') again.setSelectionRange(again.value.length, again.value.length);
      }
    }

    function renderDupe() {
      const d = s.dupe;
      const here = d.found_in.includes('local'), there = d.found_in.includes('ibroadcast');
      const where = here && there ? `in ${folderLabel()} on this Mac and in iBroadcast` : here ? `in ${folderLabel()} on this Mac` : 'in iBroadcast';
      sheet.append(el('h2', { text: 'You already have this song' }));
      sheet.append(el('p', {}, [el('b', { text: d.name }), ` is already ${where}. `,
        here ? 'Replace swaps the copy on this Mac for this one.'
             : 'Stashing it again saves it on this Mac and uploads a second copy to iBroadcast.']));
      sheet.append(el('div', { class: 'buttons' }, [
        el('button', { type: 'button', text: 'Cancel', onclick: close }),
        el('button', { type: 'button', text: 'Use Another Name', onclick: () => {
          s.dupe = null;
          render();
          const title = sheet.querySelector('input[aria-label="Title"]');
          if (title) { title.focus(); title.select(); }
        } }),
        el('button', { type: 'button', class: here ? 'danger' : '', text: here ? 'Replace' : 'Stash Anyway', onclick: () => send() }),
      ]));
    }

    async function submit() {
      if (!s.url.trim()) return;
      clearTimeout(previewTimer);
      if (!(await refreshPreview())) return;
      if (!s.playlist && s.preview.found_in.length) {
        s.dupe = { name: s.preview.name, found_in: s.preview.found_in };
        render();
        return;
      }
      send();
    }

    async function send() {
      const request = body();
      try {
        const job = await host.request('POST', '/jobs', request);
        close();
        host.onStashed(job, request);
      } catch (e) {
        s.dupe = null;
        s.error = e.message;
        render();
      }
    }

    // ---- start ----

    render();
    (s.url ? sheet.querySelector('input[aria-label="Title"]') || sheet.querySelector('input') : sheet.querySelector('input')).focus();

    Promise.all([
      host.request('GET', '/settings'),
      host.request('GET', '/folders'),
      host.request('GET', '/library').catch(() => ({ songs: [] })),
    ]).then(([settings, folders, library]) => {
      if (closed) return;
      s.format = settings.stash_format === 'mp4' ? 'mp4' : 'mp3';
      s.rule = (settings.name_rule || s.rule).map((p) => Object.assign({}, p));
      s.albumFolders = !!settings.album_folders;
      s.folders = folders.folders || [];
      const songs = (library.songs || []).filter((song) => song.kind === 'audio');
      s.albums = counted(songs.map((song) => song.album));
      s.artists = counted(songs.map((song) => song.artist));
      render();
      schedulePreview();
    }).catch((e) => { s.error = e.message; render(); });
    if (s.url) lookUp();

    return { close };
  }

  globalThis.MagpieStashForm = { open };
})();
