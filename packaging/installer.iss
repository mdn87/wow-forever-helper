; Inno Setup 6 installer script for WoW Companion (per-user Windows install)
; Installs to %LOCALAPPDATA%\Programs\WoWCompanion without requiring admin rights.
; Runtime user data (%LOCALAPPDATA%\WoWForeverHelper) is preserved on upgrade and uninstall.

#ifndef AppVersion
  #define AppVersion "0.1.6"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\WoWCompanion"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId=WoWForeverHelper.Companion
AppName=WoW Companion
AppVersion={#AppVersion}
AppVerName=WoW Companion {#AppVersion}
AppPublisher=WoW Forever Helper
DefaultDirName={localappdata}\Programs\WoWCompanion
DefaultGroupName=WoW Companion
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutputDir}
OutputBaseFilename=WoWCompanion-Setup-v{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName=WoW Companion
UninstallDisplayIcon={app}\WoWCompanion.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\WoW Companion"; Filename: "{app}\WoWCompanion.exe"
Name: "{group}\WoW Companion (Simple Chat)"; Filename: "{app}\WoWCompanion.exe"; Parameters: "chat --simple"
Name: "{group}\Tester Quickstart"; Filename: "{app}\TESTER_QUICKSTART.txt"
Name: "{group}\Uninstall WoW Companion"; Filename: "{uninstallexe}"
Name: "{autodesktop}\WoW Companion"; Filename: "{app}\WoWCompanion.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\WoWCompanion.exe"; Description: "Launch WoW Companion"; Flags: nowait postinstall skipifsilent
