# Kestrel Control

A desktop app for watching a Kestrel drone: link, mode, altitude and battery
along the top, the site map in the middle, and the alerts on the right, where
you mark each one **Real threat** or **False alarm**.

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
./kestrel-control                                  # listen on tcp:127.0.0.1:5770
./kestrel-control --config sim/kestrel_sim.yaml    # site map to use until Kestrel has flown
./kestrel-control --address udp:0.0.0.0:14550      # another MAVLink drone
./kestrel-control --demo                           # pretend drone, clearly labelled
```

The address can be changed in the top bar at any time: type a port (`5770`) or a
full address and press Enter, or **Connect**. It's remembered for next time.
Clear the box and press Enter to go back to the usual one. Any pymavlink address works (`tcp:`, `udp:`,
`udpout:`, a serial port like `/dev/ttyUSB0,57600`).

Port 5770 is an extra output that `start_sim.sh` asks MAVProxy for. Use it
rather than SITL's own ports (5760-5763): those accept one program per
simulator run, so once something has connected and gone, reconnecting gets
a connection with no data. 5770 accepts the app again every time, from
Ubuntu or from the Windows .exe (WSL forwards `127.0.0.1` to Windows). If a
port connects but sends nothing for 8 s, the status bar says so. Kestrel itself
flies through 5762, so listening there can stop it reaching the drone.

**NO LINK?** The reason is shown at the bottom right. Usually the simulator
isn't running: run `./start_sim.sh` and the app connects by itself, no restart
needed. Port 5770 serves one viewer at a time, so close any second window.

**The Windows .exe and alerts:** if there is no `intrusions.log` next to the
.exe, it looks for `\\wsl.localhost\Ubuntu\home\<you>\kestrel` and reads
alerts, photos and the site config from there, saving your reviews there too.
A `config.yaml` next to the .exe still wins over the one in WSL.

| File | What Kestrel Control does with it |
|---|---|
| `active_site.yaml` | Reads the perimeter and zones Kestrel is flying, and follows changes every second |
| `config.yaml` (or `--config`) | Perimeter and zones to show until Kestrel has flown |
| `sites/` | Saves the GPS pins from the SITE page, one private file per site, kept out of git |
| `tracks/` | Reads where the drone was, one file per day |
| `intrusions.log` | Reads alerts, and picks up new ones every second |
| `behaviour/alerts.jsonl` | Reads the behaviour reader's alerts, every second |
| `behaviour/reviews.jsonl` | Saves your answers to those alerts, with your name |
| `snapshots/` | Shows the photo for each alert |
| `reviews.jsonl` | Saves your answers, one line per click; the last answer wins |
| `kestrel_control.yaml` | Site location, tile source and map style for this computer |

**Demo mode** shows a SIMULATED banner and uses a pretend drone and pretend
alerts. It doesn't open a MAVLink link, read `intrusions.log` or save any
answers.

## The SITE page: the fence as GPS pins

Stand at a corner, copy your location from your phone's map, paste it in and
press **ADD PIN**. Go round the edge in order. Pins can be named, reordered and
deleted, and every change is saved straight away.

It accepts:

- `-20.1234, 30.5678` (latitude first)
- `20°07'24.2"S 30°34'04.1"E`, or `S 20 7 24.2, E 30 34 4.1`
- a full Google Maps link with coordinates in it. Short links
  (`maps.app.goo.gl`) have none: open one in a browser and copy the full link.

Anything unclear is refused with the reason, never guessed. Phone GPS can be
several metres out, so no pin is exact.

On the map you can click to add a pin and drag one to move it. The solid line is
the fence; the dashed line is where the drone would fly, the **safety gap**
inside it (15 m unless you change it). Below the list are the fence's length,
its area and roughly how long one patrol takes, at 5 m/s with a look round at
every corner. A drone set to fly faster takes less.

**CONFIRM THIS FENCE** shows the whole shape and asks you to press again. Adding,
moving, reordering or deleting a pin, or changing the gap, means confirming
again. It can't be confirmed if the lines cross, if there's no room for the gap,
or if a narrow part would cut the flight path in pieces.

The satellite pictures come from the map provider, which can tell which area
you look at. The pins themselves are never sent. **DARK** asks for no pictures.

### What is checked

These must be fixed before a fence can be confirmed:

- fewer than 3 pins, or more than 100
- lines that cross
- a pin with latitude and longitude swapped, or a missing minus sign (it says
  what you probably meant)
- a pin more than 50 km from the others
- no room for the safety gap, or a neck too narrow to fly through

These are warnings:

- a pin much further from its neighbours than the rest
- a patrol too long for one battery, with how many sectors to split it into.
  Set **How long one battery flies** to your drone's real time; 20 minutes is
  only a starting value
- a fence far from the drone's last known take-off point
- a safety gap under 10 m, because phone GPS can be several metres out

**Heights are measured from take-off, not from the ground below.** Over a pit
the drone is higher than it says; over a rock dump it is lower and could hit it.
Set a patrol height that clears everything on the site.

### Uploading a file

**UPLOAD FILE** reads KML, GPX, GeoJSON and CSV, and always makes a new site that
needs confirming. A CSV needs a first row naming its columns: `latitude` and
`longitude`, or `easting` and `northing`, and optionally `name`. For a KMZ, unzip
it and upload the KML inside.

- KML, GPX and GeoJSON are WGS84 (the system phones use) by their own rules, and
  are read that way unless the file says otherwise or the numbers can't be degrees.
- Otherwise it asks which map system the numbers are in: WGS84, UTM, Arc 1950, or
  any other by its EPSG number. If you don't know, cancel and ask the surveyor.
- Some old systems have several official conversions that differ by many metres.
  It lists each with its accuracy and asks. The safety gap is made bigger than
  that error.
- More than 100 points are thinned, moving the line by 1 m at most.

Always compare the corners with the satellite picture. If the whole shape is
shifted, the map system was wrong.

### Flying it

```bash
python kestrel.py --site "My site"     # or pick it in the setup questions
```

Kestrel checks the site again, with the drone's real position, and refuses to
fly if it isn't confirmed, if the drone is outside the fence or too close to it,
or if the furthest corner is too far to get home from on the battery reserve.

- **The fence is a hard limit.** Every move, and the straight line to it, must
  stay inside by the gap (less up to 3 m for drift). If the drone is pushed to
  half the gap, it goes home.
- **Going home** is straight if that's clear. If it would cross the fence, Kestrel
  flies round first, then hands over to the autopilot. If the battery falls to
  half the reserve, or the position is lost, it goes straight home.
- **The autopilot gets the same fence** as a backup, and Kestrel won't fly
  without it. This replaces any fence stored on the drone. Its fence settings
  are put back after landing; the corners stay stored but switched off.
- The same pins are the fence for [staying near and crossing](BEHAVIOUR.md).
- Zones and gates in the settings file are in metres from an old take-off point,
  so they are left out of a GPS flight, and it says so.

Known limit: if Kestrel itself stops working in flight, the autopilot flies home
in a straight line, which on an L- or U-shaped site can cross the outside.

To try it without a drone: [SIM_TEST.md](SIM_TEST.md#5-fly-a-gps-site).

## Alerts from the behaviour reader

WATCH, CHECK and ALERT entries come from the [behaviour reader](BEHAVIOUR.md);
LOW, MEDIUM and HIGH come from the older scoring. Both are in one list, newest
first. Click one to see its sentence, its confidence and why, the points behind
it and its photo. Its pin is on the map.

Type your name next to **REVIEWED BY** before answering. It's saved with every
answer, and asked for again each time the app opens. REPORTS covers only the
older scoring for now.

## Which perimeter is shown

The map, globe and REPORTS use the perimeter and zones that Kestrel itself
loaded. Each time `kestrel.py` connects to the drone it writes them to
`active_site.yaml`, next to `intrusions.log`, whichever config file it was
started with. Control picks that up within about a second, with no restart.
Between flights it keeps showing the latest run's perimeter. Changing a config
file does nothing on the map until Kestrel next starts with it, because until
then the drone isn't using it either.

Above the map, **PERIMETER · KESTREL 12-26 21:08** means it came from the
Kestrel run that started then; **CONFIG FILE** means Kestrel hasn't shared one
yet. REPORTS draws older incidents on the current perimeter too.

## Where the drone was at a time

Under the map, **DRONE POSITION** has two choices. **NOW** shows the live drone
only. **AT A TIME** also marks where it was at a date and time you type or pick,
or drag to on the slider, which covers that day's recording. The past position
is an outlined arrow labelled with its time, with a dashed line for the two
minutes before it. Its distance from home, altitude, battery and mode are
written under the slider. The live drone, solid, stays on the map, and the
readouts along the top are always live. Past positions show on the 2D map only.

`kestrel.py` records the position once a second while it runs, to
`tracks/YYYY-MM-DD.csv` next to `intrusions.log` (about 0.2 MB an hour, never
deleted automatically). Flights from before this was added have no track. If
nothing was recorded within 3 seconds of the time you choose, the app says so
and gives the nearest record instead of guessing. The perimeter drawn is the
current one, even for an older time.

## Refresh

**REFRESH** (or F5 / Ctrl+R) sits beside LIVE and REPORTS. It clears the alerts
and the drone's trail from the LIVE screen, so only alerts that arrive from then
on show, and they stay cleared when the app is reopened. If the drone's link is
down it also tries to connect again straight away. The result shows beside the
button. A working link is left alone, and a link you turned off with **Stop**
stays off. It never sends flight commands.

Clearing only hides. `intrusions.log`, the photos and your answers are not
touched, REPORTS still covers every alert, and **SHOW OLD** above the alert list
brings the cleared ones back. The list of cleared alerts is kept in
`kestrel_control_cleared.txt`, next to `kestrel_control.yaml`.

## Maps

Two switches sit above the map.

- **2D MAP / GLOBE.** The globe is drawn by the app itself (no browser).
  Drag to rotate, scroll to zoom towards the cursor, and click to fly in to
  the site and land on the 2D map. Zoomed out it shows NASA's Blue Marble.
  With SATELLITE on, zooming in streams the same satellite tiles onto the
  globe, down to street level, with the perimeter, zones and drone drawn on
  top. With DARK on it stays offline, so it stops at Blue Marble's detail
  (about 10 km a pixel) and says so.
- **DARK / SATELLITE.** Dark works anywhere, with no internet. Satellite uses
  Esri World Imagery tiles, credited in the corner. Every tile you view is
  cached, so areas you've looked at before still show offline. If the
  imagery can't be reached and nothing is cached, the map goes back to dark
  and the status bar says why.

On the 2D map: scroll to zoom, drag to pan, double-click to fit the site.
Click an alert pin to open that alert. Every zone in the config is drawn:
work areas in grey, restricted zones in red, fence buffers dashed.

**Where the site is.** `config.yaml` only holds metres from take-off, so the
globe and the satellite view need the take-off point's latitude and
longitude. The app uses, in order: `--home LAT,LON` or `home:` in
`kestrel_control.yaml`; the live drone's GPS; the last location learned from
the drone; your past alerts. The top-right of the map shows which one it's using.

**`kestrel_control.yaml`** (next to `config.yaml`, kept out of git because
it holds the site's location):

```yaml
home: null              # or [-17.82, 31.05] to pin it
tiles:                  # any {z}/{x}/{y} tile server
  name: Esri World Imagery
  url: https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}
  credit: "Powered by Esri · Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community"
  max_zoom: 19
last_home: null         # written by the app
map_style: dark         # written by the app
```

Before using satellite at a real site, two things to know:
- Fetching tiles tells the tile server roughly where the site is, the same as
  opening that spot in any web map. With DARK selected, neither view sends anything.
- Esri's free basemaps have usage terms. For commercial use, check them or
  point `tiles.url` at a provider you have an agreement with.

Tiles are cached in `~/.cache/Quorin/Kestrel Control/tiles` on Ubuntu and in
`%LOCALAPPDATA%\Quorin\Kestrel Control\cache\tiles` on Windows, or
wherever `--cache` points.

## Reports

The **LIVE / REPORTS** switch under the top bar opens a report built from
`intrusions.log`. The log is only read: nothing in it is ever changed or
deleted. The report updates while Kestrel runs, keeping your filters, the
selected incident and where you had scrolled to.

- **Incidents.** Alerts within 10 m and 2 minutes of each other (chained) are
  one incident, as are alerts with the same tracker number within 2 minutes.
  Two people seen in the same camera frame are never put in one incident.
- **Filters.** Time range, level, zone, review answer (real, false alarm, not
  reviewed) and session. Review answers come from the LIVE view, so a row's
  **Review in LIVE view** button takes you there.
- **Totals and analysis.** A plain-sentence summary built only from counts in
  the log. Totals by level, zone and hour, and medium and high threats by
  zone and hour with their scoring reasons. A hotspot map, busiest hours,
  places with incidents in more than one session, changes between sessions,
  and a ranked list of what needs attention, with each item's evidence and
  score.
- **Movement** for each incident: first and last seen, time observed, path,
  distance and zones entered. It's labelled stationary, moving, loitering,
  entering a restricted zone, or *not enough data*. The thresholds are shown
  in the tab and in the PDF. Kestrel only sees people while the drone is
  looking, so gaps of more than 30 s are marked "not observed" and never
  drawn as a path.
- **What it never does.** Name anyone (tracker numbers are not identities),
  guess why someone was there, or describe activities.
- **Export.** PDF (filters, time made, summary, analysis, every incident and
  its photos) and CSV (one row per alert or position, with the photo file
  name and whether it was found). Missing photos are flagged. Simulator and
  demo data is marked SIMULATED. Exported files are named
  `kestrel_report_*` and are kept out of git, because they hold site data.

Kestrel writes three kinds of line for reports. All are appended, never
edited. `SEEN` lines older than `behaviour: keep_days` are deleted when Kestrel starts:

| Line | Meaning |
|---|---|
| `SESSION \| started \| config ... \| source simulator` | A Kestrel run started; `source simulator` when run with `sim/` settings |
| `... \| frame 1234 \|` on an alert | The camera frame the person was in |
| `SEEN \| person #12 \| approx ...` | Every 5 s, where someone already alerted on is now |

Older logs without these still work. Sessions are split at Kestrel's
"exiting" line or a 30-minute gap. Two alerts in the same second count as the
same frame. Positions at ArduPilot's simulator start point are marked
SIMULATED.

## Building a Windows .exe (later)

Build on a Windows PC; PyInstaller can't cross-build from Linux.

1. Install Python 3.12 or newer from python.org, and copy this repository over.
2. In PowerShell in the repository folder:
   ```powershell
   py -m venv venv
   venv\Scripts\activate
   pip install PySide6 pymavlink pyyaml numpy pyproj pyinstaller
   ```
   (No ultralytics or OpenCV: the app doesn't use them.)
3. Make an icon from `control/assets/kestrel_icon.png` (the Quorin mark):
   ```powershell
   python -c "from PIL import Image; Image.open('control/assets/kestrel_icon.png').save('kestrel.ico', sizes=[(16,16),(32,32),(48,48),(256,256)])"
   ```
   (`pip install pillow` first; it's only needed for this step.)
   `--add-data` below bundles the fonts and the globe image.
4. Build:
   ```powershell
   pyinstaller --noconsole --onefile --name KestrelControl --icon kestrel.ico `
     --collect-data pyproj --add-data "control/assets;control/assets" kestrel_control.py
   ```
5. You'll get `dist\KestrelControl.exe`. Put `config.yaml` next to it (and
   `intrusions.log` / `snapshots\` if you're reviewing copied evidence): the
   .exe looks next to itself for those. Or pass `--config`, `--log` and
   `--snapshots`.

Windows Defender sometimes flags fresh one-file PyInstaller builds. If it
does, build with `--onedir` instead of `--onefile`, or code-sign the .exe.

## Credits

- Globe imagery: NASA Visible Earth, Blue Marble (public domain), via
  Wikimedia Commons, "Whole world - land and oceans". The deep ocean is
  recoloured to a neutral dark to match the app.
- Satellite imagery: Esri World Imagery (credited on screen whenever it shows).
- Fonts: Archivo (Omnibus-Type) and IBM Plex Mono (IBM), both under the SIL
  Open Font License; the licences are in `control/assets/fonts/`.
