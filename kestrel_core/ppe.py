"""
PPE (hard hat / hi-vis vest) detection: the plug-in point.

=====================================================================
 PLUG-IN POINT. No PPE model ships with Kestrel yet. To add one:
   1. Get or train a YOLO model whose classes include a hard hat and/or
      a hi-vis vest (many public "construction PPE" datasets exist;
      `yolo train data=ppe.yaml model=yolo11n.pt` trains one).
   2. Put the .pt file next to kestrel.py.
   3. In config.yaml set  ppe: model: your_file.pt  and, if its class
      names differ, list them under hard_hat_classes / vest_classes.
 Any object with a detect(person_crop) -> PPE method can replace
 YoloPPE (e.g. a colour-based vest check).
=====================================================================

Without a model, PPE is "unknown" and the scoring treats it as neutral
rather than guessing. Treating unknown as "no PPE" would flag every worker.
"""
from __future__ import annotations

import os

from .assessment import PPE
from .config import resolve_path

# Below this height a person is a few pixels of colour; any PPE answer
# would be a guess, so we say "unknown".
MIN_PERSON_HEIGHT_PX = 48


class NoPPE:
    available = False

    def detect(self, crop) -> PPE:
        return PPE()


class YoloPPE:
    available = True

    def __init__(self, path: str, confidence: float, hard_hat_classes, vest_classes):
        from ultralytics import YOLO
        self.model = YOLO(path)
        self.conf = confidence
        self.hat = {c.lower() for c in hard_hat_classes}
        self.vest = {c.lower() for c in vest_classes}

    def detect(self, crop) -> PPE:
        if crop is None or crop.shape[0] < MIN_PERSON_HEIGHT_PX:
            return PPE()
        r = self.model(crop, conf=self.conf, verbose=False)[0]
        names = {r.names[int(c)].lower() for c in r.boxes.cls.tolist()}
        # Seen = worn. Not seen on a big enough crop = not worn.
        return PPE(hard_hat=bool(names & self.hat), vest=bool(names & self.vest))


def make_ppe_detector(ppe_cfg: dict, log=print):
    path = resolve_path(ppe_cfg.get("model") or "")
    if not path:
        log("PPE: no model configured; PPE will be reported as unknown")
        return NoPPE()
    if not os.path.exists(path):
        log(f"PPE: model '{path}' not found; PPE will be reported as unknown")
        return NoPPE()
    try:
        det = YoloPPE(path, ppe_cfg["confidence"], ppe_cfg["hard_hat_classes"], ppe_cfg["vest_classes"])
        log(f"PPE: using {path}")
        return det
    except Exception as e:
        log(f"PPE: could not load '{path}' ({e}); PPE will be reported as unknown")
        return NoPPE()
