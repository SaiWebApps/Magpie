// The Magpie server on this computer. The app shows what it holds and asks it
// to make every change; nothing here touches files or iBroadcast directly.

export const SERVER = "http://127.0.0.1:7865";
export const inTauri = "__TAURI_INTERNALS__" in window;

export type Folder = {
  path: string;
  name: string;
  display: string;
  exists: boolean;
  audio_default: boolean;
  video_default: boolean;
};

export type IbState = "" | "sending" | "synced" | "unverified" | "failed" | "deleting" | "uploading";

export type Song = {
  id: number;
  path: string;
  name: string;
  title: string;
  album: string;
  folder: string;
  kind: "audio" | "video";
  artist: string;
  length: number;
  size: number;
  ib_track_id: number;
  pair_state: "paired" | "unpaired";
  missing: boolean;
  ib_state: IbState;
  ib_message: string;
  ib_action: string;
  source_url: string;
};

export type Account = "connected" | "needs_permission" | "not_connected";

export type Library = {
  available: boolean;
  reason?: string;
  scanning?: boolean;
  ibroadcast?: Account;
  counts: { songs: number; videos: number; paired: number; unpaired: number; missing: number };
  songs: Song[];
  sync_counts?: Record<string, number>;
};

export type Side = { title: string; album: string };
export type SyncEntry = Song & { local: Side; remote: Side };
export type RemoteOnly = { ib_track_id: number; remote: Side & { artist: string; length: number } };

export type StashRecord = { title: string; artist?: string; album?: string; track?: number };
export type StashEntry = { url: string; title: string; track: number };

/** What the song editor changes; the name rule makes the file name from it. */
export type Details = { title: string; artist: string; album: string };

export type Job = {
  id: string;
  url: string;
  name: string;
  format: "mp3" | "mp4";
  playlist: boolean;
  folder: string | null;
  record: { fields: StashRecord; entries: StashEntry[] | null } | null;
  state: "queued" | "running" | "done" | "failed";
  message: { type: "progress" | "done"; phase?: string; percent?: number; current?: number; total?: number;
    ok?: boolean; error?: string; action?: string };
};
export type GroupKey = "renamed_in_ibroadcast" | "changed_on_mac" | "not_in_ibroadcast" | "only_in_ibroadcast" | "missing";

export type Outcome = { ok?: boolean; deleted?: boolean; started?: boolean; error?: string; action?: string; song?: Song };

/** One line of the activity list. keys are the records it touches (s<song
 * id>, t<track id>, j<job id>); undo is "" when it can't be undone, else
 * ready, queued, running, done or failed. */
export type Activity = {
  id: string;
  kind: "download" | "edit" | "move" | "delete" | "sync";
  sync_action: string;
  names: string[];
  keys: string[];
  total: number;
  done: number;
  state: "queued" | "running" | "done" | "failed";
  error: string;
  action: string;
  results: Record<string, Outcome>;
  undo: "" | "ready" | "queued" | "running" | "done" | "failed";
  job?: Job;
  created_at: number;
};

export type Queued =
  | { kind: "edit"; id: number; title?: string; artist?: string; album?: string; folder?: string }
  | { kind: "move"; ids: number[]; folder: string }
  | { kind: "delete"; ids: number[]; tracks: number[]; track_names?: Record<string, string> }
  | { kind: "sync"; action: string; ids: number[]; track_names?: Record<string, string> };

export type SyncView = {
  counts: Record<string, number>;
  groups: {
    renamed_in_ibroadcast: SyncEntry[];
    changed_on_mac: SyncEntry[];
    not_in_ibroadcast: Song[];
    only_in_ibroadcast: RemoteOnly[];
    missing: Song[];
  };
};

export type IBroadcastState = {
  account: Account;
  connecting: boolean;
  url: string;
  code: string;
  message: string;
};

export type RulePart = { field: "title" | "artist" | "album" } | { text: string };

export type DeleteWhen = "now" | "trash" | "later";

/** stash_buttons is read-only: whether a YouTube page's Stash button has talked to Magpie. */
export type Settings = {
  ibroadcast_upload: boolean;
  ibroadcast_delete: boolean;
  ibroadcast_delete_when: DeleteWhen;
  name_rule: RulePart[];
  album_folders: boolean;
  stash_format: "mp3" | "mp4";
  video_max_height: number;
  stash_buttons: boolean;
};

/** Magpie isn't answering yet. The app starts it again within seconds, so
 * the window waits and retries instead of showing an error. */
export class ServerStarting extends Error {}

/** A failure the server explained in plain words. action names the button
 * that helps: connect_ibroadcast, retry, choose_folder, locate, refresh, … */
export class ApiError extends Error {
  action: string;
  constructor(message: string, action: string) {
    super(message);
    this.action = action;
  }
}

export const SOMETHING_WRONG = "Something went wrong in Magpie. Try again.";

let token: string | null = null;

async function getToken(): Promise<string> {
  if (!token) {
    const response = await fetch(`${SERVER}/token`);
    token = (await response.json()).token as string;
  }
  return token;
}

/** A restarted server has a new token, so a 401 fetches it again and retries
 * once. Only an error the server explained (one with an action) is shown as
 * it is; anything else is SOMETHING_WRONG. */
export async function call<T>(method: string, path: string, body?: unknown, retried = false): Promise<T> {
  let response: Response;
  try {
    response = await fetch(SERVER + path, {
      method,
      headers: { Authorization: `Bearer ${await getToken()}`, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    token = null;
    throw new ServerStarting("Starting Magpie…");
  }
  if (response.status === 401 && !retried) {
    token = null;
    return call<T>(method, path, body, true);
  }
  const data = await response.json().catch(() => ({})) as { error?: string; action?: string };
  if (!response.ok) {
    if (data.action && data.error) throw new ApiError(data.error, data.action);
    throw new ApiError(SOMETHING_WRONG, "retry");
  }
  return data as T;
}

export const api = {
  activity: () => call<{ entries: Activity[] }>("GET", "/activity"),
  /** With wait, the answer comes once the entry has finished (or after a minute). */
  queue: (work: Queued, wait = false) => call<Activity>("POST", "/activity", { ...work, wait }),
  undo: (id?: string, wait = false) => call<Activity>("POST", "/activity/undo", { ...(id ? { id } : {}), wait }),
  retry: (id: string) => call<Activity>("POST", "/activity/retry", { id }),
  folders: () => call<{ folders: Folder[] }>("GET", "/folders"),
  addFolder: (path: string) => call<{ folders: Folder[] }>("POST", "/folders", { path }),
  removeFolder: (path: string) => call<{ folders: Folder[] }>("POST", "/folders/remove", { path }),
  setDefault: (kind: "audio" | "video", path: string) =>
    call<{ folders: Folder[] }>("POST", "/folders/default", { kind, path }),
  library: () => call<Library>("GET", "/library"),
  sync: () => call<SyncView>("GET", "/library/sync"),
  jobs: () => call<{ jobs: Job[] }>("GET", "/jobs/recent"),
  stash: (job: { url: string; format: "mp3" | "mp4"; playlist: boolean; folder?: string | null;
    record?: StashRecord; entries?: StashEntry[] }) =>
    call<Job>("POST", "/jobs", job),
  waveforms: () => call<{ waveforms: Record<string, string>; pending: number }>("GET", "/library/waveforms"),
  ibroadcast: () => call<IBroadcastState>("GET", "/ibroadcast"),
  connect: () => call<IBroadcastState>("POST", "/ibroadcast/connect", {}),
  disconnect: () => call<IBroadcastState>("POST", "/ibroadcast/disconnect", {}),
  settings: () => call<Settings>("GET", "/settings"),
  saveSettings: (changes: Partial<Settings>) => call<Settings>("POST", "/settings", changes),
};

export async function openInBrowser(url: string) {
  if (inTauri) {
    const { openUrl } = await import("@tauri-apps/plugin-opener");
    await openUrl(url);
  } else {
    window.open(url, "_blank");
  }
}

export async function openYouTube() {
  if (inTauri) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("open_youtube");
  } else {
    window.open("https://www.youtube.com/", "_blank");
  }
}

export async function openSafariExtensions() {
  if (inTauri) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("open_safari_extensions");
  } else {
    window.open("https://support.apple.com/guide/safari/use-safari-extensions-sfri32508/mac", "_blank");
  }
}

export async function checkForUpdate(): Promise<{ version: string; install: () => Promise<void> } | null> {
  if (!inTauri) return null;
  const { check } = await import("@tauri-apps/plugin-updater");
  const update = await check();
  if (!update) return null;
  return {
    version: update.version,
    install: async () => {
      await update.downloadAndInstall();
      const { relaunch } = await import("@tauri-apps/plugin-process");
      await relaunch();
    },
  };
}

export async function reveal(path: string): Promise<boolean> {
  if (!inTauri) return false;
  try {
    const { revealItemInDir } = await import("@tauri-apps/plugin-opener");
    await revealItemInDir(path);
    return true;
  } catch {
    return false;
  }
}

export async function pickFolder(title: string): Promise<string | null> {
  if (!inTauri) return null;
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({ directory: true, title });
  return typeof picked === "string" ? picked : null;
}

export async function startAtLogin(): Promise<boolean | null> {
  if (!inTauri) return null;
  const { isEnabled } = await import("@tauri-apps/plugin-autostart");
  return isEnabled();
}
export async function setStartAtLogin(on: boolean) {
  if (!inTauri) return;
  const { enable, disable } = await import("@tauri-apps/plugin-autostart");
  await (on ? enable() : disable());
}

export function plural(n: number, one: string, many = `${one}s`) {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}
