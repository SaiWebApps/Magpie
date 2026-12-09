import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { api, type Activity, type Folder, type Library, type Song, type SyncView } from "./api";

const FOLDERS: Folder[] = [
  { path: "/Music", name: "Music", display: "Music", exists: true, audio_default: true, video_default: false },
];

function makeSong(overrides: Partial<Song> & { id: number; name: string; title: string }): Song {
  return {
    path: `/Music/${overrides.name}.mp3`,
    album: "Test Album",
    folder: "/Music",
    kind: "audio",
    artist: "Test Artist",
    length: 180,
    size: 1024,
    ib_track_id: 1000 + overrides.id,
    pair_state: "paired",
    missing: false,
    ib_state: "synced",
    ib_message: "",
    ib_action: "",
    source_url: "",
    ...overrides,
  };
}

const SONG_A = makeSong({ id: 1, name: "Alpha Song", title: "Alpha Song", artist: "Artist A" });
const SONG_B = makeSong({ id: 2, name: "Beta Song", title: "Beta Song", artist: "Artist B" });

const BASE_LIBRARY: Library = {
  available: true,
  ibroadcast: "connected",
  counts: { songs: 2, videos: 0, paired: 2, unpaired: 0, missing: 0 },
  songs: [SONG_A, SONG_B],
  sync_counts: {},
};

const EMPTY_SYNC: SyncView = {
  counts: {},
  groups: {
    renamed_in_ibroadcast: [],
    changed_on_mac: [],
    not_in_ibroadcast: [],
    only_in_ibroadcast: [],
    missing: [],
  },
};

describe("App desktop interactions (two-song safety)", () => {
  beforeEach(() => {
    vi.spyOn(api, "library").mockResolvedValue(BASE_LIBRARY);
    vi.spyOn(api, "folders").mockResolvedValue({ folders: FOLDERS });
    vi.spyOn(api, "sync").mockResolvedValue(EMPTY_SYNC);
    vi.spyOn(api, "jobs").mockResolvedValue({ jobs: [] });
    vi.spyOn(api, "waveforms").mockResolvedValue({ waveforms: {}, pending: 0 });
    vi.spyOn(api, "activity").mockResolvedValue({ entries: [] });
    vi.spyOn(api, "ibroadcast").mockResolvedValue({
      account: "connected",
      connecting: false,
      url: "",
      code: "",
      message: "",
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("cancelling delete keeps both songs and never queues a deletion; confirming deletes only the selected song", async () => {
    const queueSpy = vi.spyOn(api, "queue").mockResolvedValue({ id: "act-del-1", state: "done" } as Activity);

    render(<App />);
    const alpha = await screen.findByText("Alpha Song");
    expect(screen.getByText("Beta Song")).toBeTruthy();

    // Select Alpha Song and press Cmd+Backspace to open Delete confirmation.
    fireEvent.mouseDown(alpha);
    fireEvent.click(alpha);
    fireEvent.keyDown(document.body, { key: "Backspace", metaKey: true });

    // Dialog asks to delete Alpha Song specifically.
    expect(await screen.findByText(/Delete “Alpha Song”\?/)).toBeTruthy();

    // Cancel -> zero queue calls, both songs still visible.
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByText(/Delete “Alpha Song”\?/)).toBeNull();
    });
    expect(queueSpy).not.toHaveBeenCalled();
    expect(screen.getByText("Alpha Song")).toBeTruthy();
    expect(screen.getByText("Beta Song")).toBeTruthy();

    // Re-open Delete confirmation and confirm -> queues delete for ONLY song 1 (not song 2).
    fireEvent.keyDown(document.body, { key: "Backspace", metaKey: true });
    expect(await screen.findByText(/Delete “Alpha Song”\?/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(queueSpy).toHaveBeenCalledTimes(1);
    });
    expect(queueSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "delete",
        ids: [1],
        tracks: [],
      }),
      true,
    );
  });

  it("clicks Undo in Activity and calls api.undo with the deleted entry ID", async () => {
    const deleteEntry: Activity = {
      id: "act-del-42",
      kind: "delete",
      sync_action: "",
      names: ["Alpha Song"],
      keys: ["s1"],
      total: 1,
      done: 1,
      state: "done",
      error: "",
      action: "",
      results: { s1: { deleted: true } },
      undo: "ready",
      created_at: Date.now() / 1000,
    };
    vi.spyOn(api, "activity").mockResolvedValue({ entries: [deleteEntry] });
    const undoSpy = vi.spyOn(api, "undo").mockResolvedValue({ ...deleteEntry, undo: "done" });

    render(<App />);
    await screen.findByText("Alpha Song");

    fireEvent.click(screen.getByRole("button", { name: "Activity" }));
    const undoBtn = await screen.findByRole("button", { name: "Undo" });
    fireEvent.click(undoBtn);

    await waitFor(() => {
      expect(undoSpy).toHaveBeenCalledWith("act-del-42");
    });
  });

  it("wires mismatch resolution buttons in the right direction (Use This Mac's vs Use iBroadcast's)", async () => {
    const mismatchSync: SyncView = {
      counts: { renamed_in_ibroadcast: 1 },
      groups: {
        ...EMPTY_SYNC.groups,
        renamed_in_ibroadcast: [
          {
            ...SONG_A,
            local: { title: "Alpha Song", album: "Local Album" },
            remote: { title: "Alpha Remote", album: "Remote Album" },
          },
        ],
      },
    };
    vi.spyOn(api, "sync").mockResolvedValue(mismatchSync);
    const queueSpy = vi.spyOn(api, "queue").mockResolvedValue({ id: "act-sync-1", state: "done" } as Activity);

    render(<App />);
    await screen.findByText("Alpha Song");

    // Open mismatch popover and click "Use This Mac's" -> action: "send" for song 1
    const mismatchBtn = await screen.findByRole("button", { name: /Mismatch/i });
    fireEvent.click(mismatchBtn);
    fireEvent.click(await screen.findByRole("button", { name: "Use This Mac's" }));

    await waitFor(() => {
      expect(queueSpy).toHaveBeenCalledWith(expect.objectContaining({
        kind: "sync",
        action: "send",
        ids: [1],
      }));
    });

    // Open mismatch popover again and click "Use iBroadcast's" -> action: "use_ibroadcast" for song 1
    queueSpy.mockClear();
    fireEvent.click(await screen.findByRole("button", { name: /Mismatch/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Use iBroadcast's" }));

    await waitFor(() => {
      expect(queueSpy).toHaveBeenCalledWith(expect.objectContaining({
        kind: "sync",
        action: "use_ibroadcast",
        ids: [1],
      }));
    });
  });

  it("edits only the selected song card when saved", async () => {
    const queueSpy = vi.spyOn(api, "queue").mockResolvedValue({ id: "act-edit-1", state: "done" } as Activity);

    render(<App />);
    const alpha = await screen.findByText("Alpha Song");
    expect(screen.getByText("Beta Song")).toBeTruthy();

    // Select Alpha Song and press Enter to open inline editor.
    fireEvent.mouseDown(alpha);
    fireEvent.click(alpha);
    fireEvent.keyDown(document.body, { key: "Enter" });

    const titleInput = await screen.findByDisplayValue("Alpha Song");
    fireEvent.change(titleInput, { target: { value: "Alpha Renamed" } });
    fireEvent.keyDown(titleInput, { key: "Enter" });

    await waitFor(() => {
      expect(queueSpy).toHaveBeenCalledTimes(1);
    });
    expect(queueSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "edit",
        id: 1,
        title: "Alpha Renamed",
      }),
      true,
    );
  });

  it("shows the 2-magpies empty state with Browse YouTube and Paste a Link when library is empty", async () => {
    vi.spyOn(api, "library").mockResolvedValue({
      available: true,
      ibroadcast: "not_connected",
      counts: { songs: 0, videos: 0, paired: 0, unpaired: 0, missing: 0 },
      songs: [],
      sync_counts: {},
    });
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    render(<App />);
    expect(await screen.findByText("Your nest is empty")).toBeTruthy();
    expect(screen.getByAltText(/Two playful magpies/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "▶ Browse YouTube" }));
    expect(openSpy).toHaveBeenCalledWith("https://www.youtube.com/", "_blank");
  });

  it("opens the Stash form pre-filled when a YouTube URL is pasted anywhere", async () => {
    const openFormSpy = vi.fn(() => ({ close: vi.fn() }));
    (window as unknown as { MagpieStashForm: { open: typeof openFormSpy } }).MagpieStashForm = { open: openFormSpy };

    render(<App />);
    await screen.findByText("Alpha Song");

    const pasteEvent = new Event("paste", { bubbles: true, cancelable: true }) as ClipboardEvent;
    Object.defineProperty(pasteEvent, "clipboardData", {
      value: { getData: () => "https://www.youtube.com/watch?v=jNQXAC9IVRw" },
    });
    window.dispatchEvent(pasteEvent);

    await waitFor(() => {
      expect(openFormSpy).toHaveBeenCalledWith(
        expect.any(Object),
        { url: "https://www.youtube.com/watch?v=jNQXAC9IVRw" },
      );
    });
  });
});
