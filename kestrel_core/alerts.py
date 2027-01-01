"""
Telling humans what the drone saw: console, intrusions.log, snapshots, clips.

Kestrel only observes and reports. Every alert says so, because the person
reading the log decides what happens next, not the drone.
"""
from __future__ import annotations

import os
import re
import time

import cv2

LEVEL_COLOURS = {"LOW": (0, 200, 0), "MEDIUM": (0, 165, 255), "HIGH": (0, 0, 255),       # BGR
                 "WATCH": (0, 200, 0), "CHECK": (0, 165, 255), "ALERT": (0, 0, 255)}
HUMAN_NOTE = "For human review: Kestrel only observes and records."


def _stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _file_stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def draw_box(frame, box, label: str, level: str):
    x1, y1, x2, y2 = (int(v) for v in box)
    colour = LEVEL_COLOURS.get(level, (255, 255, 255))
    cv2.rectangle(frame, (x1, y1), (x2, y2), colour, 2)
    cv2.putText(frame, label, (x1, max(15, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, colour, 2)
    return frame


def delete_old_sightings(log_path: str, keep_days: int, now: float | None = None) -> int:
    """Take SEEN lines (where somebody went) older than keep_days out of the
    log. Alerts, warnings and everything else stay. Returns how many went."""
    oldest = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(
        (time.time() if now is None else now) - keep_days * 86400))
    try:
        # newline="" and surrogateescape: every other line goes back byte for byte.
        with open(log_path, encoding="utf-8", errors="surrogateescape", newline="") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return 0

    def expired(line: str) -> bool:
        return re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \| SEEN \| ", line) is not None and line[:19] < oldest

    keep = [x for x in lines if not expired(x)]
    if len(keep) < len(lines):
        tmp = log_path + ".tmp"
        with open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.writelines(keep)
        os.replace(tmp, log_path)       # all or nothing: a crash can't lose the log
    return len(lines) - len(keep)


class Alerts:
    def __init__(self, log_path: str = "intrusions.log", snapshot_dir: str = "snapshots", out=print):
        self.log_path = log_path
        self.snapshot_dir = snapshot_dir
        self.out = out
        self._clip = None
        self._clip_path = None
        self._clip_frames = 0

    # ---------- console ----------

    def info(self, msg: str) -> None:
        self.out(f"{_stamp()} | {msg}")

    def warn(self, msg: str) -> None:
        self.out(f"{_stamp()} | WARNING | {msg}")
        self._append(f"{_stamp()} | WARNING | {msg}")

    # ---------- alerts with evidence ----------

    def session(self, note: str) -> None:
        """Mark the start of a Kestrel run, so reports can tell runs apart."""
        line = f"{_stamp()} | SESSION | started | {note}"
        self.out(line)
        self._append(line)

    def seen(self, track_id: int, where: str) -> None:
        """A position for someone already alerted on, so reports can show
        where they went. Log only: not printed, to keep the console readable."""
        self._append(f"{_stamp()} | SEEN | person #{track_id} | {where}")

    def alert(self, track_id: int, assessment, where: str, frame=None, box=None, note: str = "",
              frame_no: int | None = None) -> str | None:
        """Log an alert line; save a snapshot if there's a frame. Returns its path.
        frame_no identifies the camera frame, so two people alerted from the
        same frame can be told apart from one person seen twice."""
        snap = None
        if frame is not None:
            snap = self.snapshot(frame, track_id, assessment.level, box)
        parts = [_stamp(), f"ALERT {assessment.level}", f"person #{track_id}", where,
                 "; ".join(assessment.reasons)]
        if note:
            parts.append(note)
        if frame_no is not None:
            parts.append(f"frame {frame_no}")
        if snap:
            parts.append(f"snapshot {snap}")
        parts.append(HUMAN_NOTE)
        line = " | ".join(parts)
        self.out(line)
        self._append(line)
        return snap

    def snapshot(self, frame, track_id: int, level: str, box=None,
                 suffix: str = "") -> str | None:
        try:
            os.makedirs(self.snapshot_dir, exist_ok=True)
            img = frame.copy()
            if box is not None:
                draw_box(img, box, f"#{track_id} {level}", level)
            cv2.putText(img, _stamp(), (10, img.shape[0] - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
            path = os.path.join(self.snapshot_dir, f"{_file_stamp()}_person{track_id}_{level}{suffix}.jpg")
            if cv2.imwrite(path, img):
                return path
        except Exception as e:  # evidence is valuable but must never stop the flight
            self.out(f"{_stamp()} | could not save snapshot: {e}")
        return None

    # ---------- video evidence while observing ----------

    def start_clip(self, track_id: int, frame_size: tuple[int, int], fps: float = 15.0) -> None:
        self.stop_clip()
        try:
            os.makedirs(self.snapshot_dir, exist_ok=True)
            base = os.path.join(self.snapshot_dir, f"{_file_stamp()}_person{track_id}")
            # mp4 is easiest to play; MJPG/avi works on almost any OpenCV build.
            for ext, codec in ((".mp4", "mp4v"), (".avi", "MJPG")):
                writer = cv2.VideoWriter(base + ext, cv2.VideoWriter_fourcc(*codec), fps, frame_size)
                if writer.isOpened():
                    self._clip, self._clip_path, self._clip_frames = writer, base + ext, 0
                    return
                writer.release()
            self.out(f"{_stamp()} | video recording unavailable; snapshots only")
        except Exception as e:
            self.out(f"{_stamp()} | could not start recording: {e}")

    def add_frame(self, frame) -> None:
        if self._clip is not None:
            try:
                self._clip.write(frame)
                self._clip_frames += 1
            except Exception as e:
                self.out(f"{_stamp()} | recording error, stopping clip: {e}")
                self.stop_clip()

    def stop_clip(self) -> str | None:
        if self._clip is None:
            return None
        self._clip.release()
        path, frames = self._clip_path, self._clip_frames
        self._clip = self._clip_path = None
        if frames == 0:
            try:
                os.remove(path)
            except OSError:
                pass
            return None
        return path

    @property
    def recording(self) -> bool:
        return self._clip is not None

    def _append(self, line: str) -> None:
        try:
            with open(self.log_path, "a") as f:
                f.write(line + "\n")
        except OSError as e:
            self.out(f"{_stamp()} | could not write {self.log_path}: {e}")
