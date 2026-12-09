import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SettingsWindow from "./Settings";
import { api, ApiError, type Folder, type IBroadcastState, type Settings } from "./api";

const BASE_SETTINGS: Settings = {
  stash_format: "mp3",
  video_max_height: 1080,
  album_folders: false,
  name_rule: [{ field: "title" }],
  ibroadcast_upload: true,
  ibroadcast_delete: true,
  ibroadcast_delete_when: "trash",
  stash_buttons: true,
};

const BASE_FOLDERS: { folders: Folder[] } = {
  folders: [
    { path: "/Music", name: "Music", display: "Music", exists: true, audio_default: true, video_default: false },
    { path: "/Movies", name: "Movies", display: "Movies", exists: true, audio_default: false, video_default: true },
  ],
};

const BASE_IB: IBroadcastState = {
  account: "connected",
  connecting: false,
  url: "",
  code: "",
  message: "",
};

describe("SettingsWindow", () => {
  beforeEach(() => {
    vi.spyOn(api, "settings").mockResolvedValue({ ...BASE_SETTINGS });
    vi.spyOn(api, "folders").mockResolvedValue(BASE_FOLDERS);
    vi.spyOn(api, "ibroadcast").mockResolvedValue(BASE_IB);
    vi.spyOn(api, "library").mockResolvedValue({
      available: true,
      counts: { songs: 0, videos: 0, paired: 0, unpaired: 0, missing: 0 },
      songs: [],
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("submits the exact changed setting value when a switch is toggled", async () => {
    const saveSpy = vi.spyOn(api, "saveSettings").mockImplementation(async (patch) => ({
      ...BASE_SETTINGS,
      ...patch,
    }));

    render(<SettingsWindow />);

    const libraryTab = await screen.findByRole("tab", { name: "Library" });
    fireEvent.click(libraryTab);

    const albumSwitch = await screen.findByRole("switch", { name: /Put each album in its own folder/i });
    expect((albumSwitch as HTMLInputElement).checked).toBe(false);
    fireEvent.click(albumSwitch);

    await waitFor(() => {
      expect(saveSpy).toHaveBeenCalledWith({ album_folders: true });
    });
  });

  it("surfaces an error notice when saving a setting fails", async () => {
    vi.spyOn(api, "saveSettings").mockRejectedValue(new ApiError("Could not write settings", "none"));

    render(<SettingsWindow />);

    const ibTab = await screen.findByRole("tab", { name: "iBroadcast" });
    fireEvent.click(ibTab);

    const uploadSwitch = await screen.findByRole("switch", { name: /Upload new songs/i });
    fireEvent.click(uploadSwitch);

    await waitFor(() => {
      expect(screen.getByText("Could not write settings")).toBeTruthy();
    });
  });

  it("shows Dad-friendly browser extension setup with zero mention of Tampermonkey", async () => {
    vi.spyOn(api, "settings").mockResolvedValue({ ...BASE_SETTINGS, stash_buttons: false });
    render(<SettingsWindow />);

    const setupBtn = await screen.findByRole("button", { name: "Set Up…" });
    fireEvent.click(setupBtn);

    expect(await screen.findByText("Add Stash buttons to your browser")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Add to Chrome/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Enable in Safari/i })).toBeTruthy();
    expect(screen.queryByText(/Tampermonkey/i)).toBeNull();
  });
});
