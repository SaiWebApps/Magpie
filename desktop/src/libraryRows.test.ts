import { describe, expect, it } from "vitest";
import type { Folder, Job, RemoteOnly, Song, SyncEntry, SyncView } from "./api";
import {
  albumColors, applySearch, buildEntries, buildItems, compareItems, dirOf, formatLength, groupOf, ibLabel, issuesOf,
  lengthBucket, suggestionsFor, tokenLabel, type Item, type Sort, type Token,
} from "./libraryRows";

const folder = (path: string, over: Partial<Folder> = {}): Folder => ({
  path, name: path.slice(path.lastIndexOf("/") + 1), display: path, exists: true,
  audio_default: false, video_default: false, ...over,
});
const SONGS = folder("/m/Songs", { audio_default: true });
const VIDEOS = folder("/m/Videos", { video_default: true });
const EXTRA = folder("/m/Extra");
const GONE = folder("/m/Gone", { exists: false });
const FOLDERS = [SONGS, VIDEOS, EXTRA, GONE];

let nextId = 1;
const song = (over: Partial<Song> = {}): Song => {
  const id = over.id ?? nextId++;
  const name = over.name ?? `Song ${id}`;
  return {
    id, path: `/m/Songs/${name}.mp3`, name, title: name, album: "", folder: "/m/Songs", kind: "audio", artist: "",
    length: 0, size: 1, ib_track_id: 0, pair_state: "unpaired", missing: false, ib_state: "", ib_message: "",
    ib_action: "", source_url: "", ...over,
  };
};

const job = (over: Partial<Job> = {}): Job => ({
  id: "j1", url: "https://www.youtube.com/watch?v=x", name: "Stashing", format: "mp3", playlist: false, folder: null,
  record: null, state: "running", message: { type: "progress", phase: "starting" }, ...over,
});

const remote = (id: number, title: string, over: Partial<RemoteOnly["remote"]> = {}): RemoteOnly => ({
  ib_track_id: id, remote: { title, album: "", artist: "", length: 0, ...over },
});

const emptySync = (groups: Partial<SyncView["groups"]> = {}): SyncView => ({
  counts: {},
  groups: { renamed_in_ibroadcast: [], changed_on_mac: [], not_in_ibroadcast: [], only_in_ibroadcast: [], missing: [], ...groups },
});

const entry = (s: Song): SyncEntry => ({ ...s, local: { title: s.title, album: s.album }, remote: { title: "Other", album: "" } });

const one = (s: Song, opts: { sync?: SyncView | null; account?: "connected" | "not_connected" | "needs_permission";
  pending?: Map<string, string>; folders?: Folder[] } = {}) =>
  buildItems([s], opts.sync ?? null, [], opts.folders ?? FOLDERS, opts.account ?? "connected", opts.pending ?? new Map())[0];

const jobItem = (j: Job, folders = FOLDERS) => buildItems([], null, [j], folders, "connected", new Map())[0];

describe("dirOf", () => {
  it("is the folder a file is in", () => {
    expect(dirOf("/m/Songs/Album/A.mp3")).toBe("/m/Songs/Album");
    expect(dirOf("A.mp3")).toBe("A.mp3");
  });
});

describe("buildItems: songs", () => {
  it("keys each song by its id and colors its folder by its place in the list", () => {
    const item = one(song({ id: 7, folder: "/m/Extra", path: "/m/Extra/Sub/A.mp3" }));
    expect(item.key).toBe("s7");
    expect(item.mac).toEqual({ k: "folder", folder: EXTRA, color: 2 });
    expect(item.dir).toBe("/m/Extra/Sub");
    expect(item.libraryFolder).toBe("/m/Extra");
  });

  it("marks a missing file, and says whether its folder is gone", () => {
    expect(one(song({ missing: true })).mac).toEqual({ k: "missing", folderGone: false });
    expect(one(song({ missing: true, folder: "/m/Gone" })).mac).toEqual({ k: "missing", folderGone: true });
    expect(one(song({ missing: true, folder: "/not/listed" })).mac).toEqual({ k: "missing", folderGone: true });
  });

  it("never gives a video an album or an iBroadcast state", () => {
    const item = one(song({ kind: "video", album: "Clips", ib_state: "failed", ib_message: "x", ib_action: "retry" }));
    expect(item.album).toBe("");
    expect(item.ib).toEqual({ k: "none" });
  });

  it("shows work in progress as busy", () => {
    for (const ib_state of ["uploading", "sending", "deleting"] as const) {
      expect(one(song({ ib_state })).ib).toEqual({ k: "busy" });
    }
    const s = song();
    expect(one(s, { pending: new Map([[`s${s.id}`, "busy"]]) }).ib).toEqual({ k: "busy" });
  });

  it("shows a failure with its message and the action that fixes it, connected or not", () => {
    const s = song({ ib_state: "failed", ib_message: "No room", ib_action: "retry" });
    expect(one(s).ib).toEqual({ k: "failed", message: "No room", action: "retry" });
    expect(one(s, { account: "not_connected" }).ib).toEqual({ k: "failed", message: "No room", action: "retry" });
  });

  it("reads an unverified backup by its action", () => {
    expect(one(song({ ib_state: "unverified" })).ib).toEqual({ k: "busy" });
    expect(one(song({ ib_state: "unverified", ib_action: "none", ib_message: "m" })).ib).toEqual({ k: "warn", message: "m" });
    expect(one(song({ ib_state: "unverified", ib_action: "send", ib_message: "m" })).ib)
      .toEqual({ k: "failed", message: "m", action: "send" });
  });

  it("shows nothing about iBroadcast until it is connected", () => {
    expect(one(song({ pair_state: "paired" }), { account: "not_connected" }).ib).toEqual({ k: "none" });
    expect(one(song({ pair_state: "paired" }), { account: "needs_permission" }).ib).toEqual({ k: "none" });
  });

  it("shows a mismatch from either review group of the Sync view", () => {
    const a = song({ pair_state: "paired" }), b = song({ pair_state: "paired" });
    const sync = emptySync({ renamed_in_ibroadcast: [entry(a)], changed_on_mac: [entry(b)] });
    const [ia, ib] = buildItems([a, b], sync, [], FOLDERS, "connected", new Map());
    expect(ia.ib).toMatchObject({ k: "mismatch", group: "renamed_in_ibroadcast" });
    expect(ib.ib).toMatchObject({ k: "mismatch", group: "changed_on_mac" });
  });

  it("offers Back Up for an unpaired song, but not for a missing one", () => {
    expect(one(song()).ib).toEqual({ k: "backup" });
    expect(one(song({ missing: true })).ib).toEqual({ k: "none" });
    expect(one(song({ pair_state: "paired" })).ib).toEqual({ k: "ok" });
  });
});

describe("buildItems: tracks only in iBroadcast", () => {
  it("lists them with a Download cell, busy while that runs", () => {
    const sync = emptySync({ only_in_ibroadcast: [remote(42, "Online", { album: "Web", artist: "Them", length: 99 })] });
    const [item] = buildItems([], sync, [], FOLDERS, "connected", new Map());
    expect(item).toMatchObject({ key: "t42", kind: "audio", name: "Online", album: "Web", artist: "Them", length: 99,
      dir: "", mac: { k: "download" }, ib: { k: "ok" } });
    const [busy] = buildItems([], sync, [], FOLDERS, "connected", new Map([["t42", "busy"]]));
    expect(busy.mac).toEqual({ k: "busy" });
  });
});

describe("buildItems: stashes", () => {
  it("leaves out finished stashes", () => {
    expect(buildItems([], null, [job({ state: "done" })], FOLDERS, "connected", new Map())).toEqual([]);
  });

  it("shows download progress", () => {
    const item = jobItem(job({ message: { type: "progress", phase: "downloading", percent: 41.6 } }));
    expect(item).toMatchObject({ key: "jj1", progress: 41.6, lengthText: "42%", mac: { k: "none" }, ib: { k: "none" }, dir: "" });
  });

  it("shows converting as a full bar", () => {
    for (const phase of ["extracting", "merging", "fixing"]) {
      expect(jobItem(job({ message: { type: "progress", phase } }))).toMatchObject({ progress: 100, lengthText: "100%" });
    }
  });

  it("counts a playlist's songs", () => {
    expect(jobItem(job({ message: { type: "progress", phase: "playlist_item", current: 2, total: 5 } })))
      .toMatchObject({ progress: 40, lengthText: "2/5" });
    expect(jobItem(job({ message: { type: "progress", phase: "playlist_item" } })))
      .toMatchObject({ progress: 0, lengthText: "0/0" });
  });

  it("puts a song being backed up in its folder, busy in iBroadcast", () => {
    const item = jobItem(job({ message: { type: "progress", phase: "confirming" } }));
    expect(item).toMatchObject({ dir: "/m/Songs", libraryFolder: "/m/Songs", mac: { k: "folder", folder: SONGS, color: 0 },
      ib: { k: "busy" }, progress: 100, lengthText: "" });
  });

  it("uses the stash's own folder, else the default for its format", () => {
    const backing = { type: "progress" as const, phase: "backing_up" };
    expect(jobItem(job({ folder: "/m/Extra", message: backing })).dir).toBe("/m/Extra");
    expect(jobItem(job({ format: "mp4", message: backing })).dir).toBe("/m/Videos");
  });

  it("shows a failed stash with its error and no progress", () => {
    const j = job({ state: "failed", message: { type: "done", ok: false, error: "YouTube said no" } });
    const item = jobItem(j);
    expect(item.mac).toEqual({ k: "failed", error: "YouTube said no", job: j });
    expect(item.progress).toBeUndefined();
    expect(item.lengthText).toBe("");
  });

  it("names a stash by its link until it has a name, and gives a video no album", () => {
    expect(jobItem(job({ name: "" })).name).toBe("https://www.youtube.com/watch?v=x");
    const video = jobItem(job({ format: "mp4", record: { fields: { title: "t", album: "A" }, entries: null } }));
    expect(video).toMatchObject({ kind: "video", album: "" });
    expect(jobItem(job({ record: { fields: { title: "t", album: "A" }, entries: null } })).album).toBe("A");
  });
});

describe("album colors", () => {
  it("gives songs of one album one color, other albums others, and no album none", () => {
    const items = buildItems([song({ album: "B" }), song({ album: "A" }), song({ album: "B" }), song()], null, [],
      FOLDERS, "connected", new Map());
    expect(items[0].color).toBe(items[2].color);
    expect(items[0].color).not.toBe(items[1].color);
    expect(items[3].color).toBe("");
  });

  it("never repeats a color, whatever order the albums come in", () => {
    const names = Array.from({ length: 30 }, (_, i) => `album:Album ${i}`);
    const colors = albumColors(names);
    expect(new Set(colors.values()).size).toBe(30);
    expect(albumColors([...names].reverse())).toEqual(colors);
    expect(albumColors(["", ""]).size).toBe(0);
  });

  it("groups videos by folder and songs by album", () => {
    const [video, audio, loose] = buildItems([song({ kind: "video", path: "/m/Videos/Clips/c.mp4", folder: "/m/Videos" }),
      song({ album: "LP" }), song({ kind: "video", path: "c.mp4" })], null, [], FOLDERS, "connected", new Map());
    expect(groupOf(video)).toBe("folder:/m/Videos/Clips");
    expect(groupOf(audio)).toBe("album:LP");
    expect(groupOf({ ...loose, dir: "" })).toBe("");
  });
});

describe("formatLength", () => {
  it("shows minutes and seconds, and hours when there are any", () => {
    expect(formatLength(0)).toBe("");
    expect(formatLength(59.4)).toBe("0:59");
    expect(formatLength(59.6)).toBe("1:00");
    expect(formatLength(61)).toBe("1:01");
    expect(formatLength(3600)).toBe("1:00:00");
    expect(formatLength(3725)).toBe("1:02:05");
  });
});

const make = (over: Partial<Item>): Item => ({
  key: over.key ?? over.name ?? "k", kind: "audio", name: "n", album: "", artist: "", length: 0, dir: "",
  libraryFolder: "", color: "", mac: { k: "folder", color: 0 }, ib: { k: "ok" }, ...over,
});

describe("issuesOf", () => {
  it("names each problem a record has", () => {
    expect(issuesOf(make({}))).toEqual([]);
    expect(issuesOf(make({ ib: { k: "warn", message: "" } }))).toEqual(["mismatch"]);
    expect(issuesOf(make({ ib: { k: "failed", message: "", action: "" } }))).toEqual(["failed"]);
    expect(issuesOf(make({ mac: { k: "missing", folderGone: false }, ib: { k: "failed", message: "", action: "" } })))
      .toEqual(["failed", "missing"]);
    expect(issuesOf(make({ mac: { k: "failed", error: "", job: job() } }))).toEqual(["failed"]);
  });
});

describe("lengthBucket and ibLabel", () => {
  it("puts lengths in four buckets", () => {
    expect(lengthBucket(0)).toBe("Unknown length");
    expect(lengthBucket(299)).toBe("Under 5 min");
    expect(lengthBucket(300)).toBe("5–15 min");
    expect(lengthBucket(899)).toBe("5–15 min");
    expect(lengthBucket(900)).toBe("15–60 min");
    expect(lengthBucket(3600)).toBe("Over 1 hour");
  });

  it("labels iBroadcast states", () => {
    expect(ibLabel(make({ ib: { k: "none" } }))).toBe("Not backed up");
    expect(ibLabel(make({ kind: "video", ib: { k: "none" } }))).toBe("Video");
    expect(ibLabel(make({ ib: { k: "ok" } }))).toBe("Backed up");
    expect(ibLabel(make({ ib: { k: "warn", message: "" } }))).toBe("Mismatch");
    expect(ibLabel(make({ ib: { k: "busy" } }))).toBe("Backing up");
    expect(ibLabel(make({ ib: { k: "backup" } }))).toBe("Not backed up");
  });
});

describe("compareItems", () => {
  const names = (items: Item[], sort: Sort) => [...items].sort((a, b) => compareItems(a, b, sort)).map((i) => i.name);

  it("sorts names by number and without case", () => {
    const items = [make({ name: "track 10" }), make({ name: "Track 2" }), make({ name: "apple" })];
    expect(names(items, { key: "name", desc: false })).toEqual(["apple", "Track 2", "track 10"]);
    expect(names(items, { key: "name", desc: true })).toEqual(["track 10", "Track 2", "apple"]);
  });

  it("puts records without an artist or album last either way, ties by name", () => {
    const items = [make({ name: "z", artist: "" }), make({ name: "b", artist: "Abba" }), make({ name: "a", artist: "Abba" }),
      make({ name: "c", artist: "Cher" })];
    expect(names(items, { key: "artist", desc: false })).toEqual(["a", "b", "c", "z"]);
    expect(names(items, { key: "artist", desc: true })).toEqual(["c", "a", "b", "z"]);
    const albums = [make({ name: "x", album: "" }), make({ name: "y", album: "Live" })];
    expect(names(albums, { key: "album", desc: true })).toEqual(["y", "x"]);
  });

  it("puts unknown lengths last either way", () => {
    const items = [make({ name: "u", length: 0 }), make({ name: "long", length: 300 }), make({ name: "short", length: 10 }),
      make({ name: "also short", length: 10 })];
    expect(names(items, { key: "length", desc: false })).toEqual(["also short", "short", "long", "u"]);
    expect(names(items, { key: "length", desc: true })).toEqual(["long", "also short", "short", "u"]);
  });

  it("sorts by folder order, then the folder a file is in, records outside a folder last", () => {
    const items = [make({ name: "remote", mac: { k: "download" } }), make({ name: "two", mac: { k: "folder", color: 1 } }),
      make({ name: "one-b", dir: "/b", mac: { k: "folder", color: 0 } }), make({ name: "one-a", dir: "/a", mac: { k: "folder", color: 0 } })];
    expect(names(items, { key: "folder", desc: false })).toEqual(["one-a", "one-b", "two", "remote"]);
    expect(names(items, { key: "folder", desc: true })).toEqual(["two", "one-a", "one-b", "remote"]);
  });

  it("sorts problems by how urgent they are", () => {
    const items = [
      make({ name: "fine" }),
      make({ name: "backup", ib: { k: "backup" } }),
      make({ name: "running", progress: 10 }),
      make({ name: "mismatch", ib: { k: "warn", message: "" } }),
      make({ name: "missing", mac: { k: "missing", folderGone: false } }),
    ];
    expect(names(items, { key: "problems", desc: false })).toEqual(["missing", "mismatch", "running", "backup", "fine"]);
  });
});

describe("applySearch", () => {
  const items = [
    make({ key: "1", name: "One More Time", artist: "Daft Punk", album: "Discovery", libraryFolder: "/m/Songs", length: 320 }),
    make({ key: "2", name: "Aerodynamic", artist: "Daft Punk", album: "Discovery", libraryFolder: "/m/Extra", length: 200,
      ib: { k: "failed", message: "", action: "retry" } }),
    make({ key: "3", name: "Clip", kind: "video", libraryFolder: "/m/Videos", ib: { k: "none" } }),
  ];
  const keys = (tokens: Token[], text = "") => applySearch(items, tokens, text).map((i) => i.key);
  const t = (field: Token["field"], value: string, not = false): Token => ({ field, value, not });

  it("needs every typed word in the name, artist or album, in any case", () => {
    expect(keys([], "daft  more")).toEqual(["1"]);
    expect(keys([], "DISCOVERY")).toEqual(["1", "2"]);
    expect(keys([], "")).toEqual(["1", "2", "3"]);
    expect(keys([], "nothing")).toEqual([]);
  });

  it("lets either of two tokens of one kind through, and needs tokens of different kinds both", () => {
    expect(keys([t("folder", "/m/Songs"), t("folder", "/m/Extra")])).toEqual(["1", "2"]);
    expect(keys([t("album", "Discovery"), t("problem", "failed")])).toEqual(["2"]);
  });

  it("keeps out what a not-token names", () => {
    expect(keys([t("kind", "video", true)])).toEqual(["1", "2"]);
    expect(keys([t("album", "Discovery"), t("length", "15–60 min", true)], "daft")).toEqual(["1", "2"]);
    expect(keys([t("length", "Under 5 min", true)])).toEqual(["1", "3"]);
  });

  it("matches iBroadcast tokens by their label", () => {
    expect(keys([t("ib", "Failed")])).toEqual(["2"]);
    expect(keys([t("ib", "Video")])).toEqual(["3"]);
  });
});

describe("tokenLabel", () => {
  it("names problems and kinds in words", () => {
    expect(tokenLabel({ field: "problem", value: "missing" })).toBe("Missing");
    expect(tokenLabel({ field: "kind", value: "video" })).toBe("Videos");
    expect(tokenLabel({ field: "kind", value: "audio" })).toBe("Songs");
    expect(tokenLabel({ field: "album", value: "Discovery" })).toBe("Discovery");
  });
});

describe("suggestionsFor", () => {
  const items = [
    make({ key: "1", album: "Alpha", artist: "Al", libraryFolder: "/m/Songs" }),
    make({ key: "2", album: "Alpha", artist: "Bo", libraryFolder: "/m/Songs" }),
    make({ key: "3", album: "Alpine", libraryFolder: "/m/Songs" }),
    make({ key: "4", album: "Alps", libraryFolder: "/m/Songs" }),
    make({ key: "5", album: "Alto", libraryFolder: "/m/Songs" }),
    make({ key: "6", album: "Altar", libraryFolder: "/m/Songs" }),
  ];

  it("suggests nothing for empty text", () => {
    expect(suggestionsFor("  ", items, FOLDERS, [])).toEqual([]);
  });

  it("shows at most four per section, the most used first", () => {
    const albums = suggestionsFor("al", items, FOLDERS, []).filter((s) => s.field === "album");
    expect(albums.map((s) => [s.value, s.count])).toEqual([["Alpha", 2], ["Alpine", 1], ["Alps", 1], ["Altar", 1]]);
    expect(albums.every((s) => s.section === "Album")).toBe(true);
  });

  it("keeps the sections in order and leaves out tokens already chosen", () => {
    const found = suggestionsFor("al", items, FOLDERS, [{ field: "album", value: "Alpha", not: false }]);
    const sections = found.map((s) => s.section);
    expect(sections.indexOf("Album")).toBeLessThan(sections.indexOf("Artist"));
    expect(found.some((s) => s.field === "album" && s.value === "Alpha")).toBe(false);
    expect(found.filter((s) => s.field === "album").map((s) => s.value)).toEqual(["Alpine", "Alps", "Altar", "Alto"]);
  });

  it("finds folders by their name, including folders with no records", () => {
    const found = suggestionsFor("extra", items, FOLDERS, []).filter((s) => s.field === "folder");
    expect(found).toEqual([{ section: "Folder", field: "folder", value: "/m/Extra", count: 0 }]);
  });

  it("finds kinds and problems by their label", () => {
    expect(suggestionsFor("son", items, FOLDERS, []).find((s) => s.field === "kind")).toMatchObject({ value: "audio", count: 6 });
    const broken = [make({ ib: { k: "failed", message: "", action: "" } })];
    expect(suggestionsFor("fail", broken, [], [])[0]).toMatchObject({ section: "Problems", value: "failed", count: 1 });
  });
});

describe("buildEntries", () => {
  const byName: Sort = { key: "name", desc: false };
  const items = [
    make({ key: "a1", name: "Zed", album: "Moon" }),
    make({ key: "solo", name: "Bee", album: "Sun" }),
    make({ key: "a2", name: "Ant", album: "Moon" }),
    make({ key: "job", name: "Cat", album: "Moon", job: job() }),
    make({ key: "v1", name: "v1", kind: "video", dir: "/m/Videos/Trips" }),
    make({ key: "v2", name: "v2", kind: "video", dir: "/m/Videos/Trips" }),
  ];

  it("lists every record with stacks off", () => {
    expect(buildEntries(items, false, byName).map((e) => e.key)).toEqual(items.map((i) => i.key));
  });

  it("stacks an album with more than one record, and videos by folder, but never a running stash", () => {
    const entries = buildEntries(items, true, { key: "length", desc: false });
    expect(entries.map((e) => e.key)).toEqual(["stack:album:Moon", "solo", "job", "stack:folder:/m/Videos/Trips"]);
    const moon = entries[0];
    expect(moon).toMatchObject({ type: "stack", label: "Moon", folder: false });
    expect(moon.type === "stack" && moon.items.map((i) => i.key)).toEqual(["a1", "a2"]);
    expect(entries[3]).toMatchObject({ type: "stack", label: "Trips", folder: true });
  });

  it("sorts stacks by their title among records by name", () => {
    expect(buildEntries(items, true, byName).map((e) => e.key)).toEqual(["solo", "job", "stack:album:Moon", "stack:folder:/m/Videos/Trips"]);
    expect(buildEntries(items, true, { key: "name", desc: true }).map((e) => e.key))
      .toEqual(["stack:folder:/m/Videos/Trips", "stack:album:Moon", "job", "solo"]);
  });
});
