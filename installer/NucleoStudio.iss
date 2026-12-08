; ============================================================================
; NucleoStudio - Inno Setup 6 Installer Script
; ビルド例: ISCC.exe /DAppVersion=1.0.3 installer\NucleoStudio.iss
; ============================================================================

#ifndef AppVersion
  #define AppVersion "1.0.4"
#endif

#define AppName "NucleoStudio"
#define AppPublisher "aznavy"
#define AppURL "https://github.com/az0626/NucleoStudio"
#define AppExeName "NucleoStudio.exe"

[Setup]
; 固定 GUID により既存インストールを安全に上書きアップデート
AppId={{8F3B4D2E-9A71-4C5E-B621-3D9E5F1A2C4B}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} v{#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
; 管理者権限なしで導入可能 (%LOCALAPPDATA%\Programs\NucleoStudio)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
AllowNoIcons=yes
LicenseFile=..\LICENSE
OutputDir=..\dist\installer
OutputBaseFilename=NucleoStudio-Setup-{#AppVersion}
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 上書き更新時に起動中のアプリを自動終了・更新後に再起動
CloseApplications=yes
CloseApplicationsFilter=*.exe

[Languages]
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\NucleoStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
; 通常インストール時
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; アプリ内アップデート (/SILENT) 完了後の自動再起動
Filename: "{app}\{#AppExeName}"; Flags: nowait postinstall skipifnotsilent
