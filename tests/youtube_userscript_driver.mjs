#!/usr/bin/env node
// Drives a real Chromium browser on live YouTube with Magpie's shipped
// stash_form.js and magpie.user.js, routing GM_xmlhttpRequest to an isolated
// test server (never touching 127.0.0.1:7865 on the host Mac).

import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(path.join(HERE, "..", "desktop", "package.json"));
const { chromium } = require("playwright-core");

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 2) {
    out[argv[i].replace(/^--/, "")] = argv[i + 1];
  }
  return out;
}

function findBrowser() {
  const candidates = [
    process.env.MAGPIE_TEST_BROWSER,
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
  ].filter(Boolean);
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  throw new Error("No Chromium-based browser found (checked Brave, Chrome, Edge, Chromium)");
}

function fetchText(url) {
  return new Promise((resolve, reject) => {
    http.get(url, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => { body += chunk; });
      res.on("end", () => resolve({ status: res.statusCode || 0, body }));
    }).on("error", reject);
  });
}

function httpRequest(targetUrl, method, headers, body) {
  return new Promise((resolve, reject) => {
    const u = new URL(targetUrl);
    const reqHeaders = { ...(headers || {}) };
    if (body) {
      reqHeaders["Content-Length"] = String(Buffer.byteLength(body, "utf8"));
    }
    const req = http.request({
      hostname: u.hostname,
      port: u.port,
      path: u.pathname + u.search,
      method: method || "GET",
      headers: reqHeaders,
      timeout: 180000,
    }, (res) => {
      let text = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => { text += chunk; });
      res.on("end", () => {
        resolve({
          status: res.statusCode || 0,
          statusText: res.statusMessage || "",
          responseText: text,
        });
      });
    });
    req.on("error", reject);
    req.on("timeout", () => { req.destroy(new Error("timeout")); });
    if (body) req.write(body);
    req.end();
  });
}

async function installUserscript(page, stashFormJs, userscriptJs) {
  // Tampermonkey provides GM_xmlhttpRequest and evaluates @require + userscript
  // in the page context. Route http://127.0.0.1:7865 calls via __magpieGM.
  await page.evaluate(() => {
    window.GM_xmlhttpRequest = function (details) {
      const req = {
        method: details.method || "GET",
        url: details.url,
        headers: details.headers || {},
        data: details.data || null,
      };
      window.__magpieGM(req).then((res) => {
        if (details.onreadystatechange) {
          details.onreadystatechange({
            readyState: 3,
            status: res.status,
            statusText: res.statusText,
            responseText: res.responseText,
          });
          details.onreadystatechange({
            readyState: 4,
            status: res.status,
            statusText: res.statusText,
            responseText: res.responseText,
          });
        }
        if (details.onload) {
          details.onload({
            status: res.status,
            statusText: res.statusText,
            responseText: res.responseText,
          });
        }
      }).catch((err) => {
        if (details.onerror) details.onerror(err);
      });
      return { abort() {} };
    };
  });
  await page.evaluate(stashFormJs);
  await page.evaluate(userscriptJs);
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const { mode, url, server, title } = args;
  if (!mode || !url || !server) {
    throw new Error("Usage: youtube_userscript_driver.mjs --mode watch|playlist --url <url> --server <base>");
  }

  const stashFormRes = await fetchText(`${server}/stash_form.js`);
  const userscriptRes = await fetchText(`${server}/magpie.user.js`);
  if (stashFormRes.status !== 200 || userscriptRes.status !== 200) {
    throw new Error(`Failed to load scripts from ${server}: ${stashFormRes.status}, ${userscriptRes.status}`);
  }

  const browser = await chromium.launch({
    executablePath: findBrowser(),
    headless: true,
    args: ["--disable-blink-features=AutomationControlled", "--mute-audio"],
  });

  try {
    const context = await browser.newContext({
      viewport: { width: 1280, height: 900 },
      locale: "en-US",
      bypassCSP: true,
    });
    const page = await context.newPage();

    await page.exposeFunction("__magpieGM", async (req) => {
      // Rewrite Magpie's hardcoded 127.0.0.1:7865 to the isolated test server.
      const rewritten = req.url.replace(/^http:\/\/127\.0\.0\.1:7865/, server);
      return await httpRequest(rewritten, req.method, req.headers, req.data);
    });

    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60000 });
    await page.waitForTimeout(2000);
    await installUserscript(page, stashFormRes.body, userscriptRes.body);

    const btnSelector = mode === "playlist" ? ".magpie-playlist-btn" : ".magpie-stash-btn";
    await page.waitForSelector(btnSelector, { state: "visible", timeout: 30000 });
    await page.click(btnSelector);

    // Wait for the shared Stash form shadow root to open.
    await page.waitForFunction(() => {
      const host = [...document.body.children].find((el) => el.shadowRoot);
      return !!(host && host.shadowRoot.querySelector('button.primary'));
    }, { timeout: 20000 });

    if (mode === "watch" && title) {
      // Wait for YouTube title lookup to populate the Title field, then edit it.
      await page.waitForFunction(() => {
        const host = [...document.body.children].find((el) => el.shadowRoot);
        const inp = host?.shadowRoot?.querySelector('input[aria-label="Title"]');
        return !!(inp && inp.value.trim().length > 0);
      }, { timeout: 30000 });

      await page.evaluate((newTitle) => {
        const host = [...document.body.children].find((el) => el.shadowRoot);
        const inp = host.shadowRoot.querySelector('input[aria-label="Title"]');
        inp.value = newTitle;
        inp.dispatchEvent(new Event("input", { bubbles: true }));
      }, title);
    } else if (mode === "playlist") {
      // Wait for playlist entries to populate in the form.
      await page.waitForFunction(() => {
        const host = [...document.body.children].find((el) => el.shadowRoot);
        return (host?.shadowRoot?.querySelectorAll('.entries input')?.length || 0) > 0;
      }, { timeout: 30000 });
    }

    // Click the Stash submit button inside the shadow DOM.
    await page.evaluate(() => {
      const host = [...document.body.children].find((el) => el.shadowRoot);
      const btn = [...host.shadowRoot.querySelectorAll("button")].find((b) => b.textContent === "Stash");
      if (!btn) throw new Error("Stash submit button not found in form");
      btn.click();
    });

    // Wait for the persistent #magpie-status panel on the YouTube page to show completion (✓).
    const statusText = await page.waitForFunction(() => {
      const el = document.getElementById("magpie-status");
      if (!el || el.style.display === "none") return null;
      const text = el.textContent || "";
      if (text.includes("✓")) return text;
      if (text.includes("⚠")) throw new Error("Magpie status reported error: " + text);
      return null;
    }, { timeout: 120000 }).then((h) => h.jsonValue());

    let reloadStatus = null;
    if (mode === "watch") {
      await page.reload({ waitUntil: "domcontentloaded", timeout: 60000 });
      await page.waitForTimeout(2000);
      await installUserscript(page, stashFormRes.body, userscriptRes.body);
      await page.waitForSelector(".magpie-stash-btn", { state: "visible", timeout: 30000 });
      reloadStatus = await page.waitForFunction(() => {
        const el = document.getElementById("magpie-status");
        if (!el || el.style.display === "none") return null;
        const text = el.textContent || "";
        return text.includes("✓") ? text : null;
      }, { timeout: 30000 }).then((h) => h.jsonValue());
    }

    console.log(JSON.stringify({ ok: true, mode, statusText, reloadStatus }));
  } finally {
    await browser.close();
  }
}

main().catch((err) => {
  console.error(err?.stack || String(err));
  process.exit(1);
});
