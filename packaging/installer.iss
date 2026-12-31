; Inno Setup script. Run it through build.py.
; Keep AppId, so a new version replaces the previous one. It differs from the old Kexvyn's,
; so the two can be installed side by side.

[Setup]
AppId={{5D0B7E52-3C1F-4E8B-9A46-7F2C81D3E6A9}
AppName=Kexvyn
AppVersion={#AppVersion}
AppVerName=Kexvyn {#AppVersion}
AppPublisher=MadJokerAI
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\Kexvyn Qt
DefaultGroupName=Kexvyn
DisableProgramGroupPage=yes
; for this user only, so Windows does not ask for an administrator
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Kexvyn-Setup
SetupIconFile=..\kexvyn\assets\app.ico
UninstallDisplayIcon={app}\Kexvyn.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=yes
RestartApplications=no
; tells Explorer to read the "Open with" entries again
ChangesAssociations=yes

[Tasks]
Name: "startmenuicon"; Description: "Create a &Start menu shortcut"; GroupDescription: "{cm:AdditionalIcons}"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; parts of an older version that the new one no longer has
Type: filesandordirs; Name: "{app}\_internal"
; the Start menu shortcut of an earlier version, when it is not wanted now
Type: files; Name: "{group}\Kexvyn.lnk"; Tasks: not startmenuicon
Type: dirifempty; Name: "{group}"; Tasks: not startmenuicon

[Files]
Source: "..\dist\Kexvyn\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; the small updates (starter.py), which are Kexvyn's own files. The user's folders and settings are elsewhere, and stay
[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\Kexvyn Qt\updates"
Type: dirifempty; Name: "{localappdata}\Kexvyn Qt"

[Icons]
Name: "{group}\Kexvyn"; Filename: "{app}\Kexvyn.exe"; Tasks: startmenuicon
Name: "{autodesktop}\Kexvyn"; Filename: "{app}\Kexvyn.exe"; Tasks: desktopicon

; "Open with": Kexvyn is offered for pictures and clips. It never becomes the default by itself: that is the
; user's choice in Windows. Uninstalling takes all of it away again. HKA: the registry of this user.
; The file types are those of IMAGE_EXTS (gallery.py) and VIDEO_EXTS (video.py); a test compares them.
[Registry]
Root: HKA; Subkey: "Software\Classes\Kexvyn.Picture"; ValueType: string; ValueData: "Picture"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Kexvyn.Picture\DefaultIcon"; ValueType: string; ValueData: "{app}\Kexvyn.exe,0"
Root: HKA; Subkey: "Software\Classes\Kexvyn.Picture\shell\open\command"; ValueType: string; ValueData: """{app}\Kexvyn.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\Kexvyn.Clip"; ValueType: string; ValueData: "Video clip"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Kexvyn.Clip\DefaultIcon"; ValueType: string; ValueData: "{app}\Kexvyn.exe,0"
Root: HKA; Subkey: "Software\Classes\Kexvyn.Clip\shell\open\command"; ValueType: string; ValueData: """{app}\Kexvyn.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "Kexvyn"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\shell\open\command"; ValueType: string; ValueData: """{app}\Kexvyn.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\.png\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Picture"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".png"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.jpg\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Picture"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".jpg"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.jpeg\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Picture"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".jpeg"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.webp\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Picture"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".webp"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.bmp\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Picture"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".bmp"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.gif\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Picture"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".gif"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.mp4\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".mp4"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.mov\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".mov"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.m4v\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".m4v"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.mkv\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".mkv"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.avi\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".avi"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.webm\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".webm"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.wmv\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".wmv"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.mpg\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".mpg"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.mpeg\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".mpeg"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.flv\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".flv"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\.ts\OpenWithProgids"; ValueType: string; ValueName: "Kexvyn.Clip"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Kexvyn.exe\SupportedTypes"; ValueType: string; ValueName: ".ts"; ValueData: ""

[Run]
Filename: "{app}\Kexvyn.exe"; Description: "{cm:LaunchProgram,Kexvyn}"; Flags: nowait postinstall skipifsilent
; after an update from inside Kexvyn, which runs this quietly with /RELAUNCH=1
Filename: "{app}\Kexvyn.exe"; Flags: nowait; Check: Relaunch

[Code]
function Relaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;
