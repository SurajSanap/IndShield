#ifndef BundleDir
  #error "BundleDir must point to the PyInstaller IndShield directory."
#endif
#ifndef OutputFolder
  #error "OutputFolder must point to the installer output directory."
#endif
#ifndef AppVersion
  #define AppVersion "0.2.0"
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
SetupIconFile=IndShield.ico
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

[Code]
const
  WebView2Key = 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebView2Bootstrapper = 'MicrosoftEdgeWebView2Setup.exe';
  WebView2Help = 'Install the Microsoft Edge WebView2 Evergreen Runtime and run IndShield Setup again.';

function HasWebView2(RootKey: Integer): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(RootKey, WebView2Key, 'pv', Version) and
    (Version <> '') and (Version <> '0.0.0.0');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExitCode: Integer;
begin
  Result := '';
  if HasWebView2(HKCU) or HasWebView2(HKLM32) then
    Exit;

  try
    DownloadTemporaryFile('https://go.microsoft.com/fwlink/p/?LinkId=2124703', WebView2Bootstrapper, '', nil);
    if not Exec(ExpandConstant('{tmp}\' + WebView2Bootstrapper), '/silent /install', '',
                SW_HIDE, ewWaitUntilTerminated, ExitCode) then
    begin
      Log(Format('Could not launch the WebView2 bootstrapper (%d).', [ExitCode]));
      Result := WebView2Help;
    end;
    if not (HasWebView2(HKCU) or HasWebView2(HKLM32)) then
    begin
      Log(Format('WebView2 runtime is missing after bootstrapper exit (%d).', [ExitCode]));
      Result := WebView2Help;
    end;
  except
    Log(GetExceptionMessage);
    Result := WebView2Help;
  end;
end;
