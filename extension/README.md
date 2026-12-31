# Meet Notes to Claude

Records your Google Meet calls, shows what people say in English while they talk, and writes English notes when you leave. Works with Japanese and English speech.

The extension needs its helper program running on the same computer. On its own it cannot transcribe or save notes.

## Before you use it

**Recording starts by itself in every Meet call, and the other people see no notice.** Tell them, and get their agreement where your company or the law requires it. Use Pause for anything that should not be recorded.

## Using it

1. Join a Meet call. A glass pill with a timer appears at the top of the page.
2. When someone talks, the pill opens and shows their name and words in English, usually 5 to 10 seconds later.
3. Leave the call. The notes page opens and fills in by itself. A long call can take several minutes.

| What | How |
| --- | --- |
| Pause, live words on/off, open notes | Hover over the pill |
| Read earlier words | Move the mouse onto the pill or the words, then scroll up. They stay open while you read. **Latest words** jumps back to now |
| Move the pill | Drag it |
| Floating video when you leave the tab | Opens by itself if the browser allows "Automatic picture-in-picture" for meet.google.com. `Alt+P` opens it by hand |
| All your notes | http://127.0.0.1:47823/ (only opens on your own computer) |

- Your microphone is recorded only while you are unmuted in Meet.
- The pill hides while you share your own screen. Recording continues.
- When someone presents, a screenshot is saved each time their screen changes.

## Setup

Needs macOS (with Homebrew), Linux or Windows, a Chromium browser (Chrome, Edge, Brave, Dia, Arc, Vivaldi, Opera), about 2 GB of free space, and Claude Code signed in to your own account.

### 1. Install and run the server

Open a terminal and run:

```sh
git clone https://github.com/nabin-lf/meet-notes.git
cd meet-notes
bash install.sh                                          # macOS, Linux
powershell -ExecutionPolicy Bypass -File install.ps1     # Windows
```

It installs Whisper and the audio tools, asks for your name as Meet shows it, downloads the speech model (1.1 GB) and starts the server. Do this outside a call: the download can slow your connection.

The server starts by itself when you log in and keeps running in the background. It repairs itself: it starts again if it crashes, replaces Whisper if it stops or freezes, and tries failed audio and notes again. You never need to start it before a call.

It works with Google Meet in the browser only, not with the Zoom or Teams apps.

To check or control it on a Mac:

```sh
curl http://127.0.0.1:47823/status                       # should answer "ok": true
launchctl kickstart -k gui/$(id -u)/local.meet-notes     # restart
launchctl bootout gui/$(id -u)/local.meet-notes          # stop until next login
```

On Linux use `systemctl --user status meet-notes`, `restart` or `stop`. On Windows run `install.ps1` again to restart it.

For English notes, install Claude Code and sign in by running `claude` once.

### 2. Load the extension into your browser

1. Open `chrome://extensions`. Every Chromium browser understands this address.
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked**.
4. Choose `.local/share/meet-notes/extension` in your home folder. It is hidden: on a Mac press `Cmd+Shift+G` and paste `~/.local/share/meet-notes/extension`, on Linux press `Ctrl+L` and paste the path, on Windows paste `%USERPROFILE%\.local\share\meet-notes\extension` into the folder box.

   A browser installed as a Snap cannot read hidden folders. Copy the folder to a visible place and choose the copy.
5. Reload any open Meet tab.

Load it in one browser only, and leave the folder where it is: the browser reads it from there.

### 3. Try it

Make a short test call with a teammate. The pill should appear, words should show when they talk, and the notes page should open when you leave.

### Updating

Run `git pull` in the cloned folder, then `bash install.sh` again. Your name, words, recordings and notes are kept. Then click reload on the extension's card and reload Meet.

## Installing Whisper

Whisper is the speech recognition. It runs on your computer, is free, and needs no account or key. The installer does all of this for you; use these steps only to do it by hand on a Mac or to check it.

1. Install Homebrew from https://brew.sh if `brew --version` does not work.
2. Install Whisper and the audio tools:

   ```sh
   brew install whisper-cpp ffmpeg python
   ```

3. Download the speech model, **large-v3 q5_0** (1.1 GB). Do this outside a call: it can slow your connection enough to stop the video.

   ```sh
   mkdir -p ~/.local/share/meet-notes/models
   curl -L -C - -o ~/.local/share/meet-notes/models/ggml-large-v3-q5_0.bin \
     https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-q5_0.bin
   ```

   If it stops halfway, run the same command again and it continues. The finished file is 1,081,140,203 bytes (`ls -l` shows it).

4. Test it:

   ```sh
   say -o /tmp/t.aiff "Hello, this is a test."
   ffmpeg -y -loglevel error -i /tmp/t.aiff -ar 16000 /tmp/t.wav
   whisper-cli -m ~/.local/share/meet-notes/models/ggml-large-v3-q5_0.bin -l auto -np /tmp/t.wav
   ```

   It should print the sentence back.

You do not start Whisper yourself. The helper runs it in the background and restarts it if it stops.

Do not swap in the smaller `large-v3-turbo` model: it cannot translate Japanese into English, so the live words would stop working.

## Better accuracy

Put names and work words in `~/.local/share/meet-notes/words.txt`. Keep Japanese and English on separate lines: only the English lines are used for the live translation.

If a word is still heard wrong, add it to `fixes.txt` in the same folder as `heard = correct`, for example `heart fix = hotfix`.

To show a Japanese name with its English one, add it to `names.txt` in the same folder, for example `山田太郎 = Yamada`. It is then shown as 山田太郎 (Yamada).

## Where your data goes

- Audio is transcribed on your computer and is never uploaded.
- After the call, the transcript text and up to 20 screenshots are sent to Claude through your own account to write the notes.
- Notes are in `~/.claude/meetings`. Audio is in `~/.local/share/meet-notes/audio` and is kept until you delete it.

## If something is wrong

| Problem | Try |
| --- | --- |
| "Helper is off. Audio is kept" | The helper is not running. Start it (see Setup); the browser then sends what it kept |
| No pill in the call | Check the extension is on, then reload the Meet tab |
| "No sound from others yet" while people talk | Reload the Meet tab |
| No words appear | Open http://127.0.0.1:47823/status. If it does not answer, start the helper. If it does, look in `whisper.log` and check the model file is complete |
| A line says "Others" | Meet did not show who was speaking |
| The wrong person's name | Happens when people talk over each other |
| No English notes after the call | Check that `claude` works in a terminal, then read `helper.log` |

If the helper stops during a call, the browser keeps the audio and sends it when the helper is back.

## Files

- `audio-main.js`: records your voice and the others' voices in one-minute pieces
- `content.js`: the pill, live words, floating window, names and screenshots
- `background.js`: holds the audio until the helper has saved it

After changing a file, click reload on the extension's card.
