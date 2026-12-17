; Inno Setup script for Money Bot.
; 1. Build the app first:  py -m PyInstaller build_exe.spec --noconfirm
; 2. Install Inno Setup (free) from jrsoftware.org, open this file, press Compile (Ctrl+F9).
; Result: Output\MoneyBot_Setup_1.0.0.exe
;
; The installer puts the program in your user folder (no admin needed) and never touches
; %APPDATA%\MoneyBot, so uninstalling or updating keeps your settings, keys and history.

#define AppName "Money Bot"
#define AppVersion "1.0.0"
#define AppURL "https://takingtimeback.com"
#define AppPublisher "Taking Time Back"
#define AppExe "MoneyBot.exe"

[Setup]
AppId={{6F2B8B9E-4D1A-4C5E-9E1B-7A3C2D9F0B41}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
VersionInfoVersion={#AppVersion}
VersionInfoDescription=Money Bot - an experiment in automated trading
LicenseFile=docs\DISCLAIMER.txt
DefaultDirName={localappdata}\Programs\MoneyBot
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename=MoneyBot_Setup_{#AppVersion}
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start Money Bot when I log in to Windows"; GroupDescription: "Start-up:"; Flags: unchecked

[Files]
Source: "dist\MoneyBot\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Money Bot setup guide"; Filename: "{app}\_internal\ui\guide.html"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--no-browser"; Tasks: startup

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start Money Bot now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM {#AppExe} /F"; Flags: runhidden; RunOnceId: "StopMoneyBot"
