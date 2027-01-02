#!/usr/bin/env python3
"""
Kestrel - the single command that runs the whole system.

    python kestrel.py              # asks for / confirms settings, then flies
    python kestrel.py --use-saved  # skip the questions, fly the saved config

Threads:
    main        mission state machine (10 Hz) + video window
    mavlink     flight.py reader: telemetry in, heartbeat out
    perception  camera + YOLO + tracking -> queue -> mission

Whatever goes wrong, the drone must never be left hovering with nobody in
charge: Ctrl+C and q send it home, and a crash in the mission code
commands RTL and keeps watching until it has landed.
"""
import argparse
import os
import queue
import signal
import sys
import time
import traceback

from kestrel_core import active_site, gps_flight, gps_site
from kestrel_core import config as config_mod
from kestrel_core import wizard
from kestrel_core.alerts import Alerts, delete_old_sightings, draw_box
from kestrel_core.assessment import Assessor
from kestrel_core.behaviour import records as behaviour_records
from kestrel_core.behaviour.reader import BehaviourReader
from kestrel_core.flight import Flight, FlightError
from kestrel_core.mission import Mission, State
from kestrel_core.safety import SafetyGate
from kestrel_core.track import DIRNAME as TRACK_DIR, Recorder

TICK_S = 0.1


def drain(q: queue.Queue) -> list:
    items = []
    while True:
        try:
            items.append(q.get_nowait())
        except queue.Empty:
            return items


class Window:
    """Live view. Optional: a missing display must never affect the flight."""

    def __init__(self, enabled: bool):
        self.enabled = enabled
        self.cv2 = None
        if enabled:
            import cv2
            self.cv2 = cv2

    def show(self, report, mission) -> bool:
        """Returns True if the user pressed q."""
        if not self.enabled or report is None or report.frame is None:
            return False
        cv2 = self.cv2
        try:
            img = report.frame.copy()
            # Boxes come from the same report as the frame, so they line up;
            # levels come from the mission's latest assessment of each track.
            for d in report.detections:
                a = mission.assessments.get(d.track_id)
                level = a.level if a is not None else ""
                draw_box(img, d.box, f"#{d.track_id} {level or '--'}", level)
            tel = mission.flight.telemetry()
            text = f"{mission.state.name}  alt {tel.alt:.1f} m  batt {tel.battery_pct}%"
            if mission.target_id is not None:
                text += f"  target #{mission.target_id}"
            cv2.putText(img, text, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
            if report.zoom_frame is not None:
                # The zoomed view, small, in the bottom right corner.
                h, w = img.shape[0] // 2, img.shape[1] // 2
                img[-h:, -w:] = cv2.resize(report.zoom_frame, (w, h))
                cv2.rectangle(img, (img.shape[1] - w, img.shape[0] - h),
                              (img.shape[1] - 1, img.shape[0] - 1), (0, 255, 255), 1)
            cv2.imshow("Kestrel", img)
            return cv2.waitKey(1) & 0xFF == ord("q")
        except Exception as e:
            print(f"Video window disabled: {e}")
            self.enabled = False
            return False

    def close(self):
        if self.cv2 is not None:
            try:
                self.cv2.destroyAllWindows()
            except Exception:
                pass


def session_note(config_path: str, cfg) -> str:
    """One line describing this run for the log. 'simulator' when the
    simulator's config is in use, so reports mark its alerts SIMULATED."""
    sim = os.path.basename(os.path.dirname(os.path.abspath(config_path))) == "sim" \
        or "sim" in os.path.basename(config_path).lower()
    return f"config {config_path} | source {'simulator' if sim else 'drone'} | link {cfg.connection}"


def share_site(cfg, config_path: str, alerts) -> None:
    """Tell Kestrel Control which perimeter this run uses. Display only, so a
    failure here is reported but never stops the flight."""
    path = os.path.join(os.path.dirname(alerts.log_path), active_site.FILENAME)
    try:
        active_site.write(cfg, config_path, path)
    except Exception as e:
        alerts.warn(f"could not share the perimeter with Kestrel Control: {e}")


def put_fence_back(flight) -> None:
    try:
        flight.put_fence_settings_back()
    except Exception as e:
        print(f"Could not put the autopilot's fence settings back ({e}). "
              "Set FENCE_ENABLE to 0 before flying somewhere else.")


def find_sites() -> str:
    """The folder Kestrel Control saves GPS sites in."""
    here = os.path.abspath(gps_site.DIRNAME)
    return here if os.path.isdir(here) else os.path.join(config_mod.REPO_DIR, gps_site.DIRNAME)


def site_from(text: str) -> str:
    """--site takes a file, or the name of a saved site."""
    return text if os.path.exists(text) else gps_site.site_path(find_sites(), text)


def fly(cfg, show_window: bool, config_path: str = "config.yaml") -> int:
    alerts = Alerts()
    try:
        delete_old_sightings(alerts.log_path, cfg.behaviour["keep_days"])
    except OSError as e:
        alerts.warn(f"could not delete old positions from the log: {e}")
    alerts.session(session_note(config_path, cfg))
    flight = Flight(cfg.connection, SafetyGate(cfg), log=alerts.info)
    try:
        flight.connect()
    except Exception as e:
        print(f"Could not connect to the drone: {e}")
        return 1
    frame = None
    if cfg.site_file:
        # A GPS site: work out its fence and route from where the drone is
        # now, and give the autopilot the same fence as a backup.
        try:
            site = gps_site.load(cfg.site_file)
            print("Waiting for a steady GPS position...")
            cfg, frame, notes = gps_flight.prepare(cfg, site, flight.wait_position())
            for note in notes:
                print(f"  NOTE: {note}")
            flight.gate = SafetyGate(cfg)
            flight.load_fence([(p.lat, p.lon) for p in site.pins])
        except (gps_flight.SiteRefused, FlightError, ValueError, KeyboardInterrupt) as e:
            print(f"Not flying: {e or 'cancelled'}")
            put_fence_back(flight)
            flight.close()
            return 1
    share_site(cfg, config_path, alerts)
    track = Recorder(os.path.join(os.path.dirname(alerts.log_path), TRACK_DIR), warn=alerts.warn)

    # Imported here: perception pulls in OpenCV/YOLO, which the wizard doesn't need.
    from kestrel_core.perception import Perception
    reports: queue.Queue = queue.Queue(maxsize=5)
    perception = Perception(cfg, flight.telemetry, reports, log=alerts.info)
    perception.start()   # starts loading YOLO while the drone arms
    # Runs beside the old scoring while it's being tested. It writes to its
    # own records and can ask the mission to keep watching someone; the mission
    # decides, and every move still goes through the safety gate.
    behaviour = BehaviourReader(cfg, behaviour_records.Records(
        os.path.join(os.path.dirname(alerts.log_path), behaviour_records.DIRNAME),
        cfg.behaviour["keep_days"]), say=alerts.info, photo=alerts.snapshot)
    mission = Mission(cfg, flight, Assessor(cfg), alerts, perception.healthy,
                      set_zoom=perception.set_zoom, worth_watching=behaviour.worth_watching)
    window = Window(show_window)

    try:
        flight.arm()
        if frame and not gps_flight.agrees(frame, flight.telemetry()):
            flight.disarm()
            raise FlightError("the drone's position shifted while it was getting ready; try again")
    except (FlightError, KeyboardInterrupt) as e:
        print(f"Not flying: {e or 'cancelled'}")
        perception.stop()
        put_fence_back(flight)
        flight.close()
        return 1

    mission.start()
    interrupted = False
    crashed = False
    last_rtl = 0.0
    try:
        while mission.state != State.LANDED:
            started = time.monotonic()
            try:
                track.record(flight.telemetry())
                if not crashed:
                    seen = drain(reports)
                    mission.tick(seen)
                    behaviour.process(seen)
                else:
                    # The mission code failed; keep the autopilot on RTL
                    # until it lands, without trusting the mission again.
                    drain(reports)
                    tel = flight.telemetry()
                    if not tel.armed:
                        alerts.info("landed and disarmed")
                        break
                    if tel.mode not in ("RTL", "LAND") and started - last_rtl > 3:
                        flight.rtl()
                        last_rtl = started
                if window.show(perception.latest_report, mission):
                    raise KeyboardInterrupt
                time.sleep(max(0.0, TICK_S - (time.monotonic() - started)))
            except KeyboardInterrupt:
                if interrupted:
                    # Kestrel may still be flying it home round a corner of
                    # the fence. Hand over, or it would be left hovering.
                    if flight.telemetry().mode not in ("RTL", "LAND"):
                        flight.rtl()
                        time.sleep(1)
                    alerts.warn("exiting; the autopilot continues its return home by itself")
                    break
                interrupted = True
                alerts.warn("stop requested: returning home "
                            "(Ctrl+C again to exit the program; the drone still lands)")
                if crashed:
                    flight.rtl()
                else:
                    mission.emergency_return("operator stop")
            except Exception:
                alerts.warn("mission error, returning home:\n" + traceback.format_exc())
                crashed = True
                try:
                    flight.rtl()
                    last_rtl = time.monotonic()
                except Exception:
                    pass
    finally:
        alerts.stop_clip()
        perception.stop()
        window.close()
        put_fence_back(flight)
        flight.close()
    return 0


def _stop_signal(signum, frame):
    raise KeyboardInterrupt


def main() -> int:
    # Install these explicitly: a program started in the background inherits
    # "ignore SIGINT", and then Ctrl+C would silently do nothing. SIGTERM
    # (plain `kill`, or a service manager stopping us) also means "go home".
    signal.signal(signal.SIGINT, _stop_signal)
    signal.signal(signal.SIGTERM, _stop_signal)

    parser = argparse.ArgumentParser(description="Kestrel autonomous security drone")
    parser.add_argument("--config", default="config.yaml", help="settings file (default: config.yaml)")
    parser.add_argument("--use-saved", action="store_true",
                        help="fly the saved settings without asking (they're still validated)")
    parser.add_argument("--site", help="fly this GPS site (a name from Kestrel Control's SITE page, or a file) "
                                       "instead of the perimeter in metres")
    parser.add_argument("--setup-only", action="store_true", help="run the settings wizard, don't fly")
    parser.add_argument("--no-window", action="store_true", help="don't show the video window")
    args = parser.parse_args()

    try:
        if args.use_saved:
            cfg = config_mod.load(args.config)
            if args.site:
                cfg.site_file = site_from(args.site)
            print(f"Using {args.config}:\n{wizard.summary(cfg)}")
        else:
            cfg = wizard.setup(args.config, sites=find_sites())
            if args.site:
                cfg.site_file = site_from(args.site)
                print(f"Fence: {cfg.site_file}")
    except (KeyboardInterrupt, EOFError):
        # Ctrl+C / Ctrl+D mid-question: leave the old file untouched.
        print("\nSetup cancelled; nothing was saved.")
        return 1
    except (OSError, ValueError) as e:       # ConfigError is a ValueError
        print(f"Can't use {args.config}: {e}")
        return 1

    if args.setup_only:
        return 0
    if not args.use_saved:
        try:
            if input("\nTake off and start the patrol? (y/n) [n]: ").strip().lower() not in ("y", "yes"):
                print("Not flying.")
                return 0
        except (KeyboardInterrupt, EOFError):
            print("\nNot flying.")
            return 0
    return fly(cfg, show_window=not args.no_window, config_path=args.config)


if __name__ == "__main__":
    sys.exit(main())
