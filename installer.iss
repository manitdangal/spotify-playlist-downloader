; Inno Setup script: builds dist\SpotifyPlaylistDownloader-Setup.exe from the PyInstaller output.
#define AppName "Spotify Playlist Downloader"
#define AppExe "SpotifyPlaylistDownloader.exe"
#ifndef AppVersion
  #define AppVersion "2.1.0"
#endif
#ifndef Src
  #define Src "dist\SpotifyPlaylistDownloader"
#endif

[Setup]
AppId={{6F0C1E52-8B1D-4C3A-9E57-3D2B5A7C9F14}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=manitdangal
AppPublisherURL=https://github.com/manitdangal/spotify-playlist-downloader
AppSupportURL=https://github.com/manitdangal/spotify-playlist-downloader/issues
AppUpdatesURL=https://github.com/manitdangal/spotify-playlist-downloader/releases
AppCopyright=Copyright (c) 2026 manitdangal
VersionInfoCompany=manitdangal
VersionInfoDescription={#AppName} Setup
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\SpotifyPlaylistDownloader
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=TERMS.txt
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
OutputDir=dist
OutputBaseFilename=SpotifyPlaylistDownloader-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "appledriver"; Description: "Install Apple's iPhone USB driver if it's missing (from apple.com, asks for admin once; iTunes is not installed)"; GroupDescription: "iPhone:"

[Files]
Source: "{#Src}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "TERMS.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\uninstall.ps1"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "--install-apple-driver"; StatusMsg: "Checking Apple's iPhone driver..."; Tasks: appledriver; Flags: waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent
; In-app updates run Setup silently: reopen the app when done.
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent

[Code]
// Remove the uninstall entry left by the older script-based installer (v1.x).
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\SpotifyPlaylistDownloader');
end;
