# Kestrel Control

A desktop app for watching a Kestrel drone: link, mode, altitude and battery
along the top, an offline map of the site in the middle, and the alerts on
the right, where you mark each one **Real threat** or **False alarm**.

**Watch only.** Kestrel Control never sends flight commands. Every outgoing
MAVLink message goes through a guard that only lets a telemetry-rate request
out; anything else (arm, mode change, take-off, waypoints, RTL) is refused in
code before it reaches the network. It also sends no heartbeats and uses
system id 254, so it can't stand in for Kestrel's own link and hide
ArduPilot's ground-station failsafe.

## Install (once)

```bash
source ~/kestrel-ai/bin/activate
pip install -r requirements-control.txt   # PySide6; never opencv-python
./install_desktop.sh                      # app menu entry + desktop icon
```

Then start **Kestrel Control** from the app menu or the desktop icon.
Right-click it for **Demo (simulated)**. On a stock Ubuntu desktop, if the
icon is greyed out, right-click it and choose **Allow Launching**. Under WSL
the entry appears in the Windows Start menu, in the Ubuntu folder.
`./install_desktop.sh --remove` takes the shortcuts away again.

## Running from a terminal

```bash
./kestrel-control                                  # listen on tcp:127.0.0.1:5763
./kestrel-control --config sim/kestrel_sim.yaml    # the simulator's site map
./kestrel-control --address udp:0.0.0.0:14550      # another MAVLink drone
./kestrel-control --demo                           # pretend drone, clearly labelled
```

The address can also be changed in the top bar: type it and press Enter, or
use **Stop** / **Listen**. Any pymavlink address works (`tcp:`, `udp:`,
`udpout:`, a serial port like `/dev/ttyUSB0,57600`).

Port 5763 is ArduPilot SITL's second TCP port; Kestrel itself uses 5762, so
both can be connected at once.

| File | What Kestrel Control does with it |
|---|---|
| `config.yaml` (or `--config`) | Reads the perimeter and zones for the map |
| `intrusions.log` | Reads alerts, and picks up new ones every second |
| `snapshots/` | Shows the photo for each alert |
| `reviews.jsonl` | Saves your answers, one line per click; the last answer wins |

**Demo mode** shows a SIMULATED banner and uses a pretend drone and pretend
alerts. It doesn't open a MAVLink link, read `intrusions.log` or save any
answers.

Map: scroll to zoom, drag to pan, double-click to fit the site again. Click
an alert pin to open that alert.

## Building a Windows .exe (later)

Build on a Windows PC; PyInstaller can't cross-build from Linux.

1. Install Python 3.12 or newer from python.org, and copy this repository over.
2. In PowerShell in the repository folder:
   ```powershell
   py -m venv venv
   venv\Scripts\activate
   pip install PySide6 pymavlink pyyaml pyinstaller
   ```
   (No ultralytics or OpenCV: the app doesn't use them.)
3. Make an icon: convert `control/assets/kestrel.svg` to `kestrel.ico`
   (e.g. with Inkscape or any online SVG-to-ICO converter).
4. Build:
   ```powershell
   pyinstaller --noconsole --onefile --name KestrelControl --icon kestrel.ico `
     --add-data "control/assets;control/assets" kestrel_control.py
   ```
5. You'll get `dist\KestrelControl.exe`. Put `config.yaml` next to it (and
   `intrusions.log` / `snapshots\` if you're reviewing copied evidence): the
   .exe looks next to itself for those. Or pass `--config`, `--log` and
   `--snapshots`.

Windows Defender sometimes flags fresh one-file PyInstaller builds. If it
does, build with `--onedir` instead of `--onefile`, or code-sign the .exe.
