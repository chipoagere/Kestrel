"""The bar under the map: show the drone's position now, or at a chosen time."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QDateTime, Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QDateTimeEdit, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from kestrel_core.track import Sample, TrackStore, day_of

from .theme import mono


class WhenBar(QWidget):
    changed = Signal()        # a new time was chosen, or NOW

    def __init__(self, store: TrackStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.past = False
        self._setting = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(6)
        cap = QLabel("DRONE POSITION")
        cap.setObjectName("cap")
        cap.setFont(mono(7, 400, 118))
        row.addWidget(cap)
        row.addSpacing(8)
        self._group = QButtonGroup(self)
        self.b_now = self._button("NOW", "Only the live position")
        self.b_past = self._button("AT A TIME", "Show where the drone was at a date and time you choose")
        for b in (self.b_now, self.b_past):
            row.addWidget(b)
        self.b_now.setChecked(True)
        self.b_now.clicked.connect(lambda: self.set_past(False))
        self.b_past.clicked.connect(lambda: self.set_past(True))
        self.edit = QDateTimeEdit()
        self.edit.setFont(mono(8.5, 400, 100))
        self.edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.edit.setCalendarPopup(True)
        self.edit.setKeyboardTracking(False)     # wait until a typed time is complete
        self.edit.setMinimumWidth(210)
        self.edit.dateTimeChanged.connect(self._edited)
        row.addSpacing(8)
        row.addWidget(self.edit)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setPageStep(60)
        self.slider.setToolTip("Drag through that day's recording. Arrow keys move one second.")
        self.slider.valueChanged.connect(self._slid)
        row.addSpacing(8)
        row.addWidget(self.slider, 1)
        lay.addLayout(row)
        self.result = QLabel("")
        self.result.setFont(mono(8, 500, 106))
        self.result.setWordWrap(True)
        lay.addWidget(self.result)
        self._show_controls()

    def _button(self, text: str, tip: str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("seg")
        b.setFont(mono(7.5, 500, 118))
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        b.setToolTip(tip)
        self._group.addButton(b)
        return b

    def _show_controls(self) -> None:
        for w in (self.edit, self.slider, self.result):
            w.setVisible(self.past)

    @property
    def time(self) -> float:
        return float(self.edit.dateTime().toSecsSinceEpoch())

    def set_past(self, on: bool) -> None:
        started = on and not self.past
        self.past = on
        (self.b_past if on else self.b_now).setChecked(True)
        self._show_controls()
        if started:
            self.set_time(self._newest())
        else:
            self.changed.emit()

    def _newest(self) -> float:
        for d in reversed(self.store.days()):
            samples = self.store.day(d)
            if samples:
                return samples[-1].t
        return datetime.now().timestamp()

    def set_time(self, t: float) -> None:
        self._setting = True
        self.edit.setDateTime(QDateTime.fromSecsSinceEpoch(int(t)))
        self._setting = False
        self.update_range()
        self.changed.emit()

    def update_range(self) -> None:
        """Fit the slider to the chosen day's recording, which may still be growing."""
        samples = self.store.day(day_of(self.time))
        self._setting = True
        self.slider.setEnabled(bool(samples))
        if samples:
            self.slider.setRange(int(samples[0].t), int(samples[-1].t))
            if not self.slider.isSliderDown():
                self.slider.setValue(int(self.time))
        self._setting = False

    def _edited(self, _=None) -> None:
        if not self._setting:
            self.update_range()
            self.changed.emit()

    def _slid(self, value: int) -> None:
        if not self._setting:
            self._setting = True
            self.edit.setDateTime(QDateTime.fromSecsSinceEpoch(value))
            self._setting = False
            self.changed.emit()

    def show_result(self, s: Sample | None) -> None:
        t = self.time
        if s:
            batt = "--" if s.battery is None else f"{s.battery:.0f}%"
            ns, ew = "S" if s.north < 0 else "N", "W" if s.east < 0 else "E"
            self.result.setText(
                f"{abs(s.north):.0f} M {ns}, {abs(s.east):.0f} M {ew} OF HOME  \u00b7  ALTITUDE {s.alt:.1f} M"
                f"  \u00b7  BATTERY {batt}  \u00b7  {s.mode or '--'}  \u00b7  {'ARMED' if s.armed else 'DISARMED'}")
            return
        near = self.store.nearest(t)
        if near:
            self.result.setText("POSITION NOT RECORDED AT THIS TIME  \u00b7  NEAREST RECORD "
                                + datetime.fromtimestamp(near.t).strftime("%H:%M:%S"))
            return
        days = self.store.days()
        self.result.setText("NOTHING RECORDED ON THIS DAY  \u00b7  " + (
            "LATEST RECORDED DAY " + days[-1].isoformat() if days else
            "KESTREL RECORDS POSITIONS FROM ITS NEXT RUN"))
