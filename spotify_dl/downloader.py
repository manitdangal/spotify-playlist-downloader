"""Find each track on YouTube, download the audio, convert and tag it."""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Callable

import yt_dlp
from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TRCK, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover

from .spotify import UA, Track, track_details

FORMATS = {"mp3": ".mp3", "m4a": ".m4a"}
_BAD_WORDS = ("live", "cover", "remix", "karaoke", "instrumental", "sped up",
              "slowed", "reverb", "8d", "nightcore", "reaction", "lyrics video")
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def find_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("FFmpeg was not found.") from e


def safe_name(text: str) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text).strip().rstrip(".")
    return text[:150] or "untitled"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", " ", s.lower())


class _Quiet:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def _score(track: Track, entry: dict) -> float:
    title = _norm(entry.get("title") or "")
    channel = _norm(entry.get("channel") or entry.get("uploader") or "")
    want_title = _norm(track.title)
    score = 0.0
    words = [w for w in want_title.split() if len(w) > 1]
    if words:
        score += 40 * sum(w in title for w in words) / len(words)
    artist = _norm(track.artists[0]) if track.artists else ""
    if artist and (artist in title or artist in channel):
        score += 20
    if channel.endswith(" topic"):
        score += 15
    if "official audio" in title or "audio" in title:
        score += 5
    for bad in _BAD_WORDS:
        if bad in title and bad not in want_title:
            score -= 30
    dur = entry.get("duration")
    if dur and track.duration_ms:
        diff = abs(dur - track.duration_ms / 1000)
        score += max(0, 30 - diff * 2)
        if diff > 30:
            score -= 40
    return score


def find_on_youtube(track: Track) -> str | None:
    query = f"{track.artist} - {track.title}"
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True,
            "skip_download": True, "logger": _Quiet()}
    with yt_dlp.YoutubeDL(opts) as ydl:
        res = ydl.extract_info(f"ytsearch8:{query}", download=False)
    entries = [e for e in (res or {}).get("entries", []) if e and e.get("id")]
    if not entries:
        return None
    best = max(entries, key=lambda e: _score(track, e))
    return f"https://www.youtube.com/watch?v={best['id']}"


def _fetch_bytes(url: str) -> bytes | None:
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()
    except Exception:  # noqa: BLE001
        return None


def _square(data: bytes | None) -> bytes | None:
    """YouTube thumbnails are 4:3 with black bars: crop the middle square."""
    if not data:
        return data
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = img.size
        if abs(w - h) < 4:
            return data
        side = min(w, h * 3 // 4) if w > h else w
        left, top = (w - side) // 2, (h - side) // 2
        out = io.BytesIO()
        img.crop((left, top, left + side, top + side)).save(out, "JPEG", quality=92)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return data


def tag_file(path: Path, track: Track, fmt: str) -> None:
    cover = None
    if track.source_url and "/hqdefault.jpg" in track.cover_url:  # try the HD thumbnail first
        cover = _fetch_bytes(track.cover_url.replace("/hqdefault.jpg", "/maxresdefault.jpg"))
    cover = cover or _fetch_bytes(track.cover_url)
    if track.source_url:
        cover = _square(cover)
    if fmt == "mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        tags.add(TIT2(encoding=3, text=track.title))
        tags.add(TPE1(encoding=3, text=track.artist))
        if track.album:
            tags.add(TALB(encoding=3, text=track.album))
        if track.year:
            tags.add(TDRC(encoding=3, text=track.year))
        if track.number:
            tags.add(TRCK(encoding=3, text=str(track.number)))
        if cover:
            tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover))
        tags.save(path, v2_version=3)
    else:
        mp4 = MP4(path)
        mp4["\xa9nam"] = track.title
        mp4["\xa9ART"] = track.artist
        if track.album:
            mp4["\xa9alb"] = track.album
        if track.year:
            mp4["\xa9day"] = track.year
        if track.number:
            mp4["trkn"] = [(track.number, 0)]
        if cover:
            mp4["covr"] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_JPEG)]
        mp4.save()


def output_path(folder: Path, track: Track, fmt: str) -> Path:
    return folder / f"{safe_name(track.display)}{FORMATS[fmt]}"


def download_track(
    track: Track,
    folder: Path,
    fmt: str = "mp3",
    bitrate: str = "320k",
    on_status: Callable[[str], None] = lambda s: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Path:
    """Download one track. Returns the final file path. Raises on failure."""
    folder.mkdir(parents=True, exist_ok=True)
    out = output_path(folder, track, fmt)
    if out.exists() and out.stat().st_size > 0:
        on_status("Already downloaded")
        return out

    if track.source_url:  # YouTube link: download this exact video
        url = track.source_url
    else:
        on_status("Searching")
        track_details(track)
        url = find_on_youtube(track)
    if not url:
        raise RuntimeError("No match found on YouTube")
    if cancelled():
        raise RuntimeError("Cancelled")

    with tempfile.TemporaryDirectory(prefix="spdl_") as tmp:
        def hook(d):
            if cancelled():
                raise yt_dlp.utils.DownloadCancelled("Cancelled")
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                if total:
                    on_status(f"Downloading {d.get('downloaded_bytes', 0) * 100 // total}%")

        opts = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": os.path.join(tmp, "audio.%(ext)s"),
            "quiet": True, "no_warnings": True, "noplaylist": True,
            "progress_hooks": [hook], "logger": _Quiet(),
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            src = Path(ydl.prepare_filename(info))
        if not src.exists():
            found = list(Path(tmp).glob("audio.*"))
            if not found:
                raise RuntimeError("Download failed")
            src = found[0]

        on_status("Converting")
        tmp_out = Path(tmp) / f"out{FORMATS[fmt]}"
        if fmt == "mp3":
            codec = ["-c:a", "libmp3lame", "-b:a", bitrate]
        else:
            codec = ["-c:a", "aac", "-b:a", bitrate]
        cmd = [find_ffmpeg(), "-y", "-loglevel", "error", "-i", str(src), "-vn",
               *codec, str(tmp_out)]
        r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW)
        if r.returncode != 0:
            raise RuntimeError(f"FFmpeg failed: {r.stderr.strip()[:200]}")

        on_status("Tagging")
        tag_file(tmp_out, track, fmt)
        shutil.move(str(tmp_out), out)
    on_status("Done")
    return out


def write_m3u(folder: Path, name: str, files: list[Path]) -> Path:
    m3u = folder / f"{safe_name(name)}.m3u8"
    with open(m3u, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for p in files:
            f.write(p.name + "\n")
    return m3u
