// MV3 background service worker: bridges Magpie's YouTube content script to
// the local Magpie server on 127.0.0.1:7865 (including streaming NDJSON).

const ALLOWED_ORIGIN = "http://127.0.0.1:7865";

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "magpie-http") return;

  let controller = null;
  let disconnected = false;

  port.onDisconnect.addListener(() => {
    disconnected = true;
    if (controller) controller.abort();
  });

  port.onMessage.addListener(async (msg) => {
    if (!msg || typeof msg.url !== "string" || !msg.url.startsWith(ALLOWED_ORIGIN + "/")) {
      if (!disconnected) port.postMessage({ type: "error", message: "Blocked non-Magpie URL" });
      return;
    }

    controller = new AbortController();
    const opts = {
      method: msg.method || "GET",
      headers: msg.headers || {},
      signal: controller.signal,
    };
    if (msg.data !== undefined && msg.data !== null) {
      opts.body = msg.data;
    }

    try {
      const resp = await fetch(msg.url, opts);
      if (msg.stream && resp.body && resp.body.getReader) {
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let text = "";
        while (true) {
          const { done, value } = await reader.read();
          if (done || disconnected) break;
          text += decoder.decode(value, { stream: true });
          port.postMessage({
            type: "progress",
            status: resp.status,
            statusText: resp.statusText,
            responseText: text,
          });
        }
        text += decoder.decode();
        if (!disconnected) {
          port.postMessage({
            type: "done",
            status: resp.status,
            statusText: resp.statusText,
            responseText: text,
          });
        }
      } else {
        const text = await resp.text();
        if (!disconnected) {
          port.postMessage({
            type: "done",
            status: resp.status,
            statusText: resp.statusText,
            responseText: text,
          });
        }
      }
    } catch (err) {
      if (!disconnected && err && err.name !== "AbortError") {
        port.postMessage({ type: "error", message: String(err) });
      }
    }
  });
});
