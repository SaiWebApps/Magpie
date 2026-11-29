import type { Account, Folder, GroupKey, Job, RemoteOnly, Song, SyncEntry, SyncView } from "./api";

export type MacCell =
  | { k: "folder"; folder?: Folder; color: number }
  | { k: "missing"; folderGone: boolean }
  | { k: "mismatch"; entry: SyncEntry }          // the file's stored details are older than its name
  | { k: "download" }                            // only in iBroadcast
  | { k: "failed"; error: string; job: Job }     // a stash that didn't download
  | { k: "busy" }
  | { k: "none" };

export type IbCell =
  | { k: "ok" }
  | { k: "mismatch"; group: GroupKey; entry: SyncEntry }
  | { k: "failed"; message: string; action: string }
  | { k: "warn"; message: string }
  | { k: "busy" }
  | { k: "backup" }
  | { k: "none" };

export type Item = {
  key: string;
  kind: "audio" | "video";
  name: string;        // the file name exactly as on disk
  album: string;
  artist: string;
  length: number;      // seconds; 0 when unknown
  stem: string;        // the whole file name, without its extension
  prefix: string;      // the part before the first "_", "" if none
  base: string;        // the file name without the prefix
  dir: string;         // the folder the file is in, "" when it isn't on this Mac
  libraryFolder: string; // the library folder holding it, "" when none
  color: string;       // its album's color, "" when it has no album
  progress?: number;   // 0–100 while a stash runs
  lengthText?: string; // shown in place of the length while a stash runs
  song?: Song;
  remote?: RemoteOnly;
  job?: Job;
  mac: MacCell;
  ib: IbCell;
};

/** A file name's parts: the album is the part before the first "_" (through
 * the album shortcuts). The name is the whole file name, unchanged. */
export function nameParts(stem: string, aliases: Record<string, string>, tagAlbum = "") {
  const cut = stem.indexOf("_");
  if (cut <= 0 || cut === stem.length - 1) return { name: stem, album: tagAlbum, prefix: "", base: stem };
  const prefix = stem.slice(0, cut).trim();
  const base = stem.slice(cut + 1).trim();
  return { name: stem, album: aliases[prefix] ?? prefix, prefix, base };
}

export function withAlbum(stem: string, album: string, aliases: Record<string, string>): string {
  const base = nameParts(stem, aliases).base;
  const clean = album.trim();
  return clean ? `${clean}_${base}` : base;
}

export function dirOf(path: string): string {
  const cut = path.lastIndexOf("/");
  return cut > 0 ? path.slice(0, cut) : path;
}

const byText = (a: string, b: string) => a.localeCompare(b, undefined, { sensitivity: "base", numeric: true });

const MISMATCH_GROUPS: GroupKey[] = ["renamed_in_ibroadcast", "changed_on_mac", "track_numbers"];

function jobProgress(job: Job): { progress: number; text: string; saving: boolean } {
  const m = job.message;
  switch (m.phase) {
    case "downloading": return { progress: m.percent ?? 0, text: `${Math.round(m.percent ?? 0)}%`, saving: false };
    case "extracting": case "merging": case "fixing": return { progress: 100, text: "100%", saving: false };
    case "playlist_item": {
      const total = m.total || 1;
      return { progress: ((m.current ?? 0) / total) * 100, text: `${m.current ?? 0}/${m.total ?? 0}`, saving: false };
    }
    case "backing_up": case "confirming": return { progress: 100, text: "", saving: true };
    default: return { progress: 0, text: "", saving: false };
  }
}

export function buildItems(songs: Song[], sync: SyncView | null, jobs: Job[], folders: Folder[],
  account: Account, aliases: Record<string, string>, pending: Map<string, string>): Item[] {
  const reviews = new Map<number, { group: GroupKey; entry: SyncEntry }>();
  if (sync) {
    for (const group of [...MISMATCH_GROUPS, "tags_out_of_date"] as GroupKey[]) {
      for (const entry of sync.groups[group] as SyncEntry[]) reviews.set(entry.id, { group, entry });
    }
  }
  const folderAt = (path: string) => folders.findIndex((f) => f.path === path);
  const connected = account === "connected";
  const items: Item[] = [];

  for (const song of songs) {
    const parts = nameParts(song.name, aliases, song.album);
    const key = `s${song.id}`;
    const review = reviews.get(song.id);
    const index = folderAt(song.folder);
    let mac: MacCell = { k: "folder", folder: folders[index], color: index };
    if (song.missing) mac = { k: "missing", folderGone: !(folders[index]?.exists ?? false) };
    else if (review?.group === "tags_out_of_date") mac = { k: "mismatch", entry: review.entry };

    let ib: IbCell;
    const working = ["uploading", "sending", "deleting"].includes(song.ib_state);
    if (song.kind === "video") ib = { k: "none" };
    else if (pending.has(key) || working) ib = { k: "busy" };
    else if (song.ib_state === "failed") ib = { k: "failed", message: song.ib_message, action: song.ib_action };
    else if (song.ib_state === "unverified" && !song.ib_action) ib = { k: "busy" };
    else if (song.ib_state === "unverified" && song.ib_action === "none") ib = { k: "warn", message: song.ib_message };
    else if (song.ib_state === "unverified") ib = { k: "failed", message: song.ib_message, action: song.ib_action };
    else if (!connected) ib = { k: "none" };
    else if (review && MISMATCH_GROUPS.includes(review.group)) ib = { k: "mismatch", group: review.group, entry: review.entry };
    else if (song.pair_state !== "paired") ib = song.missing ? { k: "none" } : { k: "backup" };
    else ib = { k: "ok" };

    if (song.kind === "video") parts.album = "";
    items.push({ key, kind: song.kind, ...parts, artist: song.artist, length: song.length, stem: song.name,
      dir: dirOf(song.path), libraryFolder: song.folder, color: "", song, mac, ib });
  }

  for (const remote of sync?.groups.only_in_ibroadcast ?? []) {
    const key = `t${remote.ib_track_id}`;
    const parts = nameParts(remote.remote.title, aliases, remote.remote.album);
    items.push({
      key, kind: "audio", ...parts, album: remote.remote.album || parts.album, artist: remote.remote.artist,
      length: remote.remote.length, stem: remote.remote.title, dir: "", libraryFolder: "", color: "", remote,
      mac: pending.has(key) ? { k: "busy" } : { k: "download" }, ib: { k: "ok" },
    });
  }

  for (const job of jobs) {
    if (job.state === "done") continue;
    const stem = job.name || job.url;
    const parts = nameParts(stem, aliases);
    const key = `j${job.id}`;
    const step = jobProgress(job);
    const fallback = folders.findIndex((f) => (job.format === "mp3" ? f.audio_default : f.video_default));
    const index = job.folder ? folderAt(job.folder) : fallback;
    const failed = job.state === "failed";
    if (job.format === "mp4") parts.album = "";
    items.push({
      key, kind: job.format === "mp4" ? "video" : "audio", ...parts, artist: "", length: 0, stem,
      dir: step.saving ? folders[index]?.path ?? "" : "", libraryFolder: folders[index]?.path ?? "", color: "", job,
      progress: failed ? undefined : step.progress, lengthText: failed ? "" : step.text,
      mac: failed ? { k: "failed", error: job.message.error ?? "", job }
        : step.saving ? { k: "folder", folder: folders[index], color: index } : { k: "none" },
      ib: step.saving ? { k: "busy" } : { k: "none" },
    });
  }
  const colors = albumColors(items.map(groupOf));
  for (const item of items) item.color = colors.get(groupOf(item)) ?? "";
  return items;
}

export function groupOf(item: Item): string {
  if (item.kind === "video") return item.dir ? `folder:${item.dir}` : "";
  return item.album ? `album:${item.album}` : "";
}

/** A color of its own for every album, none repeated. Albums in name order
 * take hues a golden angle (≈137.5°) apart in OKLCH, where equal steps look
 * equally different, so neighbours are far apart on the wheel; three
 * lightness and chroma tiers keep albums with nearby hues apart too. The
 * lightness follows the theme through --album-l. */
export function albumColors(groups: string[]): Map<string, string> {
  const names = [...new Set(groups.filter(Boolean))].sort(byText);
  const tiers: [number, number][] = [[0, 0.19], [0.07, 0.15], [-0.07, 0.21]];
  return new Map(names.map((name, i) => {
    const hue = (i * 137.508 + 25) % 360;
    const [lift, chroma] = tiers[Math.floor(i / 3) % 3];
    return [name, `oklch(calc(var(--album-l) + ${lift}) ${chroma} ${hue.toFixed(1)})`];
  }));
}

export function formatLength(seconds: number): string {
  if (!seconds) return "";
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(r)}` : `${m}:${pad(r)}`;
}

export type Issue = "mismatch" | "failed" | "missing";
export const ISSUES: { issue: Issue; label: string }[] = [
  { issue: "mismatch", label: "Mismatched" }, { issue: "failed", label: "Failed" }, { issue: "missing", label: "Missing" },
];

export function issuesOf(item: Item): Issue[] {
  const out: Issue[] = [];
  if (item.ib.k === "mismatch" || item.ib.k === "warn" || item.mac.k === "mismatch") out.push("mismatch");
  if (item.ib.k === "failed" || item.mac.k === "failed") out.push("failed");
  if (item.mac.k === "missing") out.push("missing");
  return out;
}

const LENGTHS: [number, string][] = [[300, "Under 5 min"], [900, "5–15 min"], [3600, "15–60 min"], [Infinity, "Over 1 hour"]];

export function lengthBucket(seconds: number): string {
  if (!seconds) return "Unknown length";
  return LENGTHS.find(([limit]) => seconds < limit)![1];
}

export function ibLabel(item: Item): string {
  if (item.ib.k === "none") return item.kind === "video" ? "Video" : "Not backed up";
  return { ok: "Backed up", mismatch: "Mismatch", failed: "Failed", warn: "Mismatch", busy: "Backing up", backup: "Not backed up" }[item.ib.k];
}

// ---- sorting ----

export type SortKey = "name" | "artist" | "album" | "length" | "folder" | "problems";
export type Sort = { key: SortKey; desc: boolean };
export const DEFAULT_SORT: Sort = { key: "name", desc: false };
export const SORT_KEYS: { key: SortKey; label: string }[] = [
  { key: "name", label: "Name" }, { key: "artist", label: "Artist" }, { key: "album", label: "Album" },
  { key: "length", label: "Length" }, { key: "folder", label: "Folder" }, { key: "problems", label: "Problems" },
];


function urgency(item: Item): number {
  if (item.mac.k === "failed" || item.mac.k === "missing" || item.ib.k === "failed") return 0;
  if (item.mac.k === "mismatch" || item.ib.k === "mismatch" || item.ib.k === "warn") return 1;
  if (item.mac.k === "busy" || item.ib.k === "busy" || item.progress !== undefined) return 2;
  if (item.mac.k === "download" || item.ib.k === "backup") return 3;
  return 4;
}

/** Empty values and unknown lengths go last in either direction; ties go by name. */
export function compareItems(a: Item, b: Item, sort: Sort): number {
  const name = byText(a.name, b.name);
  const flip = (n: number) => (sort.desc ? -n : n);
  switch (sort.key) {
    case "name": return flip(name);
    case "artist": case "album": {
      const x = sort.key === "artist" ? a.artist : a.album, y = sort.key === "artist" ? b.artist : b.album;
      if (!x !== !y) return x ? -1 : 1;
      return flip(byText(x, y)) || name;
    }
    case "length":
      if (!a.length !== !b.length) return a.length ? -1 : 1;
      return flip(a.length - b.length) || name;
    case "folder": {
      const x = a.mac.k === "folder" ? a.mac.color : Infinity, y = b.mac.k === "folder" ? b.mac.color : Infinity;
      if ((x === Infinity) !== (y === Infinity)) return x === Infinity ? 1 : -1;
      return flip(x === y ? 0 : x < y ? -1 : 1) || byText(a.dir, b.dir) || name;
    }
    case "problems":
      return flip(urgency(a) - urgency(b)) || name;
  }
}

// ---- the search field: words and tokens ----

export type TokenField = "problem" | "kind" | "album" | "artist" | "folder" | "length" | "ib";
export type Token = { field: TokenField; value: string; not: boolean };

export const sameToken = (a: { field: TokenField; value: string }, b: { field: TokenField; value: string }) =>
  a.field === b.field && a.value === b.value;

function tokenMatches(item: Item, field: TokenField, value: string): boolean {
  switch (field) {
    case "problem": return issuesOf(item).includes(value as Issue);
    case "kind": return item.kind === value;
    case "album": return item.album === value;
    case "artist": return item.artist === value;
    case "folder": return item.libraryFolder === value;
    case "length": return lengthBucket(item.length) === value;
    case "ib": return ibLabel(item) === value;
  }
}

/** The records the search field leaves. Tokens of one kind (two albums) let
 * either through; tokens of different kinds (an album and Failed) must both
 * hold; a "not" token keeps out what it names. Every typed word must appear
 * in the name, artist or album. */
export function applySearch(items: Item[], tokens: Token[], text: string): Item[] {
  const words = text.toLocaleLowerCase().split(" ").filter(Boolean);
  const wanted = new Map<TokenField, string[]>();
  for (const t of tokens) if (!t.not) wanted.set(t.field, [...(wanted.get(t.field) ?? []), t.value]);
  const unwanted = tokens.filter((t) => t.not);
  return items.filter((item) => {
    for (const [field, values] of wanted) if (!values.some((v) => tokenMatches(item, field, v))) return false;
    if (unwanted.some((t) => tokenMatches(item, t.field, t.value))) return false;
    if (!words.length) return true;
    const hay = `${item.name} ${item.artist} ${item.album}`.toLocaleLowerCase();
    return words.every((w) => hay.includes(w));
  });
}

export function tokenLabel(token: { field: TokenField; value: string }): string {
  if (token.field === "problem") return ISSUES.find((i) => i.issue === token.value)?.label ?? token.value;
  if (token.field === "kind") return token.value === "video" ? "Videos" : "Songs";
  return token.value;
}

export type Suggestion = { section: string; field: TokenField; value: string; count: number };

const SECTIONS: { field: TokenField; section: string }[] = [
  { field: "problem", section: "Problems" }, { field: "kind", section: "Show" }, { field: "album", section: "Album" },
  { field: "artist", section: "Artist" }, { field: "folder", section: "Folder" }, { field: "length", section: "Length" },
  { field: "ib", section: "iBroadcast" },
];
const PER_SECTION = 4;

export function suggestionsFor(text: string, items: Item[], folders: Folder[], tokens: Token[]): Suggestion[] {
  const q = text.trim().toLocaleLowerCase();
  if (!q) return [];
  const counts = new Map<TokenField, Map<string, number>>(SECTIONS.map((s) => [s.field, new Map()]));
  const bump = (field: TokenField, value: string) => {
    if (!value) return;
    const m = counts.get(field)!;
    m.set(value, (m.get(value) ?? 0) + 1);
  };
  for (const item of items) {
    for (const issue of issuesOf(item)) bump("problem", issue);
    bump("kind", item.kind);
    bump("album", item.album);
    bump("artist", item.artist);
    bump("folder", item.libraryFolder);
    bump("length", lengthBucket(item.length));
    bump("ib", ibLabel(item));
  }
  for (const f of folders) if (!counts.get("folder")!.has(f.path)) counts.get("folder")!.set(f.path, 0);
  const out: Suggestion[] = [];
  for (const { field, section } of SECTIONS) {
    const found = [...counts.get(field)!]
      .filter(([value]) => {
        if (tokens.some((t) => sameToken(t, { field, value }))) return false;
        const label = tokenLabel({ field, value }).toLocaleLowerCase();
        const folderName = field === "folder" ? folders.find((f) => f.path === value)?.name.toLocaleLowerCase() ?? "" : "";
        return label.includes(q) || folderName.includes(q);
      })
      .sort((a, b) => b[1] - a[1] || byText(a[0], b[0]))
      .slice(0, PER_SECTION);
    for (const [value, count] of found) out.push({ section, field, value, count });
  }
  return out;
}

// ---- album stacks ----

export type Entry =
  | { type: "item"; key: string; item: Item }
  | { type: "stack"; key: string; label: string; folder: boolean; items: Item[] };

function groupLabel(group: string): string {
  const value = group.slice(group.indexOf(":") + 1);
  return group.startsWith("folder:") ? value.slice(value.lastIndexOf("/") + 1) || value : value;
}

/** With stacks on, an album of songs (or a folder of videos) with more than
 * one record becomes one stack, in the place its title (or its first record)
 * sorts to. A stash still running keeps its own record. */
export function buildEntries(items: Item[], stacks: boolean, sort: Sort): Entry[] {
  if (!stacks) return items.map((item) => ({ type: "item", key: item.key, item }));
  const groups = new Map<string, Item[]>();
  for (const item of items) {
    const g = item.job ? "" : groupOf(item);
    if (g) groups.set(g, [...(groups.get(g) ?? []), item]);
  }
  const entries: Entry[] = [];
  const placed = new Set<string>();
  for (const item of items) {
    const g = item.job ? "" : groupOf(item);
    const members = g ? groups.get(g) : undefined;
    if (members && members.length > 1) {
      if (placed.has(g)) continue;
      placed.add(g);
      entries.push({ type: "stack", key: `stack:${g}`, label: groupLabel(g), folder: g.startsWith("folder:"), items: members });
    } else {
      entries.push({ type: "item", key: item.key, item });
    }
  }
  if (sort.key === "name") {
    const label = (e: Entry) => (e.type === "stack" ? e.label : e.item.name);
    entries.sort((a, b) => (sort.desc ? -1 : 1) * byText(label(a), label(b)));
  }
  return entries;
}
