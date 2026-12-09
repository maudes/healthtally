# Sign in: one page for every way in. Which forms show depends on the setup
# (passphrase, email code, or both). The email code is entered on this same
# page, so there is no separate verify page.
from datetime import date

import requests
import streamlit as st
from api_config import API_URL

st.set_page_config(page_title="Sign in", layout="centered")

# A narrow column, so the title, the form and the footer line up
st.html("<style>.block-container{max-width:460px}</style>")
# Plain HTML, not a Streamlit heading: headings reserve room for a hidden
# anchor icon, which pushes centered text off to one side
st.html(
    "<div style='text-align:center;margin:0 0 1.2rem'>"
    "<div style='font-size:2.6rem;font-weight:700;line-height:1.2;color:#1f2a37'>HealthTally</div>"
    "<div style='color:#6b7280;margin-top:0.4rem'>Your health data, in your hands.</div>"
    "</div>"
)

notice = st.session_state.pop("notice", None)
if notice:
    st.warning(notice)

# Which logins are on depends on the setup (see the setup wizard)
options = {"passphrase_login": False, "email_otp_login": True}
try:
    options = requests.get(f"{API_URL}/api/vault/status", timeout=5).json()
    setup = requests.get(f"{API_URL}/api/setup/status", timeout=5).json()
    if not setup.get("setup_completed"):
        st.info("First time here? Open **Set up** in the sidebar to choose how to use HealthTally.")
except requests.RequestException:
    st.error("Cannot reach the HealthTally server. Is the backend running?")
    st.stop()


def sign_in_with(tokens):
    st.session_state.access_token = tokens["access_token"]
    st.session_state.refresh_token = tokens["refresh_token"]
    st.session_state.logged_in = True
    for key in ("otp_email", "otp_token", "otp_mode"):
        st.session_state.pop(key, None)
    st.rerun()


def error_text(res, fallback):
    try:
        return res.json().get("detail", fallback)
    except ValueError:
        return fallback


def passphrase_form():
    with st.form("passphrase_form"):
        passphrase = st.text_input("Passphrase", type="password")
        go = st.form_submit_button("Sign in", type="primary")
    if not go:
        return
    res = requests.post(f"{API_URL}/api/vault/login", json={"passphrase": passphrase}, timeout=60)
    if res.status_code == 200:
        sign_in_with(res.json())
    elif res.status_code == 429:
        st.error(f"Too many attempts. Try again in {res.headers.get('Retry-After', 'a while')} seconds.")
    else:
        st.error(error_text(res, "Sign in failed"))


def email_form():
    # Step 2: a code was sent, ask for it here
    if st.session_state.get("otp_token"):
        st.write(f"We sent a code to `{st.session_state.otp_email}`. It is valid for a few minutes.")
        with st.form("code_form"):
            code = st.text_input("Code", max_chars=8)
            verify = st.form_submit_button("Verify and sign in", type="primary")
        if verify:
            res = requests.post(
                f"{API_URL}/api/auth/verify",
                params={"mode": st.session_state.otp_mode},
                json={"otp": code, "token": st.session_state.otp_token},
                timeout=30,
            )
            if res.status_code == 200:
                sign_in_with(res.json())
            else:
                st.error(error_text(res, "Verification failed"))
        if st.button("Use another email"):
            for key in ("otp_email", "otp_token", "otp_mode"):
                st.session_state.pop(key, None)
            st.rerun()
        return

    # Step 1: ask for the email and send a code
    kind = st.segmented_control(
        "Account", ["I have an account", "Create an account"],
        default="I have an account", label_visibility="collapsed",
    ) or "I have an account"
    registering = kind == "Create an account"
    with st.form("email_form"):
        email = st.text_input("Email")
        go = st.form_submit_button("Send code", type="primary")
    if go:
        path = "register-request" if registering else "login-request"
        res = requests.post(f"{API_URL}/api/auth/{path}", json={"email": email}, timeout=30)
        if res.status_code == 200:
            st.session_state.otp_email = email
            st.session_state.otp_token = res.json()["token"]
            st.session_state.otp_mode = "register" if registering else "login"
            st.rerun()
        else:
            st.error(error_text(res, "Could not send the code"))


with st.container():
    use_passphrase = options.get("passphrase_login")
    use_email = options.get("email_otp_login")
    if use_passphrase and use_email:
        tab_pass, tab_email = st.tabs(["Passphrase", "Email code"])
        with tab_pass:
            passphrase_form()
        with tab_email:
            email_form()
    elif use_passphrase:
        passphrase_form()
    else:
        email_form()

st.markdown(f"<p style='text-align:center;color:#6b7280;font-size:0.85rem'>© {date.today().year} HealthTally. All rights reserved.</p>", unsafe_allow_html=True)
