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
from .targeting import CameraModel, pixel_to_ground, to_other_lens

PERSON_CLASS = 0  # COCO class 0 = person
ZOOM_MAX_AGE_S = 0.5      # an older zoom picture no longer matches the wide one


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
    # The same person in the zoomed view, when it's on and they're in it.
    zoom_box: tuple[float, float, float, float] | None = None
    zoom_ground: tuple[float, float] | None = None


@dataclass
class FrameReport:
    t: float                    # monotonic time the frame was read
    detections: list[Detection]
    frame: object = None        # BGR image with boxes drawn
    seq: int | None = None      # frame number since start, None when unknown
    zoom_frame: object = None   # zoomed view with boxes drawn, None when it's off
    pose: object = None         # the drone's Telemetry when the frame was read


class ZoomReader(threading.Thread):
    """Keeps the newest picture from the zoomed camera. Separate from the wide
    camera's loop so a missing or stuck zoom stream can't blind the drone."""

    def __init__(self, port: int, stopped: threading.Event, log):
        super().__init__(name="zoom-camera", daemon=True)
        self.port, self.stopped, self.log = port, stopped, log
        self._latest = None      # (time, frame)
        self._warned = False

    def newest(self, now: float):
        latest = self._latest
        return latest[1] if latest and now - latest[0] <= ZOOM_MAX_AGE_S else None

    def run(self) -> None:
        while not self.stopped.is_set():
            try:
                self._read()
            except Exception as e:
                if not self._warned:
                    self.log(f"Zoom camera not available ({e}); using the wide view only")
                    self._warned = True
            self.stopped.wait(3)

    def _read(self) -> None:
        cap = cv2.VideoCapture(gst_pipeline(self.port), cv2.CAP_GSTREAMER)
        try:
            if not cap.isOpened():
                raise RuntimeError(f"couldn't open UDP {self.port}")
            while not self.stopped.is_set():
                ok, frame = cap.read()
                if ok:
                    self._latest = (time.monotonic(), frame)
        finally:
            cap.release()


def match_zoom(detections, zoom_boxes, wide: CameraModel, zoom: CameraModel) -> None:
    """Give each tracked person their box in the zoomed view.

    IDs and tracking stay with the wide view; both lenses share a gimbal, so a
    wide box can be converted to where it must appear zoomed in. The zoomed
    detection has to be about there and about that size, and each is used once.
    """
    pairs = []
    for d in detections:
        x1, y1 = to_other_lens(d.box[0], d.box[1], wide, zoom)
        x2, y2 = to_other_lens(d.box[2], d.box[3], wide, zoom)
        for i, b in enumerate(zoom_boxes):
            w = min(x2, b[2]) - max(x1, b[0])
            h = min(y2, b[3]) - max(y1, b[1])
            if w <= 0 or h <= 0:
                continue
            union = (x2 - x1) * (y2 - y1) + (b[2] - b[0]) * (b[3] - b[1]) - w * h
            pairs.append((w * h / union, id(d), i, d, b))
    used = set()
    for iou, did, i, d, b in sorted(pairs, key=lambda p: -p[0]):
        if iou >= 0.3 and did not in used and i not in used:
            d.zoom_box = tuple(b)
            used |= {did, i}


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
        self._zoom_wanted = False
        self._zoom_reader: ZoomReader | None = None
        self._zoom_model = None
        self._zoom_failed = False

    def set_zoom(self, on: bool) -> None:
        """Look through the zoomed camera as well (while investigating)."""
        self._zoom_wanted = on

    def stop(self) -> None:
        self._stop.set()

    def healthy(self, now: float, max_age: float = 3.0) -> bool:
        return now - self.last_frame_time < max_age

    def run(self) -> None:
        if self.cfg.camera["zoom_udp_port"]:
            self._zoom_reader = ZoomReader(self.cfg.camera["zoom_udp_port"], self._stop, self.log)
            self._zoom_reader.start()
        model = ppe = None
        while not self._stop.is_set():
            try:
                if model is None:
                    from ultralytics import YOLO   # slow import; keep it off the startup path
                    model = YOLO(resolve_path(self.cfg.detection["model"]))
                    ppe = make_ppe_detector(self.cfg.ppe, self.log)
                    if self._zoom_reader is not None and self._zoom_model is None:
                        # Its own copy: sharing one would mix zoomed boxes into the
                        # wide tracker. Loaded now so investigating starts without a pause.
                        self._zoom_model = YOLO(resolve_path(self.cfg.detection["model"]))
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
        return FrameReport(now, detections, shown, zoom_frame=self._look_closer(detections, pose, cam),
                           pose=pose)

    def _look_closer(self, detections, pose, cam):
        """The zoomed picture for this moment, matching people filled in.
        Any failure here only loses the zoom, never the wide view."""
        if not self._zoom_wanted or self._zoom_model is None or self._zoom_failed:
            return None
        frame = self._zoom_reader.newest(time.monotonic())
        if frame is None:
            return None
        try:
            r = self._zoom_model.predict(frame, classes=[PERSON_CLASS],
                                         conf=self.cfg.detection["confidence"], verbose=False)[0]
            zoom = CameraModel(frame.shape[1], frame.shape[0], self.cfg.camera["zoom_hfov_deg"])
            match_zoom(detections, r.boxes.xyxy.tolist() if r.boxes is not None else [], cam, zoom)
            shown = frame.copy()
            for d in detections:
                if d.zoom_box is None:
                    continue
                x1, _, x2, y2 = d.zoom_box
                if pose.gimbal_pitch_deg is not None and y2 < frame.shape[0] - 2:   # feet in view
                    d.zoom_ground = pixel_to_ground((x1 + x2) / 2, y2, zoom, (pose.north, pose.east),
                                                    pose.alt, pose.heading_deg, pose.gimbal_pitch_deg)
                draw_box(shown, d.zoom_box, f"#{d.track_id}", "")
            return shown
        except Exception as e:
            self.log(f"Zoomed view stopped: {e!r}; using the wide view only")
            self._zoom_failed = True
            return None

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
