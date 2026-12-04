# IndShield Windows pilot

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

1. Open **IndShield** from the Start menu and create the local operator account.
2. Enter a USB webcam index such as `0`, or a complete HTTP or RTSP stream URL on the local network.
3. Select **Test camera** and check for a confirmation that the camera returned a video frame.
4. Select the checks you need, then **Save and open dashboard**. Use **Manage cameras** to change the source later.
5. Use **Incidents** to review any recorded events.

The pilot supports one configured camera and includes CPU fire, PPE, and person detection. Account data, camera settings, incidents, and logs are stored per user under `%LOCALAPPDATA%/IndShield`. The app binds to the local computer and keeps its data directory across reinstalls. Gemini, SMS, and the optional pose and face checkpoints are outside this pilot.

Before client distribution, confirm the redistribution terms for the bundled libraries and model checkpoints, sign the installer, and validate it on a clean client PC with the intended camera.
