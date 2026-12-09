# Records: look at, add, edit or delete the record of any day.
from datetime import date, timedelta

import health
import streamlit as st
from common import api

st.set_page_config(page_title="Records", layout="wide")
st.title("Records")

today = date.today()
if "records_day" not in st.session_state:
    st.session_state["records_day"] = today


def move(days):
    st.session_state["records_day"] = min(today, st.session_state["records_day"] + timedelta(days=days))


prev_col, date_col, next_col, today_col = st.columns([1, 3, 1, 1], vertical_alignment="bottom")
prev_col.button("◀ Previous", on_click=move, args=(-1,), use_container_width=True)
day = date_col.date_input("Day", key="records_day", max_value=today)
next_col.button("Next ▶", on_click=move, args=(1,), use_container_width=True, disabled=day >= today)
today_col.button("Today", on_click=lambda: st.session_state.update(records_day=today),
                 use_container_width=True, disabled=day == today)

res = api("get", "/api/history/", params={"record_date": day.isoformat()})
record = res.json() if res.status_code == 200 else {}
exists = "id" in record
vital, log = record.get("vital_sign") or {}, record.get("daily_log") or {}

if exists:
    flags = [
        f"{health.LABELS[k]} {vital[k]} ({health.status(k, vital[k])})"
        for k in health.RANGES
        if vital.get(k) is not None and health.status(k, vital[k]) != "normal"
    ]
    if flags:
        st.warning("Outside the usual range: " + ", ".join(flags)
                   + ". These are general reference ranges, not medical advice.")
    else:
        st.success("Everything recorded for this day is in the usual range.")
else:
    st.info("No record for this day yet. Fill in what you measured and save.")

BOWEL = {"normal": "Normal", "constipation": "Constipation", "constipated": "Constipation",
         "diarrhea": "Diarrhea", "loose": "Diarrhea"}
BOWEL_OPTIONS = ["Normal", "Constipation", "Diarrhea"]


def number(label, key, container, **kwargs):
    value = vital.get(key)
    return container.number_input(label, value=value, placeholder="not measured", **kwargs)


with st.form("record_form"):
    left, right = st.columns(2)
    with left.container(border=True):
        st.subheader("Vitals")
        a, b = st.columns(2)
        systolic = number("Systolic BP (mmHg)", "systolic_bp", a, min_value=0, step=1)
        diastolic = number("Diastolic BP (mmHg)", "diastolic_bp", b, min_value=0, step=1)
        a, b = st.columns(2)
        pre = number("Glucose before meal (mg/dL)", "pre_glucose", a, min_value=0, step=1)
        post = number("Glucose after meal (mg/dL)", "post_glucose", b, min_value=0, step=1)
        a, b, c = st.columns(3)
        heart = number("Heart rate (bpm)", "heart_rate", a, min_value=0, step=1)
        spo2 = number("SpO2 (%)", "spo2", b, min_value=0, max_value=100, step=1)
        temp = number("Temperature (°C)", "temperature_celsius", c, min_value=0.0, step=0.1, format="%.1f")
    with right.container(border=True):
        st.subheader("Daily log")
        a, b = st.columns(2)
        steps = a.number_input("Steps", value=log.get("steps"), placeholder="not recorded", min_value=0, step=100)
        medication = b.checkbox("Took medication today", value=bool(log.get("medication")))
        a, b = st.columns(2)
        appetite = a.slider("Appetite", 0, 10, value=log.get("appetite_level") if log.get("appetite_level") is not None else 5)
        mood = b.slider("Mood", 0, 10, value=log.get("mood_rate") if log.get("mood_rate") is not None else 5)
        bowel_now = BOWEL.get((log.get("bowel_status") or "normal").lower(), "Normal")
        bowel = st.segmented_control("Bowel", BOWEL_OPTIONS, default=bowel_now) or bowel_now
        meals = st.text_area("Meals", value=log.get("meals_text") or "", height=90)
        notes = st.text_area("Notes", value=log.get("notes") or "", height=90)
    saved = st.form_submit_button("Save record", type="primary")

if saved:
    payload = {
        "record_date": day.isoformat(),
        "vital_sign": {
            "systolic_bp": systolic, "diastolic_bp": diastolic,
            "pre_glucose": pre, "post_glucose": post,
            "heart_rate": heart, "temperature_celsius": temp, "spo2": spo2,
        },
        "daily_log": {
            "steps": steps, "medication": medication, "meals_text": meals,
            "appetite_level": appetite, "bowel_status": bowel,
            "mood_rate": mood, "notes": notes,
        },
    }
    out = api("put" if exists else "post", "/api/history/", json=payload,
              params={"record_date": day.isoformat()})
    if out.status_code in (200, 201):
        st.rerun()
    else:
        try:
            why = out.json().get("detail", "Unknown error")
        except ValueError:
            why = out.text[:200]
        st.error(f"Save failed: {why}")

if exists:
    with st.expander("Delete this record"):
        if st.button("Delete the record for " + day.isoformat()):
            out = api("delete", "/api/history/", params={"record_date": day.isoformat()})
            if out.status_code == 200:
                st.rerun()
            else:
                st.error("Delete failed.")
