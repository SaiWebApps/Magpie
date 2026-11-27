import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Button, Cell, Checkbox, Column, Dialog, Heading, Input, Menu, MenuItem, Modal, ModalOverlay,
  Row, SearchField, Separator, Switch, Table, TableBody, TableHeader,
  type Selection, type SortDescriptor,
} from "react-aria-components";
import {
  api, ApiError, cleanName, inTauri, openInBrowser, parseName, pickFolder, plural, restartServer, reveal, SERVER,
  serverInstalled, ServerStarting, setStartAtLogin, SOMETHING_WRONG, startAtLogin,
  type Account, type Folder, type GroupKey, type IBroadcastState, type Library, type RemoteOnly,
  type Settings, type Song, type SyncEntry, type SyncView,
} from "./api";

type View = { kind: "all" } | { kind: "folder"; path: string } | { kind: "sync" } | { kind: "settings" } | { kind: "youtube" };
type Review = { group: GroupKey; entry: SyncEntry | Song };
type Act = { label: string; run: () => void; primary?: boolean };
type Notice = { text: string; tone: "info" | "warn" | "error"; actions?: Act[] };
type Confirm = { title: string; body: string; list?: string[]; button: string; destructive?: boolean;
  extra?: Act; run: () => Promise<void> };

/** The Sync view's groups. note describes several songs, noteOne the one song
 * shown in the details panel. */
const GROUPS: { key: GroupKey; title: string; short: string; action: string; button: string; note: string;
  noteOne: string; destructive?: boolean }[] = [
  { key: "tags_out_of_date", title: "Song details out of date on this Mac", short: "Details out of date",
    action: "fix_tags", button: "Update Details",
    note: "The title and album stored inside these files are older than their names. Update Details fixes the files on this Mac; iBroadcast isn't changed.",
    noteOne: "The title and album stored inside this file are older than its name. Update Details fixes the file on this Mac; iBroadcast isn't changed." },
  { key: "renamed_in_ibroadcast", title: "Renamed in iBroadcast", short: "Renamed in iBroadcast",
    action: "use_ibroadcast_name", button: "Use iBroadcast Names",
    note: "These songs were renamed in iBroadcast. Use iBroadcast Names renames them on this Mac to match. iBroadcast isn't changed.",
    noteOne: "This song was renamed in iBroadcast. Use iBroadcast Names renames it on this Mac to match. iBroadcast isn't changed." },
  { key: "changed_on_mac", title: "Renamed on this Mac", short: "Renamed on this Mac",
    action: "send", button: "Rename in iBroadcast",
    note: "These songs were renamed on this Mac. Rename in iBroadcast changes them there to match; their plays and playlists are kept.",
    noteOne: "This song was renamed on this Mac. Rename in iBroadcast changes it there to match; its plays and playlists are kept." },
  { key: "track_numbers", title: "Track numbers differ", short: "Track number differs",
    action: "send_track_numbers", button: "Send Track Numbers",
    note: "Only the track number differs. Send Track Numbers gives each song in iBroadcast the track number its file has.",
    noteOne: "Only the track number differs. Send Track Numbers gives the song in iBroadcast the track number its file has." },
  { key: "not_in_ibroadcast", title: "Not in iBroadcast", short: "Not in iBroadcast",
    action: "upload", button: "Back Up",
    note: "These songs are on this Mac but not in iBroadcast. Back Up sends a copy of each.",
    noteOne: "This song is on this Mac but not in iBroadcast. Back Up sends a copy." },
  { key: "only_in_ibroadcast", title: "Only in iBroadcast", short: "Only in iBroadcast",
    action: "delete_remote", button: "Delete Selected from iBroadcast…", destructive: true,
    note: "These songs are in iBroadcast but not in any of your Magpie folders. They may be music you added to iBroadcast another way. Nothing is selected until you choose.",
    noteOne: "" },
  { key: "missing", title: "Missing from this Mac", short: "Missing", action: "delete",
    button: "Delete Selected from iBroadcast…", destructive: true,
    note: "These songs aren't in their folders anymore. If you moved them, choose Add Folder… and pick the folder they're in now. Otherwise you can delete them from iBroadcast too.",
    noteOne: "This song isn't in its folder anymore. If you moved it, choose Add Folder… and pick the folder it's in now." },
];

const BUSY: Record<string, string> = {
  rename: "Renaming…", delete: "Deleting…", fix_tags: "Updating…", use_ibroadcast_name: "Renaming…",
  send: "Renaming in iBroadcast…", send_track_numbers: "Sending track numbers…", upload: "Backing up…",
};

const NO_ALBUM = "No album";

const STARTING_TOO_LONG_MS = 30000;

export default function App() {
  const [folders, setFolders] = useState<Folder[]>([]);
  const [library, setLibrary] = useState<Library | null>(null);
  const [sync, setSync] = useState<SyncView | null>(null);
  const [syncError, setSyncError] = useState<ApiError | null>(null);
  const [syncBusy, setSyncBusy] = useState(false);
  const [showNumbers, setShowNumbers] = useState(false);
  const [view, setView] = useState<View>({ kind: "all" });
  const [search, setSearch] = useState("");
  const [selection, setSelection] = useState<Selection>(new Set());
  const [sort, setSort] = useState<SortDescriptor>({ column: "name", direction: "ascending" });
  const [editing, setEditing] = useState<{ id: number; draft: string; error: string } | null>(null);
  const [pending, setPending] = useState<Map<number, string>>(new Map());
  const [inspector, setInspector] = useState(true);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [menu, setMenu] = useState<{ x: number; y: number; folder: Folder } | null>(null);
  const [startingSince, setStartingSince] = useState<number | null>(null);
  const [now, setNow] = useState(Date.now());
  const [ib, setIb] = useState<IBroadcastState | null>(null);
  const [connectOpen, setConnectOpen] = useState(false);
  const undo = useRef<{ id: number; name: string }[]>([]);
  const searchRef = useRef<HTMLInputElement>(null);

  const starting = startingSince !== null;
  const account: Account = ib?.account ?? library?.ibroadcast ?? "not_connected";

  // ---- loading ----

  const loadLibrary = useCallback(async () => {
    try {
      const [f, l, i] = await Promise.all([api.folders(), api.library(), api.ibroadcast()]);
      setFolders(f.folders);
      setLibrary(l);
      setIb(i);
      setStartingSince(null);
    } catch (e) {
      if (e instanceof ServerStarting) setStartingSince((s) => s ?? Date.now());
    }
  }, []);

  const loadSync = useCallback(async (numbers?: boolean) => {
    try {
      setSync(await api.sync(numbers ?? showNumbers));
      setSyncError(null);
    } catch (e) {
      if (e instanceof ServerStarting) setStartingSince((s) => s ?? Date.now());
      else setSyncError(e as ApiError);
    }
  }, [showNumbers]);

  useEffect(() => {
    loadLibrary().then(() => loadSync());
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // The menu bar menu opens Settings or the Stash Buttons page directly.
  useEffect(() => {
    if (!inTauri) return;
    let stop: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) =>
      listen<string>("show", (e) => setView({ kind: e.payload === "settings" ? "settings" : "youtube" })))
      .then((unlisten) => { stop = unlisten; });
    return () => stop?.();
  }, []);

  // Refresh every 15 seconds, every 3 while songs are uploading or Magpie is starting.
  const working = (library?.songs ?? []).some((s) => s.ib_state === "uploading" || s.ib_state === "sending");
  useEffect(() => {
    const timer = setInterval(() => { setNow(Date.now()); loadLibrary(); },
      starting ? 2000 : working ? 3000 : 15000);
    return () => clearInterval(timer);
  }, [loadLibrary, starting, working]);

  const refresh = useCallback(async () => {
    await loadLibrary();
    await loadSync();
  }, [loadLibrary, loadSync]);

  /** The button that helps with a failure the server explained. */
  const fixFor = useCallback((action: string, retry?: () => void): Act[] => {
    if (action === "connect_ibroadcast") return [{ label: account === "needs_permission" ? "Allow in iBroadcast…" : "Connect iBroadcast…", run: () => connect(), primary: true }];
    if (action === "retry" && retry) return [{ label: "Try Again", run: retry, primary: true }];
    if (action === "refresh") return [{ label: "Refresh", run: () => refresh() }];
    if (action === "choose_folder") return [{ label: "Choose a Folder…", run: () => addFolder() }];
    return [];
  }, [account]); // eslint-disable-line react-hooks/exhaustive-deps

  const fail = useCallback((e: unknown, retry?: () => void) => {
    if (e instanceof ServerStarting) { setStartingSince((s) => s ?? Date.now()); return; }
    const err = e instanceof ApiError ? e : new ApiError(SOMETHING_WRONG, "retry");
    setNotice({ text: err.message, tone: "error", actions: fixFor(err.action, retry) });
  }, [fixFor]);

  // ---- connecting to iBroadcast ----

  const connect = useCallback(async () => {
    setConnectOpen(true);
    try {
      const state = await api.connect();
      setIb(state);
      if (state.url) await openInBrowser(state.url);
    } catch (e) {
      fail(e);
    }
  }, [fail]);

  useEffect(() => {
    if (!connectOpen) return;
    const timer = setInterval(async () => {
      try {
        const state = await api.ibroadcast();
        setIb(state);
        if (state.account === "connected" && !state.connecting) {
          setConnectOpen(false);
          setNotice({ text: "Connected to iBroadcast.", tone: "info" });
          refresh();
        }
      } catch (e) {
        fail(e);
      }
    }, 2000);
    return () => clearInterval(timer);
  }, [connectOpen, fail, refresh]);

  // ---- derived ----

  const songs = library?.songs ?? [];
  const aliases = library?.album_aliases ?? {};
  const byId = useMemo(() => new Map(songs.map((s) => [s.id, s])), [songs]);
  const folderOf = (path: string) => folders.find((f) => f.path === path);

  const reviews = useMemo(() => {
    const map = new Map<number, Review>();
    if (!sync) return map;
    for (const g of GROUPS) {
      if (g.key === "only_in_ibroadcast") continue;
      for (const entry of sync.groups[g.key] as (SyncEntry | Song)[]) map.set(entry.id, { group: g.key, entry });
    }
    return map;
  }, [sync]);

  const status = useCallback((s: Song) => statusOf(s, reviews, pending, account), [reviews, pending, account]);

  const visible = useMemo(() => {
    const words = search.toLowerCase().split(" ").filter(Boolean);
    const rows = songs.filter((s) => {
      if (view.kind === "folder" && s.folder !== view.path) return false;
      const hay = `${s.name} ${s.album} ${s.title}`.toLowerCase();
      return words.every((w) => hay.includes(w));
    });
    const key = (sort.column ?? "name") as "name" | "album" | "folder" | "status";
    const value = (s: Song) => key === "status" ? status(s).label
      : key === "folder" ? (folderOf(s.folder)?.name ?? "") : s[key] || "";
    rows.sort((a, b) => value(a).localeCompare(value(b), undefined, { sensitivity: "base", numeric: true }));
    if (sort.direction === "descending") rows.reverse();
    return rows;
  }, [songs, view, search, sort, status, folders]); // eslint-disable-line react-hooks/exhaustive-deps

  const selectedIds = useMemo(() => {
    if (selection === "all") return visible.map((s) => s.id);
    return [...selection].map(Number).filter((id) => byId.has(id));
  }, [selection, visible, byId]);
  const selected = selectedIds.length === 1 ? byId.get(selectedIds[0]) ?? null : null;

  // ---- actions ----

  const busy = (ids: number[], label: string | null) =>
    setPending((p) => { const n = new Map(p); ids.forEach((i) => (label ? n.set(i, label) : n.delete(i))); return n; });

  const applyIds = useCallback(async (action: string, ids: number[], quiet = false) => {
    busy(ids, BUSY[action] ?? "Working…");
    try {
      const { results } = await api.apply(action, ids);
      if (!quiet) {
        setNotice(summarize(action, results, ids, byId, (again) => applyIds(action, again), fixFor, (id) => {
          const song = byId.get(id);
          if (song) { setView({ kind: "all" }); setSelection(new Set([id])); setEditing({ id, draft: song.name, error: "" }); }
        }));
      }
    } catch (e) {
      fail(e, () => applyIds(action, ids));
    } finally {
      busy(ids, null);
      await refresh();
    }
  }, [byId, fail, fixFor, refresh]);

  const rename = useCallback(async (song: Song, name: string, isUndo = false) => {
    const clean = name.trim();
    if (!clean || clean === song.name) { setEditing(null); return; }
    setEditing(null);
    busy([song.id], BUSY.rename);
    try {
      const result = await api.rename(song.id, clean);
      const doUndo = () => rename(result.song, result.previous_name, true);
      if (!isUndo) undo.current.push({ id: song.id, name: result.previous_name });
      const actions: Act[] = isUndo ? [] : [{ label: "Undo", run: doUndo }];
      const state = result.song.ib_state;
      if (song.pair_state !== "paired") {
        setNotice({ text: `Renamed to “${result.song.name}”.`, tone: "info", actions });
      } else if (state === "synced") {
        setNotice({ text: `Renamed to “${result.song.name}” here and in iBroadcast.`, tone: "info", actions });
      } else {
        const fix = result.song.ib_action === "send" || result.song.ib_action === "retry"
          ? [{ label: "Send to iBroadcast Again", run: () => applyIds("send", [song.id]), primary: true }]
          : fixFor(result.song.ib_action);
        setNotice({ text: `Renamed to “${result.song.name}” on this Mac. ${result.song.ib_message}`, tone: "warn", actions: [...fix, ...actions] });
      }
    } catch (e) {
      if (e instanceof ApiError && e.action === "rename_again") {
        setEditing({ id: song.id, draft: clean, error: e.message });
      } else {
        fail(e, () => rename(song, clean, isUndo));
      }
    } finally {
      busy([song.id], null);
      await refresh();
    }
  }, [applyIds, fail, fixFor, refresh]);

  const runDelete = useCallback(async (ids: number[]) => {
    busy(ids, BUSY.delete);
    try {
      const { results } = await api.remove(ids);
      const failed = Object.entries(results).filter(([, r]) => !r.deleted);
      if (failed.length) {
        const first = byId.get(Number(failed[0][0]));
        const reason = failed[0][1].error ?? "";
        const retry = () => runDelete(failed.map(([id]) => Number(id)));
        setNotice({
          tone: "error",
          text: failed.length === 1
            ? `“${first?.name}” is in the Trash, but iBroadcast still has it. ${reason}`
            : `${plural(ids.length, "song")} are in the Trash, but iBroadcast still has ${failed.length} of them. ${reason}`,
          actions: failed[0][1].action === "connect_ibroadcast" ? fixFor("connect_ibroadcast") : [{ label: "Try Again", run: retry, primary: true }],
        });
      } else {
        setNotice({ tone: "info", text: ids.length === 1 ? `Deleted “${byId.get(ids[0])?.name}”.` : `Deleted ${plural(ids.length, "song")}.` });
        setSelection(new Set());
      }
    } catch (e) {
      fail(e, () => runDelete(ids));
    } finally {
      busy(ids, null);
      await refresh();
    }
  }, [byId, fail, fixFor, refresh]);

  const askDelete = useCallback((ids: number[]) => {
    const chosen = ids.map((i) => byId.get(i)).filter(Boolean) as Song[];
    if (!chosen.length) return;
    const names = chosen.map((s) => s.name);
    const one = chosen.length === 1;
    const onDisk = chosen.filter((s) => !s.missing);
    const inIb = chosen.filter((s) => s.pair_state === "paired");
    let body: string;
    let button = "Delete";
    if (!onDisk.length && !inIb.length) {
      body = one ? `“${names[0]}” is no longer on this Mac or in iBroadcast. This removes it from Magpie's list.`
        : "These songs are no longer on this Mac or in iBroadcast. This removes them from Magpie's list.";
      button = "Remove";
    } else {
      body = [
        onDisk.length ? (one ? "The file moves to the Trash." : "The files move to the Trash.") : "",
        inIb.length ? (one ? "iBroadcast permanently deletes its copy and its plays." : "iBroadcast permanently deletes their copies and plays.") : "",
      ].filter(Boolean).join(" ");
    }
    setConfirm({
      title: one ? `Delete “${names[0]}”?` : `Delete ${plural(chosen.length, "song")}?`,
      body, button, list: one ? undefined : names, run: () => runDelete(chosen.map((s) => s.id)),
    });
  }, [byId, runDelete]);

  const deleteRemote = useCallback((entries: RemoteOnly[]) => {
    const ids = entries.map((e) => e.ib_track_id);
    setConfirm({
      title: `Delete ${plural(ids.length, "song")} from iBroadcast?`,
      body: "iBroadcast permanently deletes them and their plays. Nothing on this Mac changes.",
      list: entries.map((e) => e.remote.title), button: "Delete",
      run: async () => {
        setSyncBusy(true);
        try {
          const { results } = await api.apply("delete_remote", ids);
          const left = Object.values(results).filter((r) => !r.deleted).length;
          setNotice(left
            ? { tone: "error", text: `iBroadcast didn't delete ${plural(left, "song")}.`, actions: [{ label: "Try Again", run: () => deleteRemote(entries), primary: true }] }
            : { tone: "info", text: `Deleted ${plural(ids.length, "song")} from iBroadcast.` });
        } catch (e) {
          fail(e, () => deleteRemote(entries));
        } finally {
          setSyncBusy(false);
          await refresh();
        }
      },
    });
  }, [fail, refresh]);

  const addFolder = useCallback(async () => {
    const path = inTauri ? await pickFolder("Add a Music Folder") : window.prompt("Folder to add:");
    if (!path) return;
    try {
      setFolders((await api.addFolder(path)).folders);
      setNotice({ tone: "info", text: `Added “${path.split("/").pop()}”. Looking for songs…` });
      setTimeout(loadLibrary, 1500);
    } catch (e) {
      fail(e);
    }
  }, [fail, loadLibrary]);

  /** The folder moved or its drive was renamed: point Magpie at where it is now. */
  const locateFolder = useCallback(async (folder: Folder) => {
    const path = await pickFolder(`Where is “${folder.name}” now?`);
    if (!path) return;
    try {
      await api.addFolder(path);
      if (folder.audio_default) await api.setDefault("audio", path);
      if (folder.video_default) await api.setDefault("video", path);
      setFolders((await api.removeFolder(folder.path)).folders);
      setView({ kind: "folder", path });
      setNotice({ tone: "info", text: `Magpie now uses “${path.split("/").pop()}” in place of “${folder.name}”.` });
      setTimeout(loadLibrary, 1500);
    } catch (e) {
      fail(e);
    }
  }, [fail, loadLibrary]);

  const folderAction = useCallback(async (key: string, folder: Folder) => {
    setMenu(null);
    try {
      if (key === "audio" || key === "video") {
        setFolders((await api.setDefault(key, folder.path)).folders);
        setNotice({ tone: "info", text: `${key === "audio" ? "Audio" : "Video"} downloads now go to “${folder.name}”.` });
      }
      if (key === "finder" && !(await reveal(folder.path))) {
        setNotice({ tone: "error", text: `Couldn't show “${folder.name}” in Finder. It may have been moved.` });
      }
      if (key === "locate") await locateFolder(folder);
      if (key === "remove") {
        setConfirm({
          title: `Remove “${folder.name}” from Magpie?`,
          body: "Its songs leave Magpie's list. The files stay in Finder, and nothing changes in iBroadcast.",
          button: "Remove",
          run: async () => {
            try {
              setFolders((await api.removeFolder(folder.path)).folders);
              setView({ kind: "all" });
              setNotice({ tone: "info", text: `Removed “${folder.name}” from Magpie. Its files are still in Finder.` });
              await loadLibrary();
            } catch (e) {
              fail(e);
            }
          },
        });
      }
    } catch (e) {
      fail(e);
    }
  }, [fail, loadLibrary, locateFolder]);

  const showInFinder = useCallback(async (song: Song) => {
    if (!(await reveal(song.path))) setNotice({ tone: "error", text: `Couldn't show “${song.name}” in Finder. It may have been moved.` });
  }, []);

  // ---- keyboard: ⌘F search, ⌘I details, ⌘Z undo rename, ⌘⌫ delete ----

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = (e.target as HTMLElement).tagName === "INPUT";
      if (e.metaKey && e.key === "f") { e.preventDefault(); searchRef.current?.focus(); }
      else if (e.metaKey && e.key === "i") { e.preventDefault(); setInspector((v) => !v); }
      else if (e.metaKey && e.key === "z" && !typing) {
        e.preventDefault();
        const last = undo.current.pop();
        const song = last && byId.get(last.id);
        if (last && song) rename(song, last.name, true);
      } else if (e.metaKey && e.key === "Backspace" && !typing) { e.preventDefault(); askDelete(selectedIds); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [byId, rename, askDelete, selectedIds]);

  // ---- rendering ----

  const toReview = sync?.counts.to_review ?? 0;
  const viewFolder = view.kind === "folder" ? folderOf(view.path) : undefined;
  const title = view.kind === "sync" ? "Sync with iBroadcast" : view.kind === "settings" ? "Settings"
    : view.kind === "youtube" ? "Stash Buttons on YouTube" : viewFolder ? viewFolder.name : "All Music";
  const songsView = view.kind === "all" || view.kind === "folder";
  const reviewHere = [...reviews.keys()].filter((id) => visible.some((s) => s.id === id)).length;

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="drag" data-tauri-drag-region />
        <div className="section">Library</div>
        <SideItem icon="♫" label="All Music" count={songs.length} on={view.kind === "all"} onPress={() => setView({ kind: "all" })} />
        <div className="section">Folders</div>
        {folders.map((f) => (
          <SideItem key={f.path} icon={f.audio_default ? "★" : f.video_default ? "▶" : "▢"} label={f.name}
            sub={!f.exists ? "Can't be found" : undefined}
            title={f.display}
            count={f.exists ? songs.filter((s) => s.folder === f.path).length : undefined}
            dim={!f.exists} on={view.kind === "folder" && view.path === f.path}
            onPress={() => setView({ kind: "folder", path: f.path })}
            onMore={(x, y) => setMenu({ x, y, folder: f })} />
        ))}
        <SideItem icon="+" label="Add Folder…" add onPress={addFolder} />
        <div className="section">iBroadcast</div>
        <SideItem icon="⟳" label="Sync" on={view.kind === "sync"} badge={toReview ? String(toReview) : undefined} warn
          onPress={() => { setView({ kind: "sync" }); loadSync(); }} />
        <div className="section">Magpie</div>
        <SideItem icon="⤓" label="Stash Buttons" on={view.kind === "youtube"} onPress={() => setView({ kind: "youtube" })} />
        <SideItem icon="⚙" label="Settings" on={view.kind === "settings"} onPress={() => setView({ kind: "settings" })} />
      </aside>

      <main className="content">
        <header className="toolbar" data-tauri-drag-region>
          <h1 data-tauri-drag-region>{title}</h1>
          {songsView && (
            <SearchField aria-label="Search songs" value={search} onChange={setSearch} className="search">
              <Input ref={searchRef} placeholder={`Search ${plural(visible.length, "song")}`} />
            </SearchField>
          )}
          {view.kind === "sync" && <Button className="btn" onPress={() => loadSync()}>Check Now</Button>}
          {songsView && (
            <Button className="icon-btn" aria-label={inspector ? "Hide Details" : "Show Details"} onPress={() => setInspector((v) => !v)}>ⓘ</Button>
          )}
        </header>

        {starting && (
          <div className="notice" role="status">
            {now - (startingSince ?? now) < STARTING_TOO_LONG_MS
              ? <><span className="spinner" aria-hidden /><span>{library ? "Reconnecting to Magpie…" : "Starting Magpie…"}</span></>
              : <><span>Magpie couldn't start. If this keeps happening, quit Magpie from the menu bar and open it again.</span>
                <Button className="btn" onPress={() => { setStartingSince(Date.now()); loadLibrary(); }}>Try Again</Button></>}
          </div>
        )}

        {notice && <NoticeBar notice={notice} onDismiss={() => setNotice(null)} />}

        {ib && account !== "connected" && !starting && view.kind !== "settings" && (
          <div className="banner" role="note">
            <span>{account === "needs_permission"
              ? "Magpie needs your permission to rename and delete songs in iBroadcast."
              : "Connect iBroadcast to back up new songs and keep their names the same in both places."}</span>
            <Button className="btn primary" onPress={connect}>
              {account === "needs_permission" ? "Allow in iBroadcast…" : "Connect iBroadcast…"}
            </Button>
          </div>
        )}

        {!library && starting && <div className="empty starting"><span className="spinner" aria-hidden /> Starting Magpie…</div>}

        {library && !library.available && songsView && (
          <div className="empty">{library.reason} <Button className="btn" onPress={() => loadLibrary()}>Try Again</Button></div>
        )}

        {view.kind === "sync" && (
          <SyncPane sync={sync} error={syncError} pending={pending} busy={syncBusy} showNumbers={showNumbers} folders={folders}
            onNumbers={(on) => { setShowNumbers(on); loadSync(on); }}
            onAction={(action, ids) => action === "delete" ? askDelete(ids) : applyIds(action, ids)}
            onDeleteRemote={deleteRemote} onLocate={locateFolder} onConnect={connect} onRetry={() => loadSync()} />
        )}

        {view.kind === "settings" && (
          <SettingsPane account={account} onConnect={connect} onNotice={setNotice} onFail={fail}
            onDisconnected={(state) => { setIb(state); refresh(); }} />
        )}

        {view.kind === "youtube" && <YouTubePane />}

        {songsView && library?.available && (
          <div className="body">
            <div className="table-wrap">
              {viewFolder && !viewFolder.exists ? (
                <div className="empty">
                  <p>“{viewFolder.name}” can't be found. It may have been moved or renamed, or it's on a drive that isn't connected.</p>
                  <Button className="btn primary" onPress={() => locateFolder(viewFolder)}>Locate Folder…</Button>{" "}
                  {!viewFolder.audio_default && !viewFolder.video_default &&
                    <Button className="btn" onPress={() => folderAction("remove", viewFolder)}>Remove from List…</Button>}
                </div>
              ) : visible.length === 0 ? (
                <div className="empty">
                  {search ? <><p>No songs match “{search}”.</p><Button className="btn" onPress={() => setSearch("")}>Clear Search</Button></>
                    : library.scanning ? <p><span className="spinner" aria-hidden /> Looking for songs…</p>
                    : <>
                      <p>No songs {viewFolder ? `in “${viewFolder.name}”` : ""} yet. Click Stash under any YouTube video to save it here, or add a folder that already has music.</p>
                      <Button className="btn" onPress={addFolder}>Add Folder…</Button>{" "}
                      <Button className="btn" onPress={() => setView({ kind: "youtube" })}>Set Up Stash Buttons…</Button>
                    </>}
                </div>
              ) : (
                <Table aria-label={title} className="songs" selectionMode="multiple" selectionBehavior="replace"
                  selectedKeys={selection} onSelectionChange={setSelection}
                  sortDescriptor={sort} onSortChange={setSort}
                  onRowAction={(key) => { const s = byId.get(Number(key)); if (s && !s.missing) setEditing({ id: s.id, draft: s.name, error: "" }); }}>
                  <TableHeader>
                    <Column id="name" isRowHeader allowsSorting>Name</Column>
                    <Column id="album" allowsSorting>Album</Column>
                    {view.kind === "all" && <Column id="folder" allowsSorting>Folder</Column>}
                    <Column id="status" allowsSorting>iBroadcast</Column>
                  </TableHeader>
                  <TableBody items={visible}>
                    {(song) => (
                      <Row id={song.id} className={song.missing ? "row missing" : "row"}>
                        <Cell>
                          {editing?.id === song.id
                            ? <RenameField key={`${song.id}-${editing.error}`} start={editing.draft} error={editing.error} aliases={aliases}
                                onDone={(name) => rename(song, name)} onCancel={() => setEditing(null)} />
                            : song.name}
                        </Cell>
                        <Cell>{song.album}</Cell>
                        {view.kind === "all" ? <Cell>{folderOf(song.folder)?.name ?? ""}</Cell> : null}
                        <Cell><Status {...status(song)} /></Cell>
                      </Row>
                    )}
                  </TableBody>
                </Table>
              )}
            </div>
            {inspector && (
              <Inspector song={selected} count={selectedIds.length} review={selected ? reviews.get(selected.id) : undefined}
                folder={selected ? folderOf(selected.folder) : undefined} status={selected ? status(selected) : undefined}
                onRename={() => selected && setEditing({ id: selected.id, draft: selected.name, error: "" })}
                onDelete={() => askDelete(selectedIds)} onFinder={() => selected && showInFinder(selected)}
                onApply={(action) => selected && (action === "delete" ? askDelete([selected.id]) : applyIds(action, [selected.id]))}
                onFix={(action) => fixFor(action)} />
            )}
          </div>
        )}

        {songsView && library?.available && (
          <footer className="statusbar">
            {plural(visible.length, "song")}
            {account === "connected" ? ` · ${visible.filter((s) => s.pair_state === "paired").length.toLocaleString()} in iBroadcast` : ""}
            {reviewHere ? ` · ${reviewHere.toLocaleString()} to review` : ""}
            {library.scanning ? " · looking for new songs…" : ""}
          </footer>
        )}
      </main>

      {menu && <FolderMenu menu={menu} onClose={() => setMenu(null)} onAction={folderAction} />}

      <ModalOverlay isOpen={connectOpen} onOpenChange={setConnectOpen} isDismissable className="overlay">
        <Modal className="alert">
          <Dialog className="alert-dialog" aria-label="Connect iBroadcast">
            {({ close }) => (
              <>
                <div className="app-icon">♫</div>
                <Heading slot="title">Approve Magpie in iBroadcast</Heading>
                {ib?.message && !ib.connecting ? <p>{ib.message}</p> : (
                  <>
                    <p>Your browser is showing iBroadcast’s approval page. Sign in if it asks, then choose Approve.</p>
                    {ib?.code && <p>If the page asks for a code, enter <b className="code-text">{ib.code}</b></p>}
                    <p className="muted"><span className="spinner" aria-hidden /> Waiting for your approval…</p>
                  </>
                )}
                <div className="alert-buttons">
                  <Button className="btn" onPress={close}>Cancel</Button>
                  {ib?.message && !ib.connecting
                    ? <Button className="btn primary" onPress={connect}>Try Again</Button>
                    : <Button className="btn primary" isDisabled={!ib?.url} onPress={() => ib?.url && openInBrowser(ib.url)}>Open the Page Again</Button>}
                </div>
              </>
            )}
          </Dialog>
        </Modal>
      </ModalOverlay>

      <ModalOverlay isOpen={!!confirm} onOpenChange={(open) => !open && setConfirm(null)} isDismissable className="overlay">
        <Modal className="alert">
          <Dialog role="alertdialog" className="alert-dialog">
            {({ close }) => (
              <>
                <div className="app-icon">♫</div>
                <Heading slot="title">{confirm?.title}</Heading>
                <p>{confirm?.body}</p>
                {confirm?.list && (
                  <ul className="names">
                    {confirm.list.slice(0, 5).map((n) => <li key={n}>{n}</li>)}
                    {confirm.list.length > 5 && <li className="muted">and {plural(confirm.list.length - 5, "more", "more")}</li>}
                  </ul>
                )}
                <div className="alert-buttons">
                  <Button className="btn" autoFocus onPress={close}>Cancel</Button>
                  <Button className="btn primary" onPress={() => { const job = confirm; close(); job?.run(); }}>{confirm?.button}</Button>
                </div>
              </>
            )}
          </Dialog>
        </Modal>
      </ModalOverlay>
    </div>
  );
}

// ---- status ----

type StatusView = { kind: "good" | "warn" | "crit" | "busy" | "none"; label: string; detail?: string };

function statusOf(song: Song, reviews: Map<number, Review>, pending: Map<number, string>, account: Account): StatusView {
  const working = { uploading: BUSY.upload, sending: BUSY.send, deleting: BUSY.delete } as Record<string, string>;
  const busy = pending.get(song.id) ?? working[song.ib_state] ?? null;
  if (busy) return { kind: "busy", label: busy };
  if (song.missing && song.ib_state === "failed") return { kind: "crit", label: "Still in iBroadcast", detail: song.ib_message };
  if (song.missing) return { kind: "crit", label: "Missing", detail: "The file isn't in its folder anymore." };
  if (song.ib_state === "failed") {
    return { kind: "crit", label: song.pair_state === "paired" ? "Rename not sent to iBroadcast" : "Not backed up", detail: song.ib_message };
  }
  if (song.ib_state === "unverified") {
    return { kind: "warn", label: song.ib_action === "none" ? "Album not changed in iBroadcast" : "Waiting for iBroadcast", detail: song.ib_message };
  }
  if (account === "needs_permission") return { kind: "none", label: "Needs permission" };
  if (account !== "connected") return { kind: "none", label: "iBroadcast not connected" };
  if (song.pair_state !== "paired") return { kind: "none", label: "Not in iBroadcast" };
  const review = reviews.get(song.id);
  if (review) return { kind: "warn", label: GROUPS.find((g) => g.key === review.group)?.short ?? "Review" };
  return { kind: "good", label: "In iBroadcast" };
}

function Status({ kind, label }: StatusView) {
  const icon = { good: "✓", warn: "!", crit: "✕", none: "○", busy: "" }[kind];
  return (
    <span className={`status ${kind}`}>
      {kind === "busy" ? <span className="spinner" aria-hidden /> : <i aria-hidden>{icon}</i>}
      {label}
    </span>
  );
}

/** One plain sentence for an action's per-song results. */
function summarize(action: string, results: Record<string, { ok?: boolean; started?: boolean; error?: string; action?: string }>,
  ids: number[], byId: Map<number, Song>, retry: (ids: number[]) => void, fixFor: (a: string, r?: () => void) => Act[],
  renameSong: (id: number) => void): Notice {
  const entries = Object.entries(results);
  const bad = entries.filter(([, r]) => r.ok === false);
  const good = entries.length - bad.length;
  const done: Record<string, (n: number) => string> = {
    fix_tags: (n) => `Updated the details of ${plural(n, "song")}.`,
    use_ibroadcast_name: (n) => `Renamed ${plural(n, "song")} to match iBroadcast.`,
    send: (n) => `Renamed ${plural(n, "song")} in iBroadcast.`,
    send_track_numbers: (n) => `Sent the track numbers of ${plural(n, "song")} to iBroadcast.`,
    upload: (n) => `Backing up ${plural(n, "song")}. Each one shows “In iBroadcast” once iBroadcast lists it; this can take a few minutes.`,
  };
  const head = (done[action] ?? ((n: number) => `Done for ${plural(n, "song")}.`))(good || ids.length);
  if (!bad.length) return { tone: "info", text: head };
  const [firstId, firstResult] = bad[0];
  const first = byId.get(Number(firstId));
  const reason = firstResult.error ? ` ${firstResult.error}` : "";
  const before = good ? head + " " : "";
  if (firstResult.action === "none") {
    return { tone: "warn", text: `${before}“${first?.name}”: ${firstResult.error ?? ""}` };
  }
  const actions = firstResult.action === "rename_again"
    ? [{ label: "Rename…", run: () => renameSong(Number(firstId)), primary: true }]
    : firstResult.action === "connect_ibroadcast" ? fixFor("connect_ibroadcast")
    : [{ label: "Try Again", run: () => retry(bad.map(([id]) => Number(id))), primary: true }];
  return {
    tone: "warn",
    text: `${before}${bad.length === 1 ? `“${first?.name}” wasn't changed.` : `${plural(bad.length, "song")} weren't changed.`}${reason}`,
    actions,
  };
}

// ---- pieces ----

function NoticeBar({ notice, onDismiss }: { notice: Notice; onDismiss: () => void }) {
  return (
    <div className={`notice ${notice.tone}`} role="status">
      <span className="notice-text">{notice.text}</span>
      <span className="notice-actions">
        {notice.actions?.map((a) => (
          <Button key={a.label} className={`btn${a.primary ? " primary" : ""}`} onPress={() => { onDismiss(); a.run(); }}>{a.label}</Button>
        ))}
        <Button className="link" onPress={onDismiss}>Dismiss</Button>
      </span>
    </div>
  );
}

function SideItem(props: {
  icon: string; label: string; sub?: string; count?: number; on?: boolean; dim?: boolean; add?: boolean; warn?: boolean;
  badge?: string; title?: string; onPress: () => void; onMore?: (x: number, y: number) => void;
}) {
  return (
    <div className={`side-row${props.on ? " on" : ""}`}
      onContextMenu={props.onMore ? (e) => { e.preventDefault(); props.onMore!(e.clientX, e.clientY); } : undefined}>
      <Button className={`side-item${props.on ? " on" : ""}${props.dim ? " dim" : ""}${props.add ? " add" : ""}`}
        onPress={props.onPress} aria-label={props.label}>
        <span className="side-icon">{props.icon}</span>
        <span className="side-text" title={props.title}>
          <span className="side-label">{props.label}</span>
          {props.sub && <span className="side-sub">{props.sub}</span>}
        </span>
        {props.badge ? <span className={`badge${props.warn ? " warn" : ""}`}>{props.badge}</span>
          : props.count !== undefined ? <span className="count">{props.count.toLocaleString()}</span> : null}
      </Button>
      {props.onMore && (
        <Button className="more" aria-label={`${props.label} options`}
          onPress={(e) => { const r = (e.target as HTMLElement).getBoundingClientRect(); props.onMore!(r.left, r.bottom); }}>…</Button>
      )}
    </div>
  );
}

function RenameField({ start, error, aliases, onDone, onCancel }: {
  start: string; error: string; aliases: Record<string, string>; onDone: (name: string) => void; onCancel: () => void;
}) {
  const [value, setValue] = useState(start);
  const clean = cleanName(value);
  const meaning = parseName(clean, aliases);
  return (
    <span className="rename">
      <input autoFocus value={value} aria-label="New name"
        onFocus={(e) => e.currentTarget.select()}
        onChange={(e) => setValue(e.currentTarget.value)}
        onKeyDown={(e) => {
          e.stopPropagation();
          if (e.key === "Enter") onDone(value);
          if (e.key === "Escape") onCancel();
        }}
        onBlur={() => !error && onDone(value)} />
      {error ? <span className="hint error">{error}</span> : (
        <span className="hint">
          {clean !== value.trim() && <>Will be saved as “{clean}”. </>}
          {meaning.album
            ? <>Album: {meaning.album}{meaning.shortcut ? ` (“${meaning.shortcut}” files under ${meaning.album})` : ""} — the part before the first “_”</>
            : <>No album: add “Album_” in front to file it under one</>}
        </span>
      )}
    </span>
  );
}

function Inspector({ song, count, review, folder, status, onRename, onDelete, onFinder, onApply, onFix }: {
  song: Song | null; count: number; review?: Review; folder?: Folder; status?: StatusView;
  onRename: () => void; onDelete: () => void; onFinder: () => void; onApply: (action: string) => void; onFix: (action: string) => Act[];
}) {
  if (!song) {
    return (
      <aside className="inspector">
        {count > 1 ? (
          <>
            <h2>{plural(count, "song")} selected</h2>
            <Button className="btn" onPress={onDelete}>Delete…</Button>
          </>
        ) : <p className="muted">Select a song to see where it is and how it stands in iBroadcast.</p>}
      </aside>
    );
  }
  const group = review && GROUPS.find((g) => g.key === review.group);
  const entry = review?.entry as SyncEntry | undefined;
  const fix = song.ib_state === "failed" || song.ib_state === "unverified"
    ? (song.ib_action === "send" || (song.ib_action === "retry" && !song.missing)
      ? [{ label: "Send to iBroadcast Again", run: () => onApply("send"), primary: true }]
      : song.ib_action === "retry" && song.missing ? [{ label: "Delete from iBroadcast Again…", run: () => onApply("delete"), primary: true }]
      : song.ib_action === "upload" ? [{ label: "Upload", run: () => onApply("upload"), primary: true }]
      : onFix(song.ib_action))
    : [];
  const why = song.missing ? "The file isn't in its folder anymore." : "";
  return (
    <aside className="inspector">
      <h2>{song.name}</h2>
      <dl>
        <dt>Title</dt><dd>{song.title}</dd>
        <dt>Album</dt><dd>{song.album || "No album"}</dd>
        <dt>Folder</dt><dd title={folder?.display}>{folder?.name ?? ""}</dd>
        <dt>iBroadcast</dt><dd>{status && <Status {...status} />}</dd>
      </dl>
      {status?.detail && <div className="note">{status.detail}</div>}
      {fix.map((a) => <Button key={a.label} className="btn primary" onPress={a.run}>{a.label}</Button>)}
      {group && !fix.length && (
        <div className="note">
          <b>{group.title}.</b>{" "}
          {entry?.remote ? <>iBroadcast has “{entry.remote.title}” in the album “{entry.remote.album || "no album"}”. </> : null}
          {group.note}
        </div>
      )}
      {group && !fix.length && !group.destructive && (
        <Button className="btn primary" onPress={() => onApply(group.action)}>{group.button}</Button>
      )}
      <div className="buttons">
        <Button className="btn" onPress={onRename} isDisabled={song.missing} aria-description={why}>Rename</Button>
        <Button className="btn" onPress={onFinder} isDisabled={song.missing} aria-description={why}>Show in Finder</Button>
        <Button className="btn" onPress={onDelete}>
          {song.missing ? (song.pair_state === "paired" ? "Delete from iBroadcast…" : "Remove from List…") : "Delete…"}
        </Button>
      </div>
      {song.missing && <p className="muted small">{why} If you moved it, add the folder it's in now.</p>}
    </aside>
  );
}

function SyncPane({ sync, error, pending, busy, showNumbers, folders, onNumbers, onAction, onDeleteRemote, onLocate, onConnect, onRetry }: {
  sync: SyncView | null; error: ApiError | null; pending: Map<number, string>; busy: boolean; showNumbers: boolean; folders: Folder[];
  onNumbers: (on: boolean) => void; onAction: (action: string, ids: number[]) => void; onDeleteRemote: (entries: RemoteOnly[]) => void;
  onLocate: (f: Folder) => void; onConnect: () => void; onRetry: () => void;
}) {
  const [picked, setPicked] = useState<Record<string, Set<string>>>({});
  if (error) {
    return (
      <div className="empty">
        <p>{error.action === "connect_ibroadcast" ? "Connect iBroadcast to compare your music with it." : error.message}</p>
        {error.action === "connect_ibroadcast"
          ? <Button className="btn primary" onPress={onConnect}>Connect iBroadcast…</Button>
          : <Button className="btn" onPress={onRetry}>Try Again</Button>}
      </div>
    );
  }
  if (!sync) return <div className="empty"><span className="spinner" aria-hidden /> Comparing with iBroadcast…</div>;
  const c = sync.counts;
  const missingFolders = folders.filter((f) => !f.exists);
  const open = GROUPS.filter((g) => (sync.groups[g.key] as unknown[]).length);
  const keyOf = (g: GroupKey, e: SyncEntry | RemoteOnly | Song) =>
    g === "only_in_ibroadcast" ? `t${(e as RemoteOnly).ib_track_id}` : String((e as Song).id);
  const chosen = (g: (typeof GROUPS)[number], entries: (SyncEntry | RemoteOnly | Song)[]) =>
    picked[g.key] ?? new Set(g.destructive ? [] : entries.map((e) => keyOf(g.key, e)));
  return (
    <div className="sync">
      <div className="tiles">
        <div className="tile"><div className="value">{c.matching.toLocaleString()}</div><div className="label"><Status kind="good" label="The same in both places" /></div></div>
        <div className="tile"><div className="value">{c.to_review.toLocaleString()}</div><div className="label"><Status kind={c.to_review ? "warn" : "good"} label="To review" /></div></div>
        <div className="tile">
          <div className="value">{c.track_numbers_only.toLocaleString()}</div>
          <div className="label">Differ only in track number</div>
          <Switch className="switch" isSelected={showNumbers} onChange={onNumbers}><span className="track" /> Show them</Switch>
        </div>
      </div>
      {missingFolders.map((f) => (
        <div key={f.path} className="banner">
          <span>The folder “{f.name}” can't be found. It may have been moved or renamed, or it's on a drive that isn't connected. Its songs show as missing until Magpie finds it.</span>
          <Button className="btn primary" onPress={() => onLocate(f)}>Locate Folder…</Button>
        </div>
      ))}
      {open.length === 0 && <div className="empty">This Mac and iBroadcast match.</div>}
      {open.map((g) => {
        const all = sync.groups[g.key] as (SyncEntry | RemoteOnly | Song)[];
        const entries = g.key === "missing"
          ? all.filter((e) => !missingFolders.some((f) => f.path === (e as Song).folder)) : all;
        if (!entries.length) return null;
        const sel = chosen(g, entries);
        const ids = entries.filter((e) => sel.has(keyOf(g.key, e)));
        const working = busy || entries.some((e) => "id" in e && pending.has((e as Song).id));
        const toggle = (k: string) => setPicked((p) => {
          const n = new Set(sel); n.has(k) ? n.delete(k) : n.add(k); return { ...p, [g.key]: n };
        });
        const run = () => g.key === "only_in_ibroadcast"
          ? onDeleteRemote(ids as RemoteOnly[])
          : onAction(g.action, (ids as Song[]).filter((s) => g.key !== "missing" || s.pair_state === "paired").map((s) => s.id));
        return (
          <section key={g.key} className="group">
            <div className="group-head">
              <h3>{g.title} · {entries.length.toLocaleString()}</h3>
              <Button className={`btn${g.destructive ? "" : " primary"}`} isDisabled={working || !ids.length} onPress={run}>
                {working ? "Working…" : g.destructive ? g.button : `${g.button}${ids.length !== entries.length ? ` (${ids.length.toLocaleString()})` : ""}`}
              </Button>
            </div>
            <p className="muted">{g.note}</p>
            <div className="diff">
              <div className="h" /><div className="h">Song</div><div className="h">On this Mac</div><div className="h">In iBroadcast</div>
              {entries.map((e) => {
                const k = keyOf(g.key, e);
                return <DiffRow key={k} entry={e} group={g.key} checked={sel.has(k)} onToggle={() => toggle(k)} />;
              })}
            </div>
          </section>
        );
      })}
    </div>
  );
}

function DiffRow({ entry, group, checked, onToggle }: {
  entry: SyncEntry | RemoteOnly | Song; group: GroupKey; checked: boolean; onToggle: () => void;
}) {
  const both = (side: { title: string; album: string }) => `${side.title} · ${side.album || "(no album)"}`;
  const box = <div><Checkbox className="check" isSelected={checked} onChange={onToggle} aria-label="Include"><span className="box" /></Checkbox></div>;
  if (group === "only_in_ibroadcast") {
    const r = entry as RemoteOnly;
    return <>{box}<div>{r.remote.title}</div><div className="muted">Not on this Mac</div><div>{both(r.remote)}</div></>;
  }
  const s = entry as SyncEntry;
  if (group === "missing") {
    return <>{box}<div>{s.name}</div><div className="muted">Missing</div><div>{s.pair_state === "paired" ? "In iBroadcast" : "Not in iBroadcast"}</div></>;
  }
  if (group === "not_in_ibroadcast") {
    return <>{box}<div>{s.name}</div><div>{s.album || "(no album)"}</div><div className="muted">Not in iBroadcast</div></>;
  }
  const mac = group === "tags_out_of_date" ? s.tags : s.local;
  const macOld = group === "tags_out_of_date" || group === "renamed_in_ibroadcast";
  return (
    <>
      {box}
      <div>{s.name}</div>
      <div className={macOld ? "old" : ""}>{both(mac)}</div>
      <div className={group === "changed_on_mac" ? "old" : ""}>{both(s.remote)}</div>
    </>
  );
}

function FolderMenu({ menu, onClose, onAction }: {
  menu: { x: number; y: number; folder: Folder }; onClose: () => void; onAction: (key: string, folder: Folder) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const away = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) onClose(); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("mousedown", away);
    window.addEventListener("keydown", esc);
    return () => { window.removeEventListener("mousedown", away); window.removeEventListener("keydown", esc); };
  }, [onClose]);
  const f = menu.folder;
  const isDefault = f.audio_default || f.video_default;
  return (
    <div ref={ref} className="context-menu" style={{ left: menu.x, top: menu.y }}>
      <Menu aria-label={`${f.name} folder`} autoFocus="first" onAction={(key) => onAction(String(key), f)}
        disabledKeys={[...(f.audio_default ? ["audio"] : []), ...(f.video_default ? ["video"] : []), ...(isDefault ? ["remove"] : []),
          ...(f.exists ? ["locate"] : ["audio", "video", "finder"])]}>
        {!f.exists && <MenuItem id="locate">Locate Folder…</MenuItem>}
        <MenuItem id="audio">{f.audio_default ? "✓ Audio downloads go here" : "Use for Audio Downloads"}</MenuItem>
        <MenuItem id="video">{f.video_default ? "✓ Video downloads go here" : "Use for Video Downloads"}</MenuItem>
        <Separator />
        <MenuItem id="finder">Show in Finder</MenuItem>
        <Separator />
        <MenuItem id="remove">{isDefault ? "Remove from List (choose another download folder first)" : "Remove from List…"}</MenuItem>
      </Menu>
    </div>
  );
}

function SettingsPane({ account, onConnect, onNotice, onFail, onDisconnected }: {
  account: Account; onConnect: () => void; onNotice: (n: Notice) => void; onFail: (e: unknown) => void;
  onDisconnected: (state: IBroadcastState) => void;
}) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [login, setLogin] = useState<boolean | null>(null);
  const [rows, setRows] = useState<[string, string][]>([]);
  useEffect(() => {
    api.settings().then((s) => { setSettings(s); setRows(Object.entries(s.album_aliases)); }).catch(onFail);
    startAtLogin().then(setLogin).catch(() => setLogin(null));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const save = async (changes: Partial<Settings>) => {
    try { setSettings(await api.saveSettings(changes)); } catch (e) { onFail(e); }
  };
  const saveRows = (next: [string, string][]) => {
    setRows(next);
    save({ album_aliases: Object.fromEntries(next.filter(([k, v]) => k.trim() && v.trim())) });
  };
  if (!settings) return <div className="empty"><span className="spinner" aria-hidden /> Loading…</div>;
  return (
    <div className="settings">
      <section>
        <h3>iBroadcast</h3>
        <p>{account === "connected" ? "Connected. New songs are backed up, and renames and deletes happen in both places."
          : account === "needs_permission" ? "Connected, but Magpie needs your permission to rename and delete songs in iBroadcast."
          : "Not connected."}</p>
        {account !== "connected" && <Button className="btn primary" onPress={onConnect}>{account === "needs_permission" ? "Allow in iBroadcast…" : "Connect iBroadcast…"}</Button>}
        {account !== "not_connected" && (
          <Button className="btn" onPress={async () => {
            try { onDisconnected(await api.disconnect()); onNotice({ tone: "info", text: "Disconnected from iBroadcast. Nothing in iBroadcast was changed." }); }
            catch (e) { onFail(e); }
          }}>Disconnect</Button>
        )}
        <Switch className="switch" isSelected={settings.ibroadcast_upload} onChange={(on) => save({ ibroadcast_upload: on })}>
          <span className="track" /> Back up new songs to iBroadcast
        </Switch>
      </section>
      <section>
        <h3>Song names</h3>
        <Switch className="switch" isSelected={settings.tag_from_filename} onChange={(on) => save({ tag_from_filename: on })}>
          <span className="track" /> Fill in each song's title and album from its name
        </Switch>
        <p className="muted">A name like “Album_Song title” files the song under that album, in Music and in iBroadcast.</p>
        <h4>Album shortcuts</h4>
        <p className="muted">Names that start with the first word are filed under the second album.</p>
        <div className="aliases">
          {rows.map(([k, v], i) => (
            <div key={i} className="alias-row">
              <input aria-label="Name starts with" value={k} onChange={(e) => { const n = [...rows]; n[i] = [e.currentTarget.value, v]; setRows(n); }} onBlur={() => saveRows(rows)} />
              <span>files under</span>
              <input aria-label="Album" value={v} onChange={(e) => { const n = [...rows]; n[i] = [k, e.currentTarget.value]; setRows(n); }} onBlur={() => saveRows(rows)} />
              <Button className="link" onPress={() => saveRows(rows.filter((_, j) => j !== i))}>Remove</Button>
            </div>
          ))}
          <Button className="btn" onPress={() => setRows([...rows, ["", ""]])}>Add Shortcut</Button>
        </div>
      </section>
      {login !== null && (
        <section>
          <h3>Magpie</h3>
          <Switch className="switch" isSelected={login} onChange={async (on) => { await setStartAtLogin(on); setLogin(on); }}>
            <span className="track" /> Open Magpie when you log in
          </Switch>
          <p className="muted">The Stash buttons on YouTube only work while Magpie is open. It stays in the menu bar when you close its window.</p>
        </section>
      )}
    </div>
  );
}

function YouTubePane() {
  return (
    <div className="settings">
      <section>
        <h3>Add the Stash button to YouTube</h3>
        <p>Magpie puts a Stash button under every YouTube video. One click saves the song to your Music folder and backs it up to iBroadcast.</p>
        <ol className="steps">
          <li>
            <p>Your browser needs the free Tampermonkey extension, which lets Magpie add its button.</p>
            <Button className="btn" onPress={() => openInBrowser("https://www.tampermonkey.net/")}>Get Tampermonkey</Button>
          </li>
          <li>
            <p>Add the Stash buttons. Tampermonkey shows a page with an Install button; choose Install.</p>
            <Button className="btn primary" onPress={() => openInBrowser(`${SERVER}/magpie.user.js`)}>Add Stash Buttons</Button>
          </li>
          <li><p>Open any YouTube video. The Stash button is next to Share.</p></li>
        </ol>
        <p className="muted">The buttons work while Magpie is open. Magpie stays in the menu bar when you close this window.</p>
      </section>
    </div>
  );
}
