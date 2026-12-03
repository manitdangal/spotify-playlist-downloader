"""Read track lists from public Spotify links.

Uses Spotify's public embed pages, so no Spotify account or API key is needed.
Works for public playlists, albums and single tracks.
"""
from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass, field

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
_LINK_RE = re.compile(
    r"(?:open\.spotify\.com/(?:intl-[a-z]{2}/)?(?:embed/)?|spotify:)"
    r"(playlist|album|track)[/:]([A-Za-z0-9]{22})"
)
_NEXT_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S
)


@dataclass
class Track:
    id: str
    title: str
    artists: list[str]
    duration_ms: int
    album: str = ""
    cover_url: str = ""
    year: str = ""
    number: int = 0
    source_url: str = ""  # exact video to download (YouTube links); empty = search

    @property
    def artist(self) -> str:
        return ", ".join(self.artists)

    @property
    def display(self) -> str:
        return f"{self.artist} - {self.title}"


@dataclass
class Collection:
    kind: str
    name: str
    owner: str
    cover_url: str
    tracks: list[Track] = field(default_factory=list)
    source: str = "spotify"


class SpotifyError(Exception):
    pass


def parse_link(link: str) -> tuple[str, str]:
    m = _LINK_RE.search(link.strip())
    if not m:
        raise SpotifyError(
            "That doesn't look like a Spotify or YouTube playlist, album or track link."
        )
    return m.group(1), m.group(2)


def _entity(kind: str, sid: str) -> dict:
    url = f"https://open.spotify.com/embed/{kind}/{sid}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            html = r.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        raise SpotifyError(f"Could not reach Spotify: {e}") from e
    m = _NEXT_RE.search(html)
    if not m:
        raise SpotifyError("Spotify returned an unexpected page. Is the link public?")
    try:
        return json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError, json.JSONDecodeError) as e:
        raise SpotifyError("This playlist is private or no longer exists.") from e


def _best_image(images: list[dict]) -> str:
    if not images:
        return ""
    best = max(images, key=lambda i: (i.get("maxWidth") or i.get("width") or 0))
    return best.get("url", "")


def track_details(track: Track) -> Track:
    """Fill in cover art and release year from the track's own page."""
    try:
        e = _entity("track", track.id)
    except SpotifyError:
        return track
    if not track.cover_url:
        track.cover_url = _best_image((e.get("visualIdentity") or {}).get("image", []))
    iso = (e.get("releaseDate") or {}).get("isoString") or ""
    if iso and not track.year:
        track.year = iso[:4]
    if e.get("artists"):
        track.artists = [a["name"] for a in e["artists"] if a.get("name")] or track.artists
    return track


def fetch(link: str) -> Collection:
    from . import youtube

    if youtube.is_youtube(link):
        return youtube.fetch(link)
    kind, sid = parse_link(link)
    e = _entity(kind, sid)
    cover = ""
    sources = (e.get("coverArt") or {}).get("sources") or []
    if sources:
        cover = sources[0].get("url", "")
    if not cover:
        cover = _best_image((e.get("visualIdentity") or {}).get("image", []))

    name = e.get("name") or e.get("title") or "Spotify"
    if kind == "track":
        t = Track(
            id=e["id"],
            title=e.get("title") or e.get("name", ""),
            artists=[a["name"] for a in e.get("artists", [])],
            duration_ms=e.get("duration", 0),
            cover_url=cover,
            year=((e.get("releaseDate") or {}).get("isoString") or "")[:4],
        )
        return Collection("track", t.display, t.artist, cover, [t])

    tracks: list[Track] = []
    for i, it in enumerate(e.get("trackList", []), 1):
        uri = it.get("uri", "")
        if not uri.startswith("spotify:track:"):
            continue  # skip podcast episodes and local files
        artists = [a.strip() for a in (it.get("subtitle") or "").split(",") if a.strip()]
        tracks.append(
            Track(
                id=uri.rsplit(":", 1)[-1],
                title=it.get("title", ""),
                artists=artists,
                duration_ms=it.get("duration", 0),
                album=name if kind == "album" else "",
                cover_url=cover if kind == "album" else "",
                year=((e.get("releaseDate") or {}).get("isoString") or "")[:4]
                if kind == "album"
                else "",
                number=i,
            )
        )
    owner = e.get("subtitle") or ""
    return Collection(kind, name, owner, cover, tracks)
