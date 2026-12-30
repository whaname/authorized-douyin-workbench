#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\DouyinWorkbench"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif
#ifndef IconFile
  #define IconFile "app.ico"
#endif

[Setup]
AppId={{E31B257A-0A76-4F9A-97B4-A31FB8990D71}
AppName=授权视频下载工作台
AppVersion={#AppVersion}
AppVerName=授权视频下载工作台 {#AppVersion}
AppPublisher=Authorized Douyin Workbench
AppPublisherURL=https://github.com/whaname/authorized-douyin-workbench
AppSupportURL=https://github.com/whaname/authorized-douyin-workbench/issues
DefaultDirName={localappdata}\Programs\AuthorizedDouyinWorkbench
DefaultGroupName=授权视频下载工作台
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=AuthorizedDouyinWorkbench-Setup-{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\DouyinWorkbench.exe
LicenseFile=..\LICENSE
InfoBeforeFile=..\packaging\INSTALL_NOTICE.txt
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
VersionInfoVersion=0.1.0.0
VersionInfoProductName=Authorized Douyin Workbench
VersionInfoDescription=Authorized Douyin Download Workbench

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\授权视频下载工作台"; Filename: "{app}\DouyinWorkbench.exe"; WorkingDir: "{app}"
Name: "{group}\卸载授权视频下载工作台"; Filename: "{uninstallexe}"
Name: "{autodesktop}\授权视频下载工作台"; Filename: "{app}\DouyinWorkbench.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\DouyinWorkbench.exe"; Description: "启动授权视频下载工作台"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

