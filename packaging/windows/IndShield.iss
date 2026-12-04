#ifndef BundleDir
  #error "BundleDir must point to the PyInstaller IndShield directory."
#endif
#ifndef OutputFolder
  #error "OutputFolder must point to the installer output directory."
#endif
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{9F447B50-C8A2-4F21-8322-3D6877626303}
AppName=IndShield
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\IndShield
DefaultGroupName=IndShield
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
AppMutex=Local\IndShield.Desktop
UninstallDisplayIcon={app}\IndShield.exe
OutputDir={#OutputFolder}
OutputBaseFilename=IndShieldSetup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\IndShield"; Filename: "{app}\IndShield.exe"

[Run]
Filename: "{app}\IndShield.exe"; Description: "Open IndShield"; Flags: nowait postinstall skipifsilent
