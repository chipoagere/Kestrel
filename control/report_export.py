"""
Export what the REPORTS tab shows: CSV (one row per alert or position) and
PDF (filters, time made, summary, analysis, incidents and photos).

Exports only read the log and photos; they never change them.
"""
from __future__ import annotations

import csv
import html
import os
from datetime import datetime

from PySide6.QtCore import QMarginsF, QSizeF, Qt, QUrl
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPdfWriter, QTextDocument

from . import incidents as I
from . import report_charts as charts
from .theme import MONO, SANS, sans

CSV_COLUMNS = ["incident", "session", "kind", "time", "level", "tracker_number", "zones",
               "north_m", "east_m", "lat", "lon", "movement", "review", "reasons", "notes",
               "frame", "photo_file", "photo_found", "simulated"]


def export_csv(report: I.Report, path: str) -> int:
    """One row per alert and per later position (SEEN line). Returns the row count."""
    rows = 0
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_COLUMNS)
        for inc in report.incidents:
            found = {id(a): p for a, p in inc.photos}
            records = [(I.parse_stamp(a.stamp), "alert", a) for a in inc.alerts] + \
                      [(I.parse_stamp(s.stamp), "position", s) for s in inc.sightings]
            for _t, kind, r in sorted(records, key=lambda x: x[0]):
                ne, ll = r.north_east, r.lat_lon
                is_alert = kind == "alert"
                photo = r.snapshot if is_alert else None
                in_zones = I.alert_zones(r, report.dataset.zones) if is_alert else \
                    I.zones_names_at(ne, report.dataset.zones)
                w.writerow([
                    inc.number, inc.session, kind, r.stamp, r.level if is_alert else "",
                    r.person, "; ".join(in_zones),
                    f"{ne[0]:.1f}" if ne else "", f"{ne[1]:.1f}" if ne else "",
                    f"{ll[0]:.6f}" if ll else "", f"{ll[1]:.6f}" if ll else "",
                    inc.movement.label, I.REVIEW_TEXT[inc.review],
                    "; ".join(x for x in r.reasons if x != "SIMULATED") if is_alert else "",
                    "; ".join(r.notes) if is_alert else "",
                    r.frame_no if is_alert and r.frame_no is not None else "",
                    os.path.basename(photo) if photo else "",
                    ("yes" if found.get(id(r)) else "MISSING") if photo else ("" if not is_alert else "none logged"),
                    "SIMULATED" if inc.simulated else "no"])
                rows += 1
    return rows


# ---------- PDF ----------

def _e(s) -> str:
    return html.escape(str(s))


CSS = f"""
body {{ font-family: '{SANS}'; color: #0A0A0B; font-size: 9pt; }}
h1 {{ font-family: 'Archivo Light'; font-weight: 300; font-size: 22pt; margin: 0; }}
h2 {{ font-family: '{MONO}'; font-size: 8pt; font-weight: 500; letter-spacing: 2px; color: #55555D;
      margin-top: 18px; margin-bottom: 6px; }}
h3 {{ font-family: 'Archivo'; font-size: 11pt; font-weight: 500; margin-top: 14px; margin-bottom: 4px; }}
.cap {{ font-family: '{MONO}'; font-size: 7pt; color: #55555D; letter-spacing: 1px; }}
.mono {{ font-family: '{MONO}'; }}
.alert {{ color: #E0483D; }}
.missing {{ color: #E0483D; font-family: '{MONO}'; font-size: 7pt; }}
.sim {{ background: #0A0A0B; color: #FFFFFF; font-family: '{MONO}'; font-size: 7pt; }}
td, th {{ padding: 3px 6px; vertical-align: top; }}
th {{ font-family: '{MONO}'; font-size: 6.5pt; color: #55555D; text-align: left; font-weight: 500; }}
"""


def _table(head, rows, widths=None) -> str:
    h = "".join(f"<th{f' width={widths[k]}' if widths else ''}>{_e(c).upper()}</th>" for k, c in enumerate(head))
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return (f"<table cellspacing=0 cellpadding=3 width='100%' border=0 style='border-collapse:collapse'>"
            f"<tr style='border-bottom:1px solid #C9C9CF'>{h}</tr>{body}</table>")


def build_pdf_document(report: I.Report, perimeter, zones, made_at: datetime | None = None,
                       photo_width: int = 170) -> QTextDocument:
    made_at = made_at or datetime.now()
    doc = QTextDocument()
    doc.setDefaultFont(sans(9))
    doc.setDefaultStyleSheet(CSS)
    res = {}

    def add_image(name: str, img: QImage) -> str:
        url = f"kc://{name}"
        doc.addResource(QTextDocument.ImageResource, QUrl(url), img)
        res[name] = img
        return url

    pal = charts.LIGHT
    out = []
    if report.simulated:
        what = "ALL DATA IN THIS REPORT IS SIMULATED" if report.all_simulated else \
            "THIS REPORT CONTAINS SIMULATED DATA (MARKED SIMULATED)"
        out.append(f"<table width='100%' cellpadding=6 bgcolor='#0A0A0B'><tr><td align=center>"
                   f"<span style='color:#FFFFFF; font-family:{MONO}; font-size:8pt; letter-spacing:3px'>"
                   f"{what} \u00b7 NOT FROM A REAL DRONE</span></td></tr></table>")
    out.append("<p class=cap>KESTREL CONTROL \u00b7 INCIDENT REPORT</p>")
    out.append("<h1>Kestrel incident report</h1>")
    out.append(f"<p class=cap>MADE {made_at:%d %b %Y %H:%M} \u00b7 FROM intrusions.log (READ ONLY) \u00b7 "
               f"{len(report.incidents)} INCIDENTS</p>")
    out.append("<h2>FILTERS</h2>")
    out.append(_table(["Filter", "Value"], [[_e(k), _e(v)] for k, v in report.filters.describe(report.dataset.sessions)],
                      ["22%", "78%"]))

    out.append("<h2>SUMMARY</h2>")
    out.append("<ul>" + "".join(f"<li>{_e(s)}</li>" for s in report.summary()) + "</ul>")
    out.append("<p class=cap>Built only from the log. Tracker numbers are not identities. "
               "Kestrel does not record why anyone was there. Movement between drone passes is unknown.</p>")

    out.append("<h2>TOTALS</h2>")
    lv = report.by_level()
    zn = report.by_zone()
    bars_l = add_image("levels", charts.render(240, 90, lambda p, r: charts.paint_bars(
        p, r, [(k, lv[k], k == "HIGH") for k in ("HIGH", "MEDIUM", "LOW")], pal), pal))
    bars_z = add_image("zones", charts.render(240, max(60, 24 * len(zn)), lambda p, r: charts.paint_bars(
        p, r, [(k, v, k in {z.name for z in zones if z.kind == 'restricted'}) for k, v in zn.items()], pal), pal))
    hours = add_image("hours", charts.render(500, 120, lambda p, r: charts.paint_hours(
        p, r, report.by_hour(), report.by_hour(("MEDIUM", "HIGH")), pal), pal))
    out.append("<table width='100%'><tr>"
               "<td width='50%' class=cap>BY LEVEL</td><td width='50%' class=cap>BY ZONE (RESTRICTED IN RED)</td></tr>"
               f"<tr><td><img src='{bars_l}' width=240></td><td><img src='{bars_z}' width=240></td>"
               "</tr></table>")
    out.append(f"<p class=cap>BY HOUR OF FIRST SIGHTING (MEDIUM AND HIGH IN RED)</p><img src='{hours}' width=500>")

    out.append("<h2>ANALYSIS</h2>")
    out.append("<h3>Medium and high threats by zone and hour</h3>")
    table = report.serious_by_zone_hour()
    hrs = sorted({h for row in table.values() for h in row})
    if table:
        out.append(_table(["Zone"] + [f"{h:02d}:00" for h in hrs] + ["Total"],
                          [[_e(z)] + [str(row.get(h, "")) for h in hrs] + [f"<b>{sum(row.values())}</b>"]
                           for z, row in table.items()]))
    else:
        out.append("<p>No medium or high threats in this selection.</p>")
    reasons = report.serious_reasons()
    if reasons:
        out.append("<p class=cap>SCORING REASONS GIVEN FOR THESE INCIDENTS</p>")
        out.append(_table(["Score", "Reason", "Incidents"],
                          [[f"<span class=mono>{s:+d}</span>", _e(t[:1].upper() + t[1:]), str(n)] for t, s, n in reasons],
                          ["10%", "75%", "15%"]))

    out.append("<h3>Hotspots</h3>")
    hot = report.hotspots()
    site = add_image("hotspots", charts.render(500, 300, lambda p, r: charts.paint_site(
        p, r, perimeter, zones, pal, hotspots=hot), pal))
    out.append(f"<img src='{site}' width=500>")
    far = [c for c in hot if charts.outside_site(perimeter, zones, c["centre"])]
    out.append(f"<p class=cap>CIRCLES: INCIDENTS FIRST SEEN IN EACH {I.HOTSPOT_CELL_M:g} M CELL; RED HAS MEDIUM OR HIGH."
               + (f" {sum(c['count'] for c in far)} FURTHER THAN {charts.SITE_MARGIN_M:g} M FROM THE SITE ARE"
                  " DOTTED AT THE EDGE." if far else "") + "</p>")
    busiest = sorted(range(24), key=lambda h: -report.by_hour()[h])[:3]
    bh = [f"{h:02d}:00\u2013{(h + 1) % 24:02d}:00 ({report.by_hour()[h]})" for h in busiest if report.by_hour()[h]]
    out.append(f"<p><b>Busiest hours:</b> {_e(', '.join(bh) or 'none')}</p>")
    rep = report.repeat_locations()
    if rep:
        out.append("<p><b>Repeat locations</b> (incidents in more than one session):</p>")
        out.append(_table(["Place (N, E of home)", "Zone", "Incidents", "Sessions"],
                          [[f"<span class=mono>{c['centre'][0]:.0f} m N, {c['centre'][1]:.0f} m E</span>",
                            _e(', '.join(c['zones']) or I.NO_ZONE), str(c['count']),
                            _e(', '.join(str(s) for s in c['sessions']))] for c in rep]))
    else:
        out.append("<p><b>Repeat locations:</b> none in more than one session.</p>")

    out.append("<h3>Changes between sessions</h3>")
    ch = report.session_changes()
    out.append(_table(["Session", "Incidents", "High", "Medium", "Restricted", "Change"],
                      [[_e(r["session"].short), str(r["incidents"]), str(r["levels"]["HIGH"]),
                        str(r["levels"]["MEDIUM"]), str(r["restricted"]), _e(r["text"])] for r in ch]))

    out.append("<h3>Needing attention, ranked</h3>")
    att = report.attention()
    if att:
        out.append(_table(["Rank", "Incident", "Score", "Evidence"],
                          [[str(k), f"#{it['incident'].number} \u00b7 {it['incident'].level}"
                            + (" \u00b7 SIMULATED" if it['incident'].simulated else ""),
                            str(it["score"]), _e("; ".join(it["evidence"]))] for k, it in enumerate(att, 1)],
                          ["8%", "26%", "10%", "56%"]))
        out.append("<p class=cap>SCORE = HIGH 30 / MEDIUM 15, NOT REVIEWED 10 (REAL 5), RESTRICTED ZONE 10, "
                   "REPEAT PLACE 5, MISSING PHOTO 3. FALSE ALARMS LEFT OUT.</p>")
    else:
        out.append("<p>Nothing needs attention in this selection.</p>")

    out.append("<h3>Movement thresholds</h3>")
    out.append(_table(["Term", "Meaning"], [[_e(k), _e(v)] for k, v in I.THRESHOLDS], ["24%", "76%"]))

    out.append("<h2>INCIDENTS</h2>")
    for inc in report.incidents:
        m = inc.movement
        colour = "#E0483D" if inc.level == "HIGH" else "#0A0A0B"
        sim = " <span class=sim>&nbsp;SIMULATED&nbsp;</span>" if inc.simulated else ""
        out.append(f"<h3><span style='color:{colour}'>Incident {inc.number} \u00b7 {inc.level}</span>{sim}</h3>")
        facts = [
            ["First seen", f"{m.first_seen:%d %b %Y %H:%M:%S}"], ["Last seen", f"{m.last_seen:%H:%M:%S}"],
            ["Time observed", I.fmt_duration(m.observed_s) + (f" (of {I.fmt_duration(m.span_s)})" if m.gaps else "")],
            ["Distance", "unknown" if m.distance_m is None else f"{m.distance_m:.0f} m (observed path only)"],
            ["Zones entered", ", ".join(m.zones_entered) or I.NO_ZONE],
            ["Movement", f"<b>{_e(m.label)}</b> \u2013 {_e(m.why)}"],
            ["Session", str(inc.session)], ["Tracker numbers", ", ".join(f"#{p}" for p in inc.persons)],
            ["Alerts / positions", f"{len(inc.alerts)} / {len(m.points)}"],
            ["Review", I.REVIEW_TEXT[inc.review]],
        ]
        left = _table(["", ""], [[f"<span class=cap>{_e(k).upper()}</span>", v if k == "Movement" else _e(v)]
                                 for k, v in facts], ["36%", "64%"])
        right = ""
        if m.points:
            segs = [[q.ne for q in seg] for seg in m.path]
            img = add_image(f"path{inc.number}", charts.render(220, 150, lambda p, r, s=segs: charts.paint_site(
                p, r, perimeter, zones, pal, paths=[s], show_labels=False), pal))
            right = f"<img src='{img}' width=220>"
        out.append(f"<table width='100%'><tr><td width='60%'>{left}</td><td width='40%'>{right}</td></tr></table>")
        out.append("<p class=cap>REASONS</p><p>" + "<br>".join(_e(r) for r in inc.reasons) + "</p>")
        cells, missing = [], []
        for k, (a, path) in enumerate(inc.photos):
            if path:
                img = QImage(path)
                if not img.isNull():
                    img = img.scaledToWidth(photo_width * 2, Qt.SmoothTransformation)
                    url = add_image(f"photo{inc.number}_{k}", img)
                    cells.append(f"<td><img src='{url}' width={photo_width}><br>"
                                 f"<span class=cap>{_e(a.stamp[11:])} \u00b7 {_e(a.level)} \u00b7 "
                                 f"{_e(os.path.basename(path))}</span></td>")
                    continue
            if a.snapshot:
                missing.append(a.snapshot)
        if cells:
            rows_html = "".join("<tr>" + "".join(cells[i:i + 3]) + "</tr>" for i in range(0, len(cells), 3))
            out.append(f"<table cellpadding=3>{rows_html}</table>")
        for s in missing:
            out.append(f"<p class=missing>PHOTO MISSING: {_e(s)}</p>")
        if not cells and not missing:
            out.append("<p class=missing>NO PHOTO WAS LOGGED FOR THIS INCIDENT</p>")
        out.append("<hr>")
    doc.setHtml("<html><body>" + "".join(out) + "</body></html>")
    doc._images = res      # keep images alive while printing
    return doc


def export_pdf(report: I.Report, path: str, perimeter, zones, made_at: datetime | None = None) -> None:
    doc = build_pdf_document(report, perimeter, zones, made_at)
    writer = QPdfWriter(path)
    writer.setTitle("Kestrel incident report" + (" (SIMULATED)" if report.simulated else ""))
    writer.setCreator("Kestrel Control")
    writer.setResolution(144)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait,
                                     QMarginsF(14, 14, 14, 14), QPageLayout.Millimeter))
    # Lay out in points (1/72 inch), so 9pt text and 500-wide images fit an
    # A4 page as they would on paper; print_ scales it to the PDF.
    doc.setPageSize(writer.pageLayout().paintRect(QPageLayout.Point).size())
    doc.print_(writer)
