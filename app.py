r"""Entry point used by PyInstaller.

With no arguments it opens the window. With a link it downloads from the
command line, e.g.  SpotifyPlaylistDownloader.exe <link> -o D:\Music
Output also goes to %APPDATA%\SpotifyPlaylistDownloader\last-run.log because
the windowed .exe has no console.
"""
import os
import sys
from pathlib import Path

def install_apple_driver() -> int:
    """Used by Setup.exe: install Apple's USB driver if it is missing."""
    import tkinter
    from tkinter import messagebox

    from spotify_dl import devices

    if devices.apple_drivers_installed():
        return 0
    root = tkinter.Tk()
    root.withdraw()
    try:
        msg = devices.install_apple_drivers(log=lambda m: None)
    except Exception as e:  # noqa: BLE001
        msg = f"Couldn't install Apple's driver: {e}\nYou can retry later from the app."
    messagebox.showinfo("Spotify Playlist Downloader", msg)
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--install-apple-driver"]:
        raise SystemExit(install_apple_driver())
    if sys.argv[1:2] == ["--iphone-check"]:  # troubleshooting: `--iphone-check song.mp3`, changes nothing
        if sys.stdout is None:
            log_dir = Path(os.environ.get("APPDATA", Path.home())) / "SpotifyPlaylistDownloader"
            log_dir.mkdir(parents=True, exist_ok=True)
            sys.stdout = sys.stderr = open(log_dir / "last-run.log", "w", encoding="utf-8", buffering=1)
        from spotify_dl import devices, iphone_sync

        print("Apple driver installed:", devices.apple_drivers_installed())
        try:
            print(iphone_sync.send_songs([Path(a) for a in sys.argv[2:]], None, print, dry_run=True))
        except Exception as e:  # noqa: BLE001
            print(f"{type(e).__name__}: {e}")
        raise SystemExit(0)
    if len(sys.argv) > 1:
        log_dir = Path(os.environ.get("APPDATA", Path.home())) / "SpotifyPlaylistDownloader"
        log_dir.mkdir(parents=True, exist_ok=True)
        if sys.stdout is None:  # windowed build: send output to a log file
            sys.stdout = sys.stderr = open(log_dir / "last-run.log", "w", encoding="utf-8", buffering=1)
        from spotify_dl.cli import main as cli_main
        raise SystemExit(cli_main())
    from spotify_dl.gui import main
    main()
