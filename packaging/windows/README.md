# IndShield for Windows

[Download the Windows x64 preview installer](https://github.com/SurajSanap/IndShield/releases/download/windows-v0.3.0/IndShieldSetup.exe). The [0.3.0 release](https://github.com/SurajSanap/IndShield/releases/tag/windows-v0.3.0) includes the SHA-256 checksum and third-party notices.

The installer adds IndShield to the Start menu. IndShield opens in its own resizable Windows window with an animated startup screen. Create the operator account and test a camera in that window. Keep the dashboard feed open while monitoring. Closing the window stops the local service.

The desktop window uses Microsoft Edge WebView2. Setup downloads the Evergreen Runtime from Microsoft when it is missing. An offline PC can run setup once the runtime is installed.

## Build on Windows x64

Use Python 3.12, a CPU build of PyTorch, and the Inno Setup compiler. Activate the build environment before running these commands from the repository root.

```powershell
python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r packaging/windows/requirements.txt
python packaging/windows/build.py --inno-compiler "C:/Program Files/Inno Setup 7/ISCC.exe"
```

The installer is written to `dist/windows/IndShieldSetup.exe`. Omit `--inno-compiler` to build the unpacked app only.

## First run

1. Open **IndShield** from the Start menu and create the local operator account. After sign-in, all workspace pages are available.
2. Open **Cameras** and enter a USB webcam index such as `0`, a local HTTP or RTSP stream URL, or an IP Webcam address and port.
3. Select **Test camera** to confirm the source returns a frame. Choose the safety checks you need and save the camera.
4. Add or edit more cameras from **Cameras**. Switch feeds from **Overview** and review recorded events in **Incidents**.

The Windows app includes fire, PPE, restricted-zone person detection, emergency pose detection, and local employee enrollment and recognition. It also includes incident analytics with CSV export, workplace reports on this PC, motion analysis, and the local safety assistant. Accounts, camera settings, incidents, and logs are stored per user under `%LOCALAPPDATA%/IndShield` and retained across upgrades.

For optional online integrations, add your credentials to `%LOCALAPPDATA%/IndShield/.env` and restart IndShield. Set `GEMINI_API_KEY` for Gemini and optionally `GEMINI_MODEL`. For fire SMS, set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, and `ADMIN_PHONE_NUMBER`. Setup keeps these settings local to your PC.

Before client distribution, confirm the redistribution terms for the bundled libraries and model checkpoints, sign the installer, and validate it on a clean client PC with the intended camera.
