; Inno Setup 6 Script for MuseRouter + Muse Studio
#define MyAppName "MuseRouter"
#ifndef MyAppVersion
  #define MyAppVersion "0.6.3"
#endif
#define MyAppPublisher "HTMedia"
#define MyAppURL "https://htmediakey.click"
#define MyAppExeName "start_muserouter.bat"
#define StudioAppName "Muse Studio"
#define StudioExeName "musestudio.exe"
#ifndef SourceDir
  #define SourceDir "dist_release"
#endif
#ifndef OutputDir
  #define OutputDir "release"
#endif

[Setup]
AppId={{B4E7C912-3D5A-4F81-9E2C-7A1B6D8F3054}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={localappdata}\MuseRouter
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir={#OutputDir}
OutputBaseFilename=MuseRouter_Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
CloseApplications=no
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
SetupWindowTitle=Cài đặt {#MyAppName} v{#MyAppVersion}
WelcomeLabel1=Chào mừng bạn đến với Bộ cài đặt {#MyAppName}!
WelcomeLabel2=MuseRouter — Gateway AI tương thích OpenAI (Swarm Live Monitor, Token Usage, NordVPN SOCKS5 & Auto-Assign Proxy) tích hợp kèm Muse Studio (Infinite Canvas miễn phí key bản quyền).%n%nNhấn "Next" để bắt đầu cài đặt 1-Click ngay.
SelectDirLabel3=Hệ thống sẽ cài đặt {#MyAppName} và {#StudioAppName} vào thư mục sau:
ClickNext=Nhấn "Next" để tiếp tục, hoặc nhấn "Browse" để chọn thư mục khác.
FinishedLabel=Cài đặt {#MyAppName} và {#StudioAppName} đã hoàn tất thành công!%n%nNhấn "Finish" để mở {#MyAppName} và truy cập Dashboard ngay.
ClickFinish=Nhấn "Finish" để hoàn tất.

[Tasks]
Name: "desktopicon"; Description: "Tạo biểu tượng {#MyAppName} và {#StudioAppName} ngoài màn hình Desktop"; GroupDescription: "Tùy chọn cài đặt:"; Flags: checkedonce

[Dirs]
Name: "{app}\data"
Name: "{app}\studio\projects"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: ".env,data\*,backup_versions\*,app\*.py,*.db,*.sqlite*,accounts.json,license.json,keys.json,tasks.json,proxies.json,api_key,admin_key,tunnel_token,studio\studio_settings.json,studio\projects_registry.json,studio\projects\*,studio\studio.log,*\node_modules\*"
Source: "{#SourceDir}\.env"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall

[Icons]
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{autodesktop}\{#StudioAppName}"; Filename: "{app}\{#StudioExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#StudioExeName}"; Tasks: desktopicon
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\{#StudioAppName}"; Filename: "{app}\{#StudioExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#StudioExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Mở {#MyAppName} ngay bây giờ"; Flags: postinstall nowait skipifsilent shellexec
Filename: "{app}\{#StudioExeName}"; Description: "Mở {#StudioAppName} (Infinite Canvas)"; Flags: postinstall nowait skipifsilent shellexec unchecked
