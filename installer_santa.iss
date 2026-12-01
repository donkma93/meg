; ==============================================================================
; MEGAMU Santa Auto - Inno Setup 6 Installer Script
; Version 1.0 - Snowman (467) Auto Santa Town + Auto Reset (Lorencia -> Lv10)
; ==============================================================================

#define MyAppName "MEGAMU Santa Auto"
#define MyAppPublisher "MEGAMU Auto Team"
#define MyAppExeName "MEGAMU_Santa_Auto.exe"

#ifndef MyAppVersion
  #define MyAppVersion "1.0"
#endif

#ifndef SourceDir
  #define SourceDir "installer_staging_santa"
#endif

#ifndef OutputDir
  #define OutputDir "dist_installer"
#endif

#ifndef OutputFileName
  #define OutputFileName "MEGAMU_Santa_Auto_Setup_v" + MyAppVersion
#endif

[Setup]
AppId={{9A6F3C41-7E2D-4C8B-B15A-47D8E21C6201}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir={#OutputDir}
OutputBaseFilename={#OutputFileName}
SetupIconFile=megamu_dashboard_icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\megamu_dashboard_icon.ico
UninstallDisplayName={#MyAppName} v{#MyAppVersion}
VersionInfoVersion={#MyAppVersion}.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} Setup
VersionInfoProductVersion={#MyAppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Dirs]
Name: "{app}"; Permissions: users-modify
Name: "{app}\config"; Permissions: users-modify

[Files]
Source: "{#SourceDir}\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\megamu_dashboard_icon.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\config\megamu_offsets.json"; DestDir: "{app}\config"; Flags: ignoreversion
Source: "{#SourceDir}\config\snowman_santa_config.json"; DestDir: "{app}\config"; Flags: ignoreversion onlyifdoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\megamu_dashboard_icon.ico"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\megamu_dashboard_icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall runascurrentuser skipifsilent
