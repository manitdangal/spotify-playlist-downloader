"""Command line: spotify-dl <link> [-o folder] [-f mp3|m4a] [-b 320k] [-j 3]"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .downloader import download_track, safe_name, write_m3u
from .spotify import fetch


def main(argv=None):
    ap = argparse.ArgumentParser(prog="spotify-dl", description="Download a Spotify playlist, album or track.")
    ap.add_argument("link")
    ap.add_argument("-o", "--output", default=str(Path.home() / "Music" / "Spotify Downloads"))
    ap.add_argument("-f", "--format", choices=["mp3", "m4a"], default="mp3")
    ap.add_argument("-b", "--bitrate", default="320k")
    ap.add_argument("-j", "--jobs", type=int, default=3)
    a = ap.parse_args(argv)

    col = fetch(a.link)
    folder = Path(a.output)
    if col.kind != "track":
        folder = folder / safe_name(col.name)
    print(f"{col.name}: {len(col.tracks)} songs -> {folder}")

    def one(t):
        try:
            p = download_track(t, folder, a.format, a.bitrate)
            print(f"  OK    {t.display}")
            return p
        except Exception as e:  # noqa: BLE001
            print(f"  FAIL  {t.display}: {e}")
            return None

    with ThreadPoolExecutor(a.jobs) as ex:
        files = list(ex.map(one, col.tracks))
    ok = [p for p in files if p]
    if ok and col.kind != "track":
        write_m3u(folder, col.name, ok)
    print(f"Done: {len(ok)}/{len(col.tracks)} saved.")
    return 0 if len(ok) == len(col.tracks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
