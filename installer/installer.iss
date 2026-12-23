; installer.iss — Inno Setup script for Pixie Assistant
;
; Builds the Windows installer for Pixie:
;   - copies the WHOLE dist\Pixie folder (built by PyInstaller in --onedir mode:
;     Pixie.exe + all DLLs/dependencies next to it; this is INTENTIONALLY different from
;     Nuitka/PyInstaller --onefile: a single self-extracting exe is far more often
;     falsely flagged by antivirus/SmartScreen as a trojan, while a plain
;     folder with a plain exe almost never is)
;   - copies the ue_versions folder: reference, recipes and plugin for each UE version (Pro content, access is blocked in code
;     through licensing.is_pro_active(), so it is always safe to copy)
;   - registers the pixie:// protocol (to auto-apply the license key
;     from the email, see licensing.try_apply_from_argv + main.py)
;   - creates shortcuts on the desktop and in the Start menu
;   - creates the registry key HKCU\Software\Pixie (used by licensing.py
;     to store machine_id; the settings themselves live in config.json next to
;     the exe, which onboarding creates automatically on first run,
;     so we do not put it in the installer)
;
; Build main.py into an exe BEFORE running Inno Setup (PyInstaller, --onedir):
;   cd agent
;   pyinstaller --noconfirm --onedir --windowed --name Pixie ^
;       --collect-all google.genai --collect-all customtkinter ^
;       --hidden-import=onboarding --hidden-import=app_shell ^
;       --hidden-import=ui_theme --hidden-import=presets ^
;       --icon=icon.ico main.py
;
; Then compile this file with the Inno Setup Compiler (ISCC.exe):
;   ISCC.exe installer.iss
;   (CI passes the release version via /DMyAppVersion="1.2.0")
;
; Requires Inno Setup 6+: https://jrsoftware.org/isinfo.php

#define MyAppName "Pixie"
#ifndef MyAppVersion
  #define MyAppVersion "1.7.1"
#endif
#define MyAppPublisher "Pixie Assistant"
#define MyAppURL "https://pixie-ai.pro/"
#define MyAppExeName "Pixie.exe"

; Paths are relative to this .iss file: adjust them to your layout
; if main.py is built into a different directory.
#define SourceDist "..\agent\dist"
#define SourcePython "..\agent"

[Setup]
AppId={{B3B9F0B0-6E6B-4C60-9C0E-PIXIE00000001}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; We have no EV Code Signing at launch: the installer and exe are unsigned.
; Windows SmartScreen may show an "Unknown publisher" warning on
; first run until reputation builds up or an Authenticode certificate
; is bought. This is expected and stated in the GitHub release notes.
OutputDir=output
; The file name is FIXED (no version) so the website can give a
; permanent direct download link to the latest release:
;   https://github.com/<org>/<repo>/releases/latest/download/PixieSetup.exe
; The version is still visible to the user in the installer itself (AppVersion) and
; in the GitHub Release title.
OutputBaseFilename=PixieSetup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; lowest: install into %LOCALAPPDATA%\Programs without admin rights and without UAC
; (simpler for users, no UAC confirmation prompt).
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#MyAppName}
UsePreviousAppDir=yes
; An update started from the app closes whatever still holds the old files (Restart Manager).
CloseApplications=force
ArchitecturesInstallIn64BitMode=x64compatible



[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; 1.5: the recipes moved from ue_versions\5.8\recipes to ue_versions\_shared\recipes (they serve every UE 5 version).
Type: filesandordirs; Name: "{app}\ue_versions\5.8\recipes"

[Files]
; The whole PyInstaller --onedir folder (Pixie.exe + all DLLs/dependencies next to it).
; That is why Source points to "\Pixie\*" and not to a single exe file.
Source: "{#SourceDist}\Pixie\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; Files for each Unreal Engine version: ue_versions\<version>\ (version notes, the shipped PixieBridge build in
; plugin\, created by ue_plugin\build_plugin.ps1) and ue_versions\_shared\ (API rules and recipes for every UE 5
; version). Versions without a shipped build get one built on the user's PC (plugin_builder.py -> {app}\plugin_builds).
; Needed only for Pro features, but always copied: the guard in
; licensing.is_pro_active() blocks access without a subscription.
Source: "{#SourcePython}\ue_versions\*"; DestDir: "{app}\ue_versions"; Excludes: "README.md"; Flags: ignoreversion recursesubdirs createallsubdirs

; The RSA public key is required; the private key must NEVER get in here.
Source: "{#SourcePython}\public_key.pem"; DestDir: "{app}"; Flags: ignoreversion; Check: FileExists(ExpandConstant('{#SourcePython}\public_key.pem'))

; config.json is NOT copied: main.py/config_loader.py creates it automatically
; on first run (through the onboarding wizard), so its absence
; in the installer is the correct behavior, not an oversight.

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
; --- Registering the pixie:// protocol ---
; After installation, clicking a pixie://license/<KEY> link in the email starts
; Pixie.exe with that link as an argument (sys.argv[1] in main.py),
; which is parsed by licensing.try_apply_from_argv().
Root: HKCU; Subkey: "Software\Classes\pixie"; ValueType: string; ValueName: ""; ValueData: "URL:Pixie Protocol"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\pixie"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\pixie\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"",1"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\pixie\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" ""%1"""; Flags: uninsdeletekey

; --- HKCU\Software\Pixie: the place for machine_id (created automatically
; by the app itself through licensing.save_machine_id_to_registry, but we
; create the key in advance so the uninstaller can remove it cleanly). ---
Root: HKCU; Subkey: "Software\Pixie"; Flags: uninsdeletekeyifempty

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
; One-click update from the app (updates.installer_command): PixieSetup.exe /SILENT /RELAUNCH ...;
; the installer starts Pixie again by itself once the new files are in place.
Filename: "{app}\{#MyAppExeName}"; Flags: nowait; Check: IsRelaunch

[UninstallDelete]
; Delete the license state/config on full uninstall so no keys are left
; on disk (the user can reinstall and activate again).
Type: files; Name: "{app}\pixie_license_state.json"
Type: files; Name: "{app}\config.json"
; A damaged settings file kept for the user, and an unfinished save: both hold the API and licence keys.
Type: files; Name: "{app}\config.json.*"
; --- v1.2.8: full cleanup of Pixie's runtime artifacts ---
; The uninstaller used to leave pixie_agent.log, pixie_debug.log,
; script_library_index.json and the contents of the _internal folder behind, so
; after uninstalling, the directory still had "a root Pixie folder
; with logs and script_library_index". Now we delete ALL artifacts:
;   - agent logs and debug logs (pixie_agent.log, pixie_agent.log.1..N,
;     pixie_debug.log)
;   - the UE script library index (script_library_index.json)
;   - pixie_config.json (if it was created)
;   - the _internal folder (PyInstaller --onedir unpacks only DLLs/data there,
;     all files are regenerated on the next install)
;   - the ue_versions folder, if it is empty after the files are deleted
Type: files; Name: "{app}\pixie_agent.log"
Type: files; Name: "{app}\pixie_agent.log.*"
Type: files; Name: "{app}\pixie_debug.log"
Type: files; Name: "{app}\script_library_index.json"
Type: files; Name: "{app}\script_library_index.json.tmp"
Type: files; Name: "{app}\pixie_config.json"
Type: files; Name: "{app}\pixie_config.example.json"
Type: files; Name: "{app}\*.log"
; v1.9.5: Pixie's long-term memory lives next to the exe; a full uninstall removes it so a fresh install
; does not inherit conversations from an old installation. Normal in-app updates do not run this section.
Type: filesandordirs; Name: "{app}\memory"
Type: files; Name: "{app}\_internal\*"
Type: dirifempty; Name: "{app}\_internal"
Type: dirifempty; Name: "{app}\ue_versions"
Type: filesandordirs; Name: "{app}\plugin_builds"
; Cursor control: the icon model and its runtime, downloaded when the user switched it on.
Type: filesandordirs; Name: "{app}\cursor"
Type: dirifempty; Name: "{app}"

[Code]
// True for the silent update started from the app (updates.installer_command passes /RELAUNCH).
// A normal install keeps the usual "Launch Pixie" checkbox on the last page instead.
function IsRelaunch: Boolean;
begin
  Result := WizardSilent and (Pos('/RELAUNCH', UpperCase(GetCmdTail)) > 0);
end;
