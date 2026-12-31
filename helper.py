#!/usr/bin/env python3
"""Local helper for the "Meet Notes to Claude" browser extension.

Listens on 127.0.0.1:47823.
  POST /meeting  meeting state from Meet (attendees, start/end, captions if any)
  POST /audio    one recorded minute (base64 webm/opus, stereo: L = you, R = others)

Audio minutes are transcribed locally with whisper.cpp in the language spoken.
When the meeting ends and all audio is transcribed, `claude -p` writes the notes
in English: summary, action items, and a full English transcript. Original-language
lines stay at the bottom. Output: ~/.claude/meetings/<YYYY-MM-DD>_<HHMM>_<meet-code>.md
"""
import base64
import array
import json
import math
import os
import queue
import re
import shutil
import subprocess
import threading
import sys
import time
import urllib.error
import wave
import urllib.request
import uuid
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import viewer  # noqa: E402

WINDOWS = os.name == "nt"
if WINDOWS and not sys.flags.utf8_mode:
    sys.exit("Start this with: python -X utf8 helper.py")  # else Japanese text is saved broken

PORT = 47823
WAIT = 25
HOME = os.path.expanduser("~")
OUT = f"{HOME}/.claude/meetings"
BASE = f"{HOME}/.local/share/meet-notes"
STATE = f"{BASE}/state"
AUDIO = f"{BASE}/audio"
try:
    with open(f"{BASE}/model.txt") as _f:  # written by install.py --model
        MODEL = f"{BASE}/models/ggml-{_f.read().strip()}.bin"
except OSError:
    MODEL = f"{BASE}/models/ggml-large-v3-q5_0.bin"
os.environ["PATH"] = os.pathsep.join([f"{BASE}/whisper", "/opt/homebrew/bin", "/usr/local/bin", f"{HOME}/.local/bin",
                                      os.environ.get("PATH", "/usr/bin:/bin")])
CLAUDE = shutil.which("claude") or "claude"
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
WHISPER_SERVER = shutil.which("whisper-server") or "whisper-server"
ASR_PORT = 47824
ASR_TIMEOUT = 180 if sys.platform == "darwin" else 900  # without a GPU a long sentence takes minutes
try:
    with open(f"{BASE}/name.txt") as _f:  # your name exactly as Meet shows it
        NAME = _f.read().strip() or "Me"
except OSError:
    NAME = "Me"
SHORT = NAME.split()[0]
ME = f"{SHORT} (you)"
for d in (OUT, STATE, AUDIO):
    os.makedirs(d, exist_ok=True)

lock = threading.RLock()
jobs = queue.Queue()
# Whisper often "hears" these on silence; drop them.
HALLUCINATIONS = re.compile(
    r"^(ご視聴ありがとうございました。?|ありがとうございました。?|チャンネル登録.*|Thank you\.?|(Thank you|Thanks) (so much )?for watching[.!]?|you|\[.*\]|\(.*\)|\*.*\*|♪+|…+|\.+)$"
)


# Whisper learned from online videos, so on noise it also makes up their endings and
# subtitle credits. Sentences like these are removed wherever they appear.
VIDEO_PHRASES = re.compile(
    r"(thank(s| you)( (so|very) much)? for (watching|viewing)|(like and )?subscribe (to|and|for)\b.*\b(channel|bell|videos?)|"
    r"(please|don't forget to|like and) subscribe\W*$|see you (in the )?next (video|time)\W*$|subtitles? by |teksting av |terima kasih telah menonton|amara\.org|"
    r"ご視聴(いただき)?(、)?(誠に)?ありがとう|チャンネル登録|高評価.*お願い|次(回)?の動画で|字幕.*(作成|提供|視聴)|"
    r"[\u0400-\u04ff]{3,}|^(muchas )?gracias\W*$|^obrigad[oa]\W*$|^tchau\W*$)", re.I)


def no_video_phrases(text):
    parts = re.findall(r"[^.!?。！？]+(?:[.!?。！？]+|$)\s*", text)
    kept = [p for p in parts if not VIDEO_PHRASES.search(p.strip())]
    return text if len(kept) == len(parts) else "".join(kept).strip()


def log(msg):
    with open(f"{BASE}/helper.log", "a") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def parse(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone() if iso else None


def load(k):
    p = f"{STATE}/{k}.json"
    with lock:  # Windows cannot replace a file while somebody reads it
        if os.path.exists(p):
            with open(p) as f:
                return json.load(f)
    return {"meeting": {}, "audio_lines": [], "pending": 0, "final": False, "summarized": False}


def save(k, st):
    p = f"{STATE}/{k}.json"
    with open(p + ".tmp", "w") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(p + ".tmp", p)


def find_key(code, started):
    """Reuse the meeting with this code that started within 3 hours, else a new one."""
    s = parse(started) or datetime.now().astimezone()
    for name in sorted(os.listdir(STATE), reverse=True):
        if name.endswith(f"_{code}.json"):
            t = datetime.strptime(name[:15], "%Y-%m-%d_%H%M").astimezone()
            if abs((s - t).total_seconds()) < 3 * 3600:
                return name[:-5]
    return f"{s:%Y-%m-%d_%H%M}_{code}"


def caption_speaker_at(m, when):
    """Whoever had a Meet caption line closest before `when` (labels 'Others')."""
    best = None
    for ln in m.get("lines") or []:
        t = parse(ln.get("t"))
        if t and t <= when + timedelta(seconds=3) and ln.get("speaker") not in (None, NAME, "You"):
            best = ln["speaker"]
    return best


def talker(talk, t0, t1):
    """The person whose sound icon in Meet moved the longest between t0 and t1."""
    a, b, total = t0.timestamp() * 1000, t1.timestamp() * 1000, {}
    for x in talk or []:
        both = min(b, x["b"] + 300) - max(a, x["a"] - 300)
        if both > 0 and x["n"] not in (NAME, "You"):
            total[x["n"]] = total.get(x["n"], 0) + both
    if total:
        return max(total, key=total.get)
    # Meet's icon can start late or stop early: take the nearest person within 1.5 s
    near = [(max(x["a"] - b, a - x["b"]), x["n"]) for x in talk or [] if x["n"] not in (NAME, "You")]
    return min(near)[1] if near and min(near)[0] <= 1500 else None


def add_quiet(said, dur, t0, talk):
    """Add the moments where Meet shows somebody speaking but the sound is so faint
    that it was taken for silence, or a person with a weak microphone would vanish."""
    base, out = t0.timestamp(), [list(u) for u in said]
    for x in sorted((x for x in talk or [] if x["n"] not in (NAME, "You")), key=lambda x: x["a"]):
        a, b = max(0.0, x["a"] / 1000 - base - 0.4), min(dur, x["b"] / 1000 - base + 0.4)
        if b - a >= 1.6 and all(b <= u[0] + 0.8 or a >= u[1] - 0.8 for u in out):
            while b - a > 14:
                out.append([a, a + 14])
                a += 14
            out.append([a, b])
    return sorted(out)


def by_person(said, t0, talk):
    """Cut a stretch of speech where Meet shows that someone else took over."""
    base, out = t0.timestamp(), []
    spans = [(x["n"], x["a"] / 1000 - base, x["b"] / 1000 - base) for x in talk or [] if x["n"] not in (NAME, "You")]
    for a, b in said:
        runs, t = [], a
        while t < b:
            now = [s for s in spans if s[1] <= t <= s[2]]
            who = max(now, key=lambda s: s[1])[0] if now else (runs[-1][0] if runs else None)
            if runs and (runs[-1][0] in (who, None)):
                runs[-1][0] = who
            else:
                runs.append([who, t])
            t += 0.2
        cuts = [a]
        for _, start in runs[1:]:
            if start - cuts[-1] >= 1 and b - start >= 1:
                cuts.append(start)
        out += [[x, y] for x, y in zip(cuts, cuts[1:] + [b])]
    return out


def render(k, st):
    m = st["meeting"]
    start, end = parse(m.get("startedAt")), parse(m.get("endedAt"))
    title = m.get("title") or m.get("code") or k
    out = [f"# {title}", ""]
    if start:
        out.append(f"- **Date:** {start:%a %d %b %Y}")
        out.append(f"- **Time:** {start:%H:%M} – {end:%H:%M}" if end else f"- **Started:** {start:%H:%M} (still running)")
    if start and end:
        mins = round((end - start).total_seconds() / 60)
        out.append(f"- **Duration:** {mins // 60}h {mins % 60}m")
    out.append(f"- **Link:** {m.get('url', '')}")
    out.append(f"- **People:** {', '.join(m.get('participants') or []) or 'unknown'}")
    out.append(f"- **Transcript lines:** {len(st['audio_lines'])}"
               + (f" ({st['pending']} minute(s) still transcribing)" if st.get("pending") else ""))
    if not st.get("english"):
        out.append("- **Status:** English notes are written when the meeting ends.")
    out.append("")
    if st.get("english"):
        # The page shows English only; this file also keeps the Japanese under each line.
        notes, mark, script = st["english"].strip().partition("## Transcript")
        if mark:
            head, _, script = script.partition("\n")
            said = [(f"{parse(x['t']):%H:%M:%S}", x["text"]) for x in sorted(st["audio_lines"], key=lambda x: x["t"])]
            script = f"{mark} (English, with the original Japanese)\n\n{viewer.with_original(script, said)}"
        out += [notes + script, ""]
    if st.get("shots"):
        out += ["## Screenshots of the shared screen", ""]
        for sh in st["shots"]:
            out.append(f"- `{parse(sh['t']):%H:%M:%S}` ![]({sh['file']})")
        out.append("")
    out += ["## Original transcript (as spoken, from audio)", ""]
    for ln in sorted(st["audio_lines"], key=lambda x: x["t"]):
        out.append(f"- `{parse(ln['t']):%H:%M:%S}` **{ln['speaker']}:** {ln['text']}")
    if m.get("lines"):
        out += ["", "## Meet live captions (only if captions were on)", ""]
        for ln in m["lines"]:
            out.append(f"- `{parse(ln.get('t')):%H:%M:%S}` **{ln.get('speaker', '?')}:** {ln.get('text', '')}")
    with open(f"{OUT}/{k}.md", "w") as f:
        f.write(with_names("\n".join(out)) + "\n")


def kill_whisper(why):
    log(f"whisper-server {why}, restarting it")
    if WINDOWS:
        subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process -Filter "
                        f"\"Name='whisper-server.exe' AND CommandLine LIKE '%--port {ASR_PORT}%'\" | "
                        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"])
    else:
        subprocess.run(["pkill", "-9", "-f", f"whisper-server.*--port {ASR_PORT}"])


def start_whisper():
    """Keep the speech model loaded in its own local process. Starts it again when it
    has stopped, and also when it is running but no longer answers."""
    silent, begun, proc = 0, 0.0, None
    while True:
        time.sleep(3)
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{ASR_PORT}/", timeout=5).close()
            silent = 0
            continue
        except urllib.error.HTTPError:
            silent = 0
            continue
        except urllib.error.URLError as e:
            refused = isinstance(e.reason, ConnectionRefusedError)
        except Exception:
            refused = False
        if not refused:
            silent += 1
            if silent < 3:
                continue
            kill_whisper("is frozen")
        elif time.time() - begun < 90 and proc and proc.poll() is None:
            continue  # still loading the model
        silent, begun = 0, time.time()
        try:
            with open(f"{BASE}/whisper.log", "w") as f:
                proc = subprocess.Popen([WHISPER_SERVER, "-m", MODEL, "--host", "127.0.0.1", "--port", str(ASR_PORT),
                                         "-l", "auto", "-t", str(max(4, (os.cpu_count() or 4) // 2))], stdout=f, stderr=f)
            log("whisper-server started")
        except OSError as e:
            proc = None
            log(f"whisper-server cannot start: {e}")
            time.sleep(30)


CJK = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
NEPALI = re.compile(r"[\u0900-\u097f]")


def hints(lang=None):
    """Names and work words from words.txt: Whisper recognises them better. A hint pulls
    the answer into its own script, so Nepali speech gets only the Nepali lines, English
    only the English ones and Japanese those two without Nepali. No language: all lines."""
    fits = {None: lambda ln: True, "ne": NEPALI.search, "ja": lambda ln: not NEPALI.search(ln),
            "en": lambda ln: not NEPALI.search(ln) and not CJK.search(ln)}[lang]
    try:
        with open(f"{BASE}/words.txt") as f:
            return " ".join(ln.strip() for ln in f if ln.strip() and fits(ln))
    except OSError:
        return ""


def fix_words(text):
    """Correct known mishearings listed in fixes.txt (heard = correct)."""
    try:
        with open(f"{BASE}/fixes.txt") as f:
            pairs = [ln.split("=", 1) for ln in f if "=" in ln and not ln.startswith("#")]
    except OSError:
        return text
    for wrong, right in pairs:
        wrong, right = wrong.strip(), right.strip()
        if wrong and right:
            edge = "" if CJK.search(wrong) else r"\b"
            text = re.sub(edge + re.escape(wrong) + edge, lambda m: right, text, flags=re.I)
    return text


def english_names():
    """names.txt: name in Meet = English name."""
    try:
        with open(f"{BASE}/names.txt") as f:
            pairs = [[x.strip() for x in ln.split("=", 1)] for ln in f if "=" in ln and not ln.startswith("#")]
    except OSError:
        return {}
    return {a: b for a, b in pairs if a and b}


def with_names(text):
    """山田太郎 becomes 山田太郎 (Yamada), unless the English name already follows."""
    for a, b in sorted(english_names().items(), key=lambda x: -len(x[0])):
        words = "|".join(map(re.escape, b.split()))  # "Yamada (山田太郎)" is turned round, not doubled
        text = re.sub(rf"(?:\b(?:{words})\b\s*)+[(（]{re.escape(a)}[)）]", lambda m: f"{a} ({b})", text)
        text = re.sub(re.escape(a) + r"(?!\s*[(（])", lambda m: f"{a} ({b})", text)
    return text


def clean(text):
    """Drop what Whisper makes up on noise: the hint list itself, or one word in a loop."""
    text = no_video_phrases(text)
    parts = [p.strip() for p in re.split(r"[,、。.!?！？]+", text) if p.strip()]
    known = hints()
    if len(parts) >= 2 and all(p in known for p in parts):
        return ""
    if len(parts) >= 3 and len(set(parts)) == 1:
        return ""
    return "" if len(text) > 12 and text in known else text


def ask_whisper(wav, lang, english, seconds=30, prompt="", detect=False):
    """detect: also say which language it sounds like, which takes about 1.5 s more."""
    b = uuid.uuid4().hex
    fields = {"response_format": "verbose_json", "temperature": "0", "language": lang, "prompt": prompt, "translate": "true" if english else "false",
              "no_language_probabilities": "false" if detect else "true"}
    if seconds < 14:  # Whisper always looks at 30 s; looking only as far as the sound goes is 2 to 3 times faster
        fields["audio_ctx"] = str(max(512, int(seconds * 50) + 100))
    body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode() for n, v in fields.items())
    with open(wav, "rb") as f:
        body += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n\r\n'.encode() + f.read()
    body += f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(f"http://127.0.0.1:{ASR_PORT}/inference", body, {"Content-Type": f"multipart/form-data; boundary={b}"})
    for attempt in range(20):
        try:
            with urllib.request.urlopen(req, timeout=ASR_TIMEOUT) as r:
                r = json.load(r)
                # Whisper can say it all again after the sound is over: no speech starts there.
                r["segments"] = [s for i, s in enumerate(r.get("segments") or []) if not i or s.get("start", 0) < seconds - 0.45]
                return r
        except urllib.error.HTTPError:
            raise
        except TimeoutError:
            kill_whisper("took too long")
            raise
        except (urllib.error.URLError, ConnectionError):  # restarting, or still loading the model
            time.sleep(3)
    raise RuntimeError("whisper-server does not answer")


def utterances(wav):
    """Stretches of speech as [start, end] in seconds, split at pauses. Each one gets
    its own language, so English right after Japanese is not forced into Japanese."""
    dur = max(0.0, (os.path.getsize(wav) - 44) / 32000)
    err = subprocess.run([FFMPEG, "-hide_banner", "-i", wav, "-af", "silencedetect=noise=-42dB:d=0.6", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    out, a = [], 0.0
    for kind, t in re.findall(r"silence_(start|end): (-?[\d.]+)", err):
        t = max(0.0, float(t))
        if kind == "end":
            a = t
        elif a is not None:
            out.append([a, t])
            a = None
    if a is not None:
        out.append([a, dur])
    joined = []
    for a, b in out:
        if b - a < 0.15:
            continue
        if joined and a - joined[-1][1] < 0.9 and b - joined[-1][0] < 14:
            joined[-1][1] = b
        else:
            joined.append([a, b])
    return [u for u in joined if u[1] - u[0] >= 0.45], dur


def repeats_at(parts):
    """Which phrase says an earlier one again, or None. Whisper does that when the
    language changes without a pause: it repeats itself instead of hearing the rest."""
    seen = set()
    for i, s in enumerate(parts):
        text = re.sub(r"\W", "", s["text"]).lower()
        if len(text) >= 8 and text in seen:
            return i
        seen.add(text)
    return None


def all_katakana(r):
    """Real Japanese sentences are full of hiragana; "グッドモーニング" is somebody speaking English."""
    text = "".join(s["text"] for s in r.get("segments") or [])
    return len(re.findall(r"[\u30a1-\u30fa]", text)) >= 5 and len(re.findall(r"[\u3041-\u3096\u4e00-\u9fff]", text)) < len(text) * 0.15


heard_last = {"lang": "ja"}  # language of the latest clear sentence
STOCK = re.compile(r"^((thank you|thanks|bye|gracias|you)\W*)+$", re.I)


def loudness(wav):
    """Average level in dB. Voices in Meet are around -20, room noise is below -45."""
    with wave.open(wav) as f:
        x = array.array("h", f.readframes(f.getnframes()))
    return 10 * math.log10(max(1e-10, sum(v * v for v in x) / max(1, len(x)) / 32768 ** 2))


def made_up(r, seen):
    """Is this a line Whisper invented on noise? Its "no speech" score is 0.45 to 0.9 then,
    but some real sentences score that high too. So the score only removes short lines:
    any short one when nobody was seen speaking, else just the usual inventions."""
    parts = r.get("segments") or []
    if max([s.get("no_speech_prob", 0) for s in parts] or [0]) <= 0.45:
        return False
    text = " ".join(s["text"].strip() for s in parts)
    short = len(CJK.findall(text)) <= 10 and len(re.findall(r"[A-Za-z']+", text)) <= 5
    return bool(STOCK.match(text)) or (short and not seen)


def hear(wav, a, b, live=False, done=True, seen=None, others=False, parts=False):
    """Text of one utterance: as spoken (Japanese or English), or in English for the
    live words. An unfinished live sentence gets a quick pass without language detection.
    seen: did Meet show somebody speaking at this moment? None when not known."""
    part, rest = f"{wav[:-4]}.part.wav", None
    subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, a - 0.2):.2f}", "-t", f"{b - a + 0.4:.2f}",
                    "-i", wav, part], check=True, timeout=20)
    if others and not seen and loudness(part) < (-50 if seen is None else -45):
        os.remove(part)  # too faint to be a voice, and Meet shows nobody speaking
        return ""
    while not live and live_busy.is_set():  # people are waiting for the live words
        time.sleep(0.2)
    def ask(lang, detect=False):
        prompt = ""
        if b - a >= 2.5 or (seen and b - a >= 0.8):  # on short noise hints do harm
            prompt = hints(lang if not live else "en") if not (live and lang == "ne") else ""
        return ask_whisper(part, lang, live, b - a + 0.4, prompt, detect)
    # People mostly go on in the language of the sentence before: try that one and look
    # at the same time what it really is. Only a change of language needs a second pass.
    lang = heard_last["lang"]
    r = ask(lang, detect=done)
    p = r.get("language_probabilities")
    if p and not made_up(r, seen):
        # Whisper knows Japanese and English, but seldom recognises Nepali: it guesses Hindi,
        # Persian, Korean and more, none of them surely. So whatever is neither is Nepali.
        ja, en = p.get("ja", 0), p.get("en", 0)
        if ja > 0.05:  # short Japanese sentences can sound a little Korean or Chinese
            ja += p.get("ko", 0) + p.get("zh", 0) + p.get("yue", 0)
        score = {"ja": ja, "en": en, "ne": 1 - ja - en}
        best = max(score, key=score.get)
        if best != lang:
            lang = best
            r = ask(lang)
        # English with a strong Japanese accent is taken for Japanese and written in katakana.
        if lang == "ja" and not live and all_katakana(r):
            lang = "en"
            r = ask(lang)
        if b - a >= 2.5 and score[lang] > 0.6:
            heard_last["lang"] = lang
    if made_up(r, seen):
        os.remove(part)
        return ""
    if live and CJK.search(" ".join(s["text"] for s in r.get("segments") or [])):  # not translated: ask again, plainly
        r = ask_whisper(part, "ne" if lang == "ne" else "ja", True, b - a + 0.4)
    os.remove(part)
    i = repeats_at(r.get("segments") or [])
    if i:  # keep what came before and hear the rest by itself, in its own language
        cut = max(0.0, a - 0.2) + r["segments"][i].get("start", 0)
        r["segments"] = r["segments"][:i]
        if cut - a >= 1 and b - cut >= 1:
            rest = hear(wav, cut, b, live, done, seen, others, parts)
    good = [s["text"].strip() for s in r.get("segments") or []
            if not (s.get("no_speech_prob", 0) > 0.6 and s.get("avg_logprob", 0) < -0.8)]
    if parts:  # each phrase with its own time, so names can be added without cutting the sound
        said = [(a - min(a, 0.2) + s.get("start", 0), a - min(a, 0.2) + s.get("end", b - a), s["text"].strip()) for s in r.get("segments") or []
                if not (s.get("no_speech_prob", 0) > 0.6 and s.get("avg_logprob", 0) < -0.8)]
        whole = clean(" ".join(t for _, _, t in said if t and not HALLUCINATIONS.match(t)))
        said = [(x, max(x, y), fix_words(no_video_phrases(t))) for x, y, t in said if t and not HALLUCINATIONS.match(t)] if whole else []
        return [p for p in said if p[2]] + (rest or [])
    text = fix_words(clean(" ".join(t for t in good if t and not HALLUCINATIONS.match(t))))
    return f"{'' if live and CJK.search(text) else text} {rest or ''}".strip()


def transcribe_channel(wav, t0=None, talk=None):
    """Everything said in this recording -> list of (start_seconds, end_seconds, text).
    Whisper hears whole stretches of speech, because short cuts lose the context and
    come out wrong; the phrases are then split where Meet shows another speaker."""
    res = []
    at = lambda s: t0 + timedelta(seconds=s)
    said, dur = utterances(wav)
    for a, b in add_quiet(said, dur, t0, talk) if talk else said:
        seen = bool(talker(talk, at(a), at(b))) if talk else None
        last = None
        for x, y, text in hear(wav, a, b, seen=seen, others=talk is not None, parts=True) or []:
            who = "me" if talk is None else talker(talk, at(x), at(y))
            if last is not None and who == last:
                res[-1] = (res[-1][0], y, f"{res[-1][2]} {text}")
            else:
                res.append((x, y, text))
            last = who  # None, a name not known, keeps phrases apart
    return res


def worker():
    while True:
        k, path, started = jobs.get()
        ok, new = False, []
        with lock:
            heard = load(k).get("talk", {}).get(path)
        try:
            base = path[:-5]
            for ch, who in ((0, ME), (1, "Others")):
                wav = f"{base}.ch{ch}.wav"
                subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", path,
                                "-af", f"pan=mono|c0=c{ch}", "-ar", "16000", wav], check=True)
                new += [(who, off, end, text) for off, end, text in transcribe_channel(wav, parse(started), heard if ch else None)]
                for f in (wav, wav[:-4] + ".json"):
                    if os.path.exists(f):
                        os.remove(f)
            ok = True
        except Exception as e:
            log(f"transcribe {path}: {e}")
        with lock:
            st = load(k)
            talk = st.setdefault("talk", {}).get(path)
            for who, off, end, text in new if ok else []:
                t = parse(started) + timedelta(seconds=off)
                person = talker(talk, t, parse(started) + timedelta(seconds=end)) if who == "Others" else None
                name = caption_speaker_at(st["meeting"], t) if who == "Others" else None
                st["audio_lines"].append({"t": t.isoformat(), "speaker": person or (f"Others ({name}?)" if name else who), "text": text})
            st.setdefault("todo", {}).pop(path, None)
            if ok:
                st["talk"].pop(path, None)
            if not ok:  # audio stays on disk; heal() tries it again
                st.setdefault("failed", {})[path] = started
            st["pending"] = len(st["todo"])
            save(k, st)
            render(k, st)
            maybe_finish(k, st)
        jobs.task_done()


live_wanted = {}  # meeting code -> last time a floating window asked for live text
live_lines = {}   # meeting -> newest preview lines (memory only, never saved)
live_lag = {}     # meeting -> seconds from speech checkpoint to text
live_busy = threading.Event()
live_done = {}    # finished sentences of the minute being recorded
live_jobs = queue.Queue(maxsize=1)


def live_worker():
    """Live words in English, only while someone is looking at them."""
    while True:
        live_busy.clear()
        k, path, started, ended, talk = live_jobs.get()
        live_busy.set()
        try:
            t0, t1 = parse(started), parse(ended)
            for key in [x for x in live_done if x[0] != path]:
                del live_done[key]
            before = live_lines.get(k, {}).get("lines", [])
            keep = [x for x in before if parse(x["t"]) < t0]
            got = []

            def show(lines):  # called after every sentence, so nobody waits for the last one
                lines = [x for x in lines if parse(x["t"]) > t1 - timedelta(seconds=90)]
                live_lines[k] = {"at": time.time(), "lines": sorted(lines, key=lambda x: parse(x["t"]))}

            for ch, who in ((0, ME), (1, "Others")):
                wav = f"{BASE}/live.ch{ch}.wav"
                # the piece is still being recorded, so "ended too early" is normal: do not log it
                subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "fatal", "-i", path,
                                "-af", f"pan=mono|c0=c{ch}", "-ar", "16000", wav], check=True, timeout=20)
                said, dur = utterances(wav)
                if ch:
                    said = by_person(add_quiet(said, dur, t0, talk), t0, talk)
                for a, b in said:
                    if b < dur - 40:
                        continue
                    key = (path, ch, round(a, 1))
                    line = live_done.get(key)
                    if line is None:
                        finished = dur - b > 1
                        at, to = t0 + timedelta(seconds=a), t0 + timedelta(seconds=b)
                        person = talker(talk, at, to) if ch else None
                        text = hear(wav, a, b, live=True, done=finished, seen=bool(person) if ch and talk is not None else None, others=bool(ch))
                        line = {"t": at.isoformat(), "speaker": person or who, "text": text}
                        if finished:  # no need to hear it again
                            live_done[key] = line
                    if line["text"]:
                        got.append(line)
                        show(keep + got + [x for x in before if parse(x["t"]) > max(parse(y["t"]) for y in got)])
            show(keep + got)
            live_lag[k] = round(time.time() - t1.timestamp(), 1)
        except Exception as e:
            log(f"live {path}: {e}")


def live_preview(code, k, path, body):
    if time.time() - live_wanted.get(code, 0) < 15 and jobs.qsize() < 3:
        try:
            live_jobs.get_nowait()  # still waiting its turn: the newer recording holds the same sound and more
        except queue.Empty:
            pass
        try:
            live_jobs.put_nowait((k, path, body.get("startedAt"), body.get("endedAt"), body.get("talk")))
        except queue.Full:
            pass  # another request was quicker


def enqueue(k, st, path, started):
    """Call with the lock held. The queue is saved on disk, so restarts lose nothing."""
    st.setdefault("partial", {}).pop(path, None)
    st.setdefault("todo", {})[path] = started
    st["pending"] = len(st["todo"])
    save(k, st)
    jobs.put((k, path, started))


def maybe_finish(k, st):
    if st.get("final") and not st.get("pending") and not st.get("summarized"):
        st["summarized"] = True
        save(k, st)
        threading.Thread(target=english_notes, args=(k,), daemon=True).start()


def shots_note(k, st):
    shots = st.get("shots") or []
    if not shots:
        return ""
    step = max(1, len(shots) // 20)
    pick = shots[::step][:20]
    files = "\n".join(f"- [{parse(s['t']):%H:%M:%S}] {OUT}/{s['file']}" for s in pick)
    return ("Screenshots of the screen that was shared (use the Read tool to look at them; use what "
            "they show, e.g. slide titles, tables, tickets, to make the notes more accurate, and "
            "mention the relevant screenshot time in Key points when useful):\n" + files + "\n\n")


notes_failed = {}  # meeting -> times writing the notes failed


def english_notes(k):
    time.sleep(WAIT)  # the last audio minute arrives just after you leave
    with lock:  # minutes cut short by closing the tab
        st = load(k)
        for p, t in list(st.get("partial", {}).items()):
            if os.path.exists(p):
                enqueue(k, st, p, t)
    while load(k).get("pending"):
        time.sleep(10)
    st = load(k)
    if not st.get("final"):  # you rejoined; notes are written after the real end
        return
    lines = sorted(st["audio_lines"], key=lambda x: x["t"])
    transcript = "\n".join(f"[{parse(l['t']):%H:%M:%S}] {l['speaker']}: {l['text']}" for l in lines)
    if not transcript:
        transcript = "\n".join(f"{l.get('speaker')}: {l.get('text')}" for l in st["meeting"].get("lines") or [])
    if len(transcript) < 50:
        return
    people = ", ".join(st["meeting"].get("participants") or [])
    prompt = (
        "Below is a transcript of a Google Meet call, made from the call audio with Whisper in the "
        "language spoken (Japanese, Nepali, English or mixed). "
        f"'{ME}' is {SHORT}'s own microphone; the other names come from Meet's speaking light and can be wrong when people talk over each other; 'Others' is someone unknown."
        f" People in the call: {people}. Expect speech-recognition errors.\n\n"
        "Write everything in ENGLISH only, as markdown, with exactly these sections:\n"
        "## Summary\n(3-6 sentences)\n"
        "## Key points\n(bullets)\n"
        "## Decisions\n"
        f"## Action items\n(who – what – when if said; mark {SHORT}'s with **{SHORT}**)\n"
        "## Open questions\n"
        "## Transcript (English)\n(one output line for every transcript line, in the same order, as "
        "'[HH:MM:SS] speaker: natural English', with exactly the same time and speaker. The original "
        "Japanese is shown under each line, so do not merge, move or skip lines; use the lines around it "
        "to work out who does what; mark unclear parts as [unclear])\n\n"
        "Outside the transcript section call people by their English names where given here: "
        + (", ".join(f"{a} = {b}" for a, b in english_names().items()) or "none given")
        + ". Refer to people by name or as 'they', never he or she. Do not invent anything that is not in the transcript. Output only the markdown.\n\n"
        + shots_note(k, st)
        + transcript[:250000]
    )
    try:
        # The prompt goes in as input: Windows and Linux refuse command lines this long.
        r = subprocess.run([CLAUDE, "-p", "--allowedTools", "Read"], input=prompt, cwd=OUT,
                           capture_output=True, text=True, timeout=1800)
        if r.returncode == 0 and r.stdout.strip():
            with lock:
                st = load(k)
                st["english"] = r.stdout
                save(k, st)
                render(k, st)
        else:
            log(f"english notes {k}: exit {r.returncode} {r.stderr[:300]}")
            notes_failed[k] = notes_failed.get(k, 0) + 1
    except Exception as e:
        log(f"english notes {k}: {e}")
        notes_failed[k] = notes_failed.get(k, 0) + 1


def page_list():
    items = []
    for name in os.listdir(OUT):
        k = name[:-3]
        if name.endswith(".md") and os.path.exists(f"{STATE}/{k}.json"):
            st = load(k)
            st = json.loads(with_names(json.dumps(st, ensure_ascii=False)))
            items.append((k, st, parse(st["meeting"].get("startedAt")), parse(st["meeting"].get("endedAt"))))
    return viewer.page_list(sorted(items, key=lambda x: x[0], reverse=True))


def page_meeting(k):
    st = load(k)
    m = st["meeting"]
    st = json.loads(with_names(json.dumps(st, ensure_ascii=False)))
    return viewer.page_meeting(k, st, parse(m.get("startedAt")), parse(m.get("endedAt")), lambda t: f"{parse(t):%H:%M:%S}")


class H(BaseHTTPRequestHandler):
    def _allowed(self):
        """Only the extension and pages opened directly on this computer. Websites are
        refused, so no page you visit can read or write your meeting notes."""
        host = self.headers.get("Host", "").split(":")[0]
        origin = self.headers.get("Origin")
        if self.command == "GET" and self.headers.get("Sec-Fetch-Site") == "cross-site" \
                and self.headers.get("Sec-Fetch-Mode") != "navigate" and not (origin or "").startswith("chrome-extension://"):
            return False
        return host in ("127.0.0.1", "localhost") and (not origin or origin.startswith("chrome-extension://"))

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._allowed():
            return self.send_error(403)
        from urllib.parse import unquote
        p = unquote(self.path.split("?")[0])
        try:
            if p == "/":
                return self._send(200, page_list())
            if p == "/status":
                return self._send(200, json.dumps({"ok": True, "queue": jobs.qsize(), "live_lag": live_lag, "live_asked": {c: round(time.time() - t, 1) for c, t in live_wanted.items()}}), "application/json")
            if p.startswith("/latest/"):
                code = p[8:]
                ks = sorted(f[:-5] for f in os.listdir(STATE) if f.endswith(f"_{code}.json"))
                st = load(ks[-1]) if ks else {"audio_lines": [], "pending": 0}
                if "live=1" in self.path:
                    live_wanted[code] = time.time()
                live = live_lines.get(ks[-1]) if ks else None
                live = live["lines"] if live and time.time() - live["at"] < 60 else []
                lines = sorted(st["audio_lines"], key=lambda x: x["t"])[-3:]
                return self._send(200, json.dumps({"lines": lines, "live": live, "names": english_names(), "startedAt": st["meeting"].get("startedAt") if st.get("meeting") else None, "pending": st.get("pending", 0)}, ensure_ascii=False),
                                  "application/json")
            if p.startswith("/code/"):
                code = p[6:]
                ks = sorted(f[:-3] for f in os.listdir(OUT) if f.endswith(f"_{code}.md"))
                self.send_response(302)
                self.send_header("Location", f"/m/{ks[-1]}" if ks else "/")
                self.end_headers()
                return
            if p.startswith("/m/"):
                k = p[3:]
                md = f"{OUT}/{k}.md"
                if not re.fullmatch(r"[\w-]+", k) or not os.path.exists(md):
                    return self._send(404, "not found")
                return self._send(200, page_meeting(k))
            if p.startswith("/files/"):
                rel = p[7:]
                full = os.path.realpath(f"{OUT}/{rel}")
                if not full.startswith(os.path.realpath(OUT) + os.sep) or not os.path.isfile(full):
                    return self._send(404, "not found")
                return self._send(200, open(full, "rb").read(), "image/jpeg")
        except Exception as e:
            log(f"GET {p}: {e}")
        return self._send(404, "not found")

    def do_POST(self):
        if not self._allowed():
            return self.send_error(403)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            code = body.get("code", "")
            if not re.fullmatch(r"[a-z]{3}-[a-z]{4}-[a-z]{3}", code):
                raise ValueError("bad meet code")
            if self.path == "/meeting":
                with lock:
                    k = find_key(code, body.get("startedAt"))
                    st = load(k)
                    first_start = st["meeting"].get("startedAt")
                    st["meeting"] = body
                    if first_start:
                        st["meeting"]["startedAt"] = first_start
                    if body.get("final"):
                        st["final"] = True
                    elif st.get("final") and body.get("inCall"):  # rejoined the same call: keep recording
                        st["final"] = False
                        st["summarized"] = False
                        st["english"] = None
                    save(k, st)
                    render(k, st)
                    maybe_finish(k, st)
            elif self.path == "/audio":
                started = body.get("meetingStartedAt") or body.get("startedAt")
                data = base64.b64decode(body["audio"])
                if len(data) < 2000:
                    raise ValueError("empty audio")
                with lock:
                    k = find_key(code, started)
                    st = load(k)
                    if not st["meeting"]:
                        st["meeting"] = {"code": code, "url": f"https://meet.google.com/{code}", "startedAt": started}
                    d = f"{AUDIO}/{k}"
                    os.makedirs(d, exist_ok=True)
                    path = f"{d}/{int(body.get('seq', 0)):010d}.webm"
                    done = os.path.exists(path) and path not in st.get("partial", {})
                    if not done:
                        with open(path + ".tmp", "wb") as f:
                            f.write(data)
                            f.flush()
                            os.fsync(f.fileno())
                        os.replace(path + ".tmp", path)
                        st.setdefault("talk", {})[path] = body.get("talk") or []
                        if body.get("partial"):
                            st.setdefault("partial", {})[path] = body.get("startedAt")
                            save(k, st)
                        else:
                            enqueue(k, st, path, body.get("startedAt"))
                live_preview(code, k, path, body)
            elif self.path == "/shot":
                started = body.get("meetingStartedAt")
                with lock:
                    k = find_key(code, started)
                    st = load(k)
                    if not st["meeting"]:
                        st["meeting"] = {"code": code, "url": f"https://meet.google.com/{code}", "startedAt": started}
                    t = parse(body["t"])
                    rel = f"{k}/{t:%H%M%S}.jpg"
                    os.makedirs(f"{OUT}/{k}", exist_ok=True)
                    with open(f"{OUT}/{rel}", "wb") as f:
                        f.write(base64.b64decode(body["jpeg"]))
                    st.setdefault("shots", []).append({"t": body["t"], "file": rel})
                    save(k, st)
                    render(k, st)
            else:
                raise ValueError("unknown path")
            self.send_response(200)
        except ValueError as e:
            log(f"POST {self.path}: {e}")
            self.send_response(400)
        except Exception as e:
            log(f"POST {self.path}: {e}")
            self.send_response(500)
        self.end_headers()

    def log_message(self, *a):
        pass


def resume():
    """After a restart: finish queued (and failed) audio minutes and unwritten notes."""
    for name in sorted(os.listdir(STATE)):
        if not name.endswith(".json"):
            continue
        k = name[:-5]
        with lock:
            st = load(k)
            todo = {**(st.get("failed") or {}), **(st.get("todo") or {})}
            st["todo"], st["failed"] = {}, {}
            for p, t in todo.items():
                if os.path.exists(p):
                    enqueue(k, st, p, t)
            st["pending"] = len(st["todo"])
            if st.get("final") and not st.get("english"):
                st["summarized"] = False
            save(k, st)
            maybe_finish(k, st)


def retry_failed(tries):
    """Audio or notes that failed earlier get up to 5 more chances."""
    for name in os.listdir(STATE):
        if not name.endswith(".json"):
            continue
        k = name[:-5]
        with lock:
            st = load(k)
            again = {p: t for p, t in (st.get("failed") or {}).items() if os.path.exists(p) and tries.get(p, 0) < 5}
            for p, t in again.items():
                tries[p] = tries.get(p, 0) + 1
                st["failed"].pop(p)
                enqueue(k, st, p, t)
            write = k in notes_failed and tries.get(k, 0) < 5 and st.get("final") and not st.get("english")
        if again:
            log(f"trying {len(again)} failed minute(s) again: {k}")
        if write:
            tries[k] = tries.get(k, 0) + 1
            notes_failed.pop(k)
            log(f"writing the notes again: {k}")
            threading.Thread(target=english_notes, args=(k,), daemon=True).start()


def heal(threads):
    """Every 15 s: is every part alive and does this server answer? If not, quit, and
    the system (or keep_running) starts a fresh copy within seconds. Nothing is lost: the queue is on disk."""
    deaf, tries, last = 0, {}, time.time()
    while True:
        time.sleep(15)
        dead = [t.name for t in threads if not t.is_alive()]
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/status", timeout=10).close()
            deaf = 0
        except Exception:
            deaf += 1
        if dead or deaf >= 3:
            log(f"restarting myself: {'stopped part ' + ', '.join(dead) if dead else 'not answering'}")
            os._exit(1)
        if time.time() - last > 300:
            last = time.time()
            try:
                retry_failed(tries)
            except Exception as e:
                log(f"retry: {e}")


def keep_running():
    """For systems without launchd or systemd: start the helper again whenever it stops."""
    hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}  # else ffmpeg flashes windows
    python = sys.executable.replace("pythonw.exe", "python.exe")
    while True:
        with open(f"{BASE}/helper.log", "a") as f:
            subprocess.run([python, "-X", "utf8", os.path.abspath(__file__)], stdin=subprocess.DEVNULL, stdout=f, stderr=f, **hidden)
        time.sleep(3)


if __name__ == "__main__":
    if "--keep-running" in sys.argv:
        keep_running()
    ThreadingHTTPServer.allow_reuse_address = not WINDOWS  # there it would let two helpers share the port
    server = ThreadingHTTPServer(("127.0.0.1", PORT), H)  # first: a second copy must stop before touching the queue
    resume()
    parts = [threading.Thread(target=f, name=f.__name__, daemon=True) for f in (worker, start_whisper, live_worker)]
    for part in parts:
        part.start()
    threading.Thread(target=heal, args=(parts,), daemon=True).start()
    server.serve_forever()
