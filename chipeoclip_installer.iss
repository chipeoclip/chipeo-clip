; ChipeoClip - Instalador de Windows (Inno Setup)
; El usuario ELIGE la carpeta de instalacion (pagina de directorio
; estandar de Inno Setup), se crea acceso directo en el menu Inicio,
; acceso directo en el escritorio (opcional, marcado por defecto),
; desinstalador e icono del programa.
; Compilar con:  iscc chipeoclip_installer.iss
; Espera el .exe portable en dist\ChipeoClip.exe y el icono logo.ico
; en la carpeta del proyecto (ambos los genera build-windows.yml).

#define MyAppName "ChipeoClip"
#define MyAppVersion "1.29"
#define MyAppPublisher "ChipeoClip"
#define MyAppExeName "ChipeoClip.exe"

[Setup]
AppId={{8F3C2A10-7B4D-4E6A-9C21-5D8E0A1B3F47}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
; La pagina para elegir la carpeta de instalacion queda ACTIVA
; (no se pone DisableDirPage): el usuario decide donde instalar.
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
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Abrir {#MyAppName} ahora"; Flags: nowait postinstall skipifsilent
