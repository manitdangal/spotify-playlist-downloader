"""Read track lists from YouTube and YouTube Music links (playlists, albums, videos).

Each track keeps the exact video URL, so downloading skips the search step.
"""
from __future__ import annotations

import re

import yt_dlp

from .spotify import Collection, SpotifyError, Track

_YT_RE = re.compile(r"(?:^|//)(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/", re.I)
_NOISE = re.compile(
    r"\s*[\(\[][^\)\]]*\b(?:official|oficial|video|v[ií]deo|audio|lyrics?|letra|visuali[sz]er|"
    r"remaster(?:ed)?|hd|hq|4k|mv|m/v|performance|explicit|clip)\b[^\)\]]*[\)\]]",
    re.I,
)


class _Quiet:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def is_youtube(link: str) -> bool:
    return bool(_YT_RE.search(link.strip()))


def _artist_title(title: str, channel: str, artist: str = "", track: str = "") -> tuple[str, list[str]]:
    """Best guess of (song title, artists) from what YouTube gives us."""
    if track and artist:
        return track, [a.strip() for a in re.split(r",|&", artist) if a.strip()]
    title = _NOISE.sub("", title or "").strip()
    channel = re.sub(r"\s*-\s*Topic$|VEVO$|\s*Of(?:f)?icial$", "", channel or "", flags=re.I).strip()
    if " - " in title:
        left, right = title.split(" - ", 1)
        return right.strip(), [a.strip() for a in re.split(r",|&| x ", left) if a.strip()]
    return title or "Unknown", [channel] if channel else ["Unknown artist"]


def _thumb(entry: dict) -> str:
    thumbs = entry.get("thumbnails") or []
    if thumbs:
        best = max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
        if best.get("url"):
            return best["url"].split("?")[0] if "ytimg" in best["url"] else best["url"]
    vid = entry.get("id")
    return f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else ""


def _track(entry: dict, number: int = 0) -> Track | None:
    vid = entry.get("id")
    if not vid or len(vid) != 11:
        return None
    title, artists = _artist_title(entry.get("title", ""),
                                   entry.get("channel") or entry.get("uploader") or "",
                                   entry.get("artist") or entry.get("creator") or "",
                                   entry.get("track") or "")
    return Track(
        id=vid, title=title, artists=artists,
        duration_ms=int((entry.get("duration") or 0) * 1000),
        album=entry.get("album") or "",
        cover_url=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        year=str(entry.get("release_year") or (entry.get("upload_date") or "")[:4]),
        number=number,
        source_url=f"https://www.youtube.com/watch?v={vid}",
    )


def fetch(link: str) -> Collection:
    link = link.strip()
    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "extract_flat": "in_playlist", "logger": _Quiet()}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(link, download=False)
    except Exception as e:  # noqa: BLE001
        msg = str(e).split(": ", 1)[-1][:160]
        raise SpotifyError(f"Couldn't read that YouTube link: {msg}") from e
    if not info:
        raise SpotifyError("Couldn't read that YouTube link.")

    entries = info.get("entries")
    if entries is None:  # a single video
        t = _track(info)
        if not t:
            raise SpotifyError("That YouTube video can't be downloaded.")
        return Collection("track", t.display, t.artist, _thumb(info), [t], source="youtube")

    tracks = [t for t in (_track(e, i) for i, e in enumerate(entries, 1) if e) if t]
    if not tracks:
        raise SpotifyError("That YouTube playlist is empty or private.")
    name = re.sub(r"^Album - ", "", info.get("title") or "YouTube playlist")
    kind = "album" if (info.get("title") or "").startswith("Album - ") else "playlist"
    owner = re.sub(r"\s*-\s*Topic$", "", info.get("channel") or info.get("uploader") or "YouTube")
    if kind == "album":
        for t in tracks:
            t.album = t.album or name
    cover = _thumb(info) or tracks[0].cover_url
    return Collection(kind, name, owner, cover, tracks, source="youtube")
