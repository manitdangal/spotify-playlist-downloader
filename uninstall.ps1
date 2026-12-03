$name = "Spotify Playlist Downloader"
$dest = Join-Path $env:LOCALAPPDATA "Programs\SpotifyPlaylistDownloader"
Get-Process SpotifyPlaylistDownloader -ErrorAction SilentlyContinue | Stop-Process -Force
foreach ($dir in @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))) {
    Remove-Item (Join-Path $dir "$name.lnk") -ErrorAction SilentlyContinue
}
Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SpotifyPlaylistDownloader" -Recurse -ErrorAction SilentlyContinue
Set-Location $env:TEMP
Remove-Item $dest -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "$name was removed. Your downloaded music was not touched."
