"""
The drone's eyes: camera -> YOLO person detection -> ByteTrack IDs -> ground
position estimate, running in its own thread.

Results go to the mission through a queue rather than a flag file: no stale
files after a crash, and the mission gets every detail (IDs, boxes,
positions), not just "someone is there".

This thread is allowed to fail. Every error is caught, the camera is
reopened, and `last_frame_time` lets the mission notice if the eyes have
gone dark, so it can keep patrolling or head home instead of hovering
forever waiting for a signal that will never come.
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field

import cv2

from .alerts import draw_box
from .assessment import PPE
from .config import resolve_path
from .ppe import make_ppe_detector
from .targeting import CameraModel, pixel_to_ground

PERSON_CLASS = 0  # COCO class 0 = person


def gst_pipeline(port: int) -> str:
    # max-buffers=1 drop=true: always hand over the newest frame, never a
    # backlog. Old frames would make positions lag behind the drone.
    return (f"udpsrc port={port} caps=application/x-rtp,media=video,"
            "clock-rate=90000,encoding-name=H264 "
            "! rtph264depay ! avdec_h264 ! videoconvert "
            "! video/x-raw,format=BGR ! appsink drop=true sync=false max-buffers=1")


@dataclass
class Detection:
    track_id: int
    box: tuple[float, float, float, float]   # x1, y1, x2, y2 pixels
    confidence: float
    ground: tuple[float, float] | None       # estimated (north, east)
    ppe: PPE = field(default_factory=PPE)


@dataclass
class FrameReport:
    t: float                    # monotonic time the frame was read
    detections: list[Detection]
    frame: object = None        # BGR image with boxes drawn
    seq: int | None = None      # frame number since start, None when unknown


class Perception(threading.Thread):
    def __init__(self, cfg, pose_source, out_queue: queue.Queue, log=print):
        super().__init__(name="perception", daemon=True)
        self.cfg = cfg
        self.pose_source = pose_source   # () -> Telemetry, read at frame time
        self.out = out_queue
        self.log = log
        self._stop = threading.Event()
        self.last_frame_time = 0.0
        self.latest_frame = None         # for the on-screen window
        self.latest_report = None        # frame + its detections, kept together for the window
        # Frame numbers keep counting across camera reconnects, so they stay
        # unique for the whole run.
        self._seq_base = 0

    def stop(self) -> None:
        self._stop.set()

    def healthy(self, now: float, max_age: float = 3.0) -> bool:
        return now - self.last_frame_time < max_age

    def run(self) -> None:
        model = ppe = None
        while not self._stop.is_set():
            try:
                if model is None:
                    from ultralytics import YOLO   # slow import; keep it off the startup path
                    model = YOLO(resolve_path(self.cfg.detection["model"]))
                    ppe = make_ppe_detector(self.cfg.ppe, self.log)
                self._stream(model, ppe)
            except Exception as e:
                self.log(f"Perception error: {e!r}; retrying in 3 s")
                # Reload from scratch: tracker state after a crash can't be
                # trusted, and a reload only costs a second or two.
                model = None
            self._stop.wait(3)

    def _stream(self, model, ppe) -> None:
        cap = cv2.VideoCapture(gst_pipeline(self.cfg.camera["udp_port"]), cv2.CAP_GSTREAMER)
        if not cap.isOpened():
            raise RuntimeError("couldn't open the camera stream (is Gazebo streaming on UDP "
                               f"{self.cfg.camera['udp_port']}?)")
        self.log("Camera connected; AI watching")
        cam = None
        seq = 0
        no_frame_since = time.monotonic()
        try:
            while not self._stop.is_set():
                ok, frame = cap.read()
                now = time.monotonic()
                if not ok:
                    if now - no_frame_since > 5:
                        raise RuntimeError("camera stopped sending frames")
                    continue
                no_frame_since = now
                pose = self.pose_source()   # drone pose as close to frame time as we can get
                if cam is None:
                    cam = CameraModel(frame.shape[1], frame.shape[0], self.cfg.camera["hfov_deg"])
                report = self._process(model, ppe, frame, pose, cam, now)
                seq += 1
                report.seq = self._seq_base + seq
                self.last_frame_time = now
                self.latest_frame = report.frame
                self.latest_report = report
                self._publish(report)
        finally:
            self._seq_base += seq
            cap.release()

    def _process(self, model, ppe, frame, pose, cam, now) -> FrameReport:
        r = model.track(frame, persist=True, classes=[PERSON_CLASS],
                        conf=self.cfg.detection["confidence"],
                        tracker=resolve_path(self.cfg.detection["tracker"]), verbose=False)[0]
        shown = frame.copy()
        detections = []
        boxes = r.boxes
        if boxes is not None and boxes.id is not None:
            for box, tid, conf in zip(boxes.xyxy.tolist(), boxes.id.int().tolist(), boxes.conf.tolist()):
                x1, y1, x2, y2 = box
                # Feet = bottom-centre of the box: the only part touching the ground.
                # pose.gimbal_pitch_deg is the camera's pitch at frame time
                # (reported by the gimbal when it can); None = unknown.
                ground = None if pose.gimbal_pitch_deg is None else pixel_to_ground(
                    (x1 + x2) / 2, y2, cam, (pose.north, pose.east),
                    pose.alt, pose.heading_deg, pose.gimbal_pitch_deg)
                crop = frame[max(0, int(y1)):int(y2), max(0, int(x1)):int(x2)]
                detections.append(Detection(tid, (x1, y1, x2, y2), conf, ground, ppe.detect(crop)))
                draw_box(shown, box, f"#{tid}", "")
        return FrameReport(now, detections, shown)

    def _publish(self, report: FrameReport) -> None:
        # If the mission falls behind, drop the oldest report, not the newest.
        try:
            self.out.put_nowait(report)
        except queue.Full:
            try:
                self.out.get_nowait()
            except queue.Empty:
                pass
            self.out.put_nowait(report)
