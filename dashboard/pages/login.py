# pages/login.py
import streamlit as st
import requests
from api_config import API_URL

st.set_page_config(page_title="Login")
st.title("Login")

notice = st.session_state.pop("notice", None)
if notice:
    st.warning(notice)

# Which logins are on depends on the setup (see the setup wizard)
options = {"passphrase_login": False, "email_otp_login": True}
try:
    options = requests.get(f"{API_URL}/api/vault/status", timeout=5).json()
    setup = requests.get(f"{API_URL}/api/setup/status", timeout=5).json()
    if not setup.get("setup_completed"):
        st.info("First time here? Open the Setup page to choose how to use HealthTally.")
except requests.RequestException:
    pass


def email_login():
    email = st.text_input("Email")
    if st.button("Send OTP"):
        res = requests.post(
            f"{API_URL}/api/auth/login-request",
            json={"email": email}
        )
        if res.status_code == 200:
            st.session_state.otp_email = email
            st.session_state.otp_token = res.json()["token"]
            st.session_state.mode = "login"
            st.switch_page("pages/verify.py")
        else:
            st.error(res.json()["detail"])


def passphrase_login():
    passphrase = st.text_input("Passphrase", type="password")
    if st.button("Log in"):
        res = requests.post(
            f"{API_URL}/api/vault/login",
            json={"passphrase": passphrase},
            timeout=60,
        )
        if res.status_code == 200:
            st.session_state.access_token = res.json()["access_token"]
            st.session_state.refresh_token = res.json()["refresh_token"]
            st.session_state.logged_in = True
            st.success("Logged in.")
            st.rerun()
        elif res.status_code == 429:
            wait = res.headers.get("Retry-After", "a while")
            st.error(f"Too many attempts. Try again in {wait} seconds.")
        else:
            st.error(res.json().get("detail", "Login failed"))


use_passphrase = options.get("passphrase_login")
use_email = options.get("email_otp_login")
if use_passphrase and use_email:
    tab_pass, tab_email = st.tabs(["Passphrase", "Email"])
    with tab_pass:
        passphrase_login()
    with tab_email:
        email_login()
elif use_passphrase:
    passphrase_login()
else:
    email_login()
