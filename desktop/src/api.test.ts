import { afterEach, describe, expect, it, vi } from "vitest";

type Reply = { status: number; body?: unknown; raw?: string } | Error;

/** fetch answering each call from the list in turn, and noting every call. */
function stubFetch(replies: Reply[]) {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const reply = replies.shift();
    if (!reply) throw new Error(`unexpected fetch ${url}`);
    if (reply instanceof Error) throw reply;
    const text = reply.raw ?? (reply.body === undefined ? "" : JSON.stringify(reply.body));
    return new Response(text, { status: reply.status });
  });
  vi.stubGlobal("fetch", fetch);
  return calls;
}

async function freshApi() {
  vi.resetModules();
  return import("./api");
}

type Failure = { message: string; action: string };
const unexpected = (): Failure => { throw new Error("the call should have failed"); };

const auth = (call: { init?: RequestInit }) => (call.init?.headers as Record<string, string>).Authorization;

afterEach(() => { vi.unstubAllGlobals(); });

describe("call", () => {
  it("fetches the token once and sends it with every request", async () => {
    const calls = stubFetch([{ status: 200, body: { token: "t1" } }, { status: 200, body: { a: 1 } }, { status: 200, body: { b: 2 } }]);
    const { call } = await freshApi();
    expect(await call("GET", "/settings")).toEqual({ a: 1 });
    expect(await call("POST", "/settings", { x: true })).toEqual({ b: 2 });
    expect(calls.map((c) => c.url)).toEqual(["http://127.0.0.1:7865/token", "http://127.0.0.1:7865/settings",
      "http://127.0.0.1:7865/settings"]);
    expect(auth(calls[1])).toBe("Bearer t1");
    expect(calls[1].init?.body).toBeUndefined();
    expect(calls[2].init?.method).toBe("POST");
    expect(calls[2].init?.body).toBe(JSON.stringify({ x: true }));
  });

  it("on a 401 fetches a new token and tries once more", async () => {
    const calls = stubFetch([{ status: 200, body: { token: "old" } }, { status: 401, body: { error: "unauthorized" } },
      { status: 200, body: { token: "new" } }, { status: 200, body: { ok: true } }]);
    const { call } = await freshApi();
    expect(await call("GET", "/library")).toEqual({ ok: true });
    expect(calls.map((c) => c.url.split("7865")[1])).toEqual(["/token", "/library", "/token", "/library"]);
    expect(auth(calls[3])).toBe("Bearer new");
  });

  it("tries only once more after a 401", async () => {
    const calls = stubFetch([{ status: 200, body: { token: "a" } }, { status: 401 }, { status: 200, body: { token: "b" } }, { status: 401 }]);
    const { call, ApiError, SOMETHING_WRONG } = await freshApi();
    const error = await call("GET", "/library").then(unexpected, (e: Failure) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.message).toBe(SOMETHING_WRONG);
    expect(error.action).toBe("retry");
    expect(calls).toHaveLength(4);
  });

  it("shows an error the server explained as it is, with its action", async () => {
    stubFetch([{ status: 200, body: { token: "t" } }, { status: 400, body: { error: "That folder is gone.", action: "choose_folder" } }]);
    const { call, ApiError } = await freshApi();
    const error = await call("POST", "/jobs", {}).then(unexpected, (e: Failure) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect([error.message, error.action]).toEqual(["That folder is gone.", "choose_folder"]);
  });

  it("shows any other failure as something went wrong, to try again", async () => {
    stubFetch([{ status: 200, body: { token: "t" } }, { status: 400, body: { error: "body must be a JSON object" } },
      { status: 500, raw: "<html>oops</html>" }, { status: 404, body: { action: "refresh" } }]);
    const { call, SOMETHING_WRONG } = await freshApi();
    for (let i = 0; i < 3; i++) {
      const error = await call("GET", "/x").then(unexpected, (e: Failure) => e);
      expect([error.message, error.action]).toEqual([SOMETHING_WRONG, "retry"]);
    }
  });

  it("says Magpie is starting when the server can't be reached, and asks for a new token next time", async () => {
    const calls = stubFetch([new TypeError("Load failed"), { status: 200, body: { token: "t" } }, new TypeError("Load failed"),
      { status: 200, body: { token: "t2" } }, { status: 200, body: { fine: 1 } }]);
    const { call, ServerStarting } = await freshApi();
    await expect(call("GET", "/library")).rejects.toBeInstanceOf(ServerStarting);
    await expect(call("GET", "/library")).rejects.toBeInstanceOf(ServerStarting);
    expect(await call("GET", "/library")).toEqual({ fine: 1 });
    expect(calls.map((c) => c.url.split("7865")[1])).toEqual(["/token", "/token", "/library", "/token", "/library"]);
  });

  it("answers an empty success body with an empty object", async () => {
    stubFetch([{ status: 200, body: { token: "t" } }, { status: 200, raw: "" }]);
    const { call } = await freshApi();
    expect(await call("POST", "/ibroadcast/disconnect", {})).toEqual({});
  });
});

describe("plural", () => {
  it("counts with the right noun", async () => {
    const { plural } = await freshApi();
    expect(plural(1, "song")).toBe("1 song");
    expect(plural(2, "song")).toBe("2 songs");
    expect(plural(0, "video")).toBe("0 videos");
    expect(plural(1200, "item")).toBe(`${(1200).toLocaleString()} items`);
  });
});

describe("outside the app", () => {
  it("has no folder picker, Finder or login item, and opens links in a new tab", async () => {
    const { inTauri, pickFolder, reveal, startAtLogin, openInBrowser } = await freshApi();
    expect(inTauri).toBe(false);
    expect(await pickFolder("x")).toBeNull();
    expect(await reveal("/x")).toBe(false);
    expect(await startAtLogin()).toBeNull();
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    await openInBrowser("https://example.com/");
    expect(open).toHaveBeenCalledWith("https://example.com/", "_blank");
    open.mockRestore();
  });
});
