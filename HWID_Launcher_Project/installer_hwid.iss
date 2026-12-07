; ==============================================================================
; HWID Launcher - Inno Setup 6 Installer Script
; ==============================================================================

#define MyAppName "HWID Launcher"
#define MyAppPublisher "HWID Launcher Team"
#define MyAppExeName "HWID_Launcher.exe"

#ifndef MyAppVersion
  #define MyAppVersion "1.0"
#endif

#ifndef SourceDir
  #define SourceDir "release\HWID_Launcher_v1.0"
#endif

#ifndef OutputDir
  #define OutputDir "release"
#endif

#ifndef OutputFileName
  #define OutputFileName "HWID_Launcher_Setup_v" + MyAppVersion
#endif

[Setup]
AppId={{6D2B7A18-9F42-4C5E-A813-29C4D5B87E41}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir={#OutputDir}
OutputBaseFilename={#OutputFileName}
#ifexist "..\megamu_dashboard_icon.ico"
SetupIconFile=..\megamu_dashboard_icon.ico
#endif
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#MyAppExeName}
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
Name: "{app}\bin"; Permissions: users-modify

[Files]
Source: "{#SourceDir}\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\bin\HWIDTool.exe"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "{#SourceDir}\bin\HWIDTool_x64.dll"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "{#SourceDir}\bin\HWIDTool_x86.dll"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "{#SourceDir}\hwid_config.json"; DestDir: "{app}"; Flags: ignoreversion onlyifdoesntexist
Source: "{#SourceDir}\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall runascurrentuser skipifsilent
