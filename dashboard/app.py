from datetime import date

import streamlit as st
import common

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
    pages = {
        "Pages": [
            st.Page("pages/login.py", title="Login"),
            st.Page("pages/register.py", title="Register"),
            st.Page("pages/verify.py", title="Verify"),
            st.Page("pages/setup.py", title="Setup"),
        ]
    }

# 執行導覽
pg = st.navigation(pages)
pg.run()
