// Meet Notes to Claude: audio recorder (runs in the page's own JS world).
//
// Records a stereo file per minute: LEFT = your microphone, RIGHT = everyone
// else. Each minute is a standalone webm/opus file, handed to the extension's
// content script via window.postMessage.
//
// Works without reloading Meet: besides hooking new WebRTC connections, it
// picks up the remote audio from the <audio>/<video> elements Meet plays, and
// opens its own microphone stream (muted whenever your Meet mic is muted).
(() => {
  const VERSION = 9;
  if ((window.__meetNotesAudio || 0) >= VERSION) return;
  if (window.__meetNotesAudioStop) window.__meetNotesAudioStop(); // stop an older copy
  window.__meetNotesAudio = VERSION;

  const remoteTracks = new Set();
  const micTracks = new Set();
  const keep = new Map(); // remote track -> silent player
  const status = (window.__meetNotesStatus = { remote: 0, mic: 0, recording: false, sent: 0, ctx: "none" });

  // 0. Meet decodes voices itself (AudioWorklet) and plays them through Web Audio
  //    stream destinations; the plain WebRTC tracks stay silent. So note every
  //    stream destination the page creates. Kept on window so that an updated
  //    copy of this script can take over in the middle of a call.
  const tap = window.__meetNotesTap || (window.__meetNotesTap = { dests: new Set(), micCtx: new WeakSet(), own: new WeakSet() });
  const isMic = (t) => t && t.kind === "audio" && !/^(remote audio|MediaStreamAudio)/i.test(t.label);
  if (!tap.hooked && window.AudioContext) {
    tap.hooked = true;
    const noteDest = (n) => { if (!tap.own.has(n.context)) tap.dests.add(n); };
    const noteSrc = (n) => { if (n.mediaStream && n.mediaStream.getAudioTracks().some(isMic)) tap.micCtx.add(n.context); };
    const method = (proto, name, note) => {
      const orig = proto[name];
      if (orig) proto[name] = function (...args) { const n = orig.apply(this, args); try { note(n); } catch (_) {} return n; };
    };
    method(AudioContext.prototype, "createMediaStreamDestination", noteDest);
    method(AudioContext.prototype, "createMediaStreamSource", noteSrc);
    for (const [name, note] of [["MediaStreamAudioDestinationNode", noteDest], ["MediaStreamAudioSourceNode", noteSrc]]) {
      const C = window[name];
      if (C) window[name] = new Proxy(C, { construct(T, args, nt) { const n = Reflect.construct(T, args, nt); try { note(n); } catch (_) {} return n; } });
    }
  }

  // Know when you share your own screen, so the panel can hide from viewers.
  if (window.MediaDevices && MediaDevices.prototype.getDisplayMedia && !tap.share) {
    tap.share = new Set();
    const get = MediaDevices.prototype.getDisplayMedia;
    MediaDevices.prototype.getDisplayMedia = async function (...args) {
      const s = await get.apply(this, args);
      s.getVideoTracks().forEach((t) => tap.share.add(t));
      return s;
    };
  }

  // Our floating window replaces Meet's: ignore Meet's own request for the
  // browser's "you left the tab" signal (content.js registers ours).
  if (window.MediaSession && !tap.pip) {
    tap.pip = true;
    const set = MediaSession.prototype.setActionHandler;
    MediaSession.prototype.setActionHandler = function (type, fn) {
      if (type === "enterpictureinpicture") return undefined;
      return set.call(this, type, fn);
    };
  }

  // 1. Hook new peer connections (only matters when loaded before joining).
  const NativePC = window.__meetNotesNativePC || window.RTCPeerConnection;
  window.__meetNotesNativePC = NativePC;
  if (NativePC && !window.__meetNotesPCHooked) {
    window.__meetNotesPCHooked = true;
    window.RTCPeerConnection = function (...args) {
      const pc = new NativePC(...args);
      pc.addEventListener("track", (e) => {
        if (e.track && e.track.kind === "audio") window.dispatchEvent(new CustomEvent("__meetNotesTrack", { detail: e.track }));
      });
      return pc;
    };
    window.RTCPeerConnection.prototype = NativePC.prototype;
    Object.setPrototypeOf(window.RTCPeerConnection, NativePC);
  }
  const onTrack = (e) => addRemote(e.detail);
  window.addEventListener("__meetNotesTrack", onTrack);

  // Meet keeps calling these on its live connections. Noting the connection as it
  // goes past lets us join a call that was already running (no page refresh).
  const pcs = tap.pcs || (tap.pcs = new Set());
  const undo = [];
  const PC = NativePC && NativePC.prototype, RX = window.RTCRtpReceiver && RTCRtpReceiver.prototype;
  const spy = (proto, name, note) => {
    const orig = proto && proto[name];
    if (typeof orig !== "function") return;
    const wrapped = function (...args) { try { note(this); } catch (_) {} return orig.apply(this, args); };
    proto[name] = wrapped;
    undo.push(() => { if (proto[name] === wrapped) proto[name] = orig; });
  };
  const nativeReceivers = PC && PC.getReceivers;
  ["getStats", "getReceivers", "getSenders", "getTransceivers", "setRemoteDescription", "setLocalDescription", "createDataChannel", "addTransceiver", "addTrack"]
    .forEach((n) => spy(PC, n, (pc) => pcs.add(pc)));
  ["getStats", "getSynchronizationSources", "getContributingSources"]
    .forEach((n) => spy(RX, n, (r) => { if (r.track && r.track.kind === "audio") addRemote(r.track); }));
  function scanConnections() {
    pcs.forEach((pc) => {
      if (pc.connectionState === "closed") { pcs.delete(pc); return; }
      nativeReceivers.call(pc).forEach((r) => { if (r.track && r.track.kind === "audio") addRemote(r.track); });
    });
    status.pcs = pcs.size;
  }

  let ctx, left, right, raw, native, decoded, anD, anN, merger, dest, micGain, anL, anR;
  const lv = (an) => { if (!an) return 0; const b = new Float32Array(an.fftSize); an.getFloatTimeDomainData(b);
    let s = 0; for (const x of b) s += x * x; return Math.min(1, Math.sqrt(s / b.length) * 6); };
  const levelTimer = setInterval(() => {
    if (ctx) pickRoute();
    if (ctx) window.postMessage({ __meetNotesLevel: [lv(anL), lv(anR)] }, "*");
  }, 120);
  // Meet plays voices either plainly or through its own decoder, and can change over in the
  // middle of a call. Take the decoder while it has sound, so no voice is recorded twice,
  // and go back to the plain route once only that one has had sound for half a second.
  let alone = 0;
  function pickRoute() {
    if (lv(anD) > 0.01) { alone = 0; native.gain.value = 0; }
    else if (!native.gain.value && lv(anN) > 0.01) {
      alone = alone || Date.now();
      if (Date.now() - alone > 500) native.gain.value = 1;
    }
  }
  function graph() {
    if (ctx) return;
    ctx = new AudioContext({ sampleRate: 48000 });
    tap.own.add(ctx);
    merger = ctx.createChannelMerger(2);
    left = ctx.createGain();
    right = ctx.createGain();
    raw = ctx.createGain(); native = ctx.createGain(); decoded = ctx.createGain(); // plain WebRTC / decoded by Meet
    raw.connect(native); native.connect(right); decoded.connect(right);
    anD = ctx.createAnalyser(); anD.fftSize = 512; decoded.connect(anD);
    anN = ctx.createAnalyser(); anN.fftSize = 512; raw.connect(anN);
    left.connect(merger, 0, 0);
    right.connect(merger, 0, 1);
    anL = ctx.createAnalyser(); anR = ctx.createAnalyser();
    anL.fftSize = anR.fftSize = 512;
    left.connect(anL); right.connect(anR);
    dest = ctx.createMediaStreamDestination();
    dest.channelCount = 2;
    merger.connect(dest);
  }
  function plug(track, into) {
    graph();
    const src = ctx.createMediaStreamSource(new MediaStream([track]));
    const mono = ctx.createChannelMerger(1);
    src.connect(mono);
    mono.connect(into);
    track.addEventListener("ended", () => { try { src.disconnect(); } catch (_) {} });
  }
  function addRemote(t) {
    if (!t || t.readyState === "ended" || remoteTracks.has(t) || micTracks.has(t)) return;
    graph(); // must exist before `raw` is read
    try { plug(t, raw); } catch (e) { status.error = String(e); return; } // retried by the next scan
    // Chrome only decodes a remote track for Web Audio while an element plays it.
    const el = new Audio(); el.muted = true; el.srcObject = new MediaStream([t]); el.play().catch(() => {});
    keep.set(t, el);
    remoteTracks.add(t); status.remote = remoteTracks.size;
    t.addEventListener("ended", () => { remoteTracks.delete(t); keep.delete(t); status.remote = remoteTracks.size; });
  }

  // Meet's decoded voices. Anything that carries your own microphone is refused:
  // it is recorded separately, and only while you are unmuted.
  const nativeSenders = PC && PC.getSenders;
  const taps = new Map(); // destination node -> source in our graph
  function scanDecoded() {
    const sent = new Set();
    pcs.forEach((pc) => { try { nativeSenders.call(pc).forEach((s) => s.track && sent.add(s.track.id)); } catch (_) {} });
    tap.dests.forEach((d) => {
      const t = d.stream.getAudioTracks()[0];
      const bad = !t || t.readyState === "ended" || d.context.state === "closed" || tap.micCtx.has(d.context) || sent.has(t.id);
      if (bad) {
        if (taps.has(d)) { taps.get(d).disconnect(); taps.delete(d); }
        if (!t || t.readyState === "ended" || d.context.state === "closed") tap.dests.delete(d);
      } else if (!taps.has(d)) {
        graph();
        const src = ctx.createMediaStreamSource(new MediaStream([t])), mono = ctx.createChannelMerger(1);
        src.connect(mono); mono.connect(decoded);
        taps.set(d, src);
      }
    });
    status.decoded = taps.size;
  }

  // 2. Remote audio already playing in the page.
  function scanMedia() {
    document.querySelectorAll("audio, video").forEach((el) => {
      const s = el.srcObject;
      if (s && s.getAudioTracks) s.getAudioTracks().forEach(addRemote);
    });
  }

  // 3. Your microphone: our own stream (permission is already granted to Meet),
  //    silenced while Meet's mic button says you are muted.
  let micStarting = false;
  async function ensureMic() {
    if (micTracks.size || micStarting) return;
    micStarting = true;
    try {
      const s = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      graph();
      micGain = ctx.createGain();
      micGain.connect(left);
      s.getAudioTracks().forEach((t) => { micTracks.add(t); plug(t, micGain); });
      status.mic = micTracks.size;
    } catch (e) { status.micError = String(e); }
    micStarting = false;
  }
  let muted = false; // stays as last seen while the button is not on the page
  const micMuted = () => {
    if (document.querySelector('[aria-label^="Turn on microphone" i], [aria-label*="マイクをオンにする"]')) muted = true;
    else if (document.querySelector('[aria-label^="Turn off microphone" i], [aria-label*="マイクをオフにする"]')) muted = false;
    return muted;
  };

  // 4. While in a call, record one standalone file per minute.
  let joined = false; // Meet's buttons can disappear in full screen while the call goes on
  const inCall = () => (joined = !!document.querySelector('[aria-label*="Leave call" i], [aria-label*="通話から退出"]')
    || (joined && !!(document.fullscreenElement || document.querySelector("[data-participant-id]"))));
  let paused = false;
  let rec = null, recStart = null;

  function startSegment() {
    if (!dest || rec) return;
    if (ctx.state === "suspended") ctx.resume();
    const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "audio/webm";
    const r = new MediaRecorder(dest.stream, { mimeType: mime, audioBitsPerSecond: 64000 });
    const chunks = [];
    const started = new Date().toISOString();
    const n = Math.floor(Date.now() / 1000); // unique across rejoins
    r.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    const post = async (partial) => {
      const blob = new Blob(chunks, { type: mime });
      if (blob.size < 2000) return; // nothing recorded
      const buf = await blob.arrayBuffer();
      if (partial && done) return; // the complete minute already went out
      window.postMessage({ __meetNotesAudio: true, v: VERSION, seq: n, partial, startedAt: started, endedAt: new Date().toISOString(), buf }, "*", [buf]);
      if (!partial) status.sent++;
    };
    let done = false;
    // Checkpoint every 3 s: feeds the subtitles, and closing the tab loses 3 s at most.
    const cp = setInterval(() => post(true), 3000);
    r.onstop = () => { done = true; clearInterval(cp); post(false); };
    r.start(1000);
    rec = r;
    recStart = Date.now();
  }
  function stopSegment() { if (rec) { const r = rec; rec = null; try { r.stop(); } catch (_) {} } }

  // Browsers keep an AudioContext paused until you click or type in the page.
  const wake = () => ctx && ctx.state === "suspended" && ctx.resume();
  document.addEventListener("pointerdown", wake, true);
  document.addEventListener("keydown", wake, true);

  const timer = setInterval(() => {
    const call = inCall();
    if (call) {
      try { scanConnections(); scanMedia(); scanDecoded(); } catch (e) { status.error = String(e); }
      ensureMic();
    }
    if (micGain) micGain.gain.value = micMuted() ? 0 : 1;
    status.ctx = ctx ? ctx.state : "none";
    if (call && dest && !paused) {
      if (!rec) startSegment();
      else if (Date.now() - recStart >= 60000) { stopSegment(); startSegment(); }
    } else if (rec) {
      stopSegment();
    }
    status.recording = !!rec;
    status.paused = paused;
    status.sharing = [...(tap.share || [])].some((t) => t.readyState === "live");
    window.postMessage({ __meetNotesStatus: true, status: { ...status } }, "*");
  }, 1000);
  window.addEventListener("message", (e) => {
    if (e.source === window && e.data && e.data.__meetNotesPause !== undefined) {
      paused = !!e.data.__meetNotesPause;
      if (paused) stopSegment();
    }
  });
  window.addEventListener("pagehide", stopSegment);

  window.__meetNotesAudioStop = () => {
    clearInterval(timer); clearInterval(levelTimer);
    undo.forEach((f) => f());
    keep.forEach((el) => { el.srcObject = null; });
    stopSegment();
    window.removeEventListener("__meetNotesTrack", onTrack);
    micTracks.forEach((t) => t.stop());
    try { ctx && ctx.close(); } catch (_) {}
  };
})();
