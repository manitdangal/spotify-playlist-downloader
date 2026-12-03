# Spotify Playlist Downloader

A Windows desktop app that downloads **public Spotify playlists, albums and tracks**, and **YouTube / YouTube Music playlists, albums and videos**, as tagged MP3 or M4A files, and can send them to your iPhone or Android phone.

![icon](assets/icon.png)

## How it works

1. Reads the track list from Spotify's public embed page (no Spotify account or API key needed).
2. Finds each song on YouTube with [yt-dlp](https://github.com/yt-dlp/yt-dlp), picking the upload whose title, artist and length best match.
3. Converts it with FFmpeg and writes title, artist, album, year, track number and cover art.
4. Saves an `.m3u8` playlist file next to the songs.

**YouTube and YouTube Music links** skip the search: the exact videos in the playlist are downloaded, the title and artist are cleaned up (no "(Official Video)"), and the thumbnail becomes square cover art.

Songs you already have are skipped, so pressing **Download all** again only fetches what's missing or failed.

## Updates

From v2.1.0 the app checks GitHub for a newer release when it starts. If one is out, a banner offers **Update now**: it downloads the new installer, checks it against the release, installs it over the current version (settings are kept) and reopens the app.

## Send to your phone

Plug in a phone with a USB cable. The app detects it on its own and shows it under **Phone**.

- **Send to phone after download**: tick it, and the playlist goes onto the phone as soon as it finishes downloading.
- **Send a folder to phone…**: pick any music folder on your PC and send it.

**iPhone**: songs go into the iPhone's own **Music app** (offline) in a playlist with the same name, the way an iTunes sync does, but **without iTunes**. The app talks to the phone's own sync service directly, over Apple's USB driver, like 3uTools and similar tools.
- Only Apple's USB driver ("Apple Mobile Device Service") is needed. If it's missing, the app offers to install it: it downloads Apple's installer from apple.com, checks it is signed by Apple Inc., and installs just the driver (one Windows admin prompt). Setup.exe can do this for you too.
- Unlock the iPhone and tap **Trust** the first time you plug it in.
- On the iPhone, turn **off** Settings > Music > **Sync Library** (iCloud Music). Apple doesn't let any PC add songs while it's on.
- MP3 and M4A files are sent. Songs already on the phone are skipped.
- **Don't sync this iPhone's music with iTunes afterwards.** iTunes doesn't know these songs and may remove them.
- Tested on an iPhone 8 with iOS 16. The sync protocol has been the same from older iOS versions up to current ones, but not every model and version has been tested.

**Android**: songs are copied into the phone's **Music** folder (in a subfolder named after the playlist). On the phone, pick **File transfer** in the USB notification. If USB debugging is on and `adb` is installed, adb is used instead.

## Install (Windows)

Download **`SpotifyPlaylistDownloader-Setup.exe`** from [Releases](https://github.com/manitdangal/spotify-playlist-downloader/releases/latest) and run it. Nothing else is needed: Python, FFmpeg and everything else are included.

It installs to `%LOCALAPPDATA%\Programs\SpotifyPlaylistDownloader`, adds Start menu and desktop shortcuts and an uninstaller in *Apps & features*. No admin rights needed.

The installer isn't code-signed, so Windows SmartScreen may say "Windows protected your PC". Click **More info**, then **Run anyway**.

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

- Only **public** playlists work (Spotify and YouTube). Private ones and "Liked Songs" can't be read without signing in.
- Spotify's embed page lists at most the first 100 songs of a playlist.
- Audio comes from YouTube, so quality depends on the upload; very rarely the match is the wrong version.

## Credits

The iPhone sync is based on the protocol notes and signing code of [rustunes](https://github.com/fbiba/rustunes) (MIT). It uses [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) to reach the phone.

## Legal

This tool does not download from Spotify or bypass any DRM. Only download music you have the right to, and respect copyright law and YouTube's terms where you live.

Not affiliated with Spotify, Apple or YouTube. Provided as is, under the MIT license (see [LICENSE](LICENSE) and [TERMS.txt](TERMS.txt)).
