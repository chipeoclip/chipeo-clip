; ChipeoClip - Instalador ONEDIR (PREPARADO, todavía no activo)
; Instala la CARPETA del programa (ChipeoClip.exe + su carpeta
; _internal con las DLL al lado): el programa abre sin extraer
; nada a la carpeta temporal, y el error «Failed to load Python
; DLL» desaparece de raíz.
; Se usa cuando se active la transición onedir (ver LEEME.txt):
; el workflow copiaría este archivo a la raíz como
; chipeoclip_installer.iss o compilaría este directamente.
; Espera la carpeta en dist-onedir\ChipeoClip\ y logo.ico en la
; raíz del proyecto.

#define MyAppName "ChipeoClip"
#define MyAppVersion "1.30"
#define MyAppPublisher "ChipeoClip"
#define MyAppExeName "ChipeoClip.exe"

[Setup]
AppId={{8F3C2A10-7B4D-4E6A-9C21-5D8E0A1B3F47}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
OutputDir=dist
OutputBaseFilename=ChipeoClip-Setup-{#MyAppVersion}
SetupIconFile=logo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"; Flags: checkedonce

[Files]
Source: "dist-onedir\ChipeoClip\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Abrir {#MyAppName} ahora"; Flags: nowait postinstall skipifsilent
