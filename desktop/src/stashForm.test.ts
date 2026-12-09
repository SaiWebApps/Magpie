import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "../../stash_form.js";

declare global {
  interface Window {
    MagpieStashForm?: {
      open: (host: unknown, start?: { url?: string }) => { close: () => void };
    };
  }
}

function flush(ms = 20): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function shadowOfForm(): ShadowRoot {
  const host = [...document.body.children].find((el) => el.shadowRoot);
  if (!host?.shadowRoot) throw new Error("Stash form shadow root not found");
  return host.shadowRoot;
}

describe("stash_form.js", () => {
  beforeAll(() => {
    expect(window.MagpieStashForm).toBeDefined();
  });

  beforeEach(() => {
    document.body.innerHTML = "";
  });

  function makeHost(overrides: Record<string, (body?: unknown) => unknown> = {}) {
    const calls: { method: string; path: string; body: unknown }[] = [];
    const onStashed = vi.fn();
    const onClose = vi.fn();
    const request = vi.fn(async (method: string, reqPath: string, body?: unknown) => {
      calls.push({ method, path: reqPath, body });
      const key = `${method} ${reqPath.split("?")[0]}`;
      if (overrides[key]) return overrides[key](body);
      if (key === "GET /settings") {
        return { stash_format: "mp3", name_rule: [{ field: "title" }], album_folders: false };
      }
      if (key === "GET /folders") {
        return {
          folders: [
            { path: "/Music", name: "Music", display: "Music", exists: true, audio_default: true, video_default: false },
            { path: "/DJ", name: "DJ", display: "DJ", exists: true, audio_default: false, video_default: false },
          ],
        };
      }
      if (key === "GET /library") return { songs: [] };
      if (key === "POST /link/title") return { title: "Original Title" };
      if (key === "POST /link/details") {
        return { playlist: false, title: "Original Title", artist: "Original Artist", album: "Original Album", track: 0 };
      }
      if (key === "POST /stash/preview") {
        return { name: "Edited Title", places: ["/Music/Edited Title.mp3"], found_in: [] };
      }
      if (key === "POST /jobs") {
        return { id: "job-1", state: "queued" };
      }
      throw new Error(`Unexpected request: ${key}`);
    });
    return { host: { request, chooseFolder: null, onStashed, onClose }, calls, onStashed, onClose };
  }

  it("submits edited title, artist, and chosen folder", async () => {
    const { host, calls, onStashed } = makeHost();
    window.MagpieStashForm!.open(host, { url: "https://www.youtube.com/watch?v=abc12345678" });
    await flush(50);

    const shadow = shadowOfForm();
    const titleInput = shadow.querySelector<HTMLInputElement>('input[aria-label="Title"]')!;
    const artistInput = shadow.querySelector<HTMLInputElement>('input[aria-label="Artist"]')!;
    expect(titleInput.value).toBe("Original Title");

    titleInput.value = "My Edited Song";
    titleInput.dispatchEvent(new Event("input", { bubbles: true }));
    artistInput.value = "My Edited Artist";
    artistInput.dispatchEvent(new Event("input", { bubbles: true }));

    const picker = shadow.querySelector<HTMLButtonElement>("button.picker")!;
    picker.click();
    const djItem = [...shadow.querySelectorAll<HTMLElement>(".menu .item")].find((el) => el.textContent?.includes("DJ"))!;
    djItem.click();

    const stashBtn = [...shadow.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === "Stash")!;
    stashBtn.click();
    await flush(50);

    const post = calls.find((c) => c.method === "POST" && c.path === "/jobs");
    expect(post).toBeDefined();
    expect(post!.body).toMatchObject({
      url: "https://www.youtube.com/watch?v=abc12345678",
      format: "mp3",
      folder: "/DJ",
      record: { title: "My Edited Song", artist: "My Edited Artist" },
    });
    expect(onStashed).toHaveBeenCalledTimes(1);
  });

  it("cancels a duplicate without submitting POST /jobs, and submits only on Replace", async () => {
    const dupePreview = () => ({ name: "Original Title", places: ["/Music/Original Title.mp3"], found_in: ["local"] });

    // Case 1: Cancel stops the download
    const c1 = makeHost({ "POST /stash/preview": dupePreview });
    window.MagpieStashForm!.open(c1.host, { url: "https://www.youtube.com/watch?v=abc12345678" });
    await flush(50);
    let shadow = shadowOfForm();
    [...shadow.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === "Stash")!.click();
    await flush(30);
    expect(shadow.textContent).toContain("You already have this song");
    [...shadow.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === "Cancel")!.click();
    await flush(20);
    expect(c1.calls.filter((c) => c.method === "POST" && c.path === "/jobs")).toHaveLength(0);
    expect(c1.onClose).toHaveBeenCalledTimes(1);

    // Case 2: Replace submits the job
    const c2 = makeHost({ "POST /stash/preview": dupePreview });
    window.MagpieStashForm!.open(c2.host, { url: "https://www.youtube.com/watch?v=abc12345678" });
    await flush(50);
    shadow = shadowOfForm();
    [...shadow.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === "Stash")!.click();
    await flush(30);
    [...shadow.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === "Replace")!.click();
    await flush(30);
    expect(c2.calls.filter((c) => c.method === "POST" && c.path === "/jobs")).toHaveLength(1);
    expect(c2.onStashed).toHaveBeenCalledTimes(1);
  });

  it("shows server errors without closing the form", async () => {
    const { host, onStashed } = makeHost({
      "POST /jobs": () => {
        throw new Error("Disk is full");
      },
    });
    window.MagpieStashForm!.open(host, { url: "https://www.youtube.com/watch?v=abc12345678" });
    await flush(50);
    const shadow = shadowOfForm();
    [...shadow.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === "Stash")!.click();
    await flush(30);
    expect(shadow.querySelector(".error")?.textContent).toBe("Disk is full");
    expect(onStashed).not.toHaveBeenCalled();
  });
});
