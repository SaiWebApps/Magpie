import { Fragment, memo, useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import {
  Button, ComboBox, Dialog, DialogTrigger, Header, Heading, Input, ListBox, ListBoxItem, Menu, MenuItem, MenuSection,
  MenuTrigger, Modal, ModalOverlay, Popover, useFilter,
} from "react-aria-components";
import {
  api, ApiError, call, checkForUpdate, inTauri, openInBrowser, openYouTube, pickFolder, plural, reveal, ServerStarting, SOMETHING_WRONG,
  type Account, type Activity, type Details, type Folder, type IBroadcastState, type Job, type Library, type Queued,
  type Song, type SyncView,
} from "./api";
import magpiesEmpty from "./assets/magpies-empty.png";
import {
  applySearch, buildEntries, buildItems, compareItems, DEFAULT_SORT, formatLength, ISSUES, issuesOf,
  sameToken, SORT_KEYS, suggestionsFor, tokenLabel,
  type Entry, type Item, type Sort, type Token, type TokenField,
} from "./libraryRows";
import { placeColor } from "./Settings";
import { ConnectSheet, useConnect } from "./Connect";
import { FOLDER, GEAR } from "./icons";
import ibIcon from "./assets/ibroadcast.png";
import "../../stash_form.js";

/** Settings is a window of its own. */
async function openSettings(tab?: "library") {
  if (!inTauri) { window.open("#settings", "_blank"); return; }
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("open_settings", { tab: tab ?? null });
}

declare global {
  // eslint-disable-next-line no-var
  var MagpieStashForm: {
    open: (host: {
      request: (method: string, path: string, body?: unknown) => Promise<unknown>;
      chooseFolder: (() => Promise<string | null>) | null;
      onStashed: (job: Job, body: unknown) => void;
      onClose: () => void;
    }, start: { url: string }) => { close: () => void };
  };
}

type Act = { label: string; run: () => void; primary?: boolean };
type Notice = { text: string; tone: "info" | "warn" | "error"; actions?: Act[] };
type Confirm = { title: string; list?: string[]; button: string; run: () => Promise<void> | void };
type Field = "title" | "artist" | "album";
type Editing = { key: string; focus: Field; start?: string; typed?: boolean; error?: string };
type Draft = Details & { folder: string };
type Watch = "run" | "undo";

// Nothing reads the OLD_ keys; they are cleared at start so they don't linger.
const STACKS_KEY = "magpie.library.stacks";
const OLD_KEYS = ["magpie.library.columns", "magpie.stash.format"];

const STARTING_TOO_LONG_MS = 30000;
// Hold to delete: nothing shows for HOLD_DELAY_MS, so a click never flashes
// red; then the red takes HOLD_FILL_MS to fill one record, HOLD_FILL_MANY_MS
// to fill several.
const HOLD_DELAY_MS = 220;
const HOLD_FILL_MS = 1000;
const HOLD_FILL_MANY_MS = 1500;
type Hold = {
  keys: string[]; els: HTMLElement[]; marks: HTMLElement[]; fx: number; fy: number; x: number; y: number;
  start: number; last: number; progress: number; boost: number; fill: number; frame: number;
};
const SYNC_EVERY_MS = 120000;

const NOTE = <svg className="i" viewBox="0 0 16 16" fill="currentColor"><path d="M6 2.6 13 1v9.3a2.2 2.2 0 1 1-1.3-2V4.1L7.3 5.2v6.6A2.2 2.2 0 1 1 6 9.8z" /></svg>;
const PLAY = <svg className="i" viewBox="0 0 16 16" fill="currentColor"><path d="M4.5 2.8v10.4a.6.6 0 0 0 .9.5l8.1-5.2a.6.6 0 0 0 0-1L5.4 2.3a.6.6 0 0 0-.9.5z" /></svg>;
const SEARCH = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6"><circle cx="7" cy="7" r="4.6" /><path d="m10.5 10.5 3.6 3.6" strokeLinecap="round" /></svg>;
const PLUS = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="M8 3v10M3 8h10" /></svg>;
const STACK = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round"><path d="M8 2.2 14 5.2 8 8.2 2 5.2z" /><path d="M2 8.1 8 11.1 14 8.1M2 10.9 8 13.9 14 10.9" /></svg>;
const PERSON = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4"><circle cx="8" cy="5.5" r="2.6" /><path d="M2.8 14c.6-2.8 2.8-4.4 5.2-4.4s4.6 1.6 5.2 4.4" strokeLinecap="round" /></svg>;
const CLOCK = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"><circle cx="8" cy="8" r="6" /><path d="M8 4.6V8l2.4 1.6" /></svg>;
const CHEVUP = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d="m4 10 4-4 4 4" /></svg>;
const TRAY = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d="M8 2v7.5M5 6.8 8 9.8l3-3" /><path d="M2 9.5v2.6c0 .7.5 1.2 1.2 1.2h9.6c.7 0 1.2-.5 1.2-1.2V9.5" /></svg>;
const PENCIL = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round"><path d="M10.6 2.6 13.4 5.4 5.6 13.2 2.4 13.6 2.8 10.4z" /></svg>;
const TRASH = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"><path d="M2.6 4.2h10.8M6.4 4.2V2.6h3.2v1.6M4 4.2l.7 9.2h6.6l.7-9.2" /></svg>;
const SYNC = <svg className="i" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d="M13 6.2A5.2 5.2 0 0 0 3.3 5M3 9.8A5.2 5.2 0 0 0 12.7 11" /><path d="M3.1 2.6v2.6h2.6M12.9 13.4v-2.6h-2.6" /></svg>;
const YT = <svg className="i yt" viewBox="0 0 16 16" aria-hidden><rect x="0.6" y="3.2" width="14.8" height="10.2" rx="3" fill="#ff0033" /><path d="M6.5 5.9v4.8l4.1-2.4z" fill="#fff" /></svg>;
const FAV = <img className="fav" src={ibIcon} alt="" />;

function breakAfter(text: string, mark: string) {
  const parts = text.split(mark);
  return parts.map((part, i) => <Fragment key={i}>{part}{i < parts.length - 1 && <>{mark}<wbr /></>}</Fragment>);
}

const isStack = (key: string) => key.startsWith("stack:");

const WORKING = ["queued", "running"];
const isActive = (e: Activity) => WORKING.includes(e.state) || WORKING.includes(e.undo);

export default function App() {
  const [folders, setFolders] = useState<Folder[]>([]);
  const [library, setLibrary] = useState<Library | null>(null);
  const [sync, setSync] = useState<SyncView | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [activity, setActivity] = useState<Activity[]>([]);
  const [ib, setIb] = useState<IBroadcastState | null>(null);
  const [waves, setWaves] = useState<Record<string, string>>({});
  const [wavesPending, setWavesPending] = useState(0);
  const [startingSince, setStartingSince] = useState<number | null>(null);
  const [now, setNow] = useState(Date.now());

  const [text, setText] = useState("");
  const [tokens, setTokens] = useState<Token[]>([]);
  const [sort, setSort] = useState<Sort>(DEFAULT_SORT);
  const [stacksOn, setStacksOn] = useState(() => localStorage.getItem(STACKS_KEY) === "on");
  const [openStacks, setOpenStacks] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [cursor, setCursor] = useState<string | null>(null);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [pending, setPending] = useState<Map<string, string>>(new Map());
  const [dropping, setDropping] = useState(false);
  const [vanishing, setVanishing] = useState<Set<string>>(new Set());

  const [notice, setNotice] = useState<Notice | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [stashOpen, setStashOpen] = useState(false);
  const [stashUrl, setStashUrl] = useState("");
  const openStash = useCallback((url = "") => { setStashUrl(url); setStashOpen(true); }, []);

  const undoRef = useRef<() => void>(() => {});
  const watched = useRef<Map<string, Watch>>(new Map());
  const activeEntries = useRef<Set<string>>(new Set());
  const announceRef = useRef<(entry: Activity, how: Watch) => void>(() => {});
  const searchRef = useRef<HTMLInputElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const activeJobs = useRef<Set<string>>(new Set());
  const anchor = useRef<string | null>(null);
  const holdLayer = useRef<HTMLDivElement>(null);
  const dustLayer = useRef<HTMLDivElement>(null);
  const hold = useRef<Hold | null>(null);
  const swallowClick = useRef(false);
  const selectedRef = useRef<string[]>([]);

  const starting = startingSince !== null;
  const account: Account = ib?.account ?? library?.ibroadcast ?? "not_connected";
  const query = useDeferredValue(text);

  useEffect(() => { OLD_KEYS.forEach((key) => localStorage.removeItem(key)); }, []);
  useEffect(() => { localStorage.setItem(STACKS_KEY, stacksOn ? "on" : "off"); }, [stacksOn]);

  // ---- loading ----

  const waitForServer = (e: unknown) => {
    if (e instanceof ServerStarting) { setStartingSince((s) => s ?? Date.now()); return true; }
    return false;
  };

  // Each answer replaces the state only when it changed, so polling redraws nothing.
  const last = useRef<Record<string, string>>({});
  const changed = (name: string, value: unknown) => {
    const json = JSON.stringify(value);
    if (last.current[name] === json) return false;
    last.current[name] = json;
    return true;
  };

  const loadLibrary = useCallback(async () => {
    try {
      const [f, l, i] = await Promise.all([api.folders(), api.library(), api.ibroadcast()]);
      if (changed("folders", f.folders)) setFolders(f.folders);
      if (changed("library", l)) setLibrary(l);
      if (changed("ib", i)) setIb(i);
      setStartingSince(null);
    } catch (e) { waitForServer(e); }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const loadSync = useCallback(async () => {
    try {
      const view = await api.sync();
      if (changed("sync", view)) setSync(view);
    } catch (e) { waitForServer(e); }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const loadWaves = useCallback(async () => {
    try {
      const w = await api.waveforms();
      if (changed("waves", w.waveforms)) setWaves(w.waveforms);
      setWavesPending(w.pending);
    } catch (e) { waitForServer(e); }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const refresh = useCallback(async () => { await loadLibrary(); await loadSync(); }, [loadLibrary, loadSync]);

  const loadJobs = useCallback(async () => {
    try {
      const { jobs: list } = await api.jobs();
      const active = new Set(list.filter((j) => j.state !== "failed").map((j) => j.id));
      const finished = [...activeJobs.current].some((id) => !active.has(id));
      activeJobs.current = active;
      if (changed("jobs", list)) setJobs(list);
      if (finished) refresh();
    } catch (e) { waitForServer(e); }
  }, [refresh]);

  useEffect(() => { loadLibrary().then(() => { loadSync(); loadJobs(); loadWaves(); loadActivity(); }); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // An entry this window started is announced once it finishes; the list
  // reloads whenever any entry finishes, wherever it was started.
  const loadActivity = useCallback(async () => {
    try {
      const { entries } = await api.activity();
      const settled = (e: Activity, how: Watch) => {
        const state = how === "undo" ? e.undo : e.state;
        return state === "done" || state === "failed";
      };
      const active = new Set(entries.filter((e) => e.kind !== "download" && isActive(e)).map((e) => e.id));
      const finished = [...activeEntries.current].some((id) => !active.has(id));
      activeEntries.current = active;
      for (const e of entries) {
        const how = watched.current.get(e.id);
        if (how && settled(e, how)) {
          watched.current.delete(e.id);
          announceRef.current(e, how);
        }
      }
      if (changed("activity", entries)) setActivity(entries);
      if (finished) refresh();
    } catch (e) { waitForServer(e); }
  }, [refresh]); // eslint-disable-line react-hooks/exhaustive-deps

  const activityRunning = activity.some(isActive);
  useEffect(() => {
    const timer = setInterval(loadActivity, activityRunning || watched.current.size ? 1000 : 5000);
    return () => clearInterval(timer);
  }, [loadActivity, activityRunning]);

  // What changes in the Settings window shows here at once.
  useEffect(() => {
    if (!inTauri) return;
    let stop: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) => listen("settings-changed", () => { refresh(); }))
      .then((unlisten) => { stop = unlisten; });
    return () => stop?.();
  }, [refresh]);

  const songs = library?.songs ?? [];
  const working = songs.some((s) => ["uploading", "sending", "deleting"].includes(s.ib_state)) || pending.size > 0;
  useEffect(() => {
    const timer = setInterval(() => { if (starting) setNow(Date.now()); loadLibrary(); }, starting ? 2000 : working ? 3000 : 15000);
    return () => clearInterval(timer);
  }, [loadLibrary, starting, working]);

  const jobsRunning = jobs.some((j) => j.state !== "failed");
  useEffect(() => {
    const timer = setInterval(loadJobs, jobsRunning ? 1000 : 5000);
    return () => clearInterval(timer);
  }, [loadJobs, jobsRunning]);

  useEffect(() => {
    const timer = setInterval(loadSync, SYNC_EVERY_MS);
    return () => clearInterval(timer);
  }, [loadSync]);

  // Waveforms arrive in the background, a few a second, until every song has one.
  useEffect(() => {
    const timer = setInterval(loadWaves, wavesPending > 0 ? 4000 : 30000);
    return () => clearInterval(timer);
  }, [loadWaves, wavesPending]);
  useEffect(() => { loadWaves(); }, [library, loadWaves]);

  // ---- failures ----

  const fixFor = useCallback((action: string, retry?: () => void): Act[] => {
    if (action === "connect_ibroadcast") return [{ label: account === "needs_permission" ? "Allow Access…" : "Connect…", run: () => connect(), primary: true }];
    if (action === "retry" && retry) return [{ label: "Try Again", run: retry, primary: true }];
    if (action === "refresh") return [{ label: "Refresh", run: () => refresh() }];
    if (action === "choose_folder") return [{ label: "Settings…", run: () => openSettings("library") }];
    return [];
  }, [account]); // eslint-disable-line react-hooks/exhaustive-deps

  const fail = useCallback((e: unknown, retry?: () => void) => {
    if (waitForServer(e)) return;
    const err = e instanceof ApiError ? e : new ApiError(SOMETHING_WRONG, "retry");
    setNotice({ text: err.message, tone: "error", actions: fixFor(err.action, retry) });
  }, [fixFor]);

  // ---- iBroadcast connection ----

  const onConnected = useCallback(() => {
    setNotice({ text: "Connected to iBroadcast", tone: "info" });
    refresh();
  }, [refresh]);
  const { connect, open: connectOpen, setOpen: setConnectOpen } = useConnect(setIb, onConnected, fail);

  // ---- records ----

  // A record an unfinished activity entry touches shows as busy.
  const pendingAll = useMemo(() => {
    const all = new Map(pending);
    for (const e of activity) if (e.kind !== "download" && isActive(e)) e.keys.forEach((k) => all.set(k, "busy"));
    return all;
  }, [pending, activity]);

  const items = useMemo(() => buildItems(songs, sync, jobs, folders, account, pendingAll),
    [songs, sync, jobs, folders, account, pendingAll]);
  const byKey = useMemo(() => new Map(items.map((i) => [i.key, i])), [items]);

  const counted = (values: string[]) => {
    const counts = new Map<string, number>();
    for (const v of values) if (v) counts.set(v, (counts.get(v) ?? 0) + 1);
    return [...counts].map(([name, count]) => ({ name, count })).sort((a, b) => b.count - a.count);
  };
  const albums = useMemo(() => counted(items.map((i) => i.album)), [items]);
  const artists = useMemo(() => counted(items.map((i) => i.artist)), [items]);

  const visible = useMemo(() => applySearch(items, tokens, query).sort((a, b) => compareItems(a, b, sort)),
    [items, tokens, query, sort]);
  const entries = useMemo(() => buildEntries(visible, stacksOn, sort), [visible, stacksOn, sort]);

  // The records in the order the arrow keys walk them: a closed stack is one
  // stop, an open one is its records.
  const displayKeys = useMemo(() => entries.flatMap((e) =>
    e.type === "item" ? [e.key] : openStacks.has(e.key) ? e.items.map((i) => i.key) : [e.key]), [entries, openStacks]);

  const selectedKeys = useMemo(() => [...selected].filter((k) => byKey.has(k)), [selected, byKey]);
  selectedRef.current = selectedKeys;

  // ---- actions ----

  const busy = (keys: string[], on: boolean) => setPending((p) => {
    const n = new Map(p);
    keys.forEach((k) => (on ? n.set(k, "busy") : n.delete(k)));
    return n;
  });

  const trackNames = (keys: string[]) =>
    Object.fromEntries(keys.filter((k) => k[0] === "t").map((k) => [k.slice(1), byKey.get(k)?.name ?? ""]));

  const watch = (id: string, how: Watch = "run") => { watched.current.set(id, how); loadActivity(); };

  const retryEntry = useCallback(async (id: string) => {
    try { await api.retry(id); watch(id); } catch (e) { fail(e); }
  }, [fail]); // eslint-disable-line react-hooks/exhaustive-deps

  const undoEntry = useCallback(async (id?: string) => {
    try {
      const entry = await api.undo(id);
      watch(entry.id, "undo");
    } catch (e) {
      if (!id && e instanceof ApiError && e.action === "none") return;    // ⌘Z with nothing to undo
      fail(e);
    }
  }, [fail]); // eslint-disable-line react-hooks/exhaustive-deps

  const undoAct = (id: string): Act => ({ label: "Undo", run: () => undoEntry(id) });

  const announce = (e: Activity, how: Watch) => {
    const failed = (how === "undo" ? e.undo : e.state) === "failed";
    if (failed) {
      const retry = () => retryEntry(e.id);
      const fixes = fixFor(e.action, retry);
      const acts = fixes.length || e.action === "none" ? fixes : [{ label: "Try Again", run: retry, primary: true }];
      setNotice({ tone: "error", text: e.error || SOMETHING_WRONG,
        actions: [...acts, ...(how === "run" && e.undo === "ready" ? [undoAct(e.id)] : [])] });
      return;
    }
    if (how === "undo") { setNotice({ tone: "info", text: e.kind === "delete" ? "Put Back" : "Saved" }); return; }
    const undoable = e.undo === "ready" ? [undoAct(e.id)] : [];
    if (e.kind === "delete") {
      setNotice({ tone: "info", text: e.total === 1 ? "Deleted" : `Deleted ${plural(e.total, "item")}`, actions: undoable });
      setSelected(new Set());
    } else if (e.kind === "move") {
      setNotice({ tone: "info", text: "Moved", actions: undoable });
    } else if (e.kind === "edit") {
      setNotice({ tone: "info", text: "Saved", actions: undoable });
    }
  };
  announceRef.current = announce;

  const queue = useCallback(async (work: Queued, retry: () => void) => {
    try { watch((await api.queue(work)).id); } catch (e) { fail(e, retry); }
  }, [fail]); // eslint-disable-line react-hooks/exhaustive-deps

  const apply = useCallback((action: string, keys: string[]) => {
    if (!keys.length) return;
    const ids = keys.map((k) => Number(k.slice(1)));
    const again = () => apply(action, keys);
    if (action === "delete") queue({ kind: "delete", ids, tracks: [] }, again);
    else queue({ kind: "sync", action, ids, track_names: trackNames(keys) }, again);
  }, [queue, byKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const reportSaved = useCallback((before: Song, after: Song, toIbroadcast: boolean, actions: Act[]) => {
    if (toIbroadcast && before.pair_state === "paired" && after.ib_state !== "synced") {
      const again = after.ib_action === "send" || after.ib_action === "retry"
        ? [{ label: "Send Again", run: () => apply("send", [`s${before.id}`]), primary: true }]
        : fixFor(after.ib_action);
      setNotice({ tone: "warn", text: after.ib_message || "Saved on this Mac only", actions: [...again, ...actions] });
    } else {
      setNotice({ tone: "info", text: "Saved", actions });
    }
  }, [apply, fixFor]);

  /** The name rule makes the file name from the title, artist and album. */
  const saveRecord = useCallback(async (item: Item, draft: Draft) => {
    setEditing(null);
    const song = item.song;
    if (!song) return;
    const details: Details = { title: draft.title.trim(), artist: draft.artist.trim(), album: draft.album.trim() };
    const wantDetails = details.title !== song.title || details.artist !== song.artist || details.album !== song.album;
    const wantFolder = !!draft.folder && draft.folder !== item.dir;
    if (!wantDetails && !wantFolder) return;
    busy([item.key], true);
    try {
      const entry = await api.queue({ kind: "edit", id: song.id, ...(wantDetails ? details : {}),
        ...(wantFolder ? { folder: draft.folder } : {}) }, true);
      const after = entry.results[`s${song.id}`]?.song ?? song;
      if (entry.state === "failed" && entry.action === "edit_again") {
        setEditing({ key: item.key, focus: "title", start: details.title, error: entry.error });
      } else if (entry.state === "failed") {
        announce(entry, "run");
      } else if (entry.state === "done") {
        reportSaved(song, after, wantDetails, entry.undo === "ready" ? [undoAct(entry.id)] : []);
      } else {
        watch(entry.id);
      }
    } catch (e) {
      fail(e, () => saveRecord(item, draft));
    } finally {
      busy([item.key], false);
      await refresh();
    }
  }, [fail, refresh, reportSaved]); // eslint-disable-line react-hooks/exhaustive-deps

  const moveSongs = useCallback((list: Item[], folder: string) => {
    const movable = list.filter((i) => i.song && !i.song.missing && i.dir !== folder);
    if (!movable.length) return;
    queue({ kind: "move", ids: movable.map((i) => i.song!.id), folder }, () => moveSongs(list, folder));
  }, [queue]);
  undoRef.current = () => undoEntry();

  const runDelete = useCallback(async (keys: string[]) => {
    const ids = keys.filter((k) => k[0] === "s").map((k) => Number(k.slice(1)));
    const tracks = keys.filter((k) => k[0] === "t").map((k) => Number(k.slice(1)));
    busy(keys, true);
    try {
      const entry = await api.queue({ kind: "delete", ids, tracks, track_names: trackNames(keys) }, true);
      if (entry.state === "done" || entry.state === "failed") announce(entry, "run");
      else watch(entry.id);
    } catch (e) {
      fail(e, () => runDelete(keys));
    } finally {
      busy(keys, false);
      await refresh();
    }
  }, [fail, refresh, byKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const askDelete = useCallback((keys: string[]) => {
    const chosen = keys.map((k) => byKey.get(k)).filter((i): i is Item => !!i && (!!i.song || !!i.remote));
    if (!chosen.length) return;
    const one = chosen.length === 1;
    setConfirm({
      title: one ? `Delete “${chosen[0].name}”?` : `Delete ${plural(chosen.length, "item")}?`,
      list: one ? undefined : chosen.map((i) => i.name),
      button: "Delete",
      run: () => runDelete(chosen.map((i) => i.key)),
    });
  }, [byKey, runDelete]);

  const retryJob = useCallback(async (job: Job) => {
    try {
      await api.stash({ url: job.url, format: job.format, playlist: job.playlist, folder: job.folder,
        record: job.record?.fields ?? { title: job.name }, entries: job.record?.entries ?? undefined });
      await loadJobs();
    } catch (e) { fail(e, () => retryJob(job)); }
  }, [fail, loadJobs]);

  // A dropped link stashes at once; the server fills in its record from YouTube.
  const stash = useCallback(async (url: string) => {
    let playlist = false;
    try {
      const u = new URL(url);
      playlist = !u.searchParams.get("v") && !!u.searchParams.get("list");
    } catch { /* the server says what's wrong with it */ }
    try {
      const { stash_format } = await api.settings();
      await api.stash({ url, format: stash_format, playlist });
      await loadJobs();
    } catch (e) { fail(e); }
  }, [fail, loadJobs]);

  useEffect(() => {
    if (!stashOpen) return;
    const form = MagpieStashForm.open({
      request: (method, path, body) => call(method, path, body),
      chooseFolder: inTauri ? () => pickFolder("Save to") : null,
      onStashed: () => { loadJobs(); },
      onClose: () => { setStashOpen(false); setStashUrl(""); },
    }, { url: stashUrl });
    return () => form.close();
  }, [stashOpen, stashUrl, loadJobs]);

  // Pasting a YouTube link anywhere in the window opens the Stash form pre-filled.
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const target = e.target as HTMLElement | null;
      const typing = !!target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable);
      if (typing || stashOpen || !!confirm || connectOpen || editing) return;
      const pasted = e.clipboardData?.getData("text")?.trim() || "";
      if (/^https?:\/\/(www\.|m\.|music\.)?(youtube\.com|youtu\.be)\//i.test(pasted)) {
        e.preventDefault();
        openStash(pasted);
      }
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [stashOpen, confirm, connectOpen, editing, openStash]);

  // Silent background update check on startup + manual "Check for Updates…" menu item.
  const runUpdateCheck = useCallback(async (manual: boolean) => {
    try {
      const update = await checkForUpdate();
      if (update) {
        setNotice({
          tone: "info",
          text: `Magpie ${update.version} is available`,
          actions: [{
            label: "Update & Restart",
            run: () => {
              setNotice({ tone: "info", text: `Downloading Magpie ${update.version}…` });
              update.install().catch(() => setNotice({ tone: "error", text: "Could not install the update. Try again later." }));
            },
          }],
        });
      } else if (manual) {
        setNotice({ tone: "info", text: "Magpie is up to date" });
      }
    } catch {
      if (manual) setNotice({ tone: "error", text: "Couldn't check for updates right now." });
    }
  }, []);

  useEffect(() => {
    if (!inTauri) return;
    const timer = setTimeout(() => runUpdateCheck(false), 8000);
    let stop: (() => void) | undefined;
    import("@tauri-apps/api/event").then(({ listen }) =>
      listen("check-updates", () => runUpdateCheck(true)),
    ).then((unlisten) => { stop = unlisten; });
    return () => { clearTimeout(timer); stop?.(); };
  }, [runUpdateCheck]);

  const locateFolder = useCallback(async (path: string) => {
    const folder = folders.find((f) => f.path === path);
    if (!folder) return;
    const picked = await pickFolder(`Where is “${folder.name}” now?`);
    if (!picked) return;
    try {
      await api.addFolder(picked);
      if (folder.audio_default) await api.setDefault("audio", picked);
      if (folder.video_default) await api.setDefault("video", picked);
      setFolders((await api.removeFolder(folder.path)).folders);
      setTimeout(loadLibrary, 1500);
    } catch (e) { fail(e); }
  }, [folders, fail, loadLibrary]);

  const act = useMemo<Actions>(() => ({
    download: (item) => apply("download", [item.key]),
    retry: (item) => { if (item.job) retryJob(item.job); },
    locate: (path) => locateFolder(path),
    remove: (item) => askDelete([item.key]),
    ib: (item, action) => apply(action, [item.key]),
    backUp: (list) => apply("upload", list.map((i) => i.key)),
    connect,
    reveal: (path) => { reveal(path); },
    copy: (text) => {
      navigator.clipboard.writeText(text).catch(() => setNotice({ tone: "error", text: "Magpie couldn't copy the link." }));
    },
    folders,
    targets: (item) => {
      const keys = selectedRef.current;
      if (keys.length < 2 || !keys.includes(item.key)) return [item];
      return keys.map((k) => byKey.get(k)).filter((i): i is Item => !!i);
    },
    moveTo: async (list, folder) => {
      const target = folder ?? await pickFolder(list.length === 1 ? list[0].name : plural(list.length, "song"));
      if (target) moveSongs(list, target);
    },
  }), [apply, retryJob, locateFolder, askDelete, connect, folders, byKey, moveSongs]);

  // ---- selecting and editing ----

  const startEdit = useCallback((key: string, focus: Field, typed?: string) => {
    const item = byKey.get(key);
    if (!item?.song || item.song.missing) return;
    setSelected(new Set([key]));
    setCursor(key);
    setEditing({ key, focus, start: typed, typed: typed !== undefined });
  }, [byKey]);

  const toggleStack = useCallback((key: string) => setOpenStacks((s) => {
    const n = new Set(s);
    if (n.has(key)) n.delete(key); else n.add(key);
    return n;
  }), []);

  const select = useCallback((key: string, toggle: boolean, range: boolean) => {
    setCursor(key);
    setSelected((prev) => {
      if (range && anchor.current) {
        const a = displayKeys.indexOf(anchor.current), b = displayKeys.indexOf(key);
        if (a >= 0 && b >= 0) {
          const [lo, hi] = a < b ? [a, b] : [b, a];
          return new Set(displayKeys.slice(lo, hi + 1).filter((k) => !isStack(k)));
        }
      }
      anchor.current = key;
      if (toggle) {
        const n = new Set(prev);
        if (n.has(key)) n.delete(key); else n.add(key);
        return n;
      }
      return new Set([key]);
    });
  }, [displayKeys]);

  const onGridClick = (e: React.MouseEvent) => {
    if (swallowClick.current) { swallowClick.current = false; return; }
    const target = e.target as HTMLElement;
    if (!e.currentTarget.contains(target)) return;
    if (target.closest(".editing")) return;
    const card = target.closest("[data-key]") as HTMLElement | null;
    if (!card) {
      if (!target.closest("button")) { setSelected(new Set()); setCursor(null); }
      return;
    }
    const key = card.dataset.key!;
    if (isStack(key)) {
      setCursor(key);
      if (!target.closest("button")) toggleStack(key);
      return;
    }
    select(key, e.metaKey, e.shiftKey);
  };

  const onGridDoubleClick = (e: React.MouseEvent) => {
    const target = e.target as HTMLElement;
    if (!e.currentTarget.contains(target)) return;
    const field = (target.closest("[data-field]") as HTMLElement | null)?.dataset.field as Field | undefined;
    const key = (target.closest("[data-key]") as HTMLElement | null)?.dataset.key;
    if (field && key && !isStack(key)) startEdit(key, field);
  };

  // No right-click menu anywhere in the window, not even the web view's own.
  useEffect(() => {
    const none = (e: MouseEvent) => e.preventDefault();
    window.addEventListener("contextmenu", none, true);
    return () => window.removeEventListener("contextmenu", none, true);
  }, []);

  const columns = () => {
    const el = gridRef.current;
    return el ? Math.max(1, getComputedStyle(el).gridTemplateColumns.split(" ").length) : 1;
  };

  const step = useCallback((by: number) => {
    if (!displayKeys.length) return;
    const at = cursor ? displayKeys.indexOf(cursor) : -1;
    const next = displayKeys[at < 0 ? 0 : Math.min(displayKeys.length - 1, Math.max(0, at + by))];
    setCursor(next);
    anchor.current = next;
    setSelected(isStack(next) ? new Set() : new Set([next]));
  }, [displayKeys, cursor]);

  useEffect(() => {
    if (!cursor) return;
    document.querySelector(`[data-key="${CSS.escape(cursor)}"]`)?.scrollIntoView({ block: "nearest" });
  }, [cursor]);

  // ---- keyboard ----

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      const typing = target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable;
      const modal = stashOpen || !!confirm || connectOpen;
      if (e.metaKey) {
        if (e.key === "f") { e.preventDefault(); searchRef.current?.focus(); }
        else if (e.key === "n") { e.preventDefault(); setStashOpen(true); }
        else if (e.key === "z" && !typing) { e.preventDefault(); undoRef.current(); }
        else if (e.key === "Backspace" && !typing) { e.preventDefault(); askDelete(selectedKeys); }
        else if (e.key === "a" && !typing && !modal) { e.preventDefault(); setSelected(new Set(displayKeys.filter((k) => !isStack(k)))); }
        return;
      }
      if (typing || modal || editing || e.ctrlKey || e.altKey) return;
      if (target.closest("[role='dialog'], .pop")) return;
      if (target.tagName === "BUTTON" && (e.key === "Enter" || e.key === " ")) return;
      if (e.key === "ArrowRight") { e.preventDefault(); step(1); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); step(-1); }
      else if (e.key === "ArrowDown") { e.preventDefault(); step(columns()); }
      else if (e.key === "ArrowUp") { e.preventDefault(); step(-columns()); }
      else if (e.key === "Enter") {
        if (cursor && isStack(cursor)) { e.preventDefault(); toggleStack(cursor); }
        else if (selectedKeys.length === 1) { e.preventDefault(); startEdit(selectedKeys[0], "title"); }
      }
      else if (e.key === "Escape") { setSelected(new Set()); setCursor(null); }
      else if (e.key.length === 1 && e.key !== " " && selectedKeys.length === 1) {
        e.preventDefault();
        startEdit(selectedKeys[0], "title", e.key);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [stashOpen, confirm, connectOpen, editing, cursor, selectedKeys, displayKeys, step, startEdit, toggleStack, askDelete]);

  // ---- hold to delete ----

  const drawHold = (h: Hold) => {
    const layer = holdLayer.current;
    if (!layer || h.progress <= 0) return;
    swallowClick.current = true;
    if (!h.marks.length) {
      h.marks = h.els.map(() => layer.appendChild(Object.assign(document.createElement("div"), { className: "hold" })));
      if (h.keys.length > 1) {
        const count = layer.appendChild(Object.assign(document.createElement("div"), { className: "hold-count" }));
        count.textContent = h.keys.length.toLocaleString();
        Object.assign(count.style, { left: `${h.x}px`, top: `${h.y - 14}px` });
      }
    }
    h.els.forEach((el, i) => {
      const r = el.getBoundingClientRect();
      const cx = h.fx * r.width, cy = h.fy * r.height;
      const reach = Math.max(Math.hypot(cx, cy), Math.hypot(r.width - cx, cy), Math.hypot(cx, r.height - cy), Math.hypot(r.width - cx, r.height - cy));
      Object.assign(h.marks[i].style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`,
        clipPath: `circle(${(h.progress * reach).toFixed(1)}px at ${cx.toFixed(1)}px ${cy.toFixed(1)}px)` });
    });
  };

  const cancelHold = useCallback(() => {
    const h = hold.current;
    if (!h) return;
    cancelAnimationFrame(h.frame);
    hold.current = null;
    holdLayer.current?.replaceChildren();
  }, []);

  const dissolve = (el: HTMLElement) => {
    const layer = dustLayer.current;
    if (!layer || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const r = el.getBoundingClientRect();
    const color = getComputedStyle(el).getPropertyValue("--c").trim() || "var(--crit)";
    for (let i = 0; i < 64; i++) {
      const speck = document.createElement("span");
      speck.className = "dust";
      const size = 3 + Math.random() * 5;
      Object.assign(speck.style, { left: `${r.left + Math.random() * r.width}px`, top: `${r.top + Math.random() * r.height}px`,
        width: `${size}px`, height: `${size}px`, background: color, animationDelay: `${Math.random() * 120}ms` });
      speck.style.setProperty("--dx", `${(Math.random() - 0.5) * 140}px`);
      speck.style.setProperty("--dy", `${-30 - Math.random() * 110}px`);
      speck.addEventListener("animationend", () => speck.remove());
      layer.appendChild(speck);
    }
  };

  const finishHold = useCallback((h: Hold) => {
    hold.current = null;
    holdLayer.current?.replaceChildren();
    h.els.forEach(dissolve);
    setVanishing((v) => new Set([...v, ...h.keys]));
    runDelete(h.keys).finally(() => setVanishing((v) => {
      const n = new Set(v);
      h.keys.forEach((k) => n.delete(k));
      return n;
    }));
  }, [runDelete]);

  const onPointerDown = (e: React.PointerEvent) => {
    swallowClick.current = false;
    if (e.button !== 0 || e.metaKey || e.shiftKey || e.ctrlKey) return;
    const target = e.target as HTMLElement;
    if (!e.currentTarget.contains(target)) return;
    if (target.closest("button, input, .editing, .pop, .stackwrap")) return;
    const el = target.closest("[data-key]") as HTMLElement | null;
    const key = el?.dataset.key;
    const deletable = (k: string) => { const i = byKey.get(k); return !!i && (!!i.song || !!i.remote); };
    if (!el || !key || !deletable(key)) return;
    // A hold covers the selection. Pressing a record outside it selects that
    // record alone first, so what's highlighted is always what would go.
    const inSelection = selectedKeys.includes(key);
    if (!inSelection) { setSelected(new Set([key])); setCursor(key); anchor.current = key; }
    const keys = inSelection ? [key, ...selectedKeys.filter((k) => k !== key && deletable(k))] : [key];
    const els = [el, ...keys.slice(1).map((k) => document.querySelector(`[data-key="${CSS.escape(k)}"]`) as HTMLElement | null)
      .filter((x): x is HTMLElement => !!x)];
    cancelHold();
    const r = el.getBoundingClientRect();
    const now = performance.now();
    const h: Hold = { keys, els, marks: [], fx: (e.clientX - r.left) / r.width, fy: (e.clientY - r.top) / r.height,
      x: e.clientX, y: e.clientY, start: now, last: now, progress: 0, boost: 1,
      fill: keys.length > 1 ? HOLD_FILL_MANY_MS : HOLD_FILL_MS, frame: 0 };
    hold.current = h;
    const tick = (t: number) => {
      if (hold.current !== h) return;
      if (t - h.start > HOLD_DELAY_MS) h.progress = Math.min(1, h.progress + ((t - h.last) * h.boost) / h.fill);
      h.last = t;
      drawHold(h);
      if (h.progress >= 1) finishHold(h);
      else h.frame = requestAnimationFrame(tick);
    };
    h.frame = requestAnimationFrame(tick);
  };

  useEffect(() => {
    const moved = (e: PointerEvent) => {
      const h = hold.current;
      if (h && Math.hypot(e.clientX - h.x, e.clientY - h.y) > 6) cancelHold();
    };
    // A force click on the trackpad fills it faster.
    const force = (e: Event) => {
      const h = hold.current;
      const pressure = (e as MouseEvent & { webkitForce?: number }).webkitForce ?? 0;
      if (h && pressure >= 2) h.boost = 4;
    };
    window.addEventListener("pointermove", moved, true);
    window.addEventListener("pointerup", cancelHold, true);
    window.addEventListener("pointercancel", cancelHold, true);
    window.addEventListener("wheel", cancelHold, true);
    window.addEventListener("blur", cancelHold);
    window.addEventListener("webkitmouseforcedown", force, true);
    window.addEventListener("webkitmouseforcechanged", force, true);
    return () => {
      window.removeEventListener("pointermove", moved, true);
      window.removeEventListener("pointerup", cancelHold, true);
      window.removeEventListener("pointercancel", cancelHold, true);
      window.removeEventListener("wheel", cancelHold, true);
      window.removeEventListener("blur", cancelHold);
      window.removeEventListener("webkitmouseforcedown", force, true);
      window.removeEventListener("webkitmouseforcechanged", force, true);
    };
  }, [cancelHold]);

  useEffect(() => {
    if (notice?.tone !== "info") return;
    const timer = setTimeout(() => setNotice((n) => (n === notice ? null : n)), 6000);
    return () => clearTimeout(timer);
  }, [notice]);

  // ---- dropping a link on the window stashes it ----

  useEffect(() => {
    const isLink = (e: DragEvent) => {
      const types = [...(e.dataTransfer?.types ?? [])];
      return !types.includes("Files") && (types.includes("text/uri-list") || types.includes("text/plain"));
    };
    const over = (e: DragEvent) => {
      if (!isLink(e)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
      setDropping(true);
    };
    const leave = (e: DragEvent) => { if (!e.relatedTarget) setDropping(false); };
    const end = () => setDropping(false);
    const drop = (e: DragEvent) => {
      if (!isLink(e) || !e.dataTransfer) return;
      e.preventDefault();
      setDropping(false);
      const url = linkIn(e.dataTransfer);
      if (url) stash(url);
      else setNotice({ tone: "warn", text: "Magpie can only stash a link." });
    };
    window.addEventListener("dragenter", over);
    window.addEventListener("dragover", over);
    window.addEventListener("dragleave", leave);
    window.addEventListener("dragend", end);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragenter", over);
      window.removeEventListener("dragover", over);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("dragend", end);
      window.removeEventListener("drop", drop);
    };
  }, [stash]);

  // ---- rendering ----

  const card = (item: Item) => editing?.key === item.key ? (
    <RecordEditor key={`${item.key}-edit-${editing.error ?? ""}`} item={item} editing={editing}
      albums={albums} artists={artists} account={account} act={act}
      onSave={saveRecord} onCancel={() => setEditing(null)} />
  ) : (
    <RecordCard key={item.key} item={item} selected={selected.has(item.key)} cursor={cursor === item.key} vanishing={vanishing.has(item.key)}
      wave={item.song ? waves[String(item.song.id)] : undefined} account={account} act={act} />
  );

  const renderEntry = (entry: Entry) => {
    if (entry.type === "item") return card(entry.item);
    if (openStacks.has(entry.key)) {
      return (
        <div key={entry.key} className="band" style={{ "--c": entry.items[0].color } as React.CSSProperties}>
          <div className="band-head">
            <span className="glyph small">{STACK}</span>
            <span className="band-name">{entry.label}</span>
            <span className="count">{plural(entry.items.length, entry.folder ? "video" : "song")}</span>
            <Button className="band-close" aria-label="Close" onPress={() => toggleStack(entry.key)}>{CHEVUP}</Button>
          </div>
          <div className="grid inner">{entry.items.map(card)}</div>
        </div>
      );
    }
    return <StackCard key={entry.key} entry={entry} cursor={cursor === entry.key} act={act} />;
  };

  const ready = !!library?.available && items.length > 0;

  return (
    <div className="app">
      <header className="toolbar" data-tauri-drag-region>
        <div className="lights-space" data-tauri-drag-region />
        <div className="center">
          <span className="stash-twin" aria-hidden />
          <SearchBar inputRef={searchRef} text={text} onText={setText} tokens={tokens} onTokens={setTokens}
            sort={sort} onSort={setSort} items={items} folders={folders} account={account}
            showConnect={!!ib && account !== "connected"} onConnect={connect} />
          <Button className="stash" aria-label="Stash" onPress={() => openStash("")}>{PLUS}</Button>
          <Button className="yt-btn glass" aria-label="Browse YouTube" onPress={() => openYouTube()}>
            <span className="yt-play" aria-hidden>▶</span>YouTube
          </Button>
        </div>
        <div className="spacer" data-tauri-drag-region />
        <div className="cap glass">
          <Button className={`ib${stacksOn ? " on" : ""}`} aria-label="Album Stacks" aria-pressed={stacksOn}
            onPress={() => setStacksOn((on) => !on)}>{STACK}</Button>
          <ActivityButton entries={activity} fixFor={fixFor} onUndo={undoEntry} onRetry={retryEntry} onRetryJob={retryJob} />
          <Button className="ib" aria-label="Settings" onPress={() => openSettings()}>{GEAR}</Button>
        </div>
      </header>

      <main className={`scroll${dropping ? " dropping" : ""}`} onClick={onGridClick} onDoubleClick={onGridDoubleClick} onPointerDown={onPointerDown}>
        {starting && !library && (
          <div className="empty"><span className="spin" aria-hidden />
            {now - (startingSince ?? now) > STARTING_TOO_LONG_MS && (
              <p>Magpie couldn't start. <Button className="link" onPress={() => { setStartingSince(Date.now()); loadLibrary(); }}>Try Again</Button></p>
            )}
          </div>
        )}
        {library && !library.available && <div className="empty"><p>{library.reason}</p><Button className="btn" onPress={() => loadLibrary()}>Try Again</Button></div>}
        {library?.available && items.length === 0 && !dropping && (
          <div className="empty">
            {library.scanning ? <span className="spin" aria-hidden /> : (
              <div className="empty-nest">
                <div className="nest-art">
                  <img src={magpiesEmpty} alt="Two playful magpies perched on a branch with a golden music note" />
                </div>
                <h2>Your nest is empty</h2>
                <p className="muted">Browse YouTube right inside Magpie, or paste (⌘V) or drop any YouTube link here to stash your first song.</p>
                <div className="nest-actions">
                  <Button className="btn primary" onPress={() => openYouTube()}>▶ Browse YouTube</Button>
                  <Button className="btn" onPress={() => openStash("")}>Paste a Link…</Button>
                </div>
                <p className="nest-hint dim-text">
                  Want Stash buttons in your browser too?{" "}
                  <Button className="link" onPress={() => openSettings()}>Set Up…</Button>
                </p>
              </div>
            )}
          </div>
        )}
        {(ready || dropping) && (
          <div className="grid" ref={gridRef} role="list" aria-label="Library">
            {dropping && <div className="rec ghost" aria-hidden>{PLUS}</div>}
            {entries.map(renderEntry)}
          </div>
        )}
      </main>
      <div ref={holdLayer} className="hold-layer" aria-hidden />
      <div ref={dustLayer} className="dust-layer" aria-hidden />

      {notice && (
        <div className={`toast glass ${notice.tone}`} role="status">
          {notice.tone === "info" ? <span className="ok">✓</span> : <span className={`ic ${notice.tone === "error" ? "crit" : "warn"}`}>{notice.tone === "error" ? "✕" : "!"}</span>}
          <span className="toast-text">{notice.text}</span>
          {notice.actions?.map((a) => (
            <Button key={a.label} className={`act${a.primary ? " pri" : ""}`} onPress={() => { setNotice(null); a.run(); }}>{a.label}</Button>
          ))}
          <Button className="x" aria-label="Dismiss" onPress={() => setNotice(null)}>✕</Button>
        </div>
      )}

      <ConnectSheet open={connectOpen} ib={ib} onOpenChange={setConnectOpen} onRetry={connect} />

      <ModalOverlay isOpen={!!confirm} onOpenChange={(open) => !open && setConfirm(null)} isDismissable className="overlay">
        <Modal className="sheet alert">
          <Dialog role="alertdialog" className="sheet-dialog">
            {({ close }) => (
              <>
                <Heading slot="title">{confirm?.title}</Heading>
                {confirm?.list && (
                  <ul className="names">
                    {confirm.list.slice(0, 5).map((n) => <li key={n}>{n}</li>)}
                    {confirm.list.length > 5 && <li className="muted">+{confirm.list.length - 5}</li>}
                  </ul>
                )}
                <div className="sheet-buttons">
                  <Button className="btn" autoFocus onPress={close}>Cancel</Button>
                  <Button className="btn danger" onPress={() => { const job = confirm; close(); job?.run(); }}>{confirm?.button}</Button>
                </div>
              </>
            )}
          </Dialog>
        </Modal>
      </ModalOverlay>
    </div>
  );
}

function linkIn(data: DataTransfer): string | null {
  const listed = data.getData("text/uri-list").split("\n").map((l) => l.trim()).filter((l) => l && !l.startsWith("#"));
  const candidate = listed[0] || data.getData("text/plain").trim().split("\n")[0]?.trim() || "";
  try {
    const url = new URL(candidate);
    return url.protocol === "https:" || url.protocol === "http:" ? url.toString() : null;
  } catch {
    return null;
  }
}

// ---- the search field: words, tokens, the panel and the sort ----

function tokenIcon(field: TokenField, value: string) {
  if (field === "problem") return <span className={`ic ${value === "mismatch" ? "warn" : "crit"}`}>{value === "mismatch" ? "!" : "✕"}</span>;
  if (field === "kind") return value === "video" ? PLAY : NOTE;
  if (field === "album") return STACK;
  if (field === "artist") return PERSON;
  if (field === "folder") return FOLDER;
  if (field === "length") return CLOCK;
  return FAV;
}

function SearchBar({ inputRef, text, onText, tokens, onTokens, sort, onSort, items, folders, account, showConnect, onConnect }: {
  inputRef: React.RefObject<HTMLInputElement | null>; text: string; onText: (t: string) => void;
  tokens: Token[]; onTokens: React.Dispatch<React.SetStateAction<Token[]>>;
  sort: Sort; onSort: (s: Sort) => void; items: Item[]; folders: Folder[]; account: Account;
  showConnect: boolean; onConnect: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [hi, setHi] = useState(0);
  const wrap = useRef<HTMLDivElement>(null);
  const suggestions = useMemo(() => suggestionsFor(text, items, folders, tokens), [text, items, folders, tokens]);
  useEffect(() => setHi(0), [text]);

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!wrap.current?.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("pointerdown", away, true);
    return () => window.removeEventListener("pointerdown", away, true);
  }, [open]);

  const counts = useMemo(() => {
    const c = { mismatch: 0, failed: 0, missing: 0, audio: 0, video: 0, troubled: 0 };
    for (const i of items) {
      const found = issuesOf(i);
      for (const x of found) c[x]++;
      if (found.length) c.troubled++;
      c[i.kind]++;
    }
    return c;
  }, [items]);

  const has = (field: TokenField, value: string) => tokens.some((t) => sameToken(t, { field, value }));
  const add = (field: TokenField, value: string) => {
    onTokens((ts) => (ts.some((t) => sameToken(t, { field, value })) ? ts : [...ts, { field, value, not: false }]));
    onText("");
    inputRef.current?.focus();
  };
  const toggle = (field: TokenField, value: string) => {
    onTokens((ts) => (ts.some((t) => sameToken(t, { field, value }))
      ? ts.filter((t) => !sameToken(t, { field, value }))
      : [...ts, { field, value, not: false }]));
    inputRef.current?.focus();
  };
  const flip = (index: number) => onTokens((ts) => ts.map((t, i) => (i === index ? { ...t, not: !t.not } : t)));
  const remove = (index: number) => { onTokens((ts) => ts.filter((_, i) => i !== index)); inputRef.current?.focus(); };

  const onKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" && suggestions.length) { e.preventDefault(); setOpen(true); setHi((h) => Math.min(h + 1, suggestions.length - 1)); }
    else if (e.key === "ArrowUp" && suggestions.length) { e.preventDefault(); setHi((h) => Math.max(h - 1, 0)); }
    else if (e.key === "Enter") {
      e.preventDefault();
      const s = suggestions[hi];
      if (text.trim() && s && open) add(s.field, s.value);
      else setOpen(false);
    }
    else if (e.key === "Backspace" && !text && tokens.length) onTokens((ts) => ts.slice(0, -1));
    else if (e.key === "Escape") {
      e.preventDefault();
      if (text) onText("");
      else { setOpen(false); inputRef.current?.blur(); }
    }
  };

  const sorted = sort.key !== DEFAULT_SORT.key || sort.desc !== DEFAULT_SORT.desc;
  const sortLabel = SORT_KEYS.find((s) => s.key === sort.key)?.label ?? "";
  const severe = counts.failed > 0 || counts.missing > 0;
  const focus = () => { inputRef.current?.focus(); setOpen(true); };
  const keep = (e: React.MouseEvent) => e.preventDefault();

  const row = (key: string, icon: React.ReactNode, label: string, count: number | null, on: boolean, run: () => void, highlighted = false, onHover?: () => void) => (
    <button key={key} className={`o${highlighted ? " hi" : ""}${count === 0 ? " dim" : ""}`} onMouseDown={keep} onClick={run} onMouseEnter={onHover}>
      {icon}<span className="grow">{label}</span>{on && <span className="ck">✓</span>}{count !== null && <span className="n">{count.toLocaleString()}</span>}
    </button>
  );

  let panel: React.ReactNode = null;
  if (open && text.trim()) {
    if (suggestions.length) {
      panel = suggestions.map((s, i) => (
        <Fragment key={`${s.field}:${s.value}`}>
          {(i === 0 || suggestions[i - 1].section !== s.section) && <div className="h">{s.section}</div>}
          {row(`${s.field}:${s.value}`, tokenIcon(s.field, s.value), tokenLabel(s), s.count, false,
            () => add(s.field, s.value), i === hi, () => setHi(i))}
        </Fragment>
      ));
    }
  } else if (open) {
    const problems = ISSUES.filter((p) => counts[p.issue] > 0);
    panel = (
      <>
        {problems.length > 0 && <div className="h">Problems</div>}
        {problems.map((p) => row(p.issue, tokenIcon("problem", p.issue), p.label, counts[p.issue], has("problem", p.issue), () => toggle("problem", p.issue)))}
        {showConnect && row("connect", FAV, account === "needs_permission" ? "Allow iBroadcast…" : "Connect iBroadcast…", null, false, () => { setOpen(false); onConnect(); })}
        {(problems.length > 0 || showConnect) && <hr />}
        <div className="h">Show</div>
        {row("audio", NOTE, "Songs", counts.audio, has("kind", "audio"), () => toggle("kind", "audio"))}
        {row("video", PLAY, "Videos", counts.video, has("kind", "video"), () => toggle("kind", "video"))}
        <hr />
        <div className="h">Sort</div>
        <div className="sortrow">
          {SORT_KEYS.map((s) => (
            <button key={s.key} className={sort.key === s.key ? "on" : ""} onMouseDown={keep}
              onClick={() => onSort({ key: s.key, desc: sort.key === s.key ? sort.desc : false })}>{s.label}</button>
          ))}
          <button className="dir" aria-label={sort.desc ? "Descending" : "Ascending"} onMouseDown={keep}
            onClick={() => onSort({ ...sort, desc: !sort.desc })}>{sort.desc ? "↓" : "↑"}</button>
        </div>
      </>
    );
  }

  return (
    <div ref={wrap} className="searchwrap">
      <div className={`cap glass search${open ? " focus" : ""}`}
        onMouseDown={(e) => { if ((e.target as HTMLElement).closest("button, input")) return; e.preventDefault(); focus(); }}>
        {SEARCH}
        <div className="toks">
          {tokens.map((t, i) => (
            <span key={`${t.field}:${t.value}`} className={`tok${t.not ? " not" : ""}`}>
              <button className="tok-label" onMouseDown={keep} onClick={() => flip(i)}>
                {tokenIcon(t.field, t.value)}{t.not && <span className="ne">≠</span>}{tokenLabel(t)}
              </button>
              <button className="tok-x" aria-label="Remove" onMouseDown={keep} onClick={() => remove(i)}>✕</button>
            </span>
          ))}
          <input ref={inputRef} value={text} placeholder={tokens.length ? "" : "Search"} aria-label="Search"
            spellCheck={false} autoCorrect="off"
            onChange={(e) => { onText(e.currentTarget.value); setOpen(true); }}
            onFocus={() => setOpen(true)} onKeyDown={onKey} />
        </div>
        {sorted && <button className="sorted-by" onMouseDown={keep} onClick={focus}>{sortLabel} {sort.desc ? "↓" : "↑"}</button>}
        {!open && counts.troubled > 0 && (
          <button className="issues" aria-label="Problems" onMouseDown={keep} onClick={focus}>
            <span className={`ic ${severe ? "crit" : "warn"}`}>{severe ? "✕" : "!"}</span>{counts.troubled.toLocaleString()}
          </button>
        )}
      </div>
      {panel && <div className="menu panel glass">{panel}</div>}
    </div>
  );
}

// ---- records ----

type Actions = {
  download: (item: Item) => void;
  retry: (item: Item) => void;
  locate: (path: string) => void;
  remove: (item: Item) => void;
  ib: (item: Item, action: string) => void;
  backUp: (items: Item[]) => void;
  connect: () => void;
  reveal: (path: string) => void;
  copy: (text: string) => void;
  folders: Folder[];
  targets: (item: Item) => Item[];
  moveTo: (items: Item[], folder: string | null) => void;
};

const Waveform = memo(function Waveform({ data }: { data: string }) {
  const { d, width } = useMemo(() => {
    const bars = data.split(",").map(Number);
    const path = bars.map((v, i) => {
      const h = Math.max(2, (v / 100) * 40);
      return `M${i * 3} ${((40 - h) / 2).toFixed(1)}h2v${h.toFixed(1)}h-2z`;
    }).join("");
    return { d: path, width: bars.length * 3 };
  }, [data]);
  return <div className="wave" aria-hidden><svg viewBox={`0 0 ${width} 40`} preserveAspectRatio="none"><path d={d} /></svg></div>;
});

const folderColor = (item: Item) => (item.mac.k === "folder" ? placeColor(item.mac.color) : "var(--gray)");

const recordColor = (item: Item) => item.color || folderColor(item);

const RecordCard = memo(function RecordCard({ item, selected, cursor, vanishing, wave, account, act }: {
  item: Item; selected: boolean; cursor: boolean; vanishing: boolean; wave?: string; account: Account; act: Actions;
}) {
  const running = item.progress !== undefined;
  const cls = ["rec", selected && "sel", cursor && !selected && "cursor", running && "prog", vanishing && "vanish",
    !running && (item.ib.k === "busy" || item.mac.k === "busy") && "syncing",
    item.mac.k === "failed" && "fail", item.mac.k === "missing" && "dim"].filter(Boolean).join(" ");
  const style = { "--c": recordColor(item), ...(running ? { "--p": `${item.progress}%` } : {}) } as React.CSSProperties;
  return (
    <div className={cls} data-key={item.key} role="listitem" aria-selected={selected} style={style}>
      <div className="body">
        {wave && item.mac.k === "folder" && <Waveform data={wave} />}
        <div className="top">
          <span className="glyph">{item.kind === "video" ? PLAY : NOTE}</span>
          <div className="lines">
            <span className="v title" data-field="title">{breakAfter(item.name, "_")}</span>
            {item.kind === "audio" && <>
              <span className="v sub" data-field="artist">{item.artist || <span className="dim-text">—</span>}</span>
              <span className="v sub" data-field="album">{item.album || <span className="dim-text">—</span>}</span>
            </>}
          </div>
        </div>
      </div>
      <div className="foot">
        <div className="where"><MacStatus item={item} act={act} /></div>
        {item.song?.source_url && <div className="where"><YouTubeMenu url={item.song.source_url} act={act} /></div>}
        <div className="state">
          <IbStatus item={item} account={account} act={act} />
          <span className="len">{item.lengthText ?? formatLength(item.length)}</span>
        </div>
      </div>
    </div>
  );
});

function StackCard({ entry, cursor, act }: { entry: Extract<Entry, { type: "stack" }>; cursor: boolean; act: Actions }) {
  const list = entry.items;
  const dirs = [...new Set(list.map((i) => i.dir).filter(Boolean))];
  const first = list[0].mac;
  const sameFolder = list.every((i) => i.mac.k === "folder" && first.k === "folder" && i.mac.color === first.color);
  const place = sameFolder && first.k === "folder" ? placeColor(first.color) : "var(--gray)";
  const color = list[0].color;
  const total = list.reduce((t, i) => t + (i.length || 0), 0);
  const failed = list.filter((i) => i.ib.k === "failed").length;
  const mismatched = list.filter((i) => i.ib.k === "mismatch" || i.ib.k === "warn").length;
  const missing = list.filter((i) => i.mac.k === "missing").length;
  const unsaved = list.filter((i) => i.ib.k === "backup");
  const ib = failed ? <span className="cell crit">{FAV}<span className="ic crit">✕</span>{failed}</span>
    : mismatched ? <span className="cell warn">{FAV}<span className="ic warn">!</span>{mismatched}</span>
    : list.some((i) => i.ib.k === "busy") ? <span className="cell">{FAV}<span className="spin" aria-hidden /></span>
    : unsaved.length ? <Button className="cell act" onPress={() => act.backUp(unsaved)}>{FAV}Back Up</Button>
    : list.every((i) => i.ib.k === "none") ? null
    : <span className="cell">{FAV}<span className="ic good">✓</span></span>;
  return (
    <div className="stackwrap" data-key={entry.key} role="listitem" style={{ "--c": color } as React.CSSProperties}>
      <div className="layer" /><div className="layer l1" />
      <div className={`rec stack${cursor ? " cursor" : ""}`}>
        <div className="top">
          <span className="glyph">{STACK}</span>
          <div className="lines">
            <span className="v title">{breakAfter(entry.label, "_")}</span>
            <span className="count">{plural(list.length, entry.folder ? "video" : "song")}</span>
          </div>
        </div>
        <div className="foot">
          {dirs.map((dir) => (
            <div key={dir} className="where">
              <LocationMenu dir={dir} color={place} reveal={dir} targets={() => list.filter((i) => i.dir === dir)} act={act} />
            </div>
          ))}
          {missing > 0 && <div className="where"><span className="cell crit"><span className="ic crit">✕</span>{missing}</span></div>}
          <div className="state">{ib ?? <span />}<span className="len">{formatLength(total)}</span></div>
        </div>
      </div>
    </div>
  );
}

/** Title, artist and album are written into the file, and the name rule
 * renames it from them. A video has a title only. */
function RecordEditor({ item, editing, albums, artists, account, act, onSave, onCancel }: {
  item: Item; editing: Editing; albums: { name: string; count: number }[];
  artists: { name: string; count: number }[]; account: Account; act: Actions;
  onSave: (item: Item, draft: Draft) => void; onCancel: () => void;
}) {
  const song = item.song!;
  const [title, setTitle] = useState(editing.start ?? song.title);
  const [album, setAlbum] = useState(song.album);
  const [artist, setArtist] = useState(song.artist);
  const [folder, setFolder] = useState(item.dir);
  const ref = useRef<HTMLDivElement>(null);
  const done = useRef(false);
  const draft = useRef<Draft>({ title, artist, album, folder });
  draft.current = { title, artist, album, folder };

  const finish = useCallback((save: boolean) => {
    if (done.current) return;
    done.current = true;
    if (save) onSave(item, draft.current); else onCancel();
  }, [item, onSave, onCancel]);

  useEffect(() => {
    const away = (e: PointerEvent) => {
      const target = e.target as HTMLElement;
      if (ref.current?.contains(target) || target.closest?.(".pop")) return;
      finish(true);
    };
    window.addEventListener("pointerdown", away, true);
    return () => window.removeEventListener("pointerdown", away, true);
  }, [finish]);

  const onKey = (e: React.KeyboardEvent) => {
    e.stopPropagation();
    if (e.key === "Escape") { e.preventDefault(); finish(false); }
  };
  const place = (e: React.FocusEvent<HTMLInputElement>) => {
    const input = e.currentTarget;
    if (editing.typed && editing.focus === "title") input.setSelectionRange(input.value.length, input.value.length);
    else input.select();
  };
  const pick = async () => {
    const picked = await pickFolder(item.name);
    if (picked) setFolder(picked);
  };

  return (
    <div ref={ref} className="rec editing" data-key={item.key} role="listitem" onKeyDown={onKey}
      style={{ "--c": recordColor(item) } as React.CSSProperties}>
      <div className="form">
        <span className="glyph">{item.kind === "video" ? PLAY : NOTE}</span>
        <div className="name-field">
          <input className="field title-f" aria-label="Title" value={title} autoFocus={editing.focus === "title"} onFocus={place}
            spellCheck={false}
            onChange={(e) => setTitle(e.currentTarget.value)}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); finish(true); } }} />
          {editing.error && <span className="edit-error">{editing.error}</span>}
        </div>
        {item.kind === "audio" && <>
          <label>Artist</label>
          <FieldCombo label="Artist" value={artist} start={song.artist} options={artists} autoFocus={editing.focus === "artist"}
            onChange={setArtist} onEnter={() => finish(true)} onFocus={place} />
          <label>Album</label>
          <FieldCombo label="Album" value={album} start={song.album} options={albums} autoFocus={editing.focus === "album"}
            onChange={setAlbum} onEnter={() => finish(true)} onFocus={place} />
        </>}
        <label>Folder</label>
        <Button className="field picker" onPress={pick}>
          <span className="dot" style={{ background: folderColor(item) }} /><span className="p">{breakAfter(folder, "/")}</span>{FOLDER}
        </Button>
      </div>
      <div className="foot">
        <div className="state"><IbStatus item={item} account={account} act={act} /><span className="len">{formatLength(item.length)}</span></div>
      </div>
    </div>
  );
}

function FieldCombo({ label, value, start, options, autoFocus, onChange, onEnter, onFocus }: {
  label: string; value: string; start: string; options: { name: string; count: number }[]; autoFocus: boolean;
  onChange: (v: string) => void; onEnter: () => void; onFocus: (e: React.FocusEvent<HTMLInputElement>) => void;
}) {
  const { startsWith, contains } = useFilter({ sensitivity: "base" });
  const suggestions = value.trim() && value !== start
    ? [...options.filter((o) => startsWith(o.name, value)), ...options.filter((o) => !startsWith(o.name, value) && contains(o.name, value))]
      .filter((o) => o.name !== value).slice(0, 8)
    : [];
  return (
    <ComboBox aria-label={label} inputValue={value} onInputChange={onChange} allowsCustomValue menuTrigger="input"
      items={suggestions} onSelectionChange={(k) => { if (k != null) onChange(String(k)); }}>
      <Input className="field" autoFocus={autoFocus} onFocus={onFocus} spellCheck={false}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.currentTarget.getAttribute("aria-activedescendant")) { e.preventDefault(); onEnter(); }
        }} />
      <Popover className="pop glass suggest" placement="bottom start" offset={4}>
        <ListBox className="suggest-list">
          {(o: { name: string; count: number }) => (
            <ListBoxItem id={o.name} textValue={o.name} className="mi">
              <span className="grow">{o.name}</span><span className="n">{o.count}</span>
            </ListBoxItem>
          )}
        </ListBox>
      </Popover>
    </ComboBox>
  );
}

function CellPopover({ trigger, triggerClass, children }: { trigger: React.ReactNode; triggerClass: string; children: (close: () => void) => React.ReactNode }) {
  return (
    <DialogTrigger>
      <Button className={`cell ${triggerClass}`}>{trigger}</Button>
      <Popover className="pop glass detail" placement="bottom start" offset={4}>
        <Dialog className="detail-dialog" aria-label="Details">{({ close }) => <>{children(close)}</>}</Dialog>
      </Popover>
    </DialogTrigger>
  );
}

function MacStatus({ item, act }: { item: Item; act: Actions }) {
  const m = item.mac;
  if (m.k === "folder") {
    const dir = item.dir || m.folder?.path || "";
    if (!dir) return <span />;
    if (!item.song || item.song.missing) {
      return <span className="where-btn still"><span className="fold" style={{ color: placeColor(m.color) }}>{FOLDER}</span><span className="p">{breakAfter(dir, "/")}</span></span>;
    }
    return <LocationMenu dir={dir} color={placeColor(m.color)} reveal={item.song.path} targets={() => act.targets(item)} act={act} />;
  }
  if (m.k === "busy") return <span className="cell"><span className="spin" aria-hidden /></span>;
  if (m.k === "download") return <Button className="cell act" onPress={() => act.download(item)}>Download</Button>;
  if (m.k === "missing") {
    return (
      <CellPopover triggerClass="crit" trigger={<><span className="ic crit">✕</span>Missing</>}>
        {(close) => (
          <>
            <h4><span className="ic crit">✕</span>{item.name}</h4>
            <div className="btns">
              {m.folderGone && item.song && <Button className="btn primary" onPress={() => { close(); act.locate(item.song!.folder); }}>Locate Folder…</Button>}
              <Button className="btn" onPress={() => { close(); act.remove(item); }}>Delete…</Button>
            </div>
          </>
        )}
      </CellPopover>
    );
  }
  if (m.k === "failed") {
    return (
      <CellPopover triggerClass="crit" trigger={<><span className="ic crit">✕</span>Failed</>}>
        {(close) => (
          <>
            <h4><span className="ic crit">✕</span>{item.name}</h4>
            {m.error && <p className="detail-text">{m.error}</p>}
            <div className="btns"><Button className="btn primary" onPress={() => { close(); act.retry(item); }}>Try Again</Button></div>
          </>
        )}
      </CellPopover>
    );
  }
  return <span />;
}

function LocationMenu({ dir, color, reveal: shown, targets, act }: {
  dir: string; color: string; reveal: string; targets: () => Item[]; act: Actions;
}) {
  const choose = (key: React.Key) => {
    const k = String(key);
    if (k === "finder") act.reveal(shown);
    else if (k === "choose") act.moveTo(targets(), null);
    else act.moveTo(targets(), k.slice(3));
  };
  return (
    <MenuTrigger>
      <Button className="where-btn">
        <span className="fold" style={{ color }}>{FOLDER}</span>
        <span className="p">{breakAfter(dir, "/")}</span>
        <span className="chev" aria-hidden>⌄</span>
      </Button>
      <Popover className="pop glass where-pop" placement="bottom start" offset={6}>
        <Menu className="where-menu" aria-label="Location" onAction={choose}>
          <MenuItem id="finder" className="mi">Show in Finder</MenuItem>
          <MenuSection className="where-section">
            <Header className="h">Move to</Header>
            {act.folders.filter((f) => f.exists).map((f) => (
              <MenuItem key={f.path} id={`to:${f.path}`} textValue={f.path} className="mi">
                <span className="ck">{f.path === dir ? "✓" : ""}</span><span className="grow">{f.path}</span>
              </MenuItem>
            ))}
          </MenuSection>
          <MenuItem id="choose" className="mi">Choose Folder…</MenuItem>
        </Menu>
      </Popover>
    </MenuTrigger>
  );
}

function YouTubeMenu({ url, act }: { url: string; act: Actions }) {
  const choose = (key: React.Key) => (key === "open" ? openInBrowser(url) : act.copy(url));
  return (
    <MenuTrigger>
      <Button className="where-btn yt-btn" aria-label="YouTube">
        <span className="fold">{YT}</span>
        <span className="chev" aria-hidden>⌄</span>
      </Button>
      <Popover className="pop glass where-pop" placement="bottom start" offset={6}>
        <Menu className="where-menu" aria-label="YouTube" onAction={choose}>
          <MenuItem id="open" className="mi">Open on YouTube</MenuItem>
          <MenuItem id="copy" className="mi">Copy Link</MenuItem>
        </Menu>
      </Popover>
    </MenuTrigger>
  );
}

// ---- the activity list ----

const KIND_ICONS: Record<Activity["kind"], React.ReactNode> = { download: TRAY, move: FOLDER, delete: TRASH, edit: PENCIL, sync: SYNC };
const VERBS: Record<string, [string, string]> = {
  move: ["Moving", "Moved"], delete: ["Deleting", "Deleted"], edit: ["Saving", "Saved"], send: ["Sending", "Sent"],
  upload: ["Backing up", "Backed up"], use_ibroadcast: ["Updating", "Updated"], download: ["Downloading", "Downloaded"],
};

function entryLabel(e: Activity): string {
  if (e.total <= 1 || e.kind === "download") return e.names[0] || plural(1, "song");
  const [doing, did] = VERBS[e.kind === "sync" ? e.sync_action : e.kind] ?? ["", ""];
  const noun = e.kind === "delete" && e.keys.some((k) => k[0] === "t") ? "item" : "song";
  return `${isActive(e) ? doing : did} ${plural(e.total, noun)}`;
}

function entryProgress(e: Activity): { text: string; pct: number | null } {
  if (e.kind === "download") {
    const m = e.job?.message;
    if (m?.phase === "downloading") return { text: `${Math.round(m.percent ?? 0)}%`, pct: m.percent ?? 0 };
    if (m?.phase === "playlist_item" && m.total) return { text: `${m.current ?? 0}/${m.total}`, pct: ((m.current ?? 0) / m.total) * 100 };
    return { text: "", pct: null };
  }
  if (e.total > 1) return { text: `${e.done}/${e.total}`, pct: (e.done / e.total) * 100 };
  return { text: "", pct: null };
}

type EntryActions = {
  fixFor: (action: string, retry?: () => void) => Act[];
  onUndo: (id: string) => void;
  onRetry: (id: string) => void;
  onRetryJob: (job: Job) => void;
};

function ActivityRow({ e, fixFor, onUndo, onRetry, onRetryJob }: EntryActions & { e: Activity }) {
  const undoing = WORKING.includes(e.undo);
  const failed = e.state === "failed" || e.undo === "failed";
  const running = !failed && isActive(e);
  const undone = e.undo === "done";
  const retry = () => (e.kind === "download" && e.job ? onRetryJob(e.job) : onRetry(e.id));
  const fixes = failed ? fixFor(e.action, retry) : [];
  const fix = !failed || fixes.length || e.action === "none" ? fixes : [{ label: "Try Again", run: retry }];
  const progress = running ? entryProgress(e) : null;
  const icon = failed ? <span className="ic crit">✕</span>
    : e.state === "done" && !undone && e.undo !== "ready" ? <span className="ic good">✓</span>
    : KIND_ICONS[e.kind];
  return (
    <div className={`act-row${undone ? " undone" : ""}`}>
      <div className="act-line">
        <span className="act-ic">{icon}</span>
        <span className="act-name">{breakAfter(entryLabel(e), "_")}</span>
        {running && (e.state === "queued" && !undoing ? <span className="act-state">Waiting</span>
          : progress?.text ? <span className="act-state">{progress.text}</span> : <span className="spin" aria-hidden />)}
        {fix.map((a) => <Button key={a.label} className="act" onPress={a.run}>{a.label}</Button>)}
        {!running && e.undo === "ready" && <Button className="act" onPress={() => onUndo(e.id)}>Undo</Button>}
      </div>
      {progress?.pct != null && <div className="bar"><span style={{ width: `${progress.pct}%` }} /></div>}
      {failed && e.error && <p className="act-error">{e.error}</p>}
    </div>
  );
}

function ActivityButton({ entries, ...actions }: EntryActions & { entries: Activity[] }) {
  const running = entries.some(isActive);
  return (
    <DialogTrigger>
      <Button className="ib" aria-label="Activity">{running ? <span className="spin" aria-hidden /> : TRAY}</Button>
      <Popover className="pop glass activity-pop" placement="bottom end" offset={8}>
        <Dialog className="detail-dialog" aria-label="Activity">
          {entries.length ? entries.map((e) => <ActivityRow key={e.id} e={e} {...actions} />)
            : <div className="act-empty">{TRAY}</div>}
        </Dialog>
      </Popover>
    </DialogTrigger>
  );
}

function IbStatus({ item, account, act }: { item: Item; account: Account; act: Actions }) {
  const c = item.ib;
  if (c.k === "none") return null;
  if (c.k === "ok") return <span className="cell" aria-label="In iBroadcast">{FAV}<span className="ic good">✓</span></span>;
  if (c.k === "busy") return <span className="cell">{FAV}<span className="spin" aria-hidden /></span>;
  if (c.k === "backup") return <Button className="cell act" onPress={() => act.ib(item, "upload")}>{FAV}Back Up</Button>;
  if (c.k === "mismatch") {
    const e = c.entry;
    return (
      <CellPopover triggerClass="warn" trigger={<>{FAV}<span className="ic warn">!</span>Mismatch</>}>
        {(close) => (
          <>
            <h4><span className="ic warn">!</span>{item.name}</h4>
            <div className="cmp">
              <span className="k">This Mac</span>
              <span>{e.local.title} · {e.local.album || "—"}</span>
              <span className="k">{FAV}iBroadcast</span>
              <span>{e.remote.title} · {e.remote.album || "—"}</span>
            </div>
            <div className="btns">
              <Button className="btn primary" onPress={() => { close(); act.ib(item, "send"); }}>Use This Mac's</Button>
              <Button className="btn" onPress={() => { close(); act.ib(item, "use_ibroadcast"); }}>Use iBroadcast's</Button>
            </div>
          </>
        )}
      </CellPopover>
    );
  }
  const failed = c.k === "failed";
  const message = c.message;
  const action = failed ? c.action : "none";
  const fix = action === "connect_ibroadcast" ? { label: account === "needs_permission" ? "Allow Access…" : "Connect…", run: act.connect }
    : action === "send" || (action === "retry" && item.song?.pair_state === "paired" && !item.song.missing) ? { label: "Send Again", run: () => act.ib(item, "send") }
    : action === "retry" && item.song?.missing ? { label: "Delete Again", run: () => act.ib(item, "delete") }
    : action === "upload" || action === "retry" ? { label: "Back Up", run: () => act.ib(item, "upload") }
    : null;
  return (
    <CellPopover triggerClass={failed ? "crit" : "warn"}
      trigger={failed ? <>{FAV}<span className="ic crit">✕</span>Failed</> : <>{FAV}<span className="ic warn">!</span>Mismatch</>}>
      {(close) => (
        <>
          <h4><span className={`ic ${failed ? "crit" : "warn"}`}>{failed ? "✕" : "!"}</span>{item.name}</h4>
          {message && <p className="detail-text">{message}</p>}
          {fix && <div className="btns"><Button className="btn primary" onPress={() => { close(); fix.run(); }}>{fix.label}</Button></div>}
        </>
      )}
    </CellPopover>
  );
}
