# dashboard/pages/setup.py
# First-run setup wizard. It needs the one-time code printed in the server
# console and only works from the computer the server runs on.
import requests
import streamlit as st
from api_config import API_URL

st.set_page_config(page_title="Setup")
st.title("Set up HealthTally")

# The recovery key is shown once, right after setup. This comes first:
# the setup is already finished by then, and the next check would stop the
# page before the key could be shown.
recovery_key = st.session_state.get("new_recovery_key")
if recovery_key:
    st.success("Setup finished.")
    st.warning(
        "Save this recovery key now. It is the only way back in if you forget "
        "your passphrase, and it is not shown again."
    )
    st.code(recovery_key)
    if st.button("I saved it"):
        del st.session_state["new_recovery_key"]
        st.rerun()
    st.stop()

try:
    status = requests.get(f"{API_URL}/api/setup/status", timeout=5).json()
except requests.RequestException:
    st.error("Cannot reach the HealthTally server.")
    st.stop()

if status.get("setup_completed"):
    st.success("Setup is finished. Go to the Login page.")
    st.stop()

presets = {p["id"]: p for p in status["presets"]}
choice = st.radio(
    "How do you want to use HealthTally?",
    list(presets),
    format_func=lambda key: presets[key]["title"],
)
st.caption(presets[choice]["summary"])

body = {"preset": choice}
if choice == "advanced":
    passphrase_login = st.checkbox("Passphrase login")
    email_login = st.checkbox("Email OTP login", value=True)
    token_store = st.selectbox(
        "Token store", ["redis", "localkv"],
        format_func=lambda v: {"redis": "Cloud Redis", "localkv": "Local file"}[v],
    )
    storage = st.selectbox(
        "Data storage", ["env", "sqlite", "sqlcipher"],
        format_func=lambda v: {
            "env": "Database from the .env file",
            "sqlite": "Local SQLite file",
            "sqlcipher": "Local encrypted file",
        }[v],
    )
    body["advanced"] = {
        "passphrase_login": passphrase_login,
        "email_otp_login": email_login,
        "token_store": token_store,
        "storage": storage,
    }
    needs_passphrase = passphrase_login
else:
    needs_passphrase = presets[choice]["needs_passphrase"]

if needs_passphrase:
    passphrase = st.text_input("Passphrase (at least 10 characters)", type="password")
    again = st.text_input("Repeat the passphrase", type="password")
    email = st.text_input("Email (optional, for confirmation codes)")
    body["passphrase"] = passphrase
    if email:
        body["email"] = email

code = st.text_input("Setup code from the server console")

if st.button("Apply"):
    if needs_passphrase and body["passphrase"] != again:
        st.error("The two passphrases are different.")
    else:
        res = requests.post(
            f"{API_URL}/api/setup/apply",
            json=body,
            headers={"X-Setup-Code": code},
            timeout=60,  # key derivation and database creation take a moment
        )
        if res.status_code == 200:
            st.session_state["new_recovery_key"] = res.json().get("recovery_key")
            st.rerun()
        else:
            detail = res.json().get("detail", "Setup failed")
            st.error(detail if isinstance(detail, str) else str(detail))
