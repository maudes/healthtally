# Statistics: trends over a chosen period, averaged when the period is long.
from datetime import date, timedelta

import charts
import pandas as pd
import streamlit as st
from common import api

st.set_page_config(page_title="Statistics", layout="wide")
st.title("Statistics")

res = api("get", "/api/chart/me")
if res.status_code != 200:
    st.error(f"Failed to retrieve data (HTTP {res.status_code}).")
    st.stop()
data = pd.DataFrame(res.json())
if data.empty:
    st.info("No records yet. Add one on the Records page, or import a file in Settings.")
    st.stop()
data["created_at"] = pd.to_datetime(data["created_at"])
first_day, today = data["created_at"].min().date(), date.today()

choice = st.segmented_control(
    "Period", list(charts.PRESETS) + ["Custom"], default="30D",
    label_visibility="collapsed",
) or "30D"
if choice == "Custom":
    left, right = st.columns(2)
    start = left.date_input("From", value=max(first_day, today - timedelta(days=30)))
    end = right.date_input("To", value=today)
else:
    days = charts.PRESETS[choice]
    start = first_day if days is None else max(first_day, today - timedelta(days=days - 1))
    end = today

shown = data[(data["created_at"].dt.date >= start) & (data["created_at"].dt.date <= end)]
if shown.empty:
    st.warning("No records in this period.")
    st.stop()

step, label_format = charts.choose_step(start, end)
unit = {"D": "daily values", "W": "weekly averages", "MS": "monthly averages"}[step]
st.caption(f"{len(shown)} days with records, {start:%d %b %Y} to {end:%d %b %Y}. Showing {unit}"
           + (", with the lowest to highest range shaded." if step != "D" else "."))

banded = step != "D"
GROUPS = [
    ("Blood pressure", {"systolic_bp": "Systolic", "diastolic_bp": "Diastolic"},
     "mmHg", [(120, "Systolic reference"), (80, "Diastolic reference")]),
    ("Heart rate", {"heart_rate": "Heart rate"}, "beats per minute", [(75, "Typical resting")]),
    ("Blood glucose", {"pre_glucose": "Before meal", "post_glucose": "After meal"},
     "mg/dL", [(100, "Fasting upper limit")]),
    ("Blood oxygen", {"spo2": "SpO2"}, "%", []),
    ("Temperature", {"temperature_celsius": "Temperature"}, "°C", []),
]
cards = [g for g in GROUPS]
for index in range(0, len(cards), 2):
    for column, (title, columns, unit_label, refs) in zip(st.columns(2), cards[index:index + 2]):
        with column.container(border=True):
            st.subheader(title)
            long = charts.to_long(shown, columns, step)
            if long.empty:
                st.caption("No values in this period.")
            else:
                st.altair_chart(
                    charts.trend(long, label_format, unit_label, refs, banded),
                    use_container_width=True,
                )

# Summary table: per month, or per quarter when the period is over a year
st.subheader("Summary")
quarterly = (end - start).days > 366
period = shown["created_at"].dt.to_period("Q" if quarterly else "M")
table = shown.groupby(period).agg(
    days=("created_at", "count"),
    systolic=("systolic_bp", "mean"), diastolic=("diastolic_bp", "mean"),
    heart_rate=("heart_rate", "mean"), glucose_before=("pre_glucose", "mean"),
    glucose_after=("post_glucose", "mean"), spo2=("spo2", "mean"),
).round(1)
table.index = table.index.astype(str)
table.index.name = "Quarter" if quarterly else "Month"
st.dataframe(table.dropna(axis=1, how="all"), use_container_width=True)
