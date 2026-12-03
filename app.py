"""Entry point used by PyInstaller.

With no arguments it opens the window. With a link it downloads from the
command line, e.g.  SpotifyPlaylistDownloader.exe <link> -o D:\Music
Output also goes to %APPDATA%\SpotifyPlaylistDownloader\last-run.log because
the windowed .exe has no console.
"""
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    if len(sys.argv) > 1:
        log_dir = Path(os.environ.get("APPDATA", Path.home())) / "SpotifyPlaylistDownloader"
        log_dir.mkdir(parents=True, exist_ok=True)
        if sys.stdout is None:  # windowed build: send output to a log file
            sys.stdout = sys.stderr = open(log_dir / "last-run.log", "w", encoding="utf-8", buffering=1)
        from spotify_dl.cli import main as cli_main
        raise SystemExit(cli_main())
    from spotify_dl.gui import main
    main()
