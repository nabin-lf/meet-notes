"""HTML pages for the local notes viewer. No outside scripts; all text is escaped."""
import re
from html import escape

CSS = """
:root{color-scheme:dark;--fg:#e4e8ec;--strong:#f7f9fa;--mut:#a9b5bf;--acc:#9cc4ee;--you:#9fdcbb;--rec:#ff8a7f;--line:rgba(255,255,255,.1);--fs:16.5px}
*{box-sizing:border-box;margin:0}
html{background:#1f2c38;scroll-behavior:smooth;scroll-padding-top:84px}
body{color:var(--fg);font:var(--fs)/1.68 -apple-system,BlinkMacSystemFont,"SF Pro Text","Hiragino Sans","Kohinoor Devanagari",sans-serif;-webkit-font-smoothing:antialiased;padding:10px}
/* the sheet: soft slate colour field, dot grid, hairline edge */
main{position:relative;min-height:calc(100vh - 20px);border-radius:16px;isolation:isolate}
body::before,body::after{content:"";position:fixed;inset:10px;border-radius:16px;z-index:-1;pointer-events:none}
body::before{background:radial-gradient(38% 30% at 78% 24%,#463f4d,transparent),radial-gradient(44% 26% at 22% 32%,#43524f,transparent),radial-gradient(36% 30% at 40% 78%,#4a525e,transparent),radial-gradient(40% 30% at 88% 72%,#3c5363,transparent),radial-gradient(40% 26% at 12% 88%,#2c4254,transparent),#374856}
body::after{background:radial-gradient(circle,rgba(255,255,255,.13) 1px,transparent 1.3px) 0 0/28px 28px;border:1px solid rgba(190,210,228,.24)}
a{color:var(--acc);text-decoration:none}
:focus-visible{outline:2px solid var(--acc);outline-offset:3px;border-radius:7px}
.bar{position:sticky;top:10px;z-index:5;display:flex;align-items:center;gap:4px;height:54px;padding:0 12px;border-radius:16px 16px 0 0}
.bar::before{content:"";position:absolute;inset:0 1px -14px;z-index:-1;border-radius:15px 15px 0 0;-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px);-webkit-mask:linear-gradient(#000 65%,transparent);mask:linear-gradient(#000 65%,transparent)}
.bar i{flex:1}.bar hr{width:1px;height:20px;border:0;background:rgba(255,255,255,.2);margin:0 6px}
.bar a,.bar button{all:unset;box-sizing:border-box;height:36px;min-width:36px;padding:0 9px;display:flex;align-items:center;justify-content:center;gap:8px;border-radius:9px;cursor:pointer;color:#dbe1e6;font-size:14.5px}
.bar a:hover,.bar button:hover{background:rgba(255,255,255,.1)}.bar :focus-visible{outline:2px solid var(--acc);outline-offset:-2px}
.bar svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}.aa{font-size:16px}
.doc{max-width:820px;margin:0 auto;padding:44px 48px 140px}
h1{font-size:clamp(28px,4vw,36px);line-height:1.2;letter-spacing:-.022em;font-weight:700;color:var(--strong);text-wrap:balance;overflow-wrap:anywhere}
h2{font-size:1.3em;line-height:1.3;letter-spacing:-.014em;font-weight:680;color:var(--strong);margin-bottom:10px}h3{font-size:1.06em;margin:18px 0 6px;color:var(--strong)}
p{margin-bottom:10px;text-wrap:pretty}p:last-child{margin-bottom:0}strong{font-weight:640;color:var(--strong)}code{font-size:.9em}
.meta{color:var(--mut);font-variant-numeric:tabular-nums}
.hero{margin-bottom:34px}.hero .meta{margin-top:10px}
section{margin-bottom:38px}
ul{padding-left:22px}li{margin:7px 0;padding-left:3px}li::marker{color:var(--mut)}
.todo{list-style:none;padding:0}.todo li{margin:0;padding:0}.todo label{display:flex;gap:12px;padding:6px 0;cursor:pointer}
.todo input{appearance:none;flex:none;width:20px;height:20px;margin-top:.24em;border-radius:50%;border:1.6px solid var(--mut);display:grid;place-items:center;cursor:pointer}
.todo label:hover input{border-color:var(--strong)}.todo input:checked{background:var(--acc);border-color:var(--acc)}
.todo input:checked::after{content:"";width:5px;height:9px;border:solid #1f2c38;border-width:0 2px 2px 0;transform:translateY(-1px) rotate(45deg)}
.todo input:checked+span,.todo input:checked+span strong{color:var(--mut);text-decoration:line-through}
.turn{margin:0 0 18px}.turn header{display:flex;gap:10px;align-items:baseline}.turn b{font-weight:640;color:var(--acc)}.turn b.me{color:var(--you)}
.turn time{color:var(--mut);font-size:.82em;font-variant-numeric:tabular-nums}.turn p{margin:1px 0 0;overflow-wrap:anywhere}
.show{--r:14px}
.stage{position:relative;aspect-ratio:16/10;border-radius:var(--r);overflow:hidden;background:rgba(0,0,0,.28);border:1px solid rgba(255,255,255,.14)}
.stage img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}
:where(.show button){all:unset;box-sizing:border-box;cursor:pointer}.show button:focus-visible{outline:2px solid #fff;outline-offset:2px}
.ctl{position:absolute;z-index:1;display:grid;place-items:center;width:44px;height:44px;border-radius:50%;color:#fff;background:rgba(0,0,0,.42);-webkit-backdrop-filter:blur(16px) saturate(1.8);backdrop-filter:blur(16px) saturate(1.8);box-shadow:inset 0 0 0 1px rgba(255,255,255,.28);transition:background .15s,opacity .2s}
.ctl:hover{background:rgba(0,0,0,.65)}.ctl[disabled]{opacity:.3;cursor:default}
.ctl svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.prev{left:14px;top:calc(50% - 22px)}.next{right:14px;top:calc(50% - 22px)}.play{left:14px;bottom:14px}.full{right:14px;bottom:14px}
.play svg{fill:currentColor;stroke:none}
.tag{position:absolute;left:50%;bottom:20px;transform:translateX(-50%);padding:5px 13px;border-radius:16px;font-size:13.5px;line-height:1.5;color:#fff;background:rgba(0,0,0,.55);font-variant-numeric:tabular-nums;white-space:nowrap}
.strip{position:relative;display:flex;gap:9px;overflow-x:auto;padding:12px 3px;scrollbar-width:none}
.strip button{flex:none;width:112px;aspect-ratio:16/10;border-radius:8px;overflow:hidden;opacity:.5;transition:opacity .2s,box-shadow .2s}
.strip button:hover{opacity:.85}.strip button[aria-current=true]{opacity:1;box-shadow:0 0 0 2px #fff}
.strip img{display:block;width:100%;height:100%;object-fit:cover;object-position:top}
.show:fullscreen{display:flex;flex-direction:column;background:#111;padding:14px 14px 4px}.show:fullscreen .stage{flex:1;min-height:0;aspect-ratio:auto}
summary{cursor:pointer;list-style:none;display:flex;align-items:center;gap:11px;font-size:1.3em;line-height:1.3;font-weight:680;letter-spacing:-.014em;color:var(--strong)}summary::-webkit-details-marker{display:none}
summary::before{content:"";width:7px;height:7px;border:solid var(--mut);border-width:0 2px 2px 0;transform:rotate(-45deg);transition:transform .16s}details[open]>summary::before{transform:rotate(45deg) translate(-1px,-1px)}details[open]>summary{margin-bottom:14px}
.now{display:flex;gap:13px;align-items:baseline}.now h2{margin-bottom:3px}.pulse{flex:none;width:11px;height:11px;border-radius:50%;background:var(--rec);animation:p 2.4s ease-in-out infinite}.busy .pulse{background:var(--acc)}.done .pulse{background:var(--mut);animation:none}@keyframes p{50%{opacity:.35}}
.find{all:unset;box-sizing:border-box;width:100%;padding:12px 0;margin:18px 0 10px;border-bottom:1px solid var(--line)}.find::placeholder{color:var(--mut)}.find:focus{outline:0;border-color:var(--acc)}
.row{display:block;color:inherit;border-radius:12px;padding:15px 16px;margin:0 -16px 4px}.row:hover{background:rgba(255,255,255,.07)}.row b{font-size:1.12em;font-weight:660;color:var(--strong)}
.row p{margin-top:5px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.pill{float:right;color:var(--mut);margin-left:12px}.pill.live{color:var(--rec)}.pill.busy{color:var(--acc)}
[hidden]{display:none!important}
@media (max-width:700px){.doc{padding:28px 20px 90px}.bar a span{display:none}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}html{scroll-behavior:auto}}
@media print{.bar,.show,body::before,body::after{display:none}:root{--fg:#111;--strong:#000;--mut:#555;--acc:#124;--you:#142}html{background:#fff}}
"""
JS = """
const key='todo:'+location.pathname,$=(q,r=document)=>[...r.querySelectorAll(q)];
function wire(){
  let done=[];try{done=JSON.parse(localStorage.getItem(key))||[]}catch(e){}
  $('.todo input').forEach(b=>{const t=b.nextElementSibling.textContent;b.checked=done.includes(t);b.onchange=()=>{
    localStorage.setItem(key,JSON.stringify($('.todo input:checked').map(x=>x.nextElementSibling.textContent)))}});
  gallery();
  const z=document.querySelector('#size');if(z)z.onclick=()=>{const s={'16.5px':'18.5px','18.5px':'14.5px','14.5px':'16.5px'}[size()];localStorage.setItem('size',s);size()};
  const c=document.querySelector('#copy');if(c)c.onclick=async()=>{await navigator.clipboard.writeText(document.querySelector('#md').textContent);const o=c.innerHTML;c.textContent='Copied';setTimeout(()=>c.innerHTML=o,1500)};
}
const size=()=>{let s=localStorage.getItem('size')||'16.5px';document.documentElement.style.setProperty('--fs',s);return s};size();
// Shared-screen slideshow: plays by itself while in view, stops at the end or when you take over.
const PLAY="<svg viewBox='0 0 24 24'><path d='M8 5v14l11-7z'/></svg>",PAUSE="<svg viewBox='0 0 24 24'><path d='M7 5h3.5v14H7zM13.5 5H17v14h-3.5z'/></svg>";
let timer=0;
function gallery(){
  const g=document.querySelector('.show');if(!g||g.ready)return;g.ready=true;
  const q=s=>g.querySelector(s),thumbs=[...g.querySelectorAll('.strip button')],img=q('.stage img'),strip=q('.strip'),n=thumbs.length;
  let at=0,on=false,took=false,seen=false,token=0;
  const show=async i=>{
    at=Math.max(0,Math.min(n-1,i));const t=thumbs[at],mine=++token,src=t.dataset.src;
    thumbs.forEach((x,k)=>x.setAttribute('aria-current',k===at));
    q('.tag').textContent=t.dataset.t+'  ·  '+(at+1)+' of '+n;q('.prev').disabled=at===0;q('.next').disabled=at===n-1;
    strip.scrollTo({left:t.offsetLeft-strip.clientWidth/2+t.offsetWidth/2,behavior:'smooth'});
    const p=new Image();p.src=src;try{await p.decode()}catch(e){}
    if(mine!==token)return;
    if(!img.src.endsWith(src)){img.src=src;img.animate([{opacity:.25},{opacity:1}],{duration:260,easing:'ease-out'})}
    if(thumbs[at+1])new Image().src=thumbs[at+1].dataset.src;
    if(on){clearTimeout(timer);timer=setTimeout(()=>at<n-1?show(at+1):play(false),2800)}
  };
  const play=v=>{on=v;clearTimeout(timer);const b=q('.play');b.innerHTML=v?PAUSE:PLAY;b.title=v?'Pause':'Play';b.setAttribute('aria-label',b.title);if(v)show(at)};
  const go=i=>{took=true;play(false);show(i)};
  q('.prev').onclick=()=>go(at-1);q('.next').onclick=()=>go(at+1);
  q('.play').onclick=()=>{took=true;if(!on&&at===n-1)at=0;play(!on)};
  q('.full').onclick=()=>document.fullscreenElement?document.exitFullscreen():g.requestFullscreen();
  strip.onclick=e=>{const b=e.target.closest('button');if(b)go(thumbs.indexOf(b))};
  g.onkeydown=e=>{const k={ArrowRight:()=>go(at+1),ArrowLeft:()=>go(at-1),' ':()=>q('.play').click()}[e.key];
    if(k&&!(e.key===' '&&e.target.closest('button'))){e.preventDefault();k()}};
  let sx=null;q('.stage').onpointerdown=e=>sx=e.clientX;q('.stage').onpointerup=e=>{if(sx!==null&&Math.abs(e.clientX-sx)>50)go(at+(e.clientX<sx?1:-1));sx=null};
  play(false);show(0);
  new IntersectionObserver(([e])=>{seen=e.isIntersecting;
    if(!took&&!matchMedia('(prefers-reduced-motion:reduce)').matches)play(seen&&!(at===n-1))},{threshold:.6}).observe(q('.stage'));
}
wire();
// While recording or writing: refresh the content in place, keeping scroll position and open sections.
async function poll(){
  const m=document.querySelector('main');if(!m.dataset.live)return;
  try{const h=new DOMParser().parseFromString(await(await fetch(location.href)).text(),'text/html').querySelector('main');
    if(h&&h.innerHTML!==window.last&&!document.fullscreenElement){window.last=h.innerHTML;const y=scrollY,g=document.querySelector('.show'),o=$('details').map(d=>[d.id,d.open]);
      m.innerHTML=h.innerHTML;h.dataset.live?0:delete m.dataset.live;o.forEach(([i,v])=>{const d=i&&document.getElementById(i);if(d)d.open=v});
      const r=document.querySelector('.show');if(r&&g&&(document.fullscreenElement===g||r.dataset.n===g.dataset.n)){const l=g.querySelector('.strip').scrollLeft;r.replaceWith(g);g.querySelector('.strip').scrollLeft=l}wire();scrollTo({top:y,behavior:'instant'})}}catch(e){}
  setTimeout(poll,8000)}
setTimeout(poll,8000);
"""
LINE = re.compile(r"^-?\s*`?\[?(\d\d:\d\d(?::\d\d)?)\]?`?\s*(?:-\s*)?(?:\*\*)?([^:*]{1,60}?):(?:\*\*)?\s*(.+)$")


def inline(t):
    t = escape(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", t)


def blocks(text, todo=False):
    out, items = [], []

    def close():
        if items:
            out.append(f'<ul class="{"todo" if todo else ""}">' + "".join(items) + "</ul>")
            items.clear()
    for raw in text.splitlines():
        ln = raw.strip()
        m = re.match(r"^(?:[-*]|\d+\.)\s+(?:\[[ xX]\]\s*)?(.+)$", ln)
        if m:
            c = inline(m[1])
            items.append(f"<li><label><input type=checkbox><span>{c}</span></label></li>" if todo else f"<li>{c}</li>")
        elif ln:
            close()
            out.append(f"<h3>{inline(ln.lstrip('# '))}</h3>" if ln.startswith("#") else f"<p>{inline(ln)}</p>")
    close()
    return "".join(out)


CJK = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def with_original(script, rows):
    """Put the Japanese that was really said under each English line. It comes straight
    from the speech recognition, matched by time, so no translation can change it.
    rows: [(HH:MM:SS, text)] in order."""
    out, lines = [], [ln.strip() for ln in script.splitlines() if ln.strip()]
    at = [(LINE.match(ln) or [None, None])[1] for ln in lines]
    times = [t for t in at if t]
    first = True
    for ln, t in zip(lines, at):
        out.append(f"- {ln.lstrip('- ')}" if t else ln)
        if not t:
            continue
        times.pop(0)
        end = times[0] if times else "99"
        said = [x for s, x in rows if (first or s >= t) and (s < end or s == t)] if t != end else []
        first = False
        ja = " ".join(x for x in said if CJK.search(x))
        if ja:
            out.append(f"  - JP: {ja}")
    return "\n".join(out)


def talk(text):
    """Transcript as turns: lines by the same speaker in a row are joined."""
    turns = []
    for raw in text.splitlines():
        ln = raw.strip()
        m = LINE.match(ln)
        if m and turns and turns[-1][1] == m[2].strip() and len(turns[-1][2]) < 8:
            turns[-1][2].append(m[3])
        elif m:
            turns.append([m[1], m[2].strip(), [m[3]]])
        elif ln and turns:
            turns[-1][2].append(ln.lstrip("- "))
        elif ln:
            turns.append(["", "", [ln.lstrip("- ")]])
    return "".join(f"<div class=turn><header><b{' class=me' if '(you)' in w else ''}>{escape(w)}</b><time>{t}</time></header>"
                   f"{''.join(f'<p>{inline(x)}</p>' for x in ls)}</div>" for t, w, ls in turns)


def bar(left="", right=""):
    return f"<div class=bar>{left}<i></i>{right}</div>"


ICO = {
    "back": "<svg viewBox='0 0 24 24' aria-hidden=true><path d='M14.5 5.5 8 12l6.5 6.5'/></svg>",
    "todo": "<svg viewBox='0 0 24 24' aria-hidden=true><circle cx=6 cy=7 r=2.6 /><circle cx=6 cy=17 r=2.6 /><path d='M12.500 7H21M12.500 17H21'/></svg>",
    "copy": "<svg viewBox='0 0 24 24' aria-hidden=true><rect x=8 y=8 width=12.500 height=12.500 rx=2.500 /><path d='M16 5.500A2 2 0 0 0 14 3.500H5.500a2 2 0 0 0-2 2V14a2 2 0 0 0 2 2'/></svg>",
}


def shell(title, body, live=False, js=""):
    return (f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{escape(title)}</title><style>{CSS}</style><main{' data-live=1' if live else ''}>{body}</main>{js}</html>")


def when(start, end):
    if not start:
        return ""
    s = f"{start:%a %d %b %Y}, {start:%H:%M}"
    if end:
        n = round((end - start).total_seconds() / 60)
        s += f" to {end:%H:%M} ({f'{n // 60}h {n % 60}m' if n >= 60 else f'{n} min'})"
    return s


def status(st):
    if st.get("english"):
        return "", ""
    if not st.get("final"):
        return "live", "Recording"
    return ("busy", "Writing notes") if st.get("audio_lines") or st.get("pending") else ("", "No speech recorded")


def page_list(items):
    rows = []
    for k, st, start, end in items:
        m = st.get("meeting", {})
        cls, label = status(st)
        s = re.search(r"## Summary\s+(.+?)(?:\n\n|\n##|$)", st.get("english") or "", re.S)
        rows.append(f"<a class=row href='/m/{k}'><span class='pill {cls}'>{label}</span><b>{escape(m.get('title') or m.get('code') or k)}</b>"
                    f"<div class=meta>{when(start, end)}{' · ' if m.get('participants') else ''}{escape(', '.join(m.get('participants') or []))}</div>"
                    f"{f'<p>{inline(s[1])}</p>' if s else ''}</a>")
    js = ("<script>const q=document.querySelector('.find');q.oninput=()=>document.querySelectorAll('.row').forEach(r=>"
          "r.hidden=!r.textContent.toLowerCase().includes(q.value.toLowerCase()))</script>")
    return shell("Meeting notes", "" + bar() + "<div class=doc><h1>Meeting notes</h1><div class=meta style='margin-top:8px'>Stored on this computer in ~/.claude/meetings</div>"
                 "<input class=find type=search placeholder='Search meetings, people, summaries' aria-label='Search meetings'>"
                 + ("".join(rows) or "<section>No meetings yet. Join a Google Meet call and it appears here.</section>") + "</div>", js=js)


def page_meeting(k, st, start, end, tm, md=""):
    m = st.get("meeting", {})
    title = m.get("title") or m.get("code") or k
    eng, state = st.get("english") or "", status(st)[1]
    n, p = len(st.get("audio_lines", [])), st.get("pending", 0)
    parts, nav = [], []

    def add(id_, html):
        nav.append(id_)
        parts.append(f"<section id={id_}>{html}</section>")

    if not eng:
        head, msg, cls = {
            "Recording": ("Recording this meeting", "The summary and action items are written after you leave the call.", ""),
            "Writing notes": ("Writing your notes", "A long call can take several minutes. The page updates by itself.", "busy"),
        }.get(state, ("No speech recorded", "Nothing was picked up in this meeting, so there is nothing to summarise.", "done"))
        wait = f" {n} lines heard so far." if n else ""
        wait += f" {p} min of audio waiting to be transcribed." if p else ""
        parts.append(f"<section><div class='now {cls}'><span class=pulse></span><div><h2>{head}</h2><div class=meta>{msg}{wait}</div></div></div></section>")
    script = ""
    for part in re.split(r"(?m)^## ", eng)[1:]:
        head, _, body = part.partition("\n")
        head = head.strip()
        if not body.strip():
            continue
        if head.startswith("Transcript"):
            script = body
        elif head == "Summary":
            add("summary", f"<h2>Summary</h2>{blocks(body)}")
        else:
            add(re.sub(r"\W+", "-", head.lower()), f"<h2>{escape(head)}</h2>{blocks(body, head.startswith('Action'))}")
    if st.get("shots"):
        shots = [(escape(s["file"]), tm(s["t"])) for s in st["shots"]]
        arrow = "<svg viewBox='0 0 24 24' aria-hidden=true><path d='{}'/></svg>"
        add("screen", f"<h2>Shared screen</h2><div class=show data-n={len(shots)} tabindex=-1><div class=stage><img alt='Shared screen' draggable=false>"
            f"<button class='ctl prev' title=Previous aria-label=Previous>{arrow.format('M14.5 5.5 8 12l6.5 6.5')}</button>"
            f"<button class='ctl next' title=Next aria-label=Next>{arrow.format('M9.5 5.5 16 12l-6.500 6.500')}</button>"
            f"<button class='ctl play'></button><span class=tag></span>"
            f"<button class='ctl full' title='Full screen' aria-label='Full screen'>{arrow.format('M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5')}</button></div><div class=strip>"
            + "".join(f"<button data-src='/files/{f}' data-t='{t}' aria-label='Screen at {t}'><img loading=lazy src='/files/{f}' alt=''></button>" for f, t in shots)
            + "</div></div>")
    if script:
        add("transcript", f"<details id=d-en open><summary>Transcript</summary>{talk(script)}</details>")
    people = escape(", ".join(m.get("participants") or []))
    todo = f"<a href='#action-items' title='Action items' aria-label='Action items'>{ICO['todo']}</a>" if "action-items" in nav else ""
    copy = f"<button id=copy title='Copy notes' aria-label='Copy notes'>{ICO['copy']}</button><pre id=md hidden>{escape(md or eng)}</pre>" if eng else ""
    body = (bar(f"<a href='/'>{ICO['back']}<span>All meetings</span></a>",
                f"<button id=size class=aa title='Text size' aria-label='Text size'>Aa</button>{todo}{copy}")
            + f"<div class=doc><div class=hero><h1>{escape(title)}</h1><div class=meta>{when(start, end)}{'<br>' if people else ''}{people}</div></div>"
            + "".join(parts) + "</div>")
    return shell(title, body, not eng and state != "No speech recorded",
                 f"<script>{JS}</script>")
