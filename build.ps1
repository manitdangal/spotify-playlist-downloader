# Builds dist\SpotifyPlaylistDownloader\SpotifyPlaylistDownloader.exe (needs Python 3.10-3.13).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { py -3.13 -m venv .venv; if (-not $?) { python -m venv .venv } }
.\.venv\Scripts\python.exe -m pip install -q -U pip
.\.venv\Scripts\pip.exe install -q -r requirements.txt pyinstaller
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --windowed --name SpotifyPlaylistDownloader `
    --icon assets\icon.ico --add-data "assets;assets" --collect-data customtkinter `
    --collect-data imageio_ffmpeg --collect-binaries imageio_ffmpeg `
    --hidden-import win32com.shell.shell --hidden-import win32timezone app.py
Write-Host "Built. Run .\install.ps1 to install."
