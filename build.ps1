# Builds dist\SpotifyPlaylistDownloader\SpotifyPlaylistDownloader.exe (needs Python 3.10-3.13).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { py -3.13 -m venv .venv; if (-not $?) { python -m venv .venv } }
.\.venv\Scripts\python.exe -m pip install -q -U pip
.\.venv\Scripts\pip.exe install -q -r requirements.txt pyinstaller
$ErrorActionPreference = "Continue"  # PyInstaller logs to stderr
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --windowed --name SpotifyPlaylistDownloader `
    --icon assets\icon.ico --add-data "assets;assets" --collect-data customtkinter `
    --collect-data imageio_ffmpeg --collect-binaries imageio_ffmpeg `
    --collect-data pymobiledevice3 --hidden-import pymobiledevice3.lockdown `
    --hidden-import pymobiledevice3.services.afc --hidden-import win32com.shell.shell `
    --hidden-import win32timezone app.py
if ($LASTEXITCODE) { throw "PyInstaller failed" }
$version = (Select-String -Path spotify_dl\__init__.py -Pattern '"(.+)"').Matches[0].Groups[1].Value
# Stage in a short path: some bundled files go past Windows' 260-character limit otherwise.
$stage = Join-Path $env:TEMP "spdl-stage"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
robocopy dist\SpotifyPlaylistDownloader $stage /E /NFL /NDL /NJH /NJS /NP | Out-Null
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" /Q "/DSrc=$stage" "/DAppVersion=$version" installer.iss
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Write-Host "Built dist\SpotifyPlaylistDownloader-Setup.exe"
