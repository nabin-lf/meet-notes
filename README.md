# Meet Notes to Claude

Records your Google Meet calls, shows what people say in English while they talk, and writes English notes when you leave. Speech recognition runs on your own computer with Whisper. Claude Code writes the notes.

It works on macOS, Linux and Windows in any Chromium browser: Chrome, Edge, Brave, Dia, Arc, Vivaldi, Opera. It is a browser extension plus a small Python helper. It handles Japanese and English speech; Nepali is recognised too, but less reliably.

> **Recording starts by itself in every Meet call, and the other people see no notice.** Tell them first, and get their agreement where your company or the law requires it. Use Pause for anything that should not be recorded.

## Run it

You need about 2 GB of free space and [Claude Code](https://claude.com/claude-code) signed in. Without Claude Code it still records and transcribes, but writes no English notes. A Mac also needs [Homebrew](https://brew.sh). Firefox and Safari are not supported.

```sh
git clone https://github.com/nabin-lf/meet-notes.git
cd meet-notes
bash install.sh                                          # macOS, Linux
powershell -ExecutionPolicy Bypass -File install.ps1     # Windows
```

The installer adds Whisper and ffmpeg where missing, asks for your name exactly as Meet shows it, downloads the speech model (1.1 GB) and starts the helper. The helper then starts by itself at every login.

Without a fast graphics chip (an Apple Silicon Mac, or NVIDIA on Windows) the best model can be too slow for live words. The notes still come, only later. Add `--model medium-q5_0` or `--model small-q5_1` for a faster, less accurate model.

Load the extension:

1. Open `chrome://extensions` (it works in every Chromium browser) and turn on **Developer mode**.
2. Click **Load unpacked** and choose the folder the installer printed, `.local/share/meet-notes/extension` in your home folder. The folder is hidden: on a Mac press `Cmd+Shift+G` and paste the path, on Linux press `Ctrl+L`, on Windows paste it into the folder box.
3. Reload any open Meet tab.

Join a call. A glass pill with a timer appears at the top. When you leave, the notes page opens and fills in by itself. All notes are at http://127.0.0.1:47823/, which only your computer can open.

The [full guide](extension/README.md) covers the controls, updating, accuracy and troubleshooting.

### Let an AI set it up

Open Claude Code, or another coding agent, in the cloned folder and say:

> Read AGENTS.md and set this up on my computer.

You still load the extension in the browser yourself.

## How it works

```
Google Meet tab
  audio-main.js   records stereo: left = you, right = others
  content.js      pill, live words, speaker names, screenshots
        |
  background.js   keeps the audio until the helper has saved it
        |
        v
helper.py on 127.0.0.1:47823
  saves the audio and queues it on disk
        |
        +--> whisper-server on 127.0.0.1:47824   speech to text, on this computer
        +--> claude -p                           English notes after the call
        +--> viewer.py                           the notes pages
```

1. **Record.** The extension records in one-minute pieces, with a checkpoint every 5 seconds. Your microphone is recorded only while you are unmuted in Meet.
2. **Name the speakers.** Meet animates a sound icon on the tile of whoever is talking. The extension notes when, and the helper matches those times to the speech.
3. **Transcribe.** The helper splits the sound at pauses, detects the language of each stretch and sends it to Whisper large-v3. It drops phrases Whisper tends to invent on silence, such as "thanks for watching".
4. **Show live words.** Whisper also translates the newest speech into English for the pill, usually 5 to 10 seconds later.
5. **Write the notes.** After you leave, `claude -p` turns the transcript into a summary, key points, decisions, action items, open questions and a full English transcript.

The helper restarts itself if it crashes or stops answering, and restarts Whisper if that freezes. If it is down during a call, the browser keeps the audio and sends it later.

## Where your data goes

- Audio is transcribed on your computer and never uploaded.
- The transcript text and up to 20 screenshots of shared screens go to Claude through your own account.
- Notes: `~/.claude/meetings`. Audio: `~/.local/share/meet-notes/audio`, kept until you delete it.
- The helper listens on this computer only and refuses requests from websites.

## Files

| File | What it does |
| --- | --- |
| `install.sh`, `install.ps1` | Find Python and start `install.py`, on macOS and Linux or on Windows |
| `install.py` | Installs or updates everything. Safe to run again |
| `helper.py` | Saves, queues, transcribes, asks Claude for the notes, serves the pages |
| `viewer.py` | HTML for the notes pages |
| `extension/` | The browser extension |
| `words.txt` | Names and work words Whisper should know |
| `fixes.txt` | Words often heard wrong, as `heard = correct` |
| `names.txt` | English names for people, as `name in Meet = English name` |
| `test_helper.py` | Quick self-check of the helper |
| `AGENTS.md` | Guide for AI agents |
