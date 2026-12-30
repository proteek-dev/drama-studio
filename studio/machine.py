"""Everything that differs between a Mac and a Windows PC: readings, programs, files and windows. The rest of the app is shared.

Works with Python's own library until the prerequisites are in; psutil is only needed once the app itself runs.
"""
import asyncio
import collections
import ctypes
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import psutil
except ImportError:  # the first run, before the libraries are installed
    psutil = None

WIN = os.name == "nt"
MAC = sys.platform == "darwin"
KIND = "Mac" if MAC else "PC"
FILES = "Finder" if MAC else "File Explorer"
SILENT = {"creationflags": 0x08000000} if WIN else {}  # CREATE_NO_WINDOW: no black boxes flashing up


async def run(*cmd, timeout=20):
    try:
        p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, **SILENT)
    except OSError:
        return ""
    try:
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        return ""
    return out.decode(errors="replace")


def ask(*cmd, timeout=20):
    """The same, for code that isn't asynchronous. Empty if the program is missing or fails."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, **SILENT).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def detach(cmd, log, cwd=None, env=None):
    """Starts a program that outlives this one, writing to a log file."""
    how = {"creationflags": 0x08000000 | 0x00000200} if WIN else {"start_new_session": True}
    Path(log).parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as f:
        return subprocess.Popen([str(c) for c in cmd], stdout=f, stderr=f, stdin=subprocess.DEVNULL, cwd=cwd, env=env, **how)


def nvidia_smi():
    return shutil.which("nvidia-smi") or str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe")


def step_back():
    """A render or the app itself always goes first."""
    if WIN:
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    else:
        os.nice(10)


# ---- what kind of computer is this ---------------------------------------------
def computer():
    """What the prerequisites screen needs to know. gpu is None when there is none this app can use."""
    if MAC:
        chip = ask("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string").strip()
        arm = ask("/usr/sbin/sysctl", "-n", "hw.optional.arm64").strip() == "1"
        memory = int(ask("/usr/sbin/sysctl", "-n", "hw.memsize").strip() or 0)
        return {"system": f"macOS {platform.mac_ver()[0]}", "ok": arm, "gpu": chip if arm else None, "vram": memory, "memory": memory, "driver": None, "shared": True}

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in ("total", "free", "a", "b", "c", "d", "e")]

    memory = 0
    if WIN:
        s = Status(length=ctypes.sizeof(Status))
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            memory = s.total
    cards = []
    for row in ask(nvidia_smi(), "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits").splitlines():
        part = [x.strip() for x in row.split(",")]
        if len(part) == 3 and part[1].isdigit():
            cards.append((int(part[1]) * 2**20, part[0], part[2]))
    best = max(cards, default=None)
    name = "Windows 11" if WIN and sys.getwindowsversion().build >= 22000 else f"Windows {platform.release()}" if WIN else platform.system()
    return {"system": name, "ok": WIN and platform.machine().upper() == "AMD64", "gpu": best and best[1], "vram": best[0] if best else 0, "memory": memory, "driver": best and best[2], "shared": False}


# ---- live readings ------------------------------------------------------------
async def reading(root):
    """One line of the GPU and memory charts."""
    if MAC:
        gpu, vm, sw = await asyncio.gather(
            run("/usr/sbin/ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"),
            run("/usr/bin/vm_stat"),
            run("/usr/sbin/sysctl", "-n", "vm.swapusage", "kern.memorystatus_vm_pressure_level"),
        )
        g = {k: int(v) for k, v in re.findall(r'"(Device Utilization %|In use system memory)"=(\d+)', gpu)}
        page = int((re.search(r"page size of (\d+)", vm) or [0, 16384])[1])
        p = {k: int(v) * page for k, v in re.findall(r'^"?([^":\n]+)"?:\s+(\d+)\.', vm, re.M)}
        used = p.get("Anonymous pages", 0) - p.get("Pages purgeable", 0) + p.get("Pages wired down", 0) + p.get("Pages occupied by compressor", 0)
        swap = re.search(r"used = ([\d.]+)M", sw)
        now = {"gpu": g.get("Device Utilization %"), "gpuMem": g.get("In use system memory"), "used": used, "swap": int(float(swap[1]) * 1048576) if swap else 0, "pressure": int(sw.split()[-1]) if sw.split() else 1}
    else:
        rows = [r.split(",") for r in (await run(nvidia_smi(), "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits")).splitlines()]
        cards = [(int(a), int(b) * 2**20) for a, b in rows if a.strip().isdigit() and b.strip().isdigit()] if all(len(r) == 2 for r in rows) else []
        m = psutil.virtual_memory()
        busy = max(cards, default=(None, None))
        free = m.available / m.total
        now = {"gpu": busy[0], "gpuMem": busy[1], "used": m.total - m.available, "swap": psutil.swap_memory().used, "pressure": 4 if free < 0.05 else 2 if free < 0.12 else 1}
    return {"t": round(time.time()), "total": psutil.virtual_memory().total, "disk": shutil.disk_usage(root).free, **now}


async def apps(ours):
    """The programs holding the most memory. ours: names for this app's own processes, {process id: name}."""
    sums = collections.Counter()
    if MAC:
        out = await run("/usr/bin/top", "-l", "1", "-o", "mem", "-n", "40", "-stats", "pid,mem,command")
        for pid, num, unit, name in re.findall(r"^\s*(\d+)\s+([\d.]+)([KMG])[+-]?\s+(.+?)\s*$", out, re.M):
            name = ours[int(pid)] if int(pid) in ours else "Safari and web views" if name.startswith(("com.apple.WebKit", "Safari")) else re.sub(r" (Helper|\().*", "", name)
            sums[name] += float(num) * {"K": 2**10, "M": 2**20, "G": 2**30}[unit]
    else:
        def look():
            for p in psutil.process_iter(["pid", "name", "memory_info"]):
                if p.info["memory_info"] and p.info["name"]:
                    sums[ours.get(p.info["pid"]) or re.sub(r"\.exe$", "", p.info["name"], flags=re.I)] += p.info["memory_info"].rss
        await asyncio.to_thread(look)
    return [{"name": k, "mem": int(v)} for k, v in sums.most_common(5)]


# ---- ComfyUI's process ------------------------------------------------------------
def running(pid, script):
    """Is this process id still the program we started, and not something that got its number later?"""
    try:
        return bool(pid) and any(Path(a) == Path(script) for a in psutil.Process(pid).cmdline() if a.endswith(".py"))
    except (psutil.Error, OSError):
        return False


def end(pid):
    """Stops a program and everything it started."""
    try:
        p = psutil.Process(pid)
        family = [*p.children(recursive=True), p]
    except psutil.Error:
        return
    for x in family:
        try:
            x.terminate()
        except psutil.Error:
            pass
    for x in psutil.wait_procs(family, timeout=8)[1]:
        try:
            x.kill()
        except psutil.Error:
            pass


# ---- windows, files and icons ---------------------------------------------------------
def reveal(path):
    if MAC:
        subprocess.Popen(["/usr/bin/open", "-R", str(path)])
    else:
        subprocess.Popen(f'explorer /select,"{path}"', **SILENT)


def open_window(url):
    """The studio in a window of its own when Chrome, Edge or Brave is here, otherwise in the usual browser."""
    if MAC:
        for app in ("Google Chrome", "Microsoft Edge", "Brave Browser"):
            if any((d / f"{app}.app").is_dir() for d in (Path("/Applications"), Path.home() / "Applications")):
                return subprocess.Popen(["/usr/bin/open", "-na", app, "--args", f"--app={url}", "--window-size=1320,900"])
        return subprocess.Popen(["/usr/bin/open", url])
    places = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")]
    for tail in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe", r"BraveSoftware\Brave-Browser\Application\brave.exe"):
        for p in filter(None, places):
            if (exe := Path(p) / tail).is_file():
                return subprocess.Popen([str(exe), f"--app={url}", "--window-size=1320,900"], **SILENT)
    os.startfile(url)


def downloads():
    """The Downloads folder, also when it was moved to another drive."""
    if WIN:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                where = Path(os.path.expandvars(winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]))
            if where.is_dir():
                return where
        except OSError:
            pass
    return Path.home() / "Downloads"


ICON_APP = """on run
	try
		do shell script "/bin/bash " & quoted form of START & " quiet 2>&1"
	on error said number n
		if n is 2 then return -- it has already said what is wrong
		if said contains "not permitted" then
			set said to "macOS didn't let Drama Studio open its own folder. Allow it in System Settings, Privacy & Security, Files & Folders, then open Drama Studio again."
		else
			set said to "Drama Studio didn't start. The reason is in studio/data/launch.log, in its folder."
		end if
		display dialog said with title "Drama Studio" buttons {"OK"} default button 1
	end try
end run
"""


def add_icon(root):
    """A Drama Studio icon that starts the app: in Applications on a Mac, in the Start menu and on the desktop on Windows. Returns where it is."""
    root = Path(root)
    art = root / "studio" / "icon"
    if MAC:
        ours = "app.dramastudio.local"
        for name in ("Drama Studio", "Drama Studio (local)"):  # another app may already have the first name: that one stays as it is
            app = Path.home() / "Applications" / f"{name}.app"
            inside = app / "Contents"
            if not app.exists() or (inside / "Info.plist").is_file() and ours.encode() in (inside / "Info.plist").read_bytes():
                break
        else:
            raise OSError("your Applications folder already has two other apps with this name")
        # A real little app, not a script: macOS only offers to open the Desktop, Documents and Downloads folders to those.
        with tempfile.TemporaryDirectory() as tmp:
            new = Path(tmp) / app.name
            subprocess.run(["/usr/bin/osacompile", "-o", new, "-"], input=ICON_APP.replace("START", json.dumps(str(root / "studio" / "start.sh"), ensure_ascii=False)), text=True, capture_output=True, check=True)
            inside = new / "Contents"
            about = plistlib.loads((inside / "Info.plist").read_bytes())
            why = "Drama Studio's folder is in here."
            about.update(CFBundleName="Drama Studio", CFBundleIdentifier=ours, CFBundleShortVersionString="1.0", CFBundleIconFile="icon",
                         NSDesktopFolderUsageDescription=why, NSDocumentsFolderUsageDescription=why, NSDownloadsFolderUsageDescription=why, NSRemovableVolumesUsageDescription=why)
            about.pop("CFBundleIconName", None)
            (inside / "Info.plist").write_bytes(plistlib.dumps(about))
            for old in ("applet.icns", "Assets.car"):
                (inside / "Resources" / old).unlink(missing_ok=True)
            shutil.copyfile(art / "icon.icns", inside / "Resources" / "icon.icns")
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", new], capture_output=True, check=True)
            app.parent.mkdir(exist_ok=True)
            if app.exists():
                shutil.rmtree(app)
            shutil.move(new, app)
        return f"the Applications folder in your home folder, as {app.stem}"
    script = (
        "$w = New-Object -ComObject WScript.Shell\n"
        "foreach ($d in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) {\n"
        "  if (-not $d) { continue }\n"
        "  $s = $w.CreateShortcut((Join-Path $d 'Drama Studio.lnk'))\n"
        "  $s.TargetPath = $env:DS_PYTHON; $s.Arguments = '\"' + $env:DS_LAUNCH + '\"'\n"
        "  $s.WorkingDirectory = $env:DS_ROOT; $s.IconLocation = $env:DS_ICON; $s.Save()\n}\n")
    env = {**os.environ, "DS_PYTHON": str(root / "runtime" / "python" / "pythonw.exe"), "DS_LAUNCH": str(root / "studio" / "launch.py"), "DS_ROOT": str(root), "DS_ICON": str(art / "icon.ico")}
    done = subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, capture_output=True, text=True, **SILENT)
    if done.returncode:
        raise OSError(done.stderr.strip()[-200:] or "Windows didn't create the shortcut")
    return "the Start menu and your desktop"


def python():
    """This app's own Python. pythonw, which has no window, is only for starting the app from its icon."""
    exe = Path(sys.executable)
    return exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe


def stay_awake():
    """Keeps the computer from falling asleep during the setup. Call what it returns to let it sleep again."""
    if MAC:
        p = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
        return p.terminate
    if WIN:  # counts for the thread that asked, so ask and release on the same one
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        return lambda: ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
    return lambda: None


def say(text, title="Drama Studio"):
    """A small message box, for when there is no page to show it on."""
    if MAC:
        ask("/usr/bin/osascript", "-e", "on run a", "-e", 'display dialog (item 1 of a) with title (item 2 of a) buttons {"OK"} default button 1', "-e", "end run", text, title, timeout=600)
    elif WIN:
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x40)
    else:
        print(text)
