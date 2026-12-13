"""Let the vision AI draw the zones: "this is the restricted area" -> polygon boundaries on the live frame.

Vision LLMs are poor at raw pixel coordinates, so the frame is sent with a labelled 0.0-1.0 grid on top; the model
answers in those normalized coordinates. The result is validated and clipped, and the person confirms it before it
becomes a zone. Works with Groq and, when Groq is rate-limited, the OpenRouter backup.
"""
from __future__ import annotations

import json
import re

import cv2
import numpy as np

PROMPT = """You are setting up a CCTV security system. The image is one frame from the camera.
Thin grid lines are drawn on it, labelled with coordinates from 0.0 to 1.0 (x grows to the right, y grows downward).

{task}

For every area, give a polygon of 4 to 8 points (clockwise, using the grid coordinates) that covers the whole area on the
ground/floor/surface where a person would stand or pass, not just the object itself. Be accurate with the grid labels.
Reply with ONLY JSON, no markdown:
{{"zones":[{{"name":"short_snake_case_name","kind":"restricted"|"watch","reason":"<why this area matters>","polygon":[[x,y],[x,y],[x,y],[x,y]]}}]}}"""

TASK_DESCRIBED = ('The security manager describes the protected area as: "{d}". Find exactly that area in the image '
                  'and outline it. kind = "{kind}". Return one zone (two only if the description clearly names two areas). '
                  'If the described area is not visible, return {{"zones":[]}}.')
TASK_AUTO = ('Find up to 3 sensitive areas a security guard would care about in this scene: doors and entrances, windows, '
             'safes, cash counters, server racks, storage shelves, gates, restricted-looking spots. Outline each. Use kind '
             '"restricted" where nobody should enter and "watch" for ordinary areas where lingering is suspicious.')


def grid_image(frame, side: int = 768):
    """Frame with a faint 0.1-step grid and coordinate labels on the borders."""
    h, w = frame.shape[:2]
    s = side / max(h, w)
    img = cv2.resize(frame, (int(w * s), int(h * s))) if s < 1 else frame.copy()
    h, w = img.shape[:2]
    over = img.copy()
    for i in range(1, 10):
        x, y = int(w * i / 10), int(h * i / 10)
        cv2.line(over, (x, 0), (x, h), (255, 255, 255), 1)
        cv2.line(over, (0, y), (w, y), (255, 255, 255), 1)
    img = cv2.addWeighted(over, 0.35, img, 0.65, 0)
    for i in range(0, 11):
        v = f"{i / 10:.1f}"
        x, y = min(w - 26, max(2, int(w * i / 10) - 10)), min(h - 6, max(12, int(h * i / 10) + 4))
        cv2.putText(img, v, (x, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(img, v, (x, h - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(img, v, (2, y), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(img, v, (w - 26, y), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (0, 255, 255), 1, cv2.LINE_AA)
    return img


def _area(poly) -> float:
    a = np.array(poly, dtype=np.float64)
    x, y = a[:, 0], a[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2)


def parse_zones(text: str, default_kind: str = "restricted") -> list:
    """Model text -> clean zones [{name, kind, polygon, reason}]. Drops degenerate / absurd shapes."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    out = []
    for i, z in enumerate((data.get("zones") or [])[:4]):
        poly = z.get("polygon")
        if not poly and isinstance(z.get("box"), list) and len(z["box"]) == 4:          # tolerate a plain box
            x1, y1, x2, y2 = z["box"]
            poly = [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
        try:
            pts = [[min(1.0, max(0.0, float(p[0]))), min(1.0, max(0.0, float(p[1])))] for p in poly]
        except (TypeError, ValueError, IndexError):
            continue
        if len(pts) < 3 or not (0.004 <= _area(pts) <= 0.92):
            continue
        kind = z.get("kind") if z.get("kind") in ("restricted", "watch") else default_kind
        name = re.sub(r"[^\w-]+", "_", str(z.get("name") or f"{kind}_{i + 1}"))[:32].strip("_") or f"{kind}_{i + 1}"
        out.append({"name": name, "kind": kind, "reason": str(z.get("reason", ""))[:200],
                    "polygon": [[round(x, 3), round(y, 3)] for x, y in pts]})
    return out


def propose_zones(ai, frame, description: str = "", kind: str = "restricted") -> dict:
    """Ask the AI to outline an area. description empty = find the sensitive areas by itself.
    Returns {"zones": [...], "provider": "groq"|"openrouter"}; zones == [] if the AI could not find / answer."""
    if frame is None:
        raise ValueError("the camera has no picture yet")
    if not ai.available:
        raise RuntimeError("no AI is configured (add a Groq or OpenRouter key)")
    description = (description or "").strip()[:200]
    task = TASK_DESCRIBED.format(d=description, kind=kind) if description else TASK_AUTO
    text = ai.ask(grid_image(frame), PROMPT.format(task=task), max_tokens=700)
    if text is None:
        raise RuntimeError("the AI is busy (free-tier limit): try again in a minute")
    return {"zones": parse_zones(text, kind), "provider": getattr(ai, "last_provider", "")}
