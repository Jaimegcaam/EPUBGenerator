; Inno Setup script: builds EPUBGenerator-Setup.exe from the PyInstaller folder.
; iscc /DAppVersion=1.0.0 packaging\installer.iss
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{7C1E5B54-3D0A-4B7E-9F5E-2A6B8E0C4D11}
CloseApplications=yes
RestartApplications=yes
AppName=EPUBGenerator
AppVersion={#AppVersion}
AppPublisher=EPUBGenerator
DefaultDirName={autopf}\EPUBGenerator
DefaultGroupName=EPUBGenerator
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=EPUBGenerator-Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\EPUBGenerator.exe
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Files]
Source: "..\dist\EPUBGenerator\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\EPUBGenerator"; Filename: "{app}\EPUBGenerator.exe"
Name: "{autodesktop}\EPUBGenerator"; Filename: "{app}\EPUBGenerator.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; Flags: unchecked

[Run]
Filename: "{app}\EPUBGenerator.exe"; Description: "Abrir EPUBGenerator"; Flags: nowait postinstall skipifsilent
