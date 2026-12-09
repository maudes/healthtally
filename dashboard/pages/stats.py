from datetime import date, timedelta

import streamlit as st
import requests
import pandas as pd
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from api_config import API_URL

st.set_page_config(page_title="My Health Statistics")
st.title("My Health Statistics")


# Check login state
def require_login():
    if not st.session_state.get("logged_in") or not st.session_state.get("access_token"):
        st.warning("You must be logged in to access this page.")
        st.switch_page("pages/login.py")
        st.rerun()


require_login()


# Auto-refresh access token
def auto_refresh(method, url, params=None):
    access_token = st.session_state.get("access_token")
    refresh_token = st.session_state.get("refresh_token")

    headers = {"Authorization": f"Bearer {access_token}"}
    response = requests.request(method, url, headers=headers, params=params)

    if response.status_code == 401 and refresh_token:
        refresh_headers = {"Authorization": f"Bearer {refresh_token}"}
        refresh_res = requests.post(f"{API_URL}/api/auth/token-refresh", headers=refresh_headers)

        if refresh_res.status_code == 200:
            new_token = refresh_res.json().get("access_token")
            st.session_state["access_token"] = new_token
            st.session_state["logged_in"] = True
            st.rerun()
        else:
            st.session_state.clear()
            st.error("Session expired. Please login again.")
            st.switch_page("pages/login.py")
            st.rerun()

    return response


plt.rcParams.update({
    "font.size": 12, "axes.titlesize": 14, "axes.labelsize": 12,
    "xtick.labelsize": 11, "ytick.labelsize": 11, "legend.fontsize": 10,
})


def tidy(fig, ax, ylabel):
    """Readable dates: a few ticks, short labels, no overlap."""
    ax.set_ylabel(ylabel)
    locator = mdates.AutoDateLocator(minticks=4, maxticks=8)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))
    ax.grid(alpha=0.3)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=4, frameon=False)
    fig.tight_layout()


# API endpoint
record_url = f"{API_URL}/api/chart/me"

# Select date range
today = date.today()
start_date = st.date_input("Start Date", value=today - timedelta(days=30))
end_date = st.date_input("End Date", value=today)

# Call API
params = {
    "start": start_date.isoformat(),
    "end": end_date.isoformat()
}

response = auto_refresh("get", record_url, params=params)

if response.status_code == 200:
    df = pd.DataFrame(response.json())
    if df.empty:
        st.warning("No data available for the selected date range.")
        st.stop()
    df["created_at"] = pd.to_datetime(df["created_at"])

    st.subheader("Summary Statistics")
    st.write(f"{len(df)} days of records between {start_date} and {end_date}.")
    numbers = df.drop(columns=["user_id", "created_at"]).dropna(axis=1, how="all")
    st.dataframe(numbers.describe().round(1))

    # Blood Pressure Chart
    st.subheader("Blood Pressure Over Time")
    if not df.empty and all(col in df.columns for col in ["created_at", "systolic_bp", "diastolic_bp"]):
        fig1, ax1 = plt.subplots(figsize=(9, 4.5))
        ax1.plot(df["created_at"], df["systolic_bp"], label="Systolic BP", color="red")
        ax1.plot(df["created_at"], df["diastolic_bp"], label="Diastolic BP", color="blue")
        ax1.axhline(120, color="gray", linestyle="--", label="Normal Systolic")
        ax1.axhline(80, color="gray", linestyle=":", label="Normal Diastolic")
        tidy(fig1, ax1, "mmHg")
        st.pyplot(fig1)
    else:
        st.warning("Not enough data to plot the blood pressure chart.")

    # Heart Rate Chart
    st.subheader("Heart Rate Over Time")
    if not df.empty and all(col in df.columns for col in ["created_at", "heart_rate"]):
        fig2, ax2 = plt.subplots(figsize=(9, 4.5))
        ax2.plot(df["created_at"], df["heart_rate"], label="Heart Rate", color="green")
        ax2.axhline(75, color="gray", linestyle="--", label="Normal Heart Rate")
        tidy(fig2, ax2, "beats per minute")
        st.pyplot(fig2)
    else:
        st.warning("Not enough data to plot Heart Rate chart.")

    # Glucose Chart
    st.subheader("Blood Glucose Over Time")
    if all(col in df.columns for col in ["pre_glucose", "post_glucose"]):
        fig3, ax3 = plt.subplots(figsize=(9, 4.5))
        ax3.plot(df["created_at"], df["pre_glucose"], label="Before meal", color="orange")
        ax3.plot(df["created_at"], df["post_glucose"], label="After meal", color="purple")
        ax3.axhline(100, color="gray", linestyle="--", label="Fasting upper limit")
        tidy(fig3, ax3, "mg/dL")
        st.pyplot(fig3)
    else:
        st.warning("Not enough data to plot the glucose chart.")

else:
    st.error("Failed to retrieve data.")
