from datetime import date

import requests
import streamlit as st
import common
from api_config import API_URL

# 初始化登入狀態
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False

# Come back from a browser reload without logging in again
common.restore()
common.sync()

with st.sidebar:
    st.write(f"All rights reserved © {date.today().year}")


# 根據登入狀態決定可見頁面
if st.session_state.logged_in:
    pages = {
        "Pages": [
            st.Page("pages/home.py", title="Home", icon=":material/home:"),
            st.Page("pages/records.py", title="Records", icon=":material/edit_note:"),
            st.Page("pages/stats.py", title="Statistics", icon=":material/monitoring:"),
            st.Page("pages/settings.py", title="Profile & Settings", icon=":material/settings:"),
            st.Page("pages/logout.py", title="Logout", icon=":material/logout:"),
        ]
    }
else:
    # First run: offer the setup page until the wizard has been used
    try:
        setup_done = requests.get(f"{API_URL}/api/setup/status", timeout=3).json().get("setup_completed", True)
    except (requests.RequestException, ValueError):
        setup_done = True
    entries = [st.Page("pages/login.py", title="Sign in", icon=":material/login:")]
    # keep it while the recovery key is still on screen
    if not setup_done or st.session_state.get("new_recovery_key"):
        entries.append(st.Page("pages/setup.py", title="Set up", icon=":material/rocket_launch:"))
    pages = {"Pages": entries}
    if len(entries) == 1:
        # One page only: no sidebar, the Sign in page is a centered card
        st.html("<style>[data-testid='stSidebar'],[data-testid='stExpandSidebarButton'],[data-testid='stSidebarCollapsedControl']{display:none}</style>")

pg = st.navigation(pages, position="sidebar" if len(pages["Pages"]) > 1 else "hidden")
pg.run()
