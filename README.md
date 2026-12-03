# Spotify Playlist Downloader

A small Windows desktop app that downloads a **public Spotify playlist, album or track** as tagged MP3 or M4A files.

![icon](assets/icon.png)

## How it works

1. Reads the track list from Spotify's public embed page (no Spotify account or API key needed).
2. Finds each song on YouTube with [yt-dlp](https://github.com/yt-dlp/yt-dlp), picking the upload whose title, artist and length best match.
3. Converts it with FFmpeg and writes title, artist, album, year, track number and cover art.
4. Saves an `.m3u8` playlist file next to the songs.

Songs you already have are skipped, so pressing **Download all** again only fetches what's missing or failed.

## Install (Windows)

Download `SpotifyPlaylistDownloader-win64.zip` from Releases, unzip it, then run:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

It installs to `%LOCALAPPDATA%\Programs\SpotifyPlaylistDownloader`, adds Start menu and desktop shortcuts and an entry in *Apps & features* for uninstalling. No admin rights needed.

### Build from source

Needs Python 3.10–3.13.

```powershell
.\build.ps1
.\install.ps1
```

### Run without installing

```powershell
pip install -r requirements.txt
python -m spotify_dl                       # opens the window
python -m spotify_dl <link> -o D:\Music    # command line
```

## Options

| Option | Values |
|---|---|
| Format | mp3, m4a |
| Quality | 320k, 256k, 192k, 128k |
| At once | 1–6 songs downloading in parallel |
| Own folder per playlist | puts each playlist/album in its own subfolder |

Settings are remembered in `%APPDATA%\SpotifyPlaylistDownloader\settings.json`.

## Limits

- Only **public** playlists work. Private ones and "Liked Songs" can't be read without signing in.
- Spotify's embed page lists at most the first 100 songs of a playlist.
- Audio comes from YouTube, so quality depends on the upload; very rarely the match is the wrong version.

## Legal

This tool does not download from Spotify or bypass any DRM. Only download music you have the right to, and respect copyright law and YouTube's terms where you live.
