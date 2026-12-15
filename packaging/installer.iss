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

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; parts of an older version that the new one no longer has
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Kexvyn\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Kexvyn"; Filename: "{app}\Kexvyn.exe"
Name: "{autodesktop}\Kexvyn"; Filename: "{app}\Kexvyn.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Kexvyn.exe"; Description: "{cm:LaunchProgram,Kexvyn}"; Flags: nowait postinstall skipifsilent
; after an update from inside Kexvyn, which runs this quietly with /RELAUNCH=1
Filename: "{app}\Kexvyn.exe"; Flags: nowait; Check: Relaunch

[Code]
function Relaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;
