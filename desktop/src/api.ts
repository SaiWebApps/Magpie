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
  size: number;
  ib_track_id: number;
  pair_state: "paired" | "unpaired";
  missing: boolean;
  ib_state: IbState;
  ib_message: string;
  ib_action: string;
};

export type Account = "connected" | "needs_permission" | "not_connected";

export type Library = {
  available: boolean;
  reason?: string;
  scanning?: boolean;
  ibroadcast?: Account;
  counts: { songs: number; paired: number; unpaired: number; missing: number };
  songs: Song[];
  album_aliases?: Record<string, string>;
  sync_counts?: Record<string, number>;
};

export type Side = { title: string; album: string };
export type SyncEntry = Song & { local: Side; tags: Side; remote: Side; local_track?: number; remote_track?: number };
export type RemoteOnly = { ib_track_id: number; remote: Side };
export type GroupKey = "tags_out_of_date" | "renamed_in_ibroadcast" | "changed_on_mac" | "track_numbers" |
  "not_in_ibroadcast" | "only_in_ibroadcast" | "missing";

export type SyncView = {
  counts: Record<string, number>;
  groups: {
    tags_out_of_date: SyncEntry[];
    renamed_in_ibroadcast: SyncEntry[];
    changed_on_mac: SyncEntry[];
    track_numbers: SyncEntry[];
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

export type Settings = {
  ibroadcast_upload: boolean;
  tag_from_filename: boolean;
  album_aliases: Record<string, string>;
  stash_buttons_seen?: boolean;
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

/** What a person sees when something fails without an explanation. */
export const SOMETHING_WRONG = "Something went wrong in Magpie. Try again.";

let token: string | null = null;

async function getToken(): Promise<string> {
  if (!token) {
    const response = await fetch(`${SERVER}/token`);
    token = (await response.json()).token as string;
  }
  return token;
}

/** One request to the server. A restarted server has a new token, so a 401
 * fetches it again and retries once. Only an error the server explained
 * (one with an action) is shown as it is; anything else is SOMETHING_WRONG. */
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

type Results = { results: Record<string, { ok?: boolean; deleted?: boolean; started?: boolean; error?: string; action?: string }> };

export const api = {
  folders: () => call<{ folders: Folder[] }>("GET", "/folders"),
  addFolder: (path: string) => call<{ folders: Folder[] }>("POST", "/folders", { path }),
  removeFolder: (path: string) => call<{ folders: Folder[] }>("POST", "/folders/remove", { path }),
  setDefault: (kind: "audio" | "video", path: string) =>
    call<{ folders: Folder[] }>("POST", "/folders/default", { kind, path }),
  library: () => call<Library>("GET", "/library"),
  sync: (trackNumbers = false) => call<SyncView>("GET", `/library/sync${trackNumbers ? "?track_numbers=1" : ""}`),
  rename: (id: number, name: string) =>
    call<{ song: Song; previous_name: string }>("POST", "/library/rename", { id, name }),
  remove: (ids: number[]) => call<Results>("POST", "/library/delete", { ids }),
  apply: (action: string, ids: number[]) => call<Results>("POST", "/library/sync/apply", { action, ids }),
  ibroadcast: () => call<IBroadcastState>("GET", "/ibroadcast"),
  connect: () => call<IBroadcastState>("POST", "/ibroadcast/connect", {}),
  disconnect: () => call<IBroadcastState>("POST", "/ibroadcast/disconnect", {}),
  settings: () => call<Settings>("GET", "/settings"),
  saveSettings: (changes: Partial<Settings>) => call<Settings>("POST", "/settings", changes),
};

/** Start Magpie's background part again. Returns false when the app has
 * nothing to start, which only a fresh download of Magpie fixes. */
export async function restartServer(): Promise<boolean> {
  if (!inTauri) return true;
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<boolean>("restart_server");
}

/** Whether the app has its background part at all. */
export async function serverInstalled(): Promise<boolean> {
  if (!inTauri) return true;
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<boolean>("server_installed");
}

/** Open a web page in the user's browser. */
export async function openInBrowser(url: string) {
  if (inTauri) {
    const { openUrl } = await import("@tauri-apps/plugin-opener");
    await openUrl(url);
  } else {
    window.open(url, "_blank");
  }
}

/** Show a file or folder in Finder. Returns false when it can't. */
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

/** Ask for a folder with the system's folder picker. */
export async function pickFolder(title: string): Promise<string | null> {
  if (!inTauri) return null;
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({ directory: true, title });
  return typeof picked === "string" ? picked : null;
}

/** Start at login, through the app's own login item. */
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

/** The album and title a file name means: the whole name is the title, the
 * part before the first underscore is the album, through the album shortcuts. */
export function parseName(stem: string, aliases: Record<string, string> = {}): Side & { shortcut?: string } {
  const cut = stem.indexOf("_");
  if (cut <= 0 || cut === stem.length - 1) return { title: stem, album: "" };
  const prefix = stem.slice(0, cut).trim();
  const album = aliases[prefix] ?? prefix;
  return { title: stem, album, shortcut: album !== prefix ? prefix : undefined };
}

/** The name a file will actually get: the characters a Mac, Windows or Linux
 * can't use in a file name are left out, as the server does. */
export function cleanName(name: string): string {
  const unusable = new Set([..."/\\:*?\"<>|"]);
  return [...name].filter((c) => !unusable.has(c) && c >= " ").join("").trim();
}

export function plural(n: number, one: string, many = `${one}s`) {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}
