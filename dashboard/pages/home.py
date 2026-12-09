# Home: today at a glance, with a goal card.
from datetime import date, timedelta

import charts
import health
import pandas as pd
import streamlit as st
from common import api

st.set_page_config(page_title="Home", layout="wide")
today = date.today()

st.title("Today")
st.caption(f"{today:%A, %d %B %Y}")

# Data: the last two weeks (averages, sparklines), and one day to show:
# today's record, or the latest earlier one when today has none yet
recent_res = api("get", "/api/chart/me", params={"start": (today - timedelta(days=13)).isoformat()})
recent = pd.DataFrame(recent_res.json() if recent_res.status_code == 200 else [])

shown_day = today
today_res = api("get", "/api/history/", params={"record_date": today.isoformat()})
record = today_res.json() if today_res.status_code == 200 else {}
has_record = "id" in record
if not has_record and not recent.empty:
    shown_day = pd.to_datetime(recent["created_at"]).max().date()
    earlier = api("get", "/api/history/", params={"record_date": shown_day.isoformat()})
    record = earlier.json() if earlier.status_code == 200 else {}
vitals, log = record.get("vital_sign") or {}, record.get("daily_log") or {}
if shown_day != today and "id" in record:
    st.info(f"No record for today yet. Showing the latest one, from {shown_day:%A, %d %B}.")

# Top row: goal and today's status
goal_col, status_col = st.columns([3, 1])
with goal_col.container(border=True):
    goal_res = api("get", "/api/goal/me")
    current_goal = goal_res.json().get("goal_text", "") if goal_res.status_code == 200 else ""
    st.caption("MY GOAL")
    st.markdown(f"### {current_goal or 'Be Happy & Be Healthy!'}")
    with st.expander("Change goal"):
        new_goal = st.text_input("Goal", value=current_goal, label_visibility="collapsed")
        if st.button("Save goal"):
            out = api("put", "/api/goal/me", json={"goal_text": new_goal or "Be Happy & Be Healthy!"})
            if out.status_code == 200:
                st.rerun()
            else:
                st.error("Could not save the goal.")
with status_col.container(border=True):
    st.caption("TODAY'S RECORD")
    days_logged = len(recent) if not recent.empty else 0
    st.markdown(f"### {'Recorded ✓' if has_record else 'Not yet'}")
    st.caption(f"{days_logged} of the last 14 days logged")
    if st.button("Open records" if has_record else "Add today's record", use_container_width=True):
        st.switch_page("pages/records.py")


def card(column, kind, title, value, text, unit, series_key, color):
    """One tile: big number, how it compares to the 14-day average, a sparkline."""
    with column.container(border=True):
        st.caption(title.upper())
        average = None
        if not recent.empty and series_key in recent and recent[series_key].notna().any():
            average = recent[series_key].mean()
        delta = None
        if isinstance(value, (int, float)) and average is not None:
            delta = f"{value - average:+.1f} vs 14-day average"
        st.metric(title, text, delta=delta,
                  delta_color="off", label_visibility="collapsed")
        if kind:
            st.markdown(f"{health.badge(kind, value)} · {unit}")
        else:
            st.markdown(f":gray[{unit}]")
        if not recent.empty and series_key in recent and recent[series_key].notna().sum() > 1:
            st.altair_chart(charts.sparkline(recent[series_key].dropna().tolist(), color),
                            use_container_width=True)


def fmt(v):
    return "—" if v is None else f"{v}"


def pair(a, b):
    return f"{a}/{b}" if a is not None and b is not None else None


bp = pair(vitals.get("systolic_bp"), vitals.get("diastolic_bp"))
glucose_text = pair(vitals.get("pre_glucose"), vitals.get("post_glucose"))

row1 = st.columns(3)
card(row1[0], "systolic_bp", "Blood pressure", vitals.get("systolic_bp"), bp or "—", "mmHg", "systolic_bp", "#d64545")
card(row1[1], "heart_rate", "Heart rate", vitals.get("heart_rate"), fmt(vitals.get('heart_rate')), "bpm", "heart_rate", "#2f6fed")
card(row1[2], "pre_glucose", "Glucose (before / after meal)", vitals.get("pre_glucose"),
     glucose_text or "—", "mg/dL", "pre_glucose", "#e08a1e")
row2 = st.columns(3)
card(row2[0], "spo2", "Blood oxygen", vitals.get("spo2"), fmt(vitals.get('spo2')), "%", "spo2", "#1f9d8b")
card(row2[1], "temperature_celsius", "Temperature", vitals.get("temperature_celsius"),
     fmt(vitals.get('temperature_celsius')), "°C", "temperature_celsius", "#8b5cf6")
with row2[2].container(border=True):
    st.caption("STEPS · MEDICATION")
    steps = log.get("steps")
    st.metric("Steps", f"{steps:,}" if steps is not None else "—", label_visibility="collapsed")
    st.markdown(
        ":green[medication taken]" if log.get("medication") else
        (":orange[medication not taken]" if record.get("id") else ":gray[no data]")
    )
    st.caption(f"Mood {fmt(log.get('mood_rate'))}/10 · Appetite {fmt(log.get('appetite_level'))}/10")
