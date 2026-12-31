# Guide for AI agents

Meet Notes records Google Meet calls with a browser extension, transcribes them on the Mac with whisper.cpp and writes English notes with `claude -p`. `README.md` explains the design and `extension/README.md` is the user guide.

## Set it up for a user

1. Tell the user that recording starts by itself in every Meet call and that others see no notice. They must inform the other people.
2. Check for an Apple Silicon Mac (`uname -sm` prints `Darwin arm64`) and Homebrew. Check that the user is not in a call: the 1.1 GB download can slow it.
3. `install.sh` asks for a name and would wait forever without a terminal. Ask the user for their name exactly as Google Meet shows it, then write it first:

   ```sh
   mkdir -p ~/.local/share/meet-notes
   printf '%s\n' "NAME FROM THE USER" > ~/.local/share/meet-notes/name.txt
   ```

4. Run `bash install.sh`. Allow several minutes or run it in the background. If the download stops, run it again and it continues.
5. Check it: `curl -fs http://127.0.0.1:47823/status` must return `"ok": true`.
6. Ask the user to load the extension by hand: extensions page, Developer mode, Load unpacked, `~/.local/share/meet-notes/extension`, then reload Meet.
7. Notes need Claude Code signed in. The user runs `claude` once if it is not.

## Where things live

The clone is only the source. The running copy is `~/.local/share/meet-notes`, and the browser loads the extension from there.

| Path | Content |
| --- | --- |
| `~/.local/share/meet-notes/state/*.json` | One file per meeting: lines, queue, notes |
| `~/.local/share/meet-notes/audio/` | Recordings |
| `~/.local/share/meet-notes/helper.log`, `whisper.log` | Logs |
| `~/.claude/meetings/*.md` | Finished notes |
| `~/Library/LaunchAgents/local.meet-notes.plist` | Starts the helper at login |

## Change the code

- Edit the clone, then run `bash install.sh` to copy it over and restart the helper. It keeps an existing `words.txt`, `fixes.txt`, `names.txt` and `name.txt`.
- After changing `extension/`, the user must click reload on the extension's card and reload the Meet tab.
- Do not restart the helper or reload the extension during a call unless the user agrees.
- There is no test suite. Check syntax with `python3 -m py_compile helper.py viewer.py`, `node --check extension/<file>.js` and `bash -n install.sh`, then ask the user for a short test call.
- Python uses the standard library only and the extension has no build step. Keep it that way.

## Helper endpoints

| Request | Purpose |
| --- | --- |
| `GET /status` | Health and queue size |
| `GET /` and `GET /m/<meeting>` | Notes pages |
| `GET /code/<meet-code>` | Redirects to the latest notes for that code |
| `GET /latest/<meet-code>?live=1` | Newest lines; also asks for live words |
| `POST /meeting` | Meeting state: people, start, end |
| `POST /audio` | One piece of audio, base64 webm, left = user, right = others |
| `POST /shot` | Screenshot of a shared screen |

## Rules to keep

- Keep both servers on `127.0.0.1`, and keep the check in `H._allowed` that refuses websites.
- Never send audio off the Mac.
- Never commit recordings, transcripts, `state/`, `name.txt` or real people's names. `.gitignore` covers the folders.
- Do not switch to a `large-v3-turbo` model: it cannot translate, so live words would stop working.
- Call `enqueue` and `save` with `lock` held. The queue on disk is what makes restarts safe.
- Meet's page has no stable API. Buttons are found by their English and Japanese labels, so update both.

## Fix problems

| Problem | Look at |
| --- | --- |
| `/status` does not answer | `helper.log`, then `launchctl kickstart -k gui/$(id -u)/local.meet-notes` |
| No words | `whisper.log`; the model file must be 1,081,140,203 bytes |
| No pill | Extension enabled? Meet tab reloaded? |
| No notes | `claude -p "hi"` in a terminal, then `helper.log` |
| Words heard wrong | Add them to `words.txt` or `fixes.txt` in the running copy |
