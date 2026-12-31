// Relays meeting data from the Meet page to the local helper
// (http://127.0.0.1:47823), which writes ~/.claude/meetings/*.md.
const HELPER = "http://127.0.0.1:47823/meeting";

// Audio outbox: every recording is stored in IndexedDB first and removed only
// after the helper confirms it is on disk. If the helper is down, it waits here.
const db = new Promise((ok, no) => {
  const r = indexedDB.open("meet-notes", 1);
  r.onupgradeneeded = () => r.result.createObjectStore("outbox");
  r.onsuccess = () => ok(r.result);
  r.onerror = () => no(r.error);
});
async function box(mode, fn) {
  const tx = (await db).transaction("outbox", mode), q = fn(tx.objectStore("outbox"));
  return new Promise((ok, no) => { tx.oncomplete = () => ok(q && q.result); tx.onerror = tx.onabort = () => no(tx.error); });
}
let flushing = false, again = false;
async function flush() {
  if (flushing) { again = true; return; }
  flushing = true;
  try {
    do {
      again = false;
      for (const k of await box("readonly", (s) => s.getAllKeys())) {
        const v = await box("readonly", (s) => s.get(k));
        if (!v) continue;
        let r;
        try {
          r = await fetch("http://127.0.0.1:47823/audio", {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(v) });
        } catch (_) { return; } // helper is down: keep everything, retry later
        if (r.ok || r.status === 400) {
          const cur = await box("readonly", (s) => s.get(k));
          if (cur && cur.endedAt === v.endedAt) await box("readwrite", (s) => s.delete(k));
        }
      }
    } while (again);
  } finally { flushing = false; }
}
chrome.alarms.create("flush", { periodInMinutes: 1 });
chrome.alarms.onAlarm.addListener(flush);
flush();

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg && msg.type === "meet-notes-latest") {
    fetch(`http://127.0.0.1:47823/latest/${msg.code}${msg.live ? "?live=1" : ""}`).then((r) => r.json())
      .then(sendResponse).catch(() => sendResponse(null));
    return true;
  }
  if (msg && msg.type === "meet-notes-open") {
    const url = `http://127.0.0.1:47823/code/${msg.code}`;
    const opts = { url, active: true };
    if (sender.tab) { opts.index = sender.tab.index + 1; opts.windowId = sender.tab.windowId; }
    chrome.tabs.create(opts);
    return;
  }
  if (msg && msg.type === "meet-notes-audio") {
    const v = msg.payload;
    box("readwrite", (s) => s.put(v, `${v.code}/${v.seq}`)).then(() => { sendResponse({ ok: true }); flush(); })
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  const routes = { "meet-notes": "/meeting", "meet-notes-shot": "/shot" };
  if (msg && routes[msg.type]) {
    fetch(HELPER.replace("/meeting", routes[msg.type]), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(msg.payload),
    })
      .then((r) => sendResponse({ ok: r.ok }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true; // async response
  }
});

// Start capturing in Meet tabs that were already open when the extension loaded.
chrome.runtime.onInstalled.addListener(async () => {
  const tabs = await chrome.tabs.query({ url: "https://meet.google.com/*" });
  for (const t of tabs) {
    try {
      await chrome.scripting.executeScript({ target: { tabId: t.id }, files: ["audio-main.js"], world: "MAIN" });
      await chrome.scripting.executeScript({ target: { tabId: t.id }, files: ["content.js"] });
    } catch (_) {}
  }
});
