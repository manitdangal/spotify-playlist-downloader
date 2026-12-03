# Installs the built app for the current user (no admin needed).
# Run build.ps1 first, or download the release zip and run this next to it.
$ErrorActionPreference = "Stop"
$name   = "Spotify Playlist Downloader"
$src    = Join-Path $PSScriptRoot "dist\SpotifyPlaylistDownloader"
if (-not (Test-Path $src)) { $src = Join-Path $PSScriptRoot "SpotifyPlaylistDownloader" }
if (-not (Test-Path "$src\SpotifyPlaylistDownloader.exe")) { throw "Build not found. Run .\build.ps1 first." }
$dest   = Join-Path $env:LOCALAPPDATA "Programs\SpotifyPlaylistDownloader"
$exe    = Join-Path $dest "SpotifyPlaylistDownloader.exe"

Get-Process SpotifyPlaylistDownloader -ErrorAction SilentlyContinue | Stop-Process -Force
if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
Copy-Item $src $dest -Recurse
Copy-Item (Join-Path $PSScriptRoot "uninstall.ps1") $dest -ErrorAction SilentlyContinue

$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))) {
    $lnk = $shell.CreateShortcut((Join-Path $dir "$name.lnk"))
    $lnk.TargetPath = $exe; $lnk.WorkingDirectory = $dest; $lnk.IconLocation = "$exe,0"
    $lnk.Save()
}

$key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SpotifyPlaylistDownloader"
New-Item $key -Force | Out-Null
Set-ItemProperty $key DisplayName $name
Set-ItemProperty $key DisplayIcon "$exe,0"
Set-ItemProperty $key DisplayVersion "1.0.0"
Set-ItemProperty $key Publisher "spotify-playlist-downloader"
Set-ItemProperty $key InstallLocation $dest
Set-ItemProperty $key UninstallString "powershell -ExecutionPolicy Bypass -File `"$dest\uninstall.ps1`""
Set-ItemProperty $key NoModify 1; Set-ItemProperty $key NoRepair 1

Write-Host "Installed to $dest. Start it from the Start menu or the desktop shortcut."
