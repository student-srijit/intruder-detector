"""Streamlit dashboard.  Run locally:   streamlit run dashboard.py -- --out out
Point it at the `out/` folder (download it from Colab, or the DB written by run.py)."""
import argparse
import os
import sqlite3
import sys
import time

import pandas as pd
import streamlit as st

ap = argparse.ArgumentParser()
ap.add_argument("--out", default="out")
args, _ = ap.parse_known_args(sys.argv[1:])
OUT = args.out
DB = os.path.join(OUT, "events.db")

st.set_page_config(page_title="Intruder Detector", page_icon="🚨", layout="wide")
st.title("🚨 AI Intruder Detector: event review")

if not os.path.exists(DB):
    st.warning(f"No database at {DB}. Run `python run.py --source video.mp4` first, or pass --out <folder>.")
    st.stop()

conn = sqlite3.connect(DB, timeout=15)
df = pd.read_sql("SELECT * FROM events ORDER BY id DESC", conn)
if "camera" not in df.columns:      # DB from an older run
    df["camera"] = ""
try:
    cams = pd.read_sql("SELECT * FROM cameras ORDER BY name", conn)
except Exception:  # noqa: BLE001
    cams = pd.DataFrame()

# --- camera health (live setups) ---
if not cams.empty:
    st.subheader("Cameras")
    cols = st.columns(min(len(cams), 6))
    for i, c in cams.iterrows():
        icon = {"online": "🟢", "offline": "🔴", "done": "⚪"}.get(c.status, "🟡")
        with cols[i % len(cols)]:
            st.metric(f"{icon} {c['name']}", c.status,
                      f"{c.fps:.1f} fps" if c.status == "online" else f"{int(c.reconnects)} reconnects",
                      delta_color="off")
            st.caption(f"updated {c.updated}")

if df.empty:
    st.info("No events yet.")
    st.stop()

# --- headline numbers ---
real = (df.review == "real").sum()
fa = (df.review == "false_alarm").sum()
c = st.columns(5)
c[0].metric("Events", len(df))
c[1].metric("Alerts sent", int(df.alerted.sum()))
c[2].metric("Suppressed by AI", int((df.alerted == 0).sum()))
c[3].metric("Confirmed real", int(real))
c[4].metric("False alarms", int(fa))
if real + fa:
    st.caption(f"Precision of reviewed alerts: {real / (real + fa):.0%}")

# --- filters ---
with st.sidebar:
    st.header("Filters")
    types = st.multiselect("Event type", sorted(df.type.unique()), default=sorted(df.type.unique()))
    threat = st.multiselect("AI threat level", ["high", "medium", "low", "(none)"],
                            default=["high", "medium", "low", "(none)"])
    review = st.multiselect("Review status", ["pending", "real", "false_alarm"],
                            default=["pending", "real", "false_alarm"])
    camera_names = sorted(x for x in df.camera.fillna("").unique() if x)
    chosen_cams = st.multiselect("Camera", camera_names, default=camera_names) if camera_names else []
    auto = st.checkbox("Auto-refresh every 10 s", value=False)

f = df[df.type.isin(types) & df.review.isin(review)]
if chosen_cams:
    f = f[f.camera.isin(chosen_cams) | (f.camera.fillna("") == "")]
f = f[f.ai_threat.fillna("(none)").isin(threat)]

st.subheader(f"{len(f)} events")
for _, r in f.iterrows():
    with st.container(border=True):
        a, b = st.columns([1, 2])
        if r.snapshot and os.path.exists(r.snapshot):
            a.image(r.snapshot, use_container_width=True)
        lvl = r.ai_threat or r.severity
        b.markdown(f"### {r.type.replace('_', ' ').title()}  ·  `{lvl}`")
        b.write(f"{r.ts}  |  {('camera: ' + r.camera + '  |  ') if r.camera else ''}track #{r.track_id}  |  zone: {r.zone or 'n/a'}")
        b.write(r.details)
        if r.ai_description:
            b.info(f"🤖 Groq AI: {r.ai_description}")
        b.caption(f"alerted: {'yes' if r.alerted else 'no (suppressed)'}  |  review: {r.review}")
        k1, k2, _ = b.columns([1, 1, 3])
        if k1.button("✅ Real", key=f"real{r.id}"):
            conn.execute("UPDATE events SET review='real' WHERE id=?", (int(r.id),))
            conn.commit()
            st.rerun()
        if k2.button("❌ False alarm", key=f"fa{r.id}"):
            conn.execute("UPDATE events SET review='false_alarm' WHERE id=?", (int(r.id),))
            conn.commit()
            st.rerun()

if auto:
    time.sleep(10)
    st.rerun()
