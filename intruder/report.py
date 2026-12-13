"""PDF incident report: one document per incident, built only when something unusual was flagged.

Contents: key facts + timestamp, a plain-language summary of what the rule saw, the AI's assessment, the snapshot with the
person's MOVEMENT TRAIL drawn on it, keyframes from the evidence clip, the incident timeline, and SHA-256 hashes of the
evidence files (so it can be shown later that the footage was not edited). Pure fpdf2 (free, no system dependencies).
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
from datetime import datetime

import cv2
import numpy as np
from fpdf import FPDF

WHAT = {
    "restricted_zone": "A person was inside a restricted zone{zone}. Nobody is supposed to be there, so this always raises an alert.",
    "loitering": "A person stayed in a watched area{zone} longer than the allowed time (loitering).",
    "after_hours": "A person was present during the off-hours window. The site should be empty at this time.",
    "possible_fall": "A person appeared to be lying on the ground (possible fall or collapse).",
    "unknown_person": "A person whose face is not in the authorised list was detected.",
    "unusual_location": "A person was somewhere nobody has been during the learned normal for this camera{zone}.",
    "unusual_time": "A person was active at a time of day when this camera almost never sees anyone.",
    "unusual_speed": "A person moved much faster than anyone normally does here (running).",
    "camera_offline": "The camera stopped sending video (power cut, cable pulled, or the lens covered).",
}
SEV_RGB = {"high": (200, 30, 30), "medium": (210, 120, 0), "low": (60, 130, 60)}


def _t(s) -> str:
    """fpdf2 core fonts are latin-1: replace anything else (emoji, long dashes, ...)."""
    s = str(s if s is not None else "")
    s = s.replace("—", "-").replace("–", "-").replace("’", "'").replace("“", '"').replace("”", '"')
    return s.encode("latin-1", "replace").decode("latin-1")


def sha256(path: str | None) -> str:
    if not path or not os.path.isfile(path):
        return "n/a"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def trail_image(snapshot_path: str, meta: dict, out_path: str) -> str | None:
    """Snapshot with the person's path drawn as a fading trail (blue = earlier, red = now)."""
    img = cv2.imread(snapshot_path) if snapshot_path else None
    path = (meta or {}).get("path") or []
    if img is None or len(path) < 2:
        return None
    h, w = img.shape[:2]
    pts = [(int(x * w), int(y * h)) for x, y, _ in path]
    n = len(pts)
    for i in range(1, n):
        f = i / (n - 1)
        col = (int(255 * (1 - f)), 60, int(255 * f))               # BGR: blue -> red
        cv2.line(img, pts[i - 1], pts[i], col, max(2, w // 220), cv2.LINE_AA)
    cv2.circle(img, pts[0], max(5, w // 120), (255, 120, 0), -1)
    cv2.putText(img, "first seen", (pts[0][0] + 8, pts[0][1] - 8), cv2.FONT_HERSHEY_SIMPLEX, max(0.5, w / 1400), (255, 200, 0), 2)
    cv2.circle(img, pts[-1], max(6, w // 100), (0, 0, 255), 2)
    cv2.imwrite(out_path, img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return out_path


class _Pdf(FPDF):
    def __init__(self, title: str):
        super().__init__(format="A4")
        self.set_auto_page_break(True, margin=16)
        self.set_margins(15, 15, 15)
        self.doc_title = title

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "", 7.5)
        self.set_text_color(120, 120, 120)
        self.cell(0, 5, _t(f"{self.doc_title}  |  generated automatically by Intruder Guard  |  page {self.page_no()}"), align="C")


def _h(pdf: _Pdf, text: str, need: float = 30):
    if pdf.get_y() + need > pdf.h - 18:        # keep a heading together with what follows it
        pdf.add_page()
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 11.5)
    pdf.set_text_color(25, 40, 80)
    pdf.cell(0, 7, _t(text), new_x="LMARGIN", new_y="NEXT")
    pdf.set_draw_color(25, 40, 80)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(2)
    pdf.set_text_color(30, 30, 30)


def _kv(pdf: _Pdf, rows):
    for k, v in rows:
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.cell(42, 6.2, _t(k))
        pdf.set_font("Helvetica", "", 9.5)
        pdf.multi_cell(0, 6.2, _t(v), new_x="LMARGIN", new_y="NEXT")


def build_report(store, event_id: int, out_dir: str, clip_path: str | None = None) -> str | None:
    """Create (or rebuild) the PDF for the incident that event `event_id` belongs to. Returns the file path."""
    ev = store.get(event_id)
    if ev is None:
        return None
    meta = {}
    try:
        meta = json.loads(ev.get("meta") or "{}")
    except ValueError:
        pass
    clip_path = clip_path or ev.get("clip")
    ts = datetime.fromisoformat(ev["ts"])
    cam = ev.get("camera") or "camera"
    related = store.around(cam, ev["ts"], 60.0) if ev.get("camera") else [ev]
    sev = (ev.get("ai_threat") or ev.get("severity") or "medium").lower()
    rep_dir = os.path.join(out_dir, "reports")
    os.makedirs(rep_dir, exist_ok=True)
    stem = f"incident_{ev['id']}_{re.sub(r'[^A-Za-z0-9]+', '', cam)}_{ts:%Y%m%d_%H%M%S}"
    pdf = _Pdf(f"Incident #{ev['id']}")
    pdf.add_page()

    # title bar
    pdf.set_fill_color(18, 30, 60)
    pdf.rect(0, 0, 210, 28, "F")
    pdf.set_xy(15, 7)
    pdf.set_font("Helvetica", "B", 19)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(110, 9, "INCIDENT REPORT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 9, _t(f"Report #{ev['id']}   {ts:%Y-%m-%d %H:%M:%S}"), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(15)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(190, 200, 225)
    pdf.cell(0, 6, _t(f"Camera: {cam}    |    Rule: {ev['type'].replace('_', ' ')}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(33)

    # severity badge + facts
    r, g, b = SEV_RGB.get(sev, SEV_RGB["medium"])
    pdf.set_fill_color(r, g, b)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(46, 8, _t(f"THREAT: {sev.upper()}"), fill=True, align="C")
    pdf.set_text_color(30, 30, 30)
    pdf.set_font("Helvetica", "", 9.5)
    pdf.cell(0, 8, _t(f"   Alert sent: {'yes' if ev.get('alerted') else 'no'}     Human review: {ev.get('review') or 'pending'}"),
             new_x="LMARGIN", new_y="NEXT")

    _h(pdf, "1. What happened")
    zone = f" ('{ev['zone']}')" if ev.get("zone") else ""
    base = WHAT.get(ev["type"], "The rule engine flagged unusual activity.").format(zone=zone)
    when = f"At {ts:%H:%M:%S} on {ts:%A %d %B %Y}, camera '{cam}': "
    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(0, 5.6, _t(when + base), new_x="LMARGIN", new_y="NEXT")
    if ev.get("details"):
        pdf.set_font("Helvetica", "I", 9.5)
        pdf.set_text_color(90, 90, 90)
        pdf.multi_cell(0, 5.2, _t("Rule detail: " + ev["details"]), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(30, 30, 30)
    if meta.get("seen_seconds"):
        pdf.set_font("Helvetica", "", 9.5)
        pdf.multi_cell(0, 5.4, _t(f"The person had been in view for about {meta['seen_seconds']:.0f} s when this was flagged."),
                       new_x="LMARGIN", new_y="NEXT")

    _h(pdf, "2. AI assessment")
    pdf.set_font("Helvetica", "", 10)
    if ev.get("ai_threat"):
        pdf.multi_cell(0, 5.6, _t(f"Threat level: {ev['ai_threat'].upper()}.  {ev.get('ai_description') or ''}"),
                       new_x="LMARGIN", new_y="NEXT")
        if ev["type"] in ("restricted_zone", "after_hours") and ev["ai_threat"] == "low":
            pdf.set_font("Helvetica", "I", 9)
            pdf.multi_cell(0, 5, "The AI saw nothing suspicious, but the alert stands: this rule is policy (nobody should be here).",
                           new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.multi_cell(0, 5.6, "No AI opinion available for this event (free-tier AI limit reached); the alert is based on the rule alone.",
                       new_x="LMARGIN", new_y="NEXT")

    snap = ev.get("snapshot")
    trail = trail_image(snap, meta, os.path.join(rep_dir, stem + "_trail.jpg")) if snap else None
    if snap and os.path.isfile(snap):
        _h(pdf, "3. Evidence: snapshot" + (" with movement trail" if trail else ""), need=100)
        y0 = pdf.get_y()
        pdf.image(trail or snap, x=15, y=y0, w=120)
        h_img = 120 * (cv2.imread(trail or snap).shape[0] / cv2.imread(trail or snap).shape[1])
        pdf.set_xy(140, y0)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(90, 90, 90)
        pdf.multi_cell(55, 4.6, _t("Boxed person = the one flagged. "
                                   + ("Line = where they walked (blue = earlier, red = now)." if trail else "")),
                       new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(30, 30, 30)
        pdf.set_y(y0 + h_img + 3)

    keys = sorted(glob.glob(os.path.splitext(clip_path)[0] + "_k*.jpg")) if clip_path else []
    if keys:
        _h(pdf, "4. Keyframes from the evidence clip", need=50)
        y0, x = pdf.get_y(), 15
        for k in keys[:4]:
            if x > 150:
                break
            pdf.image(k, x=x, y=y0, w=43)
            x += 45
        pdf.set_y(y0 + 36)

    _h(pdf, "5. Incident timeline (+-60 s on this camera)")
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.set_fill_color(230, 234, 244)
    for w_, head in ((22, "Time"), (40, "Event"), (28, "Zone"), (22, "AI"), (0, "Detail")):
        pdf.cell(w_, 6, head, fill=True)
    pdf.ln(6)
    pdf.set_font("Helvetica", "", 8.5)
    for e in related[:25]:
        mark = ">> " if e["id"] == ev["id"] else ""
        pdf.cell(22, 5.6, datetime.fromisoformat(e["ts"]).strftime("%H:%M:%S"))
        pdf.cell(40, 5.6, _t(mark + e["type"].replace("_", " ")))
        pdf.cell(28, 5.6, _t((e.get("zone") or "-")[:16]))
        pdf.cell(22, 5.6, _t((e.get("ai_threat") or "-")))
        pdf.cell(0, 5.6, _t((e.get("details") or "")[:60]), new_x="LMARGIN", new_y="NEXT")

    _h(pdf, "6. Evidence integrity")
    pdf.set_font("Courier", "", 7.5)
    for label, path in (("snapshot", snap), ("clip", clip_path)):
        if path and os.path.isfile(path):
            pdf.multi_cell(0, 4.2, _t(f"{label}: {os.path.basename(path)}\n  SHA-256 {sha256(path)}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(100, 100, 100)
    pdf.multi_cell(0, 4.2, _t("Hashes let you prove later that the files were not changed after this report was made. "
                              "AI verdicts are advisory: a person should review the footage. "
                              f"Report generated {datetime.now():%Y-%m-%d %H:%M:%S}."), new_x="LMARGIN", new_y="NEXT")

    out = os.path.join(rep_dir, stem + ".pdf")
    pdf.output(out)
    if trail and os.path.isfile(trail):
        os.remove(trail)
    return out
