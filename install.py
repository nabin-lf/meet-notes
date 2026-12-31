#!/usr/bin/env python3
"""Sets up Meet Notes on macOS, Linux or Windows. Safe to run again: it updates the
program and keeps your name, word lists, recordings and notes.
Start it with install.sh (macOS, Linux) or install.ps1 (Windows).
  --model NAME   large-v3-q5_0 (best, default), medium-q5_0 or small-q5_1 (for slow computers)
  --no-start     copy the files only
"""
import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

SRC = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
DIR = os.path.join(HOME, ".local", "share", "meet-notes")
SYSTEM = platform.system()
PYTHON = shutil.which("python3") or sys.executable  # sys.executable names one version and breaks on upgrades
ARM = platform.machine().lower() in ("arm64", "aarch64")
LABEL = "local.meet-notes"
STATUS = "http://127.0.0.1:47823/status"

# Only models that can translate: the large-v3-turbo ones cannot, so live words would stop.
MODELS = {"large-v3-q5_0": 1081140203, "medium-q5_0": 539212467, "small-q5_1": 190085487}
MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{}.bin"

WHISPER_URL = "https://github.com/ggml-org/whisper.cpp/releases/download/b5907/"
WHISPER = {  # (system, ARM) -> file and its SHA-256
    ("Linux", False): ("whisper-bin-ubuntu-x64.tar.gz", "a6199027fe5b4239c84171d2bca4c0ff44ec86a515494d5a39b237b212d429bd"),
    ("Linux", True): ("whisper-bin-ubuntu-arm64.tar.gz", "da2e86ac058e1db0281167355428665b82c0d92e4506d186a3894bec55ceefef"),
    ("Windows", False): ("whisper-bin-x64.zip", "ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b"),
    ("Windows", True): ("whisper-bin-win-cpu-arm64.zip", "4e522946827dcbc517d3cd7ee8d6cfe760e8143076924ac8513622694aa3ccfd"),
}
WHISPER_CUDA = ("whisper-bin-win-cuda-12.4.0-x64.zip", "34f872ce724ca1ff0a4afca481853e5ee74250f8cb22153e499f953562846039")

FFMPEG = {
    "brew": ["brew", "install", "ffmpeg"],
    "winget": ["winget", "install", "-e", "--id", "Gyan.FFmpeg", "--accept-source-agreements", "--accept-package-agreements"],
    "apt-get": ["sudo", "apt-get", "install", "-y", "ffmpeg", "libgomp1"],
    "dnf": ["sudo", "dnf", "install", "-y", "ffmpeg-free", "libgomp"],
    "pacman": ["sudo", "pacman", "-S", "--needed", "--noconfirm", "ffmpeg"],
    "zypper": ["sudo", "zypper", "install", "-y", "ffmpeg", "libgomp1"],
}


def run(*cmd, **kw):
    print("    $", " ".join(cmd))
    return subprocess.run(cmd, check=True, **kw)


def quiet(*cmd):
    return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def download(url, path):
    """Continues where an earlier try stopped."""
    have = os.path.getsize(path) if os.path.exists(path) else 0
    req = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416:  # nothing left to download; the caller checks the file
            return
        raise
    with r, open(path, "ab" if r.status == 206 else "wb") as f:
        done, total, shown = f.tell(), f.tell() + int(r.headers.get("Content-Length") or 0), -1
        while block := r.read(1 << 20):
            f.write(block)
            done += len(block)
            if total and done * 10 // total > shown:
                shown = done * 10 // total
                print(f"    {shown * 10}%", flush=True)


def server_works(folder):
    """The Linux build needs a recent glibc, so start it once before relying on it."""
    exe = shutil.which("whisper-server", path=folder)
    return bool(exe) and quiet(exe, "--help")


def install_whisper():
    folder = os.path.join(DIR, "whisper")
    if server_works(folder) or shutil.which("whisper-server"):
        return
    if SYSTEM == "Darwin":
        run("brew", "install", "whisper-cpp")
        return
    name, digest = WHISPER[SYSTEM, ARM]
    if SYSTEM == "Windows" and not ARM and quiet_gpu():
        name, digest = WHISPER_CUDA
    with tempfile.TemporaryDirectory() as tmp:
        pack, out = os.path.join(tmp, name), os.path.join(tmp, "out")
        download(WHISPER_URL + name, pack)
        with open(pack, "rb") as f:
            sha = hashlib.sha256()
            while block := f.read(1 << 20):
                sha.update(block)
        if sha.hexdigest() != digest:
            sys.exit("The Whisper download is damaged. Run this again.")
        if name.endswith(".zip"):
            with zipfile.ZipFile(pack) as z:
                z.extractall(out)
        else:
            with tarfile.open(pack) as t:
                t.extractall(out)
        shutil.rmtree(folder, ignore_errors=True)
        shutil.move(os.path.join(out, os.listdir(out)[0]), folder)
    if not server_works(folder):
        shutil.rmtree(folder, ignore_errors=True)
        sys.exit("The ready-made Whisper does not run on this system. Build whisper.cpp yourself, put "
                 "whisper-server on your PATH and run this again: https://github.com/ggml-org/whisper.cpp")


def quiet_gpu():
    return bool(shutil.which("nvidia-smi")) and quiet("nvidia-smi")


def install_tools():
    if not shutil.which("ffmpeg"):
        tool = next((t for t in FFMPEG if shutil.which(t)), None)
        if not tool:
            sys.exit("Install ffmpeg, then run this again.")
        cmd = FFMPEG[tool]
        if cmd[0] == "sudo" and os.geteuid() == 0:
            cmd = cmd[1:]
        run(*cmd)
        if SYSTEM == "Windows":  # winget changes the saved PATH, not the one of this window
            add_saved_path()
        if not shutil.which("ffmpeg"):
            sys.exit("ffmpeg is installed but not found yet. Open a new terminal and run this again.")
    install_whisper()


def add_saved_path():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        os.environ["PATH"] += os.pathsep + os.path.expandvars(winreg.QueryValueEx(key, "Path")[0])


def copy_files():
    os.makedirs(os.path.join(DIR, "models"), exist_ok=True)
    if os.path.realpath(SRC) == os.path.realpath(DIR):
        return
    for f in ("helper.py", "viewer.py", "README.md", "install.py", "install.sh", "install.ps1"):
        shutil.copy2(os.path.join(SRC, f), DIR)
    shutil.copytree(os.path.join(SRC, "extension"), os.path.join(DIR, "extension"), dirs_exist_ok=True)
    for f in ("words.txt", "fixes.txt", "names.txt"):
        if not os.path.exists(os.path.join(DIR, f)):
            shutil.copy2(os.path.join(SRC, f), DIR)


def ask_name():
    path = os.path.join(DIR, "name.txt")
    if not os.path.exists(path) or not os.path.getsize(path):
        if not sys.stdin.isatty():
            sys.exit(f"Write your name, exactly as Google Meet shows it, into {path} and run this again.")
        name = input("    Your name exactly as Google Meet shows it: ").strip()
        if not name:
            sys.exit("A name is needed.")
        with open(path, "w", encoding="utf-8") as f:
            f.write(name + "\n")


def get_model(name):
    path = os.path.join(DIR, "models", f"ggml-{name}.bin")
    if not os.path.exists(path) or os.path.getsize(path) != MODELS[name]:
        download(MODEL_URL.format(name), path + ".part")
        if os.path.getsize(path + ".part") != MODELS[name]:
            sys.exit("The download is incomplete. Run this again.")
        os.replace(path + ".part", path)
    with open(os.path.join(DIR, "model.txt"), "w") as f:
        f.write(name + "\n")


def start_mac():
    import plistlib
    plist = os.path.join(HOME, "Library", "LaunchAgents", f"{LABEL}.plist")
    os.makedirs(os.path.dirname(plist), exist_ok=True)
    with open(plist, "wb") as f:
        plistlib.dump({
            "Label": LABEL, "RunAtLoad": True, "KeepAlive": True,
            "ProgramArguments": [PYTHON, "-X", "utf8", os.path.join(DIR, "helper.py")],
            "EnvironmentVariables": {"PATH": service_path(), "HOME": HOME},
            "StandardErrorPath": os.path.join(DIR, "helper.log")}, f)
    domain = f"gui/{os.getuid()}"
    quiet("launchctl", "bootout", f"{domain}/{LABEL}")
    time.sleep(1)
    run("launchctl", "bootstrap", domain, plist)


def service_path():
    """Where this terminal finds claude and ffmpeg: a login service knows neither."""
    found = [os.path.dirname(p) for p in map(shutil.which, ("claude", "node", "ffmpeg", "whisper-server")) if p]
    return os.pathsep.join(dict.fromkeys(found + [os.path.join(HOME, ".local", "bin"), "/usr/local/bin", "/usr/bin", "/bin"]))


def start_linux():
    if not (shutil.which("systemctl") and quiet("systemctl", "--user", "show-environment")):
        print("    No systemd here. Start the helper yourself, and add this to your startup programs:")
        print(f"    {PYTHON} -X utf8 {DIR}/helper.py --keep-running")
        return False
    unit = os.path.join(HOME, ".config", "systemd", "user", "meet-notes.service")
    os.makedirs(os.path.dirname(unit), exist_ok=True)
    with open(unit, "w", encoding="utf-8") as f:
        f.write(f"""[Unit]
Description=Meet Notes helper

[Service]
ExecStart="{PYTHON}" -X utf8 "{DIR}/helper.py"
Environment="PATH={service_path()}"
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
""")
    run("systemctl", "--user", "daemon-reload")
    run("systemctl", "--user", "enable", "meet-notes.service")
    run("systemctl", "--user", "restart", "meet-notes.service")
    return True


def stop_windows():
    """Also needed before copying: Windows locks programs that are running."""
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and "
                    "($_.CommandLine -like '*meet-notes*helper.py*' -or $_.CommandLine -like '*whisper-server*--port 47824*') } | "
                    "Sort-Object { $_.CommandLine -notlike '*--keep-running*' } | "
                    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"])


def start_windows():
    import winreg
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    cmd = [pythonw, "-X", "utf8", os.path.join(DIR, "helper.py"), "--keep-running"]
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
        winreg.SetValueEx(key, "MeetNotes", 0, winreg.REG_SZ, subprocess.list2cmdline(cmd))
    subprocess.Popen(cmd, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    saved = os.path.join(DIR, "model.txt")
    last = open(saved).read().strip() if os.path.exists(saved) else "large-v3-q5_0"
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=MODELS, default=last)
    ap.add_argument("--no-start", action="store_true")
    args = ap.parse_args()
    if SYSTEM not in ("Darwin", "Linux", "Windows"):
        sys.exit("This needs macOS, Linux or Windows.")
    if SYSTEM == "Windows" and not args.no_start:
        stop_windows()

    print("1/5 Program files", flush=True)
    copy_files()
    print("2/5 Whisper and audio tools", flush=True)
    install_tools()
    if not shutil.which("claude"):
        print("    Claude Code is missing. Recording works, but no English notes until you install it and sign in.")
    print("3/5 Your name", flush=True)
    ask_name()
    print(f"4/5 Speech model {args.model} ({MODELS[args.model] / 1e9:.1f} GB, once)", flush=True)
    get_model(args.model)
    print("5/5 Server", flush=True)
    if args.no_start:
        print("Files are ready. The server was not started.")
        return
    if {"Darwin": start_mac, "Linux": start_linux, "Windows": start_windows}[SYSTEM]() is not False:
        for _ in range(30):
            time.sleep(1)
            try:
                urllib.request.urlopen(STATUS, timeout=2).close()
                break
            except OSError:
                pass
        else:
            sys.exit(f"The server did not answer. See {os.path.join(DIR, 'helper.log')}")
        print("\nThe server is running: http://127.0.0.1:47823/")
    ext = os.path.join(DIR, "extension")
    print("Last step, in the browser you use for Meet (Chrome, Edge, Brave, Dia, Arc, Vivaldi, Opera):")
    print("  open chrome://extensions, turn on Developer mode,")
    print(f"    click Load unpacked and choose {ext}")


if __name__ == "__main__":
    main()
