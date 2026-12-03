"""Put songs into the iPhone's own Music app, without iTunes.

Talks to the phone's sync service (com.apple.atc) directly, through Apple's
USB driver service ("Apple Mobile Device Service"), using pymobiledevice3 for
the USB/lockdown/AFC layers. This is the same path Apple's own host software
(iTunes / Apple Devices) and tools like 3uTools use.

The protocol, the operation format and the signing calculation follow the
public, MIT-licensed research and implementation in rustunes
(https://github.com/fbiba/rustunes, docs/02-atc-sync-protocol.md and
crates/music-protocol/src/protocol/signing.rs). This file is an independent
Python implementation of that published description.

Safety rules followed here (from that research):
- Never send a "reset" sync, only a delta that adds songs.
- Reuse the phone's existing library identity, anchors and database IDs.
- Stop before any change if anything looks unexpected (session numbers,
  anchors, staging folder not empty, unknown Grappa reply).
- Never overwrite an existing file on the phone.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import hmac
import inspect
import json
import os
import plistlib
import random
import socket
import sqlite3
import string
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

Log = Callable[[str], None]

# ---------------------------------------------------------------- signing
# Fixed host Grappa request and signing constants (rustunes signing.rs, MIT).
HOST_REQUEST = bytes([
    0x01, 0x01, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11,
    0x11, 0x11, 0x04, 0x40, 0xbc, 0x27, 0x85, 0xe0, 0xdb, 0xf1, 0x66, 0x36, 0x1e, 0x07, 0x98, 0x0a,
    0x5e, 0xa4, 0x8d, 0xba, 0x95, 0xb3, 0xb8, 0xea, 0x26, 0x5d, 0x62, 0xae, 0xfe, 0xa5, 0x1b, 0xb7,
    0xb1, 0x90, 0xe0, 0xb7, 0x71, 0x26, 0x29, 0x0a, 0xd3, 0x9b, 0xb1, 0x3f, 0xec, 0xc0, 0x8c, 0x25,
    0xa9, 0x56, 0x1c, 0x51, 0x7a, 0xc1, 0x1e, 0x64, 0x90, 0x5d, 0xa0, 0x29, 0xe6, 0x1b, 0xdf, 0xd0,
    0xba, 0x22, 0xc3, 0x13,
])
_WRAP_KEY = bytes.fromhex("7776eb98ab6ce602e8e892e41ba7e915")
_KEY_XOR = bytes.fromhex("c6c7c4c5cacbc8c9cecfcccdb2b3b0b1")
_TAG_XOR = bytes.fromhex("f9fafbfcfdfefff0f1f2f3f4f5f6f7e8e9eaebec")
MAX_OPERATION_BYTES = 4 * 1024 * 1024


class SyncError(Exception):
    pass


class Signer:
    """Signs operation files for one session, from the phone's Grappa reply."""

    def __init__(self, reply: bytes):
        if len(reply) != 83 or reply[:2] != b"\x01\x01" or reply[18] != 0x40:
            raise SyncError("The iPhone answered the security handshake in an unknown way; "
                            "nothing was changed.")
        dec = Cipher(algorithms.AES(b"\x95" * 16), modes.CBC(reply[2:18])).decryptor()
        d = dec.update(reply[19:83]) + dec.finalize()
        k = bytes(d[1 + i] ^ d[39 + i] ^ _KEY_XOR[i] for i in range(16))
        enc = Cipher(algorithms.AES(_WRAP_KEY), modes.ECB()).encryptor()
        self.key = enc.update(k) + enc.finalize()
        self.tag_mask = bytes(d[18 + i] ^ _TAG_XOR[i] for i in range(20))

    def sign(self, operation: bytes) -> bytes:
        if not 0 < len(operation) <= MAX_OPERATION_BYTES:
            raise SyncError("Too much data for one sync session.")
        tag = hmac.new(self.key, operation, hashlib.sha1).digest()
        return b"\x01" + bytes(t ^ m for t, m in zip(tag, self.tag_mask))


# ---------------------------------------------------------------- helpers
async def _aw(x):
    return await x if inspect.isawaitable(x) else x


def _signed64(v: int) -> int:
    v &= (1 << 64) - 1
    return v - (1 << 64) if v >= 1 << 63 else v


def _new_pid(taken: set[int]) -> int:
    while True:
        v = _signed64(random.getrandbits(64))
        if abs(v) > 1000 and v not in taken:
            taken.add(v)
            return v


def _sort_text(s: str) -> str:
    low = s.lower()
    for art in ("the ", "a ", "an "):
        if low.startswith(art) and len(s) > len(art):
            return s[len(art):]
    return s


@dataclass
class Song:
    path: Path
    title: str
    artist: str
    album: str = ""
    album_artist: str = ""
    genre: str = ""
    year: int = 0
    track_number: int = 0
    kind: str = "MPEG audio file"
    ext: str = ".mp3"
    audio_format: int = 301
    bit_rate: int = 0
    sample_rate: float = 44100.0
    channels: int = 2
    samples: int = 0
    pid: int = 0
    sha1: str = ""

    @property
    def total_time_ms(self) -> int:
        return int(self.samples * 1000 // self.sample_rate) if self.sample_rate else 0


def read_song(path: Path) -> Song:
    """Read the tags and audio facts the phone needs. Supports MP3 and AAC (.m4a)."""
    import mutagen
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4

    ext = path.suffix.lower()
    sha1 = hashlib.sha1(path.read_bytes()).hexdigest()
    if ext == ".mp3":
        f = MP3(path)
        info = f.info
        if info.layer != 3:
            raise SyncError(f"{path.name}: only MPEG Layer III MP3 files are supported.")
        fmt = {1: 301, 2: 302, 2.5: 303}.get(info.version, 301)
        tags = f.tags or {}

        def t(k):
            v = tags.get(k)
            return str(v.text[0]) if v is not None and getattr(v, "text", None) else ""
        title, artist, album = t("TIT2"), t("TPE1"), t("TALB")
        album_artist, genre = t("TPE2"), t("TCON")
        year = t("TDRC")[:4]
        trck = t("TRCK").split("/")[0]
        song = Song(path, title or path.stem, artist, album, album_artist, genre,
                    int(year) if year.isdigit() else 0, int(trck) if trck.isdigit() else 0,
                    "MPEG audio file", ".mp3", fmt, int(info.bitrate // 1000),
                    float(info.sample_rate), int(info.channels),
                    int(round(info.length * info.sample_rate)), sha1=sha1)
    elif ext in (".m4a", ".aac", ".mp4"):
        f = MP4(path)
        info = f.info
        codec = getattr(info, "codec", "")
        if codec and not codec.startswith("mp4a"):
            raise SyncError(f"{path.name}: only AAC .m4a files are supported (this is {codec}).")
        tags = f.tags or {}

        def t(k):
            v = tags.get(k)
            return str(v[0]) if v else ""
        trkn = tags.get("trkn")
        year = t("\xa9day")[:4]
        song = Song(path, t("\xa9nam") or path.stem, t("\xa9ART"), t("\xa9alb"), t("aART"),
                    t("\xa9gen"), int(year) if year.isdigit() else 0,
                    int(trkn[0][0]) if trkn else 0, "AAC audio file", ".m4a", 502,
                    int(info.bitrate // 1000), float(info.sample_rate), int(info.channels),
                    int(round(info.length * info.sample_rate)), sha1=sha1)
    else:
        mutagen.File(path)  # raise a clear error for unreadable files
        raise SyncError(f"{path.name}: the iPhone sync supports MP3 and AAC (.m4a) files.")
    if not song.samples:
        raise SyncError(f"{path.name}: could not read the song length.")
    return song


def _insert_op(s: Song, album_pid: int, artist_pid: int, now: dt.datetime) -> dict:
    item = {"title": s.title, "sort_name": _sort_text(s.title),
            "artist": s.artist, "album": s.album, "genre": s.genre,
            "album_pid": album_pid, "artist_pid": artist_pid,
            "total_time_ms": s.total_time_ms, "is_song": True, "remember_bookmark": False,
            "date_created": now, "date_modified": now, "artwork_checksum": 0,
            "disc_number": 1}
    if s.artist:
        item["sort_artist"] = s.artist
    if s.album:
        item["sort_album"] = _sort_text(s.album)
    if s.album_artist:
        item["album_artist"] = s.album_artist
        item["sort_album_artist"] = s.album_artist
    if s.track_number:
        item["track_number"] = s.track_number
    if s.year:
        item["year"] = s.year
    avf = {"audio_format": s.audio_format, "sample_rate": float(s.sample_rate),
           "bit_rate": s.bit_rate, "duration": s.samples, "channels": s.channels}
    return {"operation": "insert_track", "pid": s.pid, "item": item,
            "item_stats": {"play_count_user": 0, "skip_count_user": 0,
                           "play_count_recent": 0, "skip_count_recent": 0,
                           "has_been_played": False},
            "avformat_info": avf, "location": {"kind": s.kind}}


def _playlist_op(pid: int, name: str, members: list[int], created: dt.datetime,
                 now: dt.datetime) -> dict:
    return {"operation": "insert_playlist", "pid": pid,
            "container": {"name": name, "date_created": created, "date_modified": now},
            "container_ui": {"play_order": 1, "album_field_order": 0, "repeat_mode": 0,
                             "is_reversed": False, "shuffle_items": False,
                             "has_been_shuffled": False},
            "item_to_container": members}


# ---------------------------------------------------------------- local memory
STATE_DIR = Path(os.environ.get("APPDATA", Path.home())) / "SpotifyPlaylistDownloader" / "iphone"


def _load_state(udid: str) -> dict:
    try:
        return json.loads((STATE_DIR / f"{udid}.json").read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return {"tracks": {}, "playlists": {}}


def _save_state(udid: str, state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_DIR / f"{udid}.json.tmp"
    tmp.write_text(json.dumps(state, indent=1), "utf-8")
    tmp.replace(STATE_DIR / f"{udid}.json")


# ---------------------------------------------------------------- ATC link
class AtcLink:
    def __init__(self, svc, log: Log):
        self.svc = svc
        self.log = log

    async def send(self, msg: dict) -> None:
        body = plistlib.dumps(msg, fmt=plistlib.FMT_BINARY)
        await _aw(self.svc.sendall(struct.pack("<I", len(body)) + body))

    async def recv(self, timeout: float = 60) -> dict:
        hdr = await asyncio.wait_for(_aw(self.svc.recvall(4)), timeout)
        n = struct.unpack("<I", hdr)[0]
        if n > 16 * 1024 * 1024:
            raise SyncError("The iPhone sent an oversized message.")
        body = await asyncio.wait_for(_aw(self.svc.recvall(n)), timeout)
        return plistlib.loads(body)

    async def wait_for(self, command: str, timeout: float = 60, session: int | None = None) -> dict:
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while True:
            left = end - loop.time()
            if left <= 0:
                raise SyncError(f"The iPhone didn't answer in time (waiting for {command}).")
            m = await self.recv(left)
            c = m.get("Command")
            if c == "Ping":
                await self.send({"Session": m.get("Session", 2), "Command": "Pong"})
                continue
            if c == "SyncFailed":
                raise SyncError(f"The iPhone refused the sync (error {m.get('Params', {}).get('ErrorCode')}).")
            if c == "IdleExit":
                raise SyncError("The iPhone closed the connection.")
            if c == command:
                return m


def _check_allowed(m: dict) -> None:
    p = m.get("Params", {})
    if p.get("DataProtected"):
        raise SyncError("Unlock the iPhone, then try again.")
    if not p.get("ManualSync", False):
        raise SyncError("The iPhone is busy syncing with another program (close iTunes / "
                        "Apple Devices / 3uTools) and try again.")
    if "Music" in (p.get("DisabledAssetTypes") or []):
        raise SyncError("The iPhone won't take music from a computer because Sync Library "
                        "(iCloud Music) is on. On the iPhone: Settings > Music > turn off "
                        "Sync Library, then try again.")


# ---------------------------------------------------------------- phone library
@dataclass
class PhoneLibrary:
    udid: str
    name: str
    product: str
    ios: str
    library_id: str          # "" when the phone has no host library yet
    prefs_ids: tuple[int, int] | None
    db_pid: int              # 0 when the phone has no db_info row yet
    container_pid: int
    anchor: int
    host_synced_rows: int
    taken_pids: set[int] = field(default_factory=set)
    existing: dict[tuple[str, str], int] = field(default_factory=dict)


async def _get(afc, path: str) -> bytes | None:
    try:
        return await _aw(afc.get_file_contents(path))
    except Exception:  # noqa: BLE001
        return None


async def _read_library(ld, afc) -> PhoneLibrary:
    vals = getattr(ld, "all_values", {}) or {}
    prefs = await _get(afc, "iTunes_Control/iTunes/iTunesPrefs")
    if prefs is None:  # Apple's host accepts the plist alone
        pl = await _get(afc, "iTunes_Control/iTunes/iTunesPrefs.plist")
        if pl:
            try:
                prefs = plistlib.loads(pl).get("iPodPrefs")
            except Exception:  # noqa: BLE001
                prefs = None
    prefs_ids = None
    library_id = ""
    if prefs and len(prefs) == 1232 and prefs[:4] == b"frpd":
        cat, user = struct.unpack_from("<QQ", prefs, 12)
        prefs_ids = (cat, user)
        if prefs[8] == 1 and cat and user and cat ^ user:
            library_id = f"{cat ^ user:016X}"
    tmp = Path(tempfile.mkdtemp(prefix="ml_"))
    try:
        got_db = False
        for n in ("MediaLibrary.sqlitedb", "MediaLibrary.sqlitedb-wal", "MediaLibrary.sqlitedb-shm"):
            data = await _get(afc, f"iTunes_Control/iTunes/{n}")
            if data is not None:
                (tmp / n).write_bytes(data)
                got_db = got_db or n.endswith("sqlitedb")
        if not got_db:
            raise SyncError("The iPhone's Music library doesn't exist yet. Open the Music app on "
                            "the iPhone once, then try again.")
        db = sqlite3.connect(tmp / "MediaLibrary.sqlitedb")
        try:
            try:
                row = db.execute("select db_pid, primary_container_pid from db_info").fetchone()
            except sqlite3.Error:
                row = None
            props = dict(db.execute("select key, value from _MLDatabaseProperties").fetchall())
            taken = {r[0] for r in db.execute("select sync_id from item_store where sync_id != 0")}
            host_rows = len(taken)
            for tbl, col in (("container", "container_pid"), ("container", "sync_id"),
                             ("album", "album_pid"), ("album", "sync_id"),
                             ("item_artist", "item_artist_pid"), ("album_artist", "sync_id")):
                try:
                    vals_ = {r[0] for r in db.execute(f"select {col} from {tbl}")}
                    if col == "sync_id":
                        host_rows += len([v for v in vals_ if v])
                    taken |= vals_
                except sqlite3.Error:
                    pass
            existing: dict[tuple[str, str], int] = {}
            try:
                for title, artist, sync_id in db.execute(
                        "select e.title, a.item_artist, coalesce(st.sync_id, 0) from item i "
                        "join item_extra e on e.item_pid = i.item_pid "
                        "left join item_artist a on a.item_artist_pid = i.item_artist_pid "
                        "left join item_store st on st.item_pid = i.item_pid"):
                    existing[((title or "").lower(), (artist or "").lower())] = sync_id or 0
            except sqlite3.Error:
                pass
        finally:
            db.close()
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    anchor = int(props.get("MLSyncClientSyncAnchor") or 0)
    return PhoneLibrary(ld.udid, vals.get("DeviceName", "iPhone"), vals.get("ProductType", ""),
                        vals.get("ProductVersion", ""), library_id, prefs_ids,
                        row[0] if row else 0, row[1] if row else 0, anchor, host_rows,
                        taken, existing)


# ---------------------------------------------------------------- first-time setup
_PREFS_FLAGS = [(0x08, 1), (0x0b, 1), (0x23, 1), (0x30, 1), (0x35, 2), (0x4b, 1), (0x4c, 1),
                (0x59, 1), (0x5b, 4), (0x68, 2), (0x7a, 1), (0x99, 2), (0x9d, 1), (0x9e, 1),
                (0xa9, 1), (0xab, 1), (0xae, 1), (0xf4, 0xff), (0x10f, 1), (0x117, 0x0f),
                (0x11d, 1), (0x11f, 1), (0x124, 1), (0x125, 1), (0x126, 0x80), (0x06, 0x19)]
_ID_LISTS = ["AudiobookPlaylistIDs", "AudiobookTrackIDs", "BookTrackIDs", "LibraryBookTrackIDs",
             "MoviePlaylistIDs", "MovieTrackIDs", "MusicAlbumIDs", "MusicArtistIDs",
             "MusicGenreIDs", "MusicPlaylistIDs", "MusicTrackIDs", "PodcastChannelIDs",
             "PodcastPlaylistIDs", "PodcastTrackIDs", "TVShowAlbumIDs", "TVShowPlaylistIDs",
             "TVShowSeriesIDs", "TVShowTrackIDs"]
_USER_NAME = "PlaylistDownloader"


def _prefs_pair(catalog_id: int, user_id: int, host: str) -> tuple[bytes, bytes]:
    """Apple's adoption image of iTunesPrefs plus iTunesPrefs.plist (rustunes prefs.rs)."""
    raw = bytearray(1232)
    raw[0:4] = b"frpd"
    raw[4] = 1
    for at, v in _PREFS_FLAGS:
        raw[at] = v
    struct.pack_into("<QQ", raw, 0x0c, catalog_id, user_id)
    struct.pack_into("<Q", raw, 0x60, catalog_id)
    host = "".join(ch for ch in host if 32 <= ord(ch) < 127)[:63] or "PC"
    for at, name in ((0x180, _USER_NAME), (0x1c0, host), (0x240, _USER_NAME), (0x280, host)):
        raw[at:at + len(name)] = name.encode("ascii")
    d = {k: [] for k in _ID_LISTS}
    d["DevicesVersion"] = "1.6.4"
    d["iPodPrefs"] = bytes(raw)
    return bytes(raw), plistlib.dumps(dict(sorted(d.items())), fmt=plistlib.FMT_XML)


def _is_new_phone(lib: PhoneLibrary) -> bool:
    return not lib.db_pid and lib.anchor == 0 and lib.host_synced_rows == 0


async def _first_time_setup(ld, afc, lib: PhoneLibrary, state: dict, log: Log) -> None:
    """Make this app the phone's first computer library (like `rustunes init`)."""
    ident = state.get("identity")
    if lib.prefs_ids is not None:
        # Only continue an interrupted setup of our own.
        if not ident or tuple(lib.prefs_ids) != (ident["catalog"], ident["user"]):
            raise SyncError("This iPhone's music library is in an unclear state (set up by "
                            "another program but empty). Nothing was changed.")
    if not ident:
        taken = set(lib.taken_pids)
        ident = {"catalog": random.getrandbits(63) | 1, "user": random.getrandbits(63) | 1,
                 "db_pid": _new_pid(taken), "container_pid": _new_pid(taken)}
        state["identity"] = ident
        _save_state(lib.udid, state)
    log("Setting up this iPhone for music from this PC (first time only)...")
    raw, plist = _prefs_pair(ident["catalog"], ident["user"], socket.gethostname())
    if not await _aw(afc.exists("iTunes_Control/iTunes")):
        await _aw(afc.makedirs("iTunes_Control/iTunes"))
    if lib.prefs_ids is None:
        await _aw(afc.set_file_contents("iTunes_Control/iTunes/iTunesPrefs", raw))
        await _aw(afc.set_file_contents("iTunes_Control/iTunes/iTunesPrefs.plist", plist))
    lib.library_id = f"{ident['catalog'] ^ ident['user']:016X}"
    lib.db_pid, lib.container_pid = ident["db_pid"], ident["container_pid"]
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)
    hidden = {"operation": "insert_playlist", "pid": lib.container_pid,
              "container": {"date_created": now, "date_modified": now, "is_hidden": True,
                            "name": (lib.name or "iPhone")[:255]},
              "container_ui": {"album_field_order": 0, "has_been_shuffled": False,
                               "is_reversed": False, "play_order": 1, "repeat_mode": 0,
                               "shuffle_items": False},
              "item_to_container": []}
    await _session(ld, afc, lib, lambda: [hidden], {}, state, log, expect_assets=False)


# ---------------------------------------------------------------- one sync session
async def _upload(afc, song: Song, log: Log) -> str:
    data = song.path.read_bytes()
    for _ in range(50):
        folder = f"iTunes_Control/Music/F{random.randrange(50):02d}"
        name = "".join(random.choice(string.ascii_uppercase) for _ in range(4)) + song.ext
        dest = f"{folder}/{name}"
        if not await _aw(afc.exists(dest)):
            break
    else:
        raise SyncError("Couldn't find a free file name on the iPhone.")
    staged = f"Airlock/Media/{song.pid}{song.ext}"
    final = f"Airlock/Media/{song.pid}"
    for p in (staged, final):
        if await _aw(afc.exists(p)):
            raise SyncError("A leftover file is in the iPhone's transfer folder; nothing was overwritten.")
    log(f"Copying to iPhone: {song.artist} - {song.title}")
    await _aw(afc.set_file_contents(staged, data))
    size = (await _aw(afc.stat(staged))).get("st_size")
    if size is not None and int(size) != len(data):
        raise SyncError(f"Copy of {song.path.name} to the iPhone was incomplete.")
    await _aw(afc.rename(staged, final))
    return dest


async def _staging_clean(afc) -> bool:
    if not await _aw(afc.exists("iTunes_Control/Sync/Media")):
        return True
    return not [n for n in await _aw(afc.listdir("iTunes_Control/Sync/Media")) if n not in (".", "..")]


async def _session(ld, afc, lib: PhoneLibrary, build_ops, by_pid: dict[int, Song],
                   state: dict, log: Log, expect_assets: bool = True) -> set[int]:
    """Run one delta session. build_ops() returns the operations after update_db_info."""
    if not await _staging_clean(afc):
        raise SyncError("The iPhone has leftover sync files from another program; nothing was changed.")
    svc = await _aw(ld.start_lockdown_service("com.apple.atc"))
    link = AtcLink(svc, log)
    committed = False
    done: set[int] = set()
    try:
        await link.send({"Session": 1, "Command": "Ping"})
        _check_allowed(await link.wait_for("SyncAllowed", 30))
        anchors = {"Media": str(lib.anchor), "VoiceMemo": "1"}
        host = {"Grappa": HOST_REQUEST, "Version": "13.2.4.123", "LibraryID": lib.library_id,
                "SyncHostName": socket.gethostname()[:60] or "PC",
                "SyncedDataclasses": ["Media"], "WindowsOSVersion": "10.0", "Type": "iTunes",
                "Wakeable": 0, "SyncedAssetTypes": ["Music"]}
        await link.send({"Session": 2, "Command": "RequestingSync",
                         "Params": {"HostInfo": host, "DataclassAnchors": anchors,
                                    "Dataclasses": ["Media", "Book", "Keybag"]}})
        log("Waiting for the iPhone to get ready...")
        ready = await link.wait_for("ReadyForSync", 60)
        rp = ready.get("Params", {})
        live = str((rp.get("DataclassAnchors") or {}).get("Media", ""))
        if live != str(lib.anchor):
            raise SyncError("The iPhone's library changed while connecting; try again. Nothing was changed.")
        grappa = (rp.get("DeviceInfo") or {}).get("Grappa")
        if not isinstance(grappa, bytes):
            raise SyncError("The iPhone didn't complete the security handshake; nothing was changed.")
        signer = Signer(grappa)

        now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)
        ops = [{"operation": "update_db_info", "pid": lib.db_pid,
                "db_info": {"primary_container_pid": lib.container_pid}}] + build_ops()
        if len(ops) > 500:
            raise SyncError("Send at most 450 songs at a time.")
        body = plistlib.dumps({"revision": lib.anchor + 1, "timestamp": now, "operations": ops},
                              fmt=plistlib.FMT_BINARY)
        cig = signer.sign(body)
        if not await _staging_clean(afc):
            raise SyncError("The iPhone has leftover sync files; nothing was changed.")
        if not await _aw(afc.exists("iTunes_Control/Sync/Media")):
            await _aw(afc.makedirs("iTunes_Control/Sync/Media"))
        await _aw(afc.set_file_contents("iTunes_Control/Sync/Media/Sync_00000000.plist", body))
        await _aw(afc.set_file_contents("iTunes_Control/Sync/Media/Sync_00000000.plist.cig", cig))
        await link.send({"Session": 2, "Command": "FinishedSyncingMetadata",
                         "Params": {"DataclassAnchors": {"Media": str(lib.anchor + 1),
                                                         "VoiceMemo": "1"},
                                    "SyncTypes": {"Media": 1, "Book": 0, "Keybag": 1}}})
        committed = True
        if by_pid:
            log("iPhone is adding the songs...")

        loop = asyncio.get_running_loop()
        end = loop.time() + 30 * 60
        while True:
            m = await link.recv(max(5.0, end - loop.time()))
            c = m.get("Command")
            if c == "Ping":
                await link.send({"Session": 2, "Command": "Pong"})
            elif c == "SyncFailed":
                raise SyncError(f"The iPhone stopped the sync (error {m.get('Params', {}).get('ErrorCode')}).")
            elif c == "IdleExit":
                raise SyncError("The iPhone closed the connection during the sync.")
            elif c == "AssetManifest":
                entries = (m.get("Params", {}).get("AssetManifest") or {}).get("Media") or []
                refuse = []
                for e in entries:
                    if not e.get("IsDownload", True):
                        continue
                    pid = int(str(e.get("AssetID", "0")).split(":")[-1])
                    parts = int((e.get("Variant") or {}).get("AssetParts", 1))
                    song = by_pid.get(pid)
                    if song is not None and parts & 1 and pid not in done:
                        dest = await _upload(afc, song, log)
                        await link.send({"Session": 2, "Command": "FileComplete",
                                         "Params": {"AssetID": str(pid), "Dataclass": "Media",
                                                    "AssetPath": dest}})
                        done.add(pid)
                        state["tracks"][song.sha1] = pid
                        _save_state(lib.udid, state)
                    elif song is None:
                        refuse.append(pid)  # artwork/Genius/lyrics or audio of another song
                for pid in refuse:
                    await link.send({"Session": 2, "Command": "FileError",
                                     "Params": {"AssetID": str(pid), "Dataclass": "Media",
                                                "ErrorCode": 16, "ErrorIsVisible": False}})
            elif c == "SyncFinished":
                break
        lib.anchor += 1
    except (OSError, asyncio.TimeoutError, ConnectionError) as e:
        raise SyncError(f"Lost the connection to the iPhone ({type(e).__name__}). "
                        + ("Some songs may still be finishing on the phone." if committed
                           else "Nothing was changed.")) from e
    finally:
        try:
            await _aw(svc.close())
        except Exception:  # noqa: BLE001
            pass
    return done


# ---------------------------------------------------------------- main entry
async def _sync(files: list[Path], playlist: str | None, log: Log, dry_run: bool,
                udid: str | None) -> str:
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.afc import AfcService

    songs = []
    for f in files:
        try:
            songs.append(read_song(f))
        except SyncError as e:
            log(f"Skipping {e}")
    if not songs:
        return "No MP3/M4A songs to send."

    log("Connecting to the iPhone...")
    try:
        ld = await create_using_usbmux(serial=udid, autopair=False)
    except Exception as e:  # noqa: BLE001
        raise SyncError("Can't talk to the iPhone. Unlock it, tap 'Trust' if asked, and make "
                        f"sure Apple's driver is installed. ({type(e).__name__})") from e
    afc = AfcService(ld)
    lib = await _read_library(ld, afc)
    log(f"Found {lib.name} (iOS {lib.ios})")
    state = _load_state(lib.udid)

    if not lib.db_pid or not lib.library_id:
        if not _is_new_phone(lib) and not (state.get("identity") and lib.prefs_ids):
            raise SyncError("This iPhone's music library is in an unclear state; nothing was "
                            "changed. Open the Music app on the iPhone and try again.")
        if dry_run:
            return f"Dry run: {lib.name} would be set up for music from this PC first."
        await _first_time_setup(ld, afc, lib, state, log)
        lib = await _read_library(ld, afc)
        if not lib.db_pid or not lib.library_id:
            raise SyncError("The iPhone didn't finish its first-time setup; try again.")

    new = [s for s in songs if s.sha1 not in state["tracks"]
           and (s.title.lower(), s.artist.lower()) not in lib.existing]
    pl_state = state["playlists"].get(playlist) if playlist else None

    def member_pid(s: Song) -> int:
        return (state["tracks"].get(s.sha1) or s.pid
                or lib.existing.get((s.title.lower(), s.artist.lower()), 0))

    already_in_pl = pl_state and all(member_pid(s) in pl_state["members"]
                                     for s in songs if member_pid(s))
    if not new and (not playlist or already_in_pl):
        return f"All {len(songs)} songs are already on {lib.name}."
    if dry_run:
        return (f"Dry run: would add {len(new)} songs to {lib.name}"
                + (f" and update playlist '{playlist}'" if playlist else "") + ". Nothing was changed.")

    for s in new:
        s.pid = _new_pid(lib.taken_pids)
    new_pl: dict | None = None

    def build_ops() -> list[dict]:
        nonlocal new_pl
        now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)
        ops = []
        albums: dict[tuple[str, str], int] = {}
        artists: dict[str, int] = {}
        for s in new:
            akey = ((s.album or s.title).lower(), (s.album_artist or s.artist).lower())
            album_pid = albums.setdefault(akey, _new_pid(lib.taken_pids))
            artist_pid = artists.setdefault((s.album_artist or s.artist).lower(),
                                            _new_pid(lib.taken_pids))
            ops.append(_insert_op(s, album_pid, artist_pid, now))
        if playlist:
            members = list(pl_state["members"]) if pl_state else []
            for s in songs:
                pid = member_pid(s)
                if pid and pid not in members:
                    members.append(pid)
            if members:
                if pl_state:
                    ops.append({"operation": "delete_playlist", "pid": pl_state["pid"]})
                created = pl_state["created"] if pl_state else now.isoformat()
                new_pl = {"pid": _new_pid(lib.taken_pids), "members": members, "created": created}
                ops.append(_playlist_op(new_pl["pid"], playlist, members,
                                        dt.datetime.fromisoformat(created), now))
        return ops

    done = await _session(ld, afc, lib, build_ops, {s.pid: s for s in new}, state, log)
    if new_pl:
        state["playlists"][playlist] = new_pl
    _save_state(lib.udid, state)

    missing = len(new) - len(done)
    parts = []
    if new:
        parts.append(f"Added {len(done)} new songs to {lib.name}'s Music app")
    else:
        parts.append(f"Songs were already on {lib.name}")
    if new_pl:
        parts.append(f"playlist '{playlist}' updated")
    msg = ", ".join(parts) + "."
    if missing:
        msg += f" {missing} songs weren't requested by the phone; try sending again."
    return msg


def send_songs(files: list[Path], playlist: str | None = None, log: Log = print,
               dry_run: bool = False, udid: str | None = None) -> str:
    """Blocking entry point used by the app."""
    return asyncio.run(_sync([Path(f) for f in files], playlist, log, dry_run, udid))
