"""In-app updates from the project's GitHub releases.

On start the app asks GitHub for the latest release. If its tag (e.g. v2.1.0)
is newer than this build, the window offers an update: the Setup.exe attached
to that release is downloaded, checked against the size and SHA-256 GitHub
reports, then run silently over the current install (settings are kept). The
installer closes this app and opens the new version when it's done.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__

REPO = "manitdangal/spotify-playlist-downloader"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "SpotifyPlaylistDownloader-Setup.exe"
CURRENT = __version__
# Only the installed .exe can update itself; running from source never offers it.
ENABLED = bool(getattr(sys, "frozen", False))


@dataclass
class Update:
    version: str
    url: str
    size: int
    sha256: str  # may be "" if GitHub didn't report one
    notes: str
    page: str


def _ver(text: str) -> tuple[int, ...]:
    parts = []
    for p in text.strip().lstrip("vV").split("."):
        digits = "".join(c for c in p if c.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts)


def is_newer(latest: str, current: str = None) -> bool:
    return _ver(latest) > _ver(current or CURRENT)


def check(timeout: float = 10) -> Update | None:
    """Return the newer release, or None (also on any network problem)."""
    if not ENABLED:
        return None
    try:
        req = urllib.request.Request(API, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "SpotifyPlaylistDownloader-updater",
        })
        with urllib.request.urlopen(req, timeout=timeout) as r:
            rel = json.load(r)
    except Exception:  # noqa: BLE001
        return None
    if rel.get("draft") or rel.get("prerelease"):
        return None
    tag = rel.get("tag_name", "")
    if not tag or not is_newer(tag):
        return None
    asset = next((a for a in rel.get("assets", []) if a.get("name") == ASSET), None)
    if not asset:
        return None
    digest = asset.get("digest") or ""
    return Update(
        version=tag.lstrip("vV"),
        url=asset["browser_download_url"],
        size=int(asset.get("size") or 0),
        sha256=digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else "",
        notes=rel.get("body") or "",
        page=rel.get("html_url") or f"https://github.com/{REPO}/releases/latest",
    )


def download(up: Update, progress: Callable[[float], None] = lambda f: None) -> Path:
    """Download and verify the installer; returns its path."""
    folder = Path(tempfile.gettempdir()) / "SpotifyPlaylistDownloader-update"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"SpotifyPlaylistDownloader-Setup-{up.version}.exe"
    part = dest.with_suffix(".part")
    h = hashlib.sha256()
    got = 0
    req = urllib.request.Request(up.url, headers={"User-Agent": "SpotifyPlaylistDownloader-updater"})
    with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
        total = up.size or int(r.headers.get("Content-Length") or 0)
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            if total:
                progress(min(got / total, 1.0))
    if up.size and got != up.size:
        part.unlink(missing_ok=True)
        raise RuntimeError("The download was incomplete. Try again.")
    if up.sha256 and h.hexdigest() != up.sha256:
        part.unlink(missing_ok=True)
        raise RuntimeError("The download didn't match the release (checksum). Try again.")
    os.replace(part, dest)
    return dest


def launch_installer(setup: Path) -> None:
    """Run the installer silently over this install. The caller should then quit."""
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                      "/CLOSEAPPLICATIONS"],
                     creationflags=flags, close_fds=True)
