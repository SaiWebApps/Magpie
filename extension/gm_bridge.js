// Provides GM_xmlhttpRequest for magpie.user.js inside the MV3 content script
// world, routing requests through background.js to http://127.0.0.1:7865.

(function () {
  "use strict";

  window.GM_xmlhttpRequest = function (details) {
    const port = chrome.runtime.connect({ name: "magpie-http" });
    let closed = false;

    port.onMessage.addListener((msg) => {
      if (closed) return;
      if (msg.type === "progress") {
        if (details.onreadystatechange) {
          details.onreadystatechange({
            readyState: 3,
            status: msg.status,
            statusText: msg.statusText,
            responseText: msg.responseText,
          });
        }
      } else if (msg.type === "done") {
        if (details.onreadystatechange) {
          details.onreadystatechange({
            readyState: 4,
            status: msg.status,
            statusText: msg.statusText,
            responseText: msg.responseText,
          });
        }
        if (details.onload) {
          details.onload({
            status: msg.status,
            statusText: msg.statusText,
            responseText: msg.responseText,
          });
        }
        closed = true;
        port.disconnect();
      } else if (msg.type === "error") {
        if (details.onerror) details.onerror(new Error(msg.message || "Request failed"));
        closed = true;
        port.disconnect();
      }
    });

    port.onDisconnect.addListener(() => {
      if (!closed) {
        closed = true;
        if (details.onerror) details.onerror(new Error("Extension disconnected"));
      }
    });

    port.postMessage({
      method: details.method || "GET",
      url: details.url,
      headers: details.headers || {},
      data: details.data === undefined ? null : details.data,
      stream: typeof details.onreadystatechange === "function",
    });

    return {
      abort() {
        if (!closed) {
          closed = true;
          port.disconnect();
        }
      },
    };
  };
})();
