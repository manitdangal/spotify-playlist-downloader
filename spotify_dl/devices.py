"""Detect a phone on USB and put downloaded songs on it.

iPhone
    Songs go into the iPhone's own Music app (offline), the same way an iTunes
    sync does it: the songs are added to iTunes on this PC, then copied to the
    phone into a playlist with the same name. Needs desktop iTunes, which also
    installs Apple's USB driver ("Apple Mobile Device Service"). If it is
    missing, `install_apple_drivers()` downloads iTunes from apple.com, checks
    the file is signed by Apple Inc. and installs it.

Android
    Songs are copied into the phone's Music folder over USB file transfer
    (MTP, phone set to "File transfer"). If USB debugging is on and adb is
    installed, adb is used instead.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
ITUNES_URL = "https://www.apple.com/itunes/download/win64"
APPLE_VID = "VID_05AC"
_MUSIC_STORAGE_HINTS = ("internal", "phone", "storage", "card", "sd")

Log = Callable[[str], None]
SYNC_LIBRARY_HELP = (
    "The iPhone didn't accept the songs. This happens when Sync Library (iCloud "
    "Music) is on: on the iPhone go to Settings > Music and turn off Sync Library, "
    "then in iTunes open the phone's Summary page, tick 'Manually manage music and "
    "videos' and click Apply. Note: turning off Sync Library removes Apple Music "
    "songs you downloaded on the phone (you can download them again later)."
)


@dataclass
class Phone:
    kind: str          # "iphone" or "android"
    name: str
    via: str = ""      # android: "mtp" or "adb"
    ref: str = ""      # android adb serial


class DeviceError(Exception):
    pass


def _com_init():
    import pythoncom

    pythoncom.CoInitialize()
    return pythoncom


# ---------------------------------------------------------------- detection
def _apple_usb_names() -> list[str]:
    """Names of Apple USB devices plugged in (works even without drivers)."""
    try:
        import win32com.client

        wmi = win32com.client.GetObject("winmgmts:")
        rows = wmi.ExecQuery(
            "SELECT Name, DeviceID FROM Win32_PnPEntity "
            f"WHERE DeviceID LIKE 'USB\\\\{APPLE_VID}%' OR Name LIKE 'Apple iP%'"
        )
        return [r.Name or "" for r in rows]
    except Exception:  # noqa: BLE001
        return []


def iphone_plugged_in() -> str | None:
    names = _apple_usb_names()
    if not names:
        return None
    for n in names:
        if "iphone" in n.lower() or "ipad" in n.lower():
            return n
    # Apple vendor id, but no friendly name yet (driver missing)
    if any("apple" in n.lower() or "usb" in n.lower() for n in names):
        return "iPhone"
    return None


def apple_drivers_installed() -> bool:
    try:
        r = subprocess.run(["sc", "query", "Apple Mobile Device Service"],
                           capture_output=True, text=True, creationflags=_NO_WINDOW)
        return "SERVICE_NAME" in r.stdout
    except Exception:  # noqa: BLE001
        return False


def itunes_installed() -> bool:
    try:
        import winreg

        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"iTunes.Application\CLSID").Close()
        return True
    except Exception:  # noqa: BLE001
        return False


def _find_adb() -> str | None:
    p = shutil.which("adb")
    if p:
        return p
    sdk = Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
    return str(sdk) if sdk.exists() else None


def _adb_devices() -> list[tuple[str, str]]:
    adb = _find_adb()
    if not adb:
        return []
    try:
        r = subprocess.run([adb, "devices", "-l"], capture_output=True, text=True,
                           timeout=8, creationflags=_NO_WINDOW)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for line in r.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            model = next((p.split(":", 1)[1] for p in parts if p.startswith("model:")), parts[0])
            out.append((parts[0], model.replace("_", " ")))
    return out


def _mtp_music_folder(want_name: str | None = None):
    """Return (device name, Shell Folder of the phone's Music folder) or None."""
    import win32com.client

    shell = win32com.client.Dispatch("Shell.Application")
    this_pc = shell.Namespace(17)
    for dev in this_pc.Items():
        if dev.IsFileSystem:
            continue
        name = dev.Name
        if "iphone" in name.lower() or "ipad" in name.lower():
            continue
        if want_name and name != want_name:
            continue
        try:
            storages = dev.GetFolder.Items()
        except Exception:  # noqa: BLE001
            continue
        for st in storages:
            if not st.IsFolder:
                continue
            if not any(h in st.Name.lower() for h in _MUSIC_STORAGE_HINTS):
                continue
            try:
                for f in st.GetFolder.Items():
                    if f.IsFolder and f.Name.lower() == "music":
                        return name, f.GetFolder
            except Exception:  # noqa: BLE001
                continue
    return None


def detect() -> list[Phone]:
    """Phones connected right now. Must be called from a COM-initialised thread."""
    phones: list[Phone] = []
    ip = iphone_plugged_in()
    if ip:
        phones.append(Phone("iphone", ip if ip != "iPhone" else "iPhone"))
    try:
        found = _mtp_music_folder()
        if found:
            phones.append(Phone("android", found[0], via="mtp"))
    except Exception:  # noqa: BLE001
        pass
    if not any(p.kind == "android" for p in phones):
        for serial, model in _adb_devices():
            phones.append(Phone("android", model, via="adb", ref=serial))
    return phones


# ---------------------------------------------------------------- Android
def _push_android_mtp(phone: Phone, files: list[Path], album: str | None, log: Log) -> int:
    found = _mtp_music_folder(phone.name)
    if not found:
        raise DeviceError("Can't open the phone's Music folder. Unlock the phone and "
                          "choose 'File transfer' in its USB notification.")
    music = found[1]
    target = music
    if album:
        existing = {i.Name: i for i in music.Items()}
        if album not in existing:
            try:
                music.NewFolder(album)
                for _ in range(20):
                    time.sleep(0.25)
                    existing = {i.Name: i for i in music.Items()}
                    if album in existing:
                        break
            except Exception:  # noqa: BLE001
                pass
        if album in existing:
            target = existing[album].GetFolder
    have = {i.Name.lower() for i in target.Items()}
    sent = 0
    for f in files:
        if f.name.lower() in have or f.stem.lower() in have:
            continue
        log(f"Copying to {phone.name}: {f.name}")
        target.CopyHere(str(f), 4 | 16 | 1024)  # no progress UI, yes-to-all, no error UI
        # CopyHere returns before the copy ends; wait for the file to show up
        deadline = time.time() + 120
        while time.time() < deadline:
            names = {i.Name.lower() for i in target.Items()}
            if f.name.lower() in names or f.stem.lower() in names:
                break
            time.sleep(0.5)
        sent += 1
    return sent


def _push_android_adb(phone: Phone, files: list[Path], album: str | None, log: Log) -> int:
    adb = _find_adb()
    if not adb:
        raise DeviceError("adb not found")
    dest = "/sdcard/Music" + (f"/{album}" if album else "")
    subprocess.run([adb, "-s", phone.ref, "shell", "mkdir", "-p", dest],
                   capture_output=True, creationflags=_NO_WINDOW)
    sent = 0
    for f in files:
        log(f"Copying to {phone.name}: {f.name}")
        r = subprocess.run([adb, "-s", phone.ref, "push", str(f), f"{dest}/{f.name}"],
                           capture_output=True, text=True, creationflags=_NO_WINDOW)
        if r.returncode == 0:
            sent += 1
    # ask Android to index the new songs so they show up in music apps
    subprocess.run([adb, "-s", phone.ref, "shell", "content", "call", "--method",
                    "scan_volume", "--uri", "content://media", "--arg", "external_primary"],
                   capture_output=True, creationflags=_NO_WINDOW)
    return sent


# ---------------------------------------------------------------- iPhone
def _wait(status, pythoncom):
    while status is not None and getattr(status, "InProgress", False):
        pythoncom.PumpWaitingMessages()
        time.sleep(0.1)


def _user_playlist(obj):
    """Make sure we can call AddTrack/AddFile on a playlist object."""
    try:
        obj.AddTrack  # noqa: B018
        return obj
    except AttributeError:
        import win32com.client

        return win32com.client.CastTo(obj, "IITUserPlaylist")


def _push_iphone(files: list[Path], playlist: str | None, log: Log) -> int:
    if not itunes_installed():
        raise DeviceError("iTunes is needed to put songs on an iPhone. "
                          "Use 'Install Apple drivers' first.")
    pythoncom = _com_init()
    import win32com.client

    log("Starting iTunes...")
    app = win32com.client.Dispatch("iTunes.Application")

    # 1) add songs to the iTunes library on this PC
    tracks = []
    lib = app.LibraryPlaylist
    for f in files:
        log(f"Adding to iTunes: {f.name}")
        st = lib.AddFile(str(f.resolve()))
        _wait(st, pythoncom)
        if st is not None and st.Tracks is not None and st.Tracks.Count:
            tracks.append(st.Tracks.Item(1))

    # 2) find the iPhone in iTunes
    def find_device():
        for i in range(1, app.Sources.Count + 1):
            s = app.Sources.Item(i)
            if s.Kind == 2:  # ITSourceKindIPod: iPhone, iPad and iPod all show up as this
                return s
        return None

    device = None
    for attempt in range(2):
        for _ in range(40):
            device = find_device()
            if device is not None and device.Name:
                break
            log("Waiting for iTunes to see the iPhone (keep it unlocked)...")
            time.sleep(1.5)
        if device is not None and device.Name:
            break
        if attempt == 0:
            # iTunes sometimes misses a phone that was plugged in before it
            # started; a restart makes it look again.
            log("Restarting iTunes so it finds the iPhone...")
            try:
                app.Quit()
            except Exception:  # noqa: BLE001
                pass
            del app
            time.sleep(6)
            app = win32com.client.Dispatch("iTunes.Application")
            lib = app.LibraryPlaylist
            tracks = []
            for f in files:  # re-fetch track objects from the new iTunes instance
                st = lib.AddFile(str(f.resolve()))
                _wait(st, pythoncom)
                if st is not None and st.Tracks is not None and st.Tracks.Count:
                    tracks.append(st.Tracks.Item(1))
    if device is None:
        raise DeviceError("iTunes can't see the iPhone. Unlock it, tap 'Trust This "
                          "Computer', then try again.")
    log(f"Found {device.Name} in iTunes")

    # 3) copy songs to the phone, into a playlist with the same name
    name = playlist or "Spotify Downloads"
    try:
        pl = device.Playlists.ItemByName(name)
        if pl is None:
            pl = app.CreatePlaylistInSource(name, device)
        pl = _user_playlist(pl)
        have = set()
        for i in range(1, pl.Tracks.Count + 1):
            t = pl.Tracks.Item(i)
            have.add((t.Name.lower(), t.Artist.lower()))
        before = pl.Tracks.Count
        sent = 0
        for t in tracks:
            if (t.Name.lower(), t.Artist.lower()) in have:
                continue
            log(f"Copying to {device.Name}: {t.Artist} - {t.Name}")
            _wait(pl.AddTrack(t), pythoncom)
            sent += 1
    except Exception as e:  # noqa: BLE001
        sent, before, err = -1, 0, e
    else:
        err = None
    if sent > 0:
        # iTunes accepts the request even when the phone refuses music
        # (Sync Library on), so check the songs really arrived.
        for _ in range(60):
            if pl.Tracks.Count >= before + sent:
                return sent
            pythoncom.PumpWaitingMessages()
            time.sleep(1)
        raise DeviceError(SYNC_LIBRARY_HELP)
    if sent == 0:
        return 0
    raise DeviceError(f"{SYNC_LIBRARY_HELP} (iTunes said: {err})") from err


# ---------------------------------------------------------------- public
def send(phone: Phone, files: list[Path], playlist: str | None, log: Log = print) -> str:
    files = [f for f in files if f and f.exists()]
    if not files:
        return "No downloaded songs to send."
    _com_init()
    if phone.kind == "iphone":
        n = _push_iphone(files, playlist, log)
        return f"Sent {n} new songs to the iPhone (Music app, playlist \"{playlist or 'Spotify Downloads'}\")."
    if phone.via == "adb":
        n = _push_android_adb(phone, files, playlist, log)
    else:
        n = _push_android_mtp(phone, files, playlist, log)
    return f"Sent {n} new songs to {phone.name} (Music folder)."


def _signed_by_apple(path: Path) -> bool:
    lit = str(path).replace("'", "''")
    ps = (f"$s=Get-AuthenticodeSignature -LiteralPath '{lit}'; "
          "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -like '*O=Apple Inc.*') "
          "{ 'OK' } else { 'BAD' }")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       timeout=60, creationflags=_NO_WINDOW)
    return r.stdout.strip() == "OK"


def install_apple_drivers(log: Log = print, include_itunes: bool = True) -> str:
    """Install Apple's USB driver (and optionally iTunes) from apple.com.

    Downloads Apple's official installer, checks it is signed by Apple Inc.,
    extracts it, checks each package's Apple signature again, then installs
    "Apple Mobile Device Support" (the driver + service 3uTools and similar
    tools rely on) silently. iTunes itself is only installed when
    include_itunes is True. Everything runs in ONE elevated step, so Windows
    shows a single admin prompt.
    """
    have_driver = apple_drivers_installed()
    have_itunes = itunes_installed()
    if have_driver and (have_itunes or not include_itunes):
        return "Apple drivers are already installed."
    tmp = Path(tempfile.mkdtemp(prefix="appledrv_"))
    try:
        exe = tmp / "iTunes64Setup.exe"
        log("Downloading Apple's installer from apple.com...")
        req = urllib.request.Request(ITUNES_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r, open(exe, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            last = -1
            while chunk := r.read(1 << 20):
                f.write(chunk)
                got += len(chunk)
                if total and got * 100 // total != last:
                    last = got * 100 // total
                    log(f"Downloading Apple's installer... {last}%")
        log("Checking the installer is signed by Apple...")
        if not _signed_by_apple(exe):
            raise DeviceError("The downloaded installer is not signed by Apple, so it was not used.")

        log("Unpacking...")
        out = tmp / "x"
        out.mkdir()
        r = subprocess.run([str(exe), "/extract", str(out)], capture_output=True,
                           timeout=600, creationflags=_NO_WINDOW)
        driver = next(out.glob("AppleMobileDeviceSupport*.msi"), None)
        itunes = next(out.glob("iTunes*.msi"), None)
        if driver is None:
            raise DeviceError("Apple's installer didn't contain the driver package.")
        packages = []
        if not have_driver:
            packages.append(driver)
        if include_itunes and not have_itunes and itunes is not None:
            packages.append(itunes)
        for pkg in packages:
            if not _signed_by_apple(pkg):
                raise DeviceError(f"{pkg.name} is not signed by Apple, so it was not installed.")

        names = " and ".join("Apple drivers" if "Device" in p.name else "iTunes" for p in packages)
        log(f"Installing {names} (approve the one Windows prompt)...")
        lines = [f"$p = Start-Process msiexec.exe -ArgumentList '/i','\"{pkg}\"','/qn','/norestart' "
                 "-Wait -PassThru; if ($p.ExitCode -notin 0,3010) { exit $p.ExitCode }"
                 for pkg in packages]
        script = tmp / "install.ps1"
        script.write_text("\n".join(lines) + "\nexit 0\n", "utf-8")

        import win32con
        import win32event
        import win32process
        from win32com.shell import shell, shellcon

        try:
            info = shell.ShellExecuteEx(
                fMask=shellcon.SEE_MASK_NOCLOSEPROCESS, lpVerb="runas", lpFile="powershell.exe",
                lpParameters=f'-NoProfile -ExecutionPolicy Bypass -File "{script}"',
                nShow=win32con.SW_HIDE)
        except Exception as e:  # noqa: BLE001
            raise DeviceError("The Windows admin prompt was declined, so nothing was installed.") from e
        win32event.WaitForSingleObject(info["hProcess"], win32event.INFINITE)
        code = win32process.GetExitCodeProcess(info["hProcess"])
        if code != 0:
            raise DeviceError(f"Apple's installer stopped with error {code}.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not apple_drivers_installed():
        raise DeviceError("The install finished but the Apple driver isn't there. "
                          "Restart the PC and try again.")
    return f"{names} installed. Unplug and replug the iPhone."
