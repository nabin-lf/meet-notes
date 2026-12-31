// Meet Notes to Claude: content script for meet.google.com.
// - Notes come from audio (audio-main.js). Captions are read only if you turn them on.
// - Records caption lines (speaker, text, time), participants, start/end time.
// - Sends the whole meeting to the background worker every 30 s and when you leave.
(function start() {
  // One live copy only: a newer copy (after an extension reload) takes over.
  const token = Math.random().toString(36).slice(2);
  window.__meetNotesLoaded = token;
  const alive = () => window.__meetNotesLoaded === token;
  document.getElementById("meet-notes-panel")?.remove();
  try { window.documentPictureInPicture?.window?.close(); } catch (_) {} // opened by an older copy
  const _si = window.setInterval.bind(window);
  const setInterval = (fn, ms) => { const id = _si(() => (alive() ? fn() : clearInterval(id)), ms); return id; };

  // After the extension is reloaded or updated, a page that was already open cannot reach
  // it any more and sendMessage throws. That must not stop the pill or log an error.
  function tell(msg, done) {
    try {
      if (!chrome.runtime?.id) return false;
      chrome.runtime.sendMessage(msg, (r) => { void chrome.runtime.lastError; done?.(r); });
      return true;
    } catch (_) { return false; }
  }
  const openNotes = () => tell({ type: "meet-notes-open", code }) || window.open("http://127.0.0.1:47823/", "_blank");

  // "New meeting", and going from one call to the next, change the address without
  // loading the page again. So begin afresh whenever another meeting code appears.
  const here = () => (location.pathname.match(/[a-z]{3}-[a-z]{4}-[a-z]{3}/) || [])[0];
  const code = here();
  const moved = _si(() => {
    if (!alive()) return clearInterval(moved);
    if (here() && here() !== code) { clearInterval(moved); start(); }
  }, 500);
  if (!code) return;

  const state = {
    code,
    url: location.href.split("?")[0],
    title: "",
    startedAt: null, // when you joined
    endedAt: null,
    participants: new Set(),
    lines: [], // {speaker, text, t}
  };
  const byEl = new WeakMap(); // caption entry element -> line record
  let captionsTried = 0;
  let lastSent = "";

  // Full screen can take Meet's buttons away while the call goes on, so once in a
  // call it counts as over only when the people are gone too.
  let joined = false;
  const inCall = () => (joined = !!document.querySelector('[aria-label*="Leave call" i], [aria-label*="通話から退出"]')
    || (joined && !!(document.fullscreenElement || document.querySelector("[data-participant-id]"))));

  const captionsRegion = () =>
    [...document.querySelectorAll("div[aria-label]")].find((d) =>
      /^(Captions|字幕)$/i.test(d.getAttribute("aria-label"))
    );

  function turnOnCaptions() {
    if (captionsTried > 5) return;
    const region = captionsRegion();
    const btn = [...document.querySelectorAll("button,[role=button]")].find((b) =>
      /^(Turn on captions|字幕をオンにする)/i.test(b.getAttribute("aria-label") || "")
    );
    if (btn && !(region && region.innerText.trim())) {
      captionsTried++;
      btn.click();
    }
  }

  function readTitle() {
    // Meeting title shown in the call bar / details; falls back to the code.
    const t = document.title.replace(/^\S*🐴\S*\s*/u, "").replace(/^Meet\s*-\s*/i, "").trim();
    if (t && t !== code && t !== "Google Meet") state.title = t;
  }

  // The name shown on a person's tile (skips icons, buttons and tooltips). Some
  // layouts hide tiles and drop the name, so names are remembered by Meet's id.
  const known = new Map();
  try { JSON.parse(sessionStorage.getItem("meetNotesNames") || "[]").forEach(([k, v]) => known.set(k, v)); } catch (_) {}
  function nameOf(tile) {
    const id = tile.getAttribute("data-participant-id"), n = nameShown(tile);
    if (!n) return known.get(id) || "";
    if (known.get(id) !== n) {
      known.set(id, n);
      try { sessionStorage.setItem("meetNotesNames", JSON.stringify([...known])); } catch (_) {}
    }
    return n;
  }
  function nameShown(tile) {
    for (const el of tile.querySelectorAll("span.notranslate, div.notranslate")) {
      if (el.closest("button,[role=button],[role=tooltip]") || el.closest("i") || el.querySelector("i")) continue;
      const n = el.textContent.trim();
      if (n && n.length < 60 && !/^[a-z]+(_[a-z]+)+$/.test(n) && !/^(You|あなた)$/i.test(n)) return n;
    }
    return "";
  }
  function readParticipants() {
    document.querySelectorAll("[data-participant-id]").forEach((el) => { const n = nameOf(el); if (n) state.participants.add(n); });
  }

  // Who is speaking: Meet animates a small sound icon on that person's tile, so
  // one element there changes class many times a second. Kept as [{n, a, b}]
  // (name, from, to in ms) and sent with the audio to put names on the lines.
  let talk = [];
  const beats = new WeakMap();
  const watcher = new MutationObserver((ms) => {
    if (!alive()) return watcher.disconnect();
    const now = Date.now();
    for (const m of ms) {
      const tile = m.target.closest("[data-participant-id]");
      if (!tile) continue;
      const seen = (beats.get(m.target) || []).filter((t) => now - t < 1200);
      if (seen.at(-1) !== now) seen.push(now);
      beats.set(m.target, seen);
      if (seen.length < 3) continue;
      const n = nameOf(tile);
      if (!n) continue;
      const last = talk.findLast((x) => x.n === n);
      if (last && now - last.b < 1500) last.b = now; else talk.push({ n, a: seen[0], b: now });
    }
    if (talk.length > 400) talk = talk.slice(-300);
  });
  watcher.observe(document.documentElement, { subtree: true, attributes: true, attributeFilter: ["class"] });
  const talkBetween = (from, to) => { const a = Date.parse(from), b = Date.parse(to); return talk.filter((x) => x.b >= a && x.a <= b); };

  // Join old text and the block's current text on their longest overlap.
  function mergeTail(old, cur) {
    if (!old) return cur;
    if (cur.startsWith(old)) return cur;
    const max = Math.min(old.length, cur.length);
    for (let k = max; k >= 8; k--) {
      if (old.endsWith(cur.slice(0, k))) return old + cur.slice(k);
    }
    const i = old.lastIndexOf(cur.slice(0, 20));
    if (i >= 0) return old.slice(0, i) + cur;
    return old + " " + cur; // no overlap found: keep both
  }

  // A caption entry is the smallest block that holds an avatar image plus text.
  function readCaptions() {
    const region = captionsRegion();
    if (!region) return;
    region.querySelectorAll("img").forEach((img) => {
      let entry = img.parentElement;
      while (entry && entry !== region && entry.innerText.split("\n").filter(Boolean).length < 2)
        entry = entry.parentElement;
      if (!entry || entry === region) return;
      const parts = entry.innerText.split("\n").map((s) => s.trim()).filter(Boolean);
      const speaker = parts[0];
      const text = parts.slice(1).join(" ");
      if (!text) return;
      let rec = byEl.get(entry);
      if (!rec) {
        rec = { speaker, text, t: new Date().toISOString() };
        byEl.set(entry, rec);
        state.lines.push(rec);
      } else if (text !== rec.seen) {
        // Meet grows one block while the person talks and trims its start, so
        // append only the new tail instead of overwriting (keeps trimmed words).
        rec.text = mergeTail(rec.text, text);
      }
      rec.seen = text;
      state.participants.add(speaker);
    });
  }

  function payload(final) {
    return {
      code: state.code,
      inCall: !final,
      url: state.url,
      title: state.title,
      startedAt: state.startedAt,
      endedAt: final ? state.endedAt || new Date().toISOString() : null,
      final,
      participants: [...state.participants],
      lines: state.lines,
    };
  }

  function send(final) {
    if (!state.startedAt || (!final && !inCall())) return;
    const p = payload(final);
    window.__meetNotesPayload = p; // also readable by the local poller
    const key = JSON.stringify([p.lines.length, p.lines.at(-1)?.text, p.participants.length, final]);
    if (key === lastSent && !final) return;
    lastSent = key;
    try {
      // Sent through the extension's background worker: Meet's page security
      // (CSP) blocks the page itself from calling 127.0.0.1.
      chrome.runtime.sendMessage({ type: "meet-notes", payload: p }, () => void chrome.runtime.lastError);
    } catch (_) {}
  }

  // Keep captions running (we read them) but invisible, in the tab and in
  // Meet's picture-in-picture window. opacity keeps innerText readable.
  const HIDE_CSS = `
    div[aria-label="Captions"], div[aria-label="字幕"] {
      opacity: 0 !important; pointer-events: none !important;
      max-height: 1px !important; overflow: hidden !important;
    }`;
  function hideCaptionsIn(doc) {
    if (!doc || doc.getElementById("meet-notes-hide")) return;
    const s = doc.createElement("style");
    s.id = "meet-notes-hide";
    s.textContent = HIDE_CSS;
    (doc.head || doc.documentElement).appendChild(s);
  }
  hideCaptionsIn(document);
  function hideInPip() {
    try {
      const w = window.documentPictureInPicture && window.documentPictureInPicture.window;
      if (w) hideCaptionsIn(w.document);
    } catch (_) {}
  }

  // Forward each recorded audio minute (from audio-main.js) to the helper.
  function b64(buf) {
    const u = new Uint8Array(buf); let s = "";
    for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
    return btoa(s);
  }
  window.addEventListener("message", (e) => {
    const d = e.data;
    if (!alive() || e.source !== window || !d || !d.__meetNotesAudio || !d.buf || !d.v) return;
    if (!state.startedAt) state.startedAt = d.startedAt;
    try {
      chrome.runtime.sendMessage({ type: "meet-notes-audio", payload: {
        code: state.code, meetingStartedAt: state.startedAt, seq: d.seq,
        startedAt: d.startedAt, endedAt: d.endedAt, partial: !!d.partial, talk: talkBetween(d.startedAt, d.endedAt), audio: b64(d.buf) } }, () => void chrome.runtime.lastError);
    } catch (_) {}
  });

  // Screenshot the shared screen while someone presents: one picture each time
  // the slide/screen changes (checked every 15 s), sent to the helper.
  let lastSig = null;
  function presenting() {
    return /Presenting|プレゼンテーション中|is presenting/.test(document.body.innerText.slice(0, 3000));
  }
  function biggestVideo() {
    let best = null, area = 0;
    document.querySelectorAll("video").forEach((v) => {
      const r = v.getBoundingClientRect();
      if (v.videoWidth && v.readyState >= 2 && r.width * r.height > area && v.videoWidth >= 640) {
        best = v; area = r.width * r.height;
      }
    });
    return best;
  }
  function signature(v) {
    const c = document.createElement("canvas"); c.width = 32; c.height = 18;
    const g = c.getContext("2d"); g.drawImage(v, 0, 0, 32, 18);
    const d = g.getImageData(0, 0, 32, 18).data, out = [];
    for (let i = 0; i < d.length; i += 4) out.push((d[i] + d[i + 1] + d[i + 2]) / 3);
    return out;
  }
  function changed(a, b) {
    if (!a || !b) return true;
    let s = 0; for (let i = 0; i < a.length; i++) s += Math.abs(a[i] - b[i]);
    return s / a.length > 6;
  }
  function screenshot() {
    if (!state.startedAt || !presenting()) return;
    const v = biggestVideo();
    if (!v) return;
    try {
      const sig = signature(v);
      if (!changed(sig, lastSig)) return;
      lastSig = sig;
      const w = Math.min(1600, v.videoWidth), h = Math.round(w * v.videoHeight / v.videoWidth);
      const c = document.createElement("canvas"); c.width = w; c.height = h;
      c.getContext("2d").drawImage(v, 0, 0, w, h);
      const jpeg = c.toDataURL("image/jpeg", 0.75).split(",")[1];
      chrome.runtime.sendMessage({ type: "meet-notes-shot", payload: {
        code: state.code, meetingStartedAt: state.startedAt, t: new Date().toISOString(), jpeg } },
        () => void chrome.runtime.lastError);
    } catch (_) {}
  }
  // ---------- In-Meet panel: small capsule, opens into a card ----------
  const audio = { recording: false, paused: false, sent: 0, remote: 0, mic: 0, ctx: "none" };
  let level = [0, 0], latest = { lines: [], pending: 0 }, lastHeard = 0;
  const HIST = 48, hist = [new Array(HIST).fill(0), new Array(HIST).fill(0)];
  window.addEventListener("message", (e) => {
    if (e.source !== window || !e.data) return;
    if (e.data.__meetNotesStatus) Object.assign(audio, e.data.status);
    if (e.data.__meetNotesLevel) {
      level = e.data.__meetNotesLevel;
      level.forEach((v, i) => { hist[i].push(audio.paused ? 0 : v); hist[i].shift(); });
      if (level[1] > 0.02) lastHeard = Date.now();
    }
  });
  const svg = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;
  const ICON = {
    pause: svg("M7 5h3.5v14H7zM13.5 5H17v14h-3.5z"),
    play: svg("M8 5v14l11-7z"),
    cc: svg("M19 4H5c-1.11 0-2 .9-2 2v12c0 1.1.89 2 2 2h14c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 14H5V6h14v12zM7 15h3c.55 0 1-.45 1-1v-1H9.500v.5h-2v-3h2v.5H11v-1c0-.55-.45-1-1-1H7c-.55 0-1 .45-1 1v4c0 .55.45 1 1 1zm7 0h3c.55 0 1-.45 1-1v-1h-1.500v.5h-2v-3h2v.5H18v-1c0-.55-.45-1-1-1h-3c-.55 0-1 .45-1 1v4c0 .55.45 1 1 1z"),
    float: svg("M19 11h-8v6h8v-6zm4 8V4.98C23 3.88 22.1 3 21 3H3c-1.1 0-2 .88-2 1.98V19c0 1.1.9 2 2 2h18c1.1 0 2-.9 2-2zm-2 .02H3V4.97h18v14.05z"),
    notes: svg("M14 2H6c-1.1 0-2 .9-2 2v16c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V8l-6-6zM6 20V4h7v5h5v11H6zm2-8h8v1.6H8V12zm0 3.6h6v1.6H8v-1.6z"),
  };
  let panel, host, ccOn = true;
  try { ccOn = localStorage.getItem("meetNotesCC") !== "0"; } catch (_) {}
  // One piece of glass: a capsule that grows into the words and shrinks again.
  const PILL = 142, HEAD = 44, OPEN = 440, MENU = 372;
  let home = [0, 0], hovering = false, sized = "";
  // Reading back: the words stay open while the mouse is on them or they are scrolled up.
  let over = false, stick = true, leaving = 0;
  const reading = () => over || !stick;
  function toLatest() {
    stick = true;
    const b = panel?.querySelector(".body");
    if (b) b.scrollTop = b.scrollHeight;
    panel?.querySelector(".glass").classList.remove("back", "attop");
  }
  function place(x, y) {
    home = [Math.max(12, Math.min(innerWidth - PILL - 12, x)), Math.max(12, Math.min(innerHeight - HEAD - 12, y))];
    host.style.left = home[0] + "px"; host.style.top = home[1] + "px";
    panel.querySelector(".glass").classList.toggle("up", home[1] > innerHeight / 2);
    sized = ""; fit();
  }
  function fit() {
    if (!panel) return;
    const g = panel.querySelector(".glass"), open = g.classList.contains("open"), long = began() && Date.now() - began() > 3600000;
    const w = Math.min(innerWidth - 24, open ? OPEN : hovering ? MENU : PILL + (long ? 16 : 0));
    const h = HEAD + (open ? Math.min(236, panel.querySelector(".feed").scrollHeight) + 20 : 0);
    const key = w + "x" + h;
    if (key === sized) return;
    sized = key;
    const left = Math.max(12, Math.min(innerWidth - w - 12, home[0] + PILL / 2 - w / 2)) - home[0];
    g.style.width = w + "px"; g.style.height = h + "px"; g.style.left = left + "px";
    lens(w, h);
  }
  // The rim bends what is behind it, as thick glass does. The bend is a picture
  // (red = sideways, green = up/down) that the browser uses to shift the backdrop.
  function lens(w, h) {
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    const g = c.getContext("2d"), im = g.createImageData(w, h), d = im.data, R = 22, rim = 20;
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const px = x + 0.5 - w / 2, py = y + 0.5 - h / 2, qx = Math.abs(px) - (w / 2 - R), qy = Math.abs(py) - (h / 2 - R);
      const ox = Math.max(qx, 0), oy = Math.max(qy, 0), len = Math.hypot(ox, oy);
      const depth = R - len - Math.min(Math.max(qx, qy), 0); // distance from the edge
      let nx = 0, ny = 0;
      if (depth < rim) {
        if (len > 0) { nx = ox / len; ny = oy / len; } else if (qx > qy) nx = 1; else ny = 1;
        const t = 1 - Math.max(0, depth) / rim, k = 1 - Math.sqrt(1 - t * t);
        nx *= -Math.sign(px) * k; ny *= -Math.sign(py) * k;
      }
      const i = (y * w + x) * 4;
      d[i] = 127.5 + nx * 127; d[i + 1] = 127.5 + ny * 127; d[i + 2] = 128; d[i + 3] = 255;
    }
    g.putImageData(im, 0, 0);
    const f = panel.querySelector("filter"), m = f.querySelector("feImage");
    for (const e of [f, m]) { e.setAttribute("width", w); e.setAttribute("height", h); }
    m.setAttribute("href", c.toDataURL());
  }
  function buildPanel() {
    if (panel || !document.body) return;
    host = document.createElement("div");
    host.id = "meet-notes-panel";
    host.style.cssText = "position:fixed;z-index:2147483647;width:0;height:0;right:auto;bottom:auto;margin:0;padding:0;border:0;background:none;overflow:visible";
    const root = host.attachShadow({ mode: "open" });
    root.innerHTML = `<style>
      *{box-sizing:border-box;margin:0}
      .glass{--ink:#fff;--soft:rgba(255,255,255,.8);--spring:linear(0,.009,.035 2.1%,.141 4.4%,.723 12.9%,.938 16.7%,1.017,1.077 20.7%,1.121 23.2%,1.133 26%,1.111 29.5%,1.013 41.2%,.992 47%,.99 52%,1.002 75%,1);
        position:absolute;top:0;width:142px;height:44px;border-radius:22px;color:var(--ink);font:400 15px/1.48 system-ui,-apple-system,"Hiragino Sans",sans-serif;
        display:flex;flex-direction:column;pointer-events:none;user-select:none;-webkit-font-smoothing:antialiased;
        box-shadow:0 1px 3px rgba(0,0,0,.22),0 16px 40px rgba(0,0,0,.26);transition:width .55s var(--spring),height .55s var(--spring),left .55s var(--spring)}
      .glass.up{top:auto;bottom:-44px;flex-direction:column-reverse}
      .glass.drag{transition:none}
      /* clear, bent glass at the rim; smoked inside so text reads over anything. No tint of its own. */
      .lens,.frost,.edge{position:absolute;inset:0;border-radius:inherit}
      .lens{background:rgba(0,0,0,.16);-webkit-backdrop-filter:blur(2px) saturate(1.6) brightness(.8);backdrop-filter:blur(2px) saturate(1.6) brightness(.8);backdrop-filter:url(#bend) blur(1px) saturate(1.6) brightness(.8)}
      .frost{background:linear-gradient(175deg,rgba(0,0,0,.12),rgba(0,0,0,.22));-webkit-backdrop-filter:blur(30px) saturate(2) brightness(.56);backdrop-filter:blur(30px) saturate(2) brightness(.56);
        -webkit-mask:linear-gradient(90deg,transparent 1px,#000 15px,#000 calc(100% - 15px),transparent calc(100% - 1px)),linear-gradient(transparent 1px,#000 8px,#000 calc(100% - 8px),transparent calc(100% - 1px));-webkit-mask-composite:source-in;mask-composite:intersect}
      .edge{padding:1.25px;background:conic-gradient(from 300deg at 50% 50%,rgba(255,255,255,.95),rgba(255,255,255,.25) 22%,rgba(255,255,255,.12) 40%,rgba(255,255,255,.75) 52%,rgba(255,255,255,.2) 68%,rgba(255,255,255,.14) 85%,rgba(255,255,255,.95));
        -webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);-webkit-mask-composite:xor;mask-composite:exclude}
      .glass::after{content:"";position:absolute;inset:0;border-radius:inherit;box-shadow:inset 0 6px 12px -7px rgba(255,255,255,.6),inset 0 -5px 10px -8px rgba(255,255,255,.3)}
      @media (prefers-reduced-transparency:reduce){.frost{background:#2a2a2c;-webkit-mask:none;mask:none}}

      .head{position:relative;z-index:1;flex:none;height:44px;display:flex;align-items:center;gap:9px;padding:0 8px 0 16px;pointer-events:auto;cursor:grab;touch-action:none;border-radius:22px;outline:none;white-space:nowrap;overflow:hidden}
      .head:active{cursor:grabbing} .head:focus-visible{box-shadow:inset 0 0 0 2px #fff}
      .dot{flex:none;width:9px;height:9px;border-radius:50%;background:rgba(255,255,255,.5)}
      .rec .dot{background:#ff6a5e;animation:breathe 2.4s ease-in-out infinite} .paused .dot{background:#ffd36b;border-radius:2px}
      @keyframes breathe{50%{opacity:.5}}
      .time{font-weight:600;font-size:14px;font-variant-numeric:tabular-nums}
      .sub{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;font-size:13px;color:var(--soft);opacity:0;transition:opacity .15s}
      .wave{flex:none;width:44px;height:18px;margin-right:8px}
      .acts{display:none;gap:4px}
      .menu .acts{display:flex} .menu .wave{display:none} .menu .sub{opacity:1}
      button{all:unset;box-sizing:border-box;width:32px;height:32px;border-radius:50%;display:grid;place-items:center;cursor:pointer;background:rgba(255,255,255,.16);transition:background .12s,transform .12s}
      button:hover{background:rgba(255,255,255,.3)} button:active{transform:scale(.92)} button:focus-visible{outline:2px solid #fff;outline-offset:1px}
      button svg{width:18px;height:18px;fill:currentColor} button[aria-pressed="true"]{background:#fff;color:#1c1c1e}

      .body{position:relative;z-index:1;flex:1;min-height:0;overflow:hidden auto;overscroll-behavior:contain;scrollbar-width:thin;scrollbar-color:rgba(255,255,255,.45) transparent;opacity:0;transition:opacity .2s;display:flex;flex-direction:column;padding:4px 20px 16px 16px}
      .open .body{opacity:1;transition-delay:.12s;pointer-events:auto}
      .latest{display:none;position:absolute;z-index:2;left:50%;bottom:10px;translate:-50% 0;width:auto;height:28px;padding:0 13px;border-radius:14px;font-size:13px;font-weight:600;background:#fff;color:#1c1c1e;pointer-events:auto}
      .latest:hover{background:#e6e6ea} .open.back .latest{display:grid} .up .latest{bottom:54px}
      .up .body{padding:16px 20px 0 16px}
      .feed{flex:none;margin-top:auto;display:flex;flex-direction:column;gap:12px;width:404px;max-width:calc(100vw - 60px)}
      .long:not(.attop) .body{-webkit-mask:linear-gradient(transparent,#000 40px);mask:linear-gradient(transparent,#000 40px)}
      .turn{display:grid;grid-template-columns:32px 1fr;gap:0 11px;align-items:start}
      .turn:not(:last-child){opacity:.82}
      .face{width:32px;height:32px;border-radius:50%;overflow:hidden;display:grid;place-items:center;font-weight:600;font-size:14px;color:#1c1c1e;background:rgba(255,255,255,.82);box-shadow:0 0 0 1px rgba(255,255,255,.4)}
      .turn:last-child .face{box-shadow:0 0 0 2px #fff}
      .face{position:relative}.face video{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;opacity:0;transition:opacity .2s}.face video.on{opacity:1}
      .turn b{display:block;font-weight:600;font-size:12.5px;line-height:1.35;color:rgba(255,255,255,.72)}
      .turn p{overflow-wrap:anywhere;text-wrap:pretty}
      .turn:last-child p{font-size:17px;line-height:1.42}
      .new{animation:arrive .5s ease-out} @keyframes arrive{from{opacity:.35}}
      @media (prefers-reduced-motion:reduce){*,.glass{animation:none!important;transition:none!important}}
    </style>
    <svg width="0" height="0" style="position:absolute" aria-hidden="true"><filter id="bend" filterUnits="userSpaceOnUse" x="0" y="0" width="142" height="44" color-interpolation-filters="sRGB">
      <feImage x="0" y="0" width="142" height="44" preserveAspectRatio="none" result="map"/><feDisplacementMap in="SourceGraphic" in2="map" scale="64" xChannelSelector="R" yChannelSelector="G"/></filter></svg>
    <div class="glass">
      <div class="lens"></div><div class="frost"></div><div class="edge"></div>
      <div class="head" tabindex="0" role="group" aria-label="Meeting notes">
        <span class="dot"></span><span class="time">00:00</span><span class="sub" role="status"></span>
        <canvas class="wave" width="88" height="36"></canvas>
        <span class="acts"><button data-a="pause"></button><button data-a="cc" aria-pressed="true" aria-label="Live words" title="Live words">${ICON.cc}</button><button data-a="open" aria-label="Open notes" title="Open notes">${ICON.notes}</button></span>
      </div>
      <div class="body"><div class="feed"></div></div>
      <button class="latest" data-a="latest">Latest words</button>
    </div>`;
    const glass = root.querySelector(".glass"), head = root.querySelector(".head");
    root.addEventListener("click", (e) => {
      const a = e.target.closest("button")?.dataset.a;
      if (a === "pause") window.postMessage({ __meetNotesPause: !audio.paused }, "*");
      if (a === "cc") { ccOn = !ccOn; try { localStorage.setItem("meetNotesCC", ccOn ? "1" : "0"); } catch (_) {} updatePanel(inCall()); }
      if (a === "open") openNotes();
      if (a === "latest") { toLatest(); updatePanel(inCall()); }
    });
    const body = root.querySelector(".body");
    glass.addEventListener("pointerenter", () => { clearTimeout(leaving); over = true; updatePanel(inCall()); });
    glass.addEventListener("pointerleave", () => {
      clearTimeout(leaving);
      leaving = setTimeout(() => {
        over = false; updatePanel(inCall());
        // left scrolled up: go back to the newest words after 30 s
        if (!stick) leaving = setTimeout(() => { toLatest(); updatePanel(inCall()); }, 30000);
      }, 600);
    });
    body.addEventListener("scroll", () => {
      stick = body.scrollHeight - body.scrollTop - body.clientHeight < 24;
      glass.classList.toggle("back", !stick);
      glass.classList.toggle("attop", !stick && body.scrollTop < 4);
    });
    new ResizeObserver(() => { if (stick) body.scrollTop = body.scrollHeight; }).observe(body);
    const menu = (on) => { hovering = on; glass.classList.toggle("menu", on); fit(); };
    head.addEventListener("pointerenter", () => menu(true));
    head.addEventListener("pointerleave", () => menu(false));
    head.addEventListener("focusin", (e) => e.target.matches(":focus-visible") && menu(true));
    head.addEventListener("focusout", () => menu(head.matches(":hover")));
    head.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button")) return;
      const dx = e.clientX - home[0], dy = e.clientY - home[1];
      head.setPointerCapture(e.pointerId);
      const mv = (ev) => { glass.classList.add("drag"); place(ev.clientX - dx, ev.clientY - dy); };
      const up = () => {
        head.removeEventListener("pointermove", mv);
        glass.classList.remove("drag");
        try { localStorage.setItem("meetNotesPos", JSON.stringify([home[0] / innerWidth, home[1] / innerHeight])); } catch (_) {}
      };
      head.addEventListener("pointermove", mv);
      head.addEventListener("pointerup", up, { once: true });
    });
    document.body.appendChild(host);
    panel = root;
    const restore = () => {
      let p = null;
      try { p = JSON.parse(localStorage.getItem("meetNotesPos")); } catch (_) {}
      if (Array.isArray(p)) place(p[0] * innerWidth, p[1] * innerHeight);
      else place((innerWidth - PILL) / 2, 14); // top centre
    };
    restore();
    window.addEventListener("resize", () => alive() && restore());
    // Full screen shows one element only; as a popover the glass stays above it.
    const onTop = () => {
      if (!alive()) return;
      if (host.hasAttribute("popover")) { try { host.hidePopover(); } catch (_) {} host.removeAttribute("popover"); }
      if (document.fullscreenElement) { host.setAttribute("popover", "manual"); try { host.showPopover(); } catch (_) {} }
      sized = ""; restore();
    };
    document.addEventListener("fullscreenchange", onTop);
    if (document.fullscreenElement) onTop();

    // Sound: rounded bars, newest on the right, green while you are the louder one.
    const g = root.querySelector(".wave").getContext("2d");
    setInterval(() => {
      if (host.style.display === "none" || hovering) return;
      g.clearRect(0, 0, 88, 36);
      for (let i = 0; i < 8; i++) {
        const a = hist[0].at(i - 8), b = hist[1].at(i - 8), v = Math.max(a, b), y = Math.max(6, Math.min(1, Math.pow(v, 0.8) * 0.94) * 36);
        g.fillStyle = a > b && a > 0.01 ? "#a9f2c8" : "#fff"; g.globalAlpha = v > 0.01 ? 1 : 0.5;
        g.beginPath(); g.roundRect(i * 11, (36 - y) / 2, 6, y, 3); g.fill();
      }
    }, 120);
  }
  // The helper knows the real start, also after the extension was updated mid-call.
  const began = () => Date.parse(latest.startedAt || state.startedAt || "") || 0;
  const pad = (n) => String(n).padStart(2, "0");
  function clock(ms) { const s = Math.max(0, Math.floor(ms / 1000)), h = Math.floor(s / 3600);
    return (h ? h + ":" : "") + pad(Math.floor(s / 60) % 60) + ":" + pad(s % 60); }
  function fmt(ms) { const m = Math.floor(ms / 60000); return m < 60 ? `${m} min` : `${Math.floor(m / 60)}h ${m % 60}m`; }
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  // You are sharing your screen: hide everything of ours from the viewers.
  const sharing = () => audio.sharing || !!meetBtn(/^Stop (presenting|sharing)|(画面共有|プレゼンテーション)を(停止|終了)/i);
  function updatePanel(call) {
    if (!call || sharing()) { if (panel) host.style.display = "none"; return; }
    buildPanel();
    if (!panel) return;
    host.style.display = "";
    const $ = (q) => panel.querySelector(q), glass = $(".glass");
    glass.classList.toggle("rec", audio.recording && !audio.paused);
    glass.classList.toggle("paused", audio.paused);
    $(".time").textContent = audio.paused ? "Paused" : clock(began() ? Date.now() - began() : 0);
    const n = state.participants.size;
    const sub = helperOff ? "Helper is off. Audio is kept" : audio.ctx === "suspended" ? "Click the page to start" : audio.micError ? "No access to your mic"
      : !audio.recording && !audio.paused ? "Starting" : !audio.paused && !audio.remote && !audio.decoded ? "No sound from others yet"
      : n > 1 ? `${n} people` : "";
    if ($(".sub").textContent !== sub) $(".sub").textContent = sub;
    const pb = $('[data-a="pause"]'), want = audio.paused ? "Resume notes" : "Pause notes";
    if (pb.title !== want) { pb.innerHTML = audio.paused ? ICON.play : ICON.pause; pb.title = want; pb.setAttribute("aria-label", want); }
    $('[data-a="cc"]').setAttribute("aria-pressed", String(ccOn));
    const all = ccOn ? pastTurns() : [];
    const now = reading() ? all : audio.paused ? [] : all.slice(-3).filter((x) => Date.now() - x.end < 40000);
    if (now.length) showTurns($(".feed"), now);
    else if (!ccOn) toLatest();
    if (stick) $(".body").scrollTop = $(".body").scrollHeight;
    glass.classList.toggle("open", !!now.length);
    glass.classList.toggle("long", $(".feed").scrollHeight > 236);
    fit();
  }
  // Lines to show, neighbouring lines of one person joined into one turn.
  const mine = (l) => /\(you\)/.test(l.speaker);
  const who = (l) => (mine(l) ? "You" : l.speaker.replace(/^Others \((.+)\?\)$/, "$1"));
  function turns() {
    const src = latest.live || [], out = []; // already in English
    for (const l of src) {
      if (/^(um+|uh+|hmm+|mm+|you|えっと|えー+|うーん)[.。…]*$/i.test(l.text)) continue;
      const n = who(l), last = out.at(-1);
      if (last && last.n === n) last.text += (/[\u3000-\u9fff]$/.test(last.text) ? "\u3000" : " ") + l.text;
      else out.push({ n, text: l.text });
    }
    return out;
  }
  // The helper sends only the last 90 s. Everything seen in this call is kept here, so
  // it can be scrolled back. A line can still change while its sentence is unfinished.
  let past = []; // {t, speaker, text} with t in ms
  function remember(live) {
    if (!live.length) return;
    const fresh = live.map((l) => ({ t: Date.parse(l.t), speaker: l.speaker, text: l.text }));
    const same = (a, b) => mine(a) === mine(b) && Math.abs(a.t - b.t) < 1000;
    // a very recent line the helper no longer sends was a wrong first guess
    past = past.filter((p) => Date.now() - p.t > 25000 || fresh.some((f) => same(p, f)));
    for (const f of fresh) {
      const p = past.find((x) => same(x, f));
      if (p) { p.speaker = f.speaker; p.text = f.text; } else past.push(f);
    }
    past.sort((a, b) => a.t - b.t);
    past = past.slice(-600);
  }
  function pastTurns() {
    const out = [];
    for (const l of past) {
      if (/^(um+|uh+|hmm+|mm+|you|えっと|えー+|うーん)[.。…]*$/i.test(l.text)) continue;
      const n = who(l), last = out.at(-1);
      if (last && last.n === n && last.text.length < 240 && l.t - last.end < 15000) { last.text += " " + l.text; last.end = l.t; }
      else out.push({ n, text: l.text, end: l.t, key: l.t + (mine(l) ? "you" : "") });
    }
    return out;
  }
  // Each turn keeps its element, so faces do not flicker and only new words fade in.
  const cards = new Map();
  // 山田太郎 is shown as 山田太郎 (Yamada); the English names come from names.txt.
  const shown = (n) => { const e = (latest.names || {})[n]; return esc(e ? `${n} (${e})` : n); };
  function showTurns(feed, list) {
    const used = new Set();
    const els = list.map((x, i) => {
      const key = x.key + x.n;
      used.add(key);
      let el = cards.get(key);
      if (!el) {
        el = document.createElement("div");
        el.className = "turn";
        el.innerHTML = `<div class="face"></div><div><b>${shown(x.n)}</b><p></p></div>`;
        cards.set(key, el);
      }
      if (el.__text !== x.text) {
        const old = el.__text || "";
        let i = 0; while (i < old.length && old[i] === x.text[i]) i++;
        el.querySelector("p").innerHTML = `${esc(x.text.slice(0, i))}<span class="new">${esc(x.text.slice(i))}</span>`;
        el.__text = x.text;
      }
      face(el.querySelector(".face"), x.n, i >= list.length - 3); // camera pictures for the newest only
      return el;
    });
    for (const [k, el] of cards) if (!used.has(k)) { el.remove(); cards.delete(k); }
    els.forEach((el, i) => { if (feed.children[i] !== el) feed.insertBefore(el, feed.children[i] || null); });
  }
  // The speaker's own camera picture; their initial when the camera is off.
  function face(box, name, live) {
    const tile = live && [...document.querySelectorAll("[data-participant-id]")].find((t) => name === "You"
      ? [...t.querySelectorAll("button[aria-label]")].some((b) => /Backgrounds and effects|Reframe|背景/.test(b.getAttribute("aria-label")) ) || /Backgrounds and effects/.test(t.textContent)
      : nameOf(t) === name && t.getBoundingClientRect().width > 40);
    const v = tile && [...tile.querySelectorAll("video")].find((x) => x.srcObject && x.videoWidth && x.getBoundingClientRect().width > 40);
    const src = v ? v.srcObject : null;
    if (!box.firstChild) box.textContent = [...name][0].toUpperCase();
    let c = box.querySelector("video");
    if (box.__src !== src) {
      box.__src = src;
      c?.remove(); c = null;
      if (src) {
        c = document.createElement("video");
        c.autoplay = c.muted = c.playsInline = true; c.srcObject = src;
        box.append(c);
        c.play().catch(() => {});
      }
    }
    // Meet pauses pictures it does not need: show the initial until there is a real one.
    if (c) {
      const t = src.getVideoTracks()[0], q = c.getVideoPlaybackQuality?.().totalVideoFrames ?? 1;
      c.classList.toggle("on", c.readyState >= 2 && c.videoWidth > 0 && !!t && t.readyState === "live" && !t.muted && q > 0);
    }
  }
  let asked = 0, helperOff = false;
  setInterval(() => {
    const live = !audio.paused && !sharing() && (!!(fw && !fw.closed) || (ccOn && !document.hidden));
    if (!inCall() || Date.now() - asked < (live ? 1500 : 10000)) return;
    asked = Date.now();
    tell({ type: "meet-notes-latest", code, live }, (r) => {
      helperOff = !r;
      if (r && r.lines) { latest = r; remember(r.live || []); }
    });
  }, 500);

  // ---------- Floating window (replaces Meet's own picture-in-picture) ----------
  let fw = null;
  const meetBtn = (re) => [...document.querySelectorAll("button,[role=button]")].find((b) => re.test(b.getAttribute("aria-label") || ""));
  function mainVideo() {
    let best = null, area = 0;
    document.querySelectorAll("video").forEach((v) => {
      const r = v.getBoundingClientRect();
      if (v.srcObject && v.readyState >= 2 && r.width * r.height > area) { best = v; area = r.width * r.height; }
    });
    return best;
  }
  let opening = false, autoOpened = false;
  async function openFloat(auto) {
    if (!alive() || opening || !inCall() || (fw && !fw.closed) || !window.documentPictureInPicture) return;
    opening = true;
    try { fw = await documentPictureInPicture.requestWindow({ width: 460, height: 300, preferInitialWindowPlacement: true }); }
    catch (e) { host && (host.dataset.floatError = String(e).slice(0, 160)); return; }
    finally { opening = false; }
    autoOpened = !!auto;
    const d = fw.document;
    d.documentElement.lang = "en";
    d.body.innerHTML = `<style>
      *{box-sizing:border-box;margin:0}
      html,body{height:100%;overflow:hidden;background:#1d2833;color:#eef1f4;-webkit-font-smoothing:antialiased;
        font:400 14px/1.5 system-ui,BlinkMacSystemFont,"Hiragino Sans","Kohinoor Devanagari",system-ui,sans-serif}
      /* the same picture, blurred, fills whatever the video does not cover */
      .bg{position:fixed;inset:-12%;width:124%;height:124%;object-fit:cover;filter:blur(34px) saturate(1.5) brightness(.5)}
      .tint{position:fixed;inset:0;background:linear-gradient(rgba(29,40,51,.3),rgba(29,40,51,.62))}
      .app{position:relative;height:100%;display:flex;flex-direction:column;padding:10px;gap:10px}
      .stage{position:relative;flex:none;border-radius:12px;overflow:hidden;box-shadow:0 0 0 .5px rgba(255,255,255,.22),0 8px 24px rgba(0,0,0,.3);background:rgba(0,0,0,.25)}
      .stage video{display:block;width:100%;max-height:52vh;object-fit:contain}
      .empty{display:none;place-items:center;height:26vh;color:#b4bec7}
      .off .stage video{display:none}.off .empty{display:grid}
      .say{flex:1;min-height:0;overflow:hidden;display:flex;flex-direction:column;justify-content:flex-end;gap:9px;padding:0 5px;
        -webkit-mask:linear-gradient(transparent,#000 26px);mask:linear-gradient(transparent,#000 26px)}
      .say p{overflow-wrap:anywhere;text-wrap:pretty}
      .say b{display:block;font-weight:600;font-size:12px;line-height:1.35;color:#a9c9ff}.say b.me{color:#8fe3b4}
      .say .none{color:#b4bec7}
      .ctl{flex:none;display:flex;align-items:center;justify-content:center;gap:9px}
      .st{position:absolute;left:8px;top:8px;display:flex;align-items:center;gap:7px;height:26px;padding:0 10px 0 9px;border-radius:13px;font-size:13px;font-variant-numeric:tabular-nums;color:#fff;
        background:rgba(20,26,34,.62);-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px)}
      .stage .mini{position:absolute;right:8px;bottom:8px;width:30%;max-width:132px;max-height:none;aspect-ratio:16/10;object-fit:cover;border-radius:9px;box-shadow:0 0 0 1px rgba(255,255,255,.35),0 4px 14px rgba(0,0,0,.4)}
      .stage .mini[hidden]{display:none}
      .dot{flex:none;width:9px;height:9px;border-radius:50%;background:#9aa6b1}.rec .dot{background:#ff6b60;animation:b 2.4s ease-in-out infinite}
      @keyframes b{50%{opacity:.4}}
      button{all:unset;flex:none;display:grid;place-items:center;width:40px;height:40px;border-radius:50%;cursor:pointer;color:#fff;
        background:rgba(255,255,255,.16);-webkit-backdrop-filter:blur(18px) saturate(1.6);backdrop-filter:blur(18px) saturate(1.6);
        box-shadow:inset 0 0 0 .5px rgba(255,255,255,.26),inset 0 1px 0 rgba(255,255,255,.18);transition:background .12s,transform .12s}
      button:hover{background:rgba(255,255,255,.28)}button:active{transform:scale(.94)}button:focus-visible{outline:2px solid #a9c9ff;outline-offset:2px}
      button svg{width:20px;height:20px;fill:currentColor}
      .muted{background:#f3d9d6;color:#8c1d18}.muted:hover{background:#fbe6e3}
      .on{background:#a9c9ff;color:#0a2350}.on:hover{background:#c4daff}
      button[hidden]{display:none}
      .leave{width:54px;border-radius:20px;background:#dc3a2f}.leave:hover{background:#ea4a3e}
      /* wide: the video is the window, text and buttons sit on top of it */
      @media (min-aspect-ratio:11/10){
        .app{padding:0;gap:0}
        .stage{position:absolute;inset:0;border-radius:0;box-shadow:none;background:none}.stage .main{width:100%;height:100%;max-height:none}.stage .mini{top:8px;bottom:auto;width:24%}.empty{height:100%}
        .say{position:absolute;left:10px;right:10px;bottom:10px;max-height:calc(100% - 20px);display:flex;gap:3px;padding:9px 13px;border-radius:14px;
          background:rgba(24,31,40,.62);-webkit-backdrop-filter:blur(22px) saturate(1.7);backdrop-filter:blur(22px) saturate(1.7);
          box-shadow:inset 0 0 0 .5px rgba(255,255,255,.24);-webkit-mask:none;mask:none;transition:transform .2s cubic-bezier(.2,.8,.2,1)}
        .say:has(.none){display:none}
        .say p{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.say p:nth-last-child(n+3){display:none}
        .say b{display:inline;font-size:inherit;margin-right:7px}
        .ctl{position:absolute;left:0;right:0;bottom:0;padding:30px 12px 11px;background:linear-gradient(transparent,rgba(12,18,25,.82));opacity:0;transition:opacity .16s}
        body:hover .ctl,.ctl:focus-within{opacity:1}
        body:hover .say,.app:has(.ctl:focus-within) .say{transform:translateY(-52px)}
      }
      @media (max-height:230px) and (max-aspect-ratio:11/10){.say{display:none}.app{justify-content:space-between}}
      @media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
    </style>
    <video class="bg" autoplay playsinline muted aria-hidden="true"></video><div class="tint"></div>
    <div class="app">
      <div class="stage"><video class="main" autoplay playsinline muted></video><video class="mini" autoplay playsinline muted hidden></video><div class="empty">Cameras are off</div>
        <span class="st"><span class="dot"></span><span class="tx">00:00</span></span></div>
      <div class="say" aria-live="polite"><p class="none">Listening. Words appear here shortly after people speak.</p></div>
      <div class="ctl"><button data-a="mic"></button><button data-a="cam"></button><button data-a="hand"></button><button class="leave" data-a="leave" aria-label="Leave call" title="Leave call">${svg("M12 9c-1.6 0-3.15.25-4.6.72v3.1c0 .39-.23.74-.56.9-.98.49-1.87 1.12-2.66 1.85-.18.18-.43.28-.7.28-.28 0-.53-.11-.71-.29L.29 13.08a.956.956 0 0 1 0-1.41C3.34 8.78 7.46 7 12 7s8.66 1.78 11.71 4.67c.18.18.29.43.29.71s-.11.53-.29.71l-2.48 2.48c-.18.18-.43.29-.71.29-.27 0-.52-.11-.7-.28a11.27 11.27 0 0 0-2.67-1.85.996.996 0 0 1-.56-.9v-3.1C15.15 9.25 13.6 9 12 9z")}</button></div>
    </div>`;
    const MIC = svg("M12 14c1.66 0 3-1.34 3-3V5c0-1.66-1.34-3-3-3S9 3.34 9 5v6c0 1.66 1.34 3 3 3zm5-3c0 2.76-2.24 5-5 5s-5-2.24-5-5H5c0 3.53 2.61 6.43 6 6.92V21h2v-3.08c3.39-.49 6-3.39 6-6.92h-2z");
    const MIC_OFF = svg("M19 11h-1.7c0 .74-.16 1.43-.43 2.05l1.23 1.23c.56-.98.9-2.09.9-3.28zm-4.02.17c0-.06.02-.11.02-.17V5c0-1.66-1.34-3-3-3S9 3.34 9 5v.18l5.98 5.99zM4.27 3 3 4.27l6.01 6.01V11c0 1.66 1.33 3 2.99 3 .22 0 .44-.03.65-.08l1.66 1.66c-.71.33-1.5.52-2.31.52-2.76 0-5.3-2.1-5.3-5.1H5c0 3.41 2.72 6.23 6 6.72V21h2v-3.28c.91-.13 1.77-.45 2.54-.9L19.73 21 21 19.73 4.27 3z");
    const CAM = svg("M17 10.5V7c0-.55-.45-1-1-1H4c-.55 0-1 .45-1 1v10c0 .55.45 1 1 1h12c.55 0 1-.45 1-1v-3.5l4 4v-11l-4 4z");
    const CAM_OFF = svg("M21 6.5l-4 4V7c0-.55-.45-1-1-1H9.82L21 17.18V6.5zM3.27 2 2 3.27 4.73 6H4c-.55 0-1 .45-1 1v10c0 .55.45 1 1 1h12c.21 0 .39-.08.54-.18L19.73 21 21 19.73 3.27 2z");
    const HAND = svg("M21 7c0-1.38-1.12-2.5-2.5-2.5-.17 0-.34.02-.5.05V4c0-1.38-1.12-2.5-2.5-2.5-.23 0-.46.03-.67.09C14.46.66 13.56 0 12.5 0c-1.23 0-2.25.89-2.46 2.06C9.87 2.02 9.69 2 9.5 2 8.12 2 7 3.12 7 4.5v5.89c-.34-.31-.76-.54-1.22-.66L5.01 9.520c-.83-.23-1.700.09-2.190.83-.38.57-.4 1.310-.15 1.950l2.560 6.430C6.490 21.910 9.570 24 13 24c4.420 0 8-3.580 8-8V7z");
    const v = d.querySelector(".main"), bg = d.querySelector(".bg"), mini = d.querySelector(".mini");
    // Each button mirrors Meet's own one: [what "off" looks like, find it, icons, names, class when off/on]
    const MIRROR = {
      mic: { find: /^Turn (on|off) microphone|マイクを(オン|オフ)/i, isOff: /^Turn on|オンに/i, on: MIC, off: MIC_OFF, name: ["Mute", "Unmute"], cls: ["", "muted"] },
      cam: { find: /^Turn (on|off) camera|カメラを(オン|オフ)/i, isOff: /^Turn on|オンに/i, on: CAM, off: CAM_OFF, name: ["Turn camera off", "Turn camera on"], cls: ["", "muted"] },
      hand: { find: /^(Raise|Lower) (your )?hand|(挙手|手を(挙げ|下げ))/i, isOff: /^Raise|挙手する|手を挙げ/i, on: HAND, off: HAND, name: ["Lower hand", "Raise hand"], cls: ["on", ""] },
    };
    d.addEventListener("click", (e) => {
      const a = e.target.closest("button")?.dataset.a;
      if (MIRROR[a]) { meetBtn(MIRROR[a].find)?.click(); setTimeout(paint, 200); setTimeout(paint, 700); }
      if (a === "leave") meetBtn(/Leave call|通話から退出/i)?.click();
    });
    const secondVideo = (main) => [...document.querySelectorAll("video")]
      .filter((x) => x !== main && x.srcObject && x.readyState >= 2 && x.videoWidth > 100 && x.getBoundingClientRect().width > 60)
      .sort((x, y) => y.getBoundingClientRect().width - x.getBoundingClientRect().width)[0];
    const me = (l) => /\(you\)/.test(l.speaker);
    const paint = () => {
      const mv = mainVideo(), src = mv ? mv.srcObject : null;
      if (v.srcObject !== src) { v.srcObject = src; bg.srcObject = src; }
      d.body.classList.toggle("off", !src);
      // A shared screen gets a small camera picture in its corner.
      const sv = mv && presenting() ? secondVideo(mv) : null, ms = sv ? sv.srcObject : null;
      if (mini.srcObject !== ms) mini.srcObject = ms;
      mini.hidden = !ms;
      for (const [a, m] of Object.entries(MIRROR)) {
        const b = d.querySelector(`[data-a="${a}"]`), real = meetBtn(m.find);
        b.hidden = !real;
        if (!real) continue;
        const off = +m.isOff.test(real.getAttribute("aria-label"));
        if (b.dataset.off === String(off)) continue;
        b.dataset.off = off;
        b.innerHTML = off ? m.off : m.on; b.className = m.cls[off];
        b.title = m.name[off]; b.setAttribute("aria-label", m.name[off]);
      }
      d.querySelector(".st").classList.toggle("rec", audio.recording && !audio.paused);
      d.querySelector(".tx").textContent = audio.paused ? "Paused" : clock(began() ? Date.now() - began() : 0);
      // finished lines first, then the quick preview of the last seconds
      d.querySelector(".say").style.visibility = sharing() ? "hidden" : "";
      const say = turns().slice(-4).map((x) => `<p><b class="${x.n === "You" ? "me" : ""}">${shown(x.n)}</b>${esc(x.text)}</p>`).join("");
      if (say && d.__say !== say) { d.__say = say; d.querySelector(".say").innerHTML = say; }
    };
    const tick = () => {
      if (!fw || fw.closed) return;
      if (!inCall() || !alive()) { fw.close(); return; }
      paint();
      setTimeout(tick, 1000);
    };
    tick();
  }
  // Opens by itself when you leave the tab or the browser, closes when you return.
  // The browser announces "leaving" through this media action; the last handler
  // registered wins, so it is renewed to stay ahead of Meet's own one.
  function armAutoFloat() {
    try { navigator.mediaSession.setActionHandler("enterpictureinpicture", () => { if (!alive()) return; if (host) host.dataset.floatAuto = new Date().toISOString(); openFloat(true); }); } catch (_) {}
  }
  const back = () => { if (alive() && autoOpened && !document.hidden && fw && !fw.closed) fw.close(); };
  document.addEventListener("visibilitychange", () => {
    if (!alive()) return;
    if (document.hidden) setTimeout(() => document.hidden && openFloat(true), 500); else back();
  });
  window.addEventListener("focus", () => setTimeout(() => document.hasFocus() && back(), 150));
  setInterval(() => inCall() && armAutoFloat(), 2000);
  document.addEventListener("keydown", (e) => {
    if (e.altKey && e.code === "KeyP" && inCall()) { e.preventDefault(); openFloat(); }
  }, true);

  setInterval(screenshot, 15000);

  setInterval(() => {
    hideInPip();
    const now = inCall();
    updatePanel(now);
    if (now && state.endedAt) state.endedAt = null; // rejoined from the same page
    if (now && !state.startedAt) state.startedAt = new Date().toISOString();
    if (now) {
      // Captions are NOT turned on: notes come from the audio. If you turn
      // captions on yourself, their speaker names are used as a bonus.
      readTitle();
      readParticipants();
      // captions are not used: notes come from voice only
    } else if (state.startedAt && !state.endedAt) {
      state.endedAt = new Date().toISOString();
      send(true);
      // You left the call: show the notes page (fills in when Claude is done).
      openNotes();
    }
  }, 1000);

  setInterval(() => send(false), 15000);
  window.addEventListener("pagehide", () => {
    if (state.startedAt && !state.endedAt) {
      state.endedAt = new Date().toISOString();
      send(true);
    }
  });
})();
