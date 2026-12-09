# dashboard/pages/settings.py
# Settings: login methods, passphrase, token store. Only the owner (the
# first account) may change them, and some changes ask for an extra check.
import json

import streamlit as st
import profile_panel
from common import api

st.set_page_config(page_title="Profile & Settings")
st.title("Profile & Settings")

if not st.session_state.get("logged_in") or not st.session_state.get("access_token"):
    st.warning("You must be logged in to access this page.")
    st.stop()


def call(method, path, json=None):
    return api(method, path, json=json)


def detail_text(res):
    detail = res.json().get("detail", "Something went wrong")
    if isinstance(detail, dict):
        return detail.get("message", str(detail))
    return str(detail)


def verified(action, label, key, run):
    """A button that first runs the extra check the action needs (email code
    or passphrase), then calls run()."""
    pending = f"pending_{key}"
    if st.button(label, key=f"go_{key}"):
        asked = call("post", "/api/stepup/request", {"action": action})
        if asked.status_code != 200:
            st.error(detail_text(asked))
        elif asked.json()["method"] == "session":
            run()
        else:
            st.session_state[pending] = asked.json()["method"]

    method = st.session_state.get(pending)
    if not method:
        return
    if method == "otp":
        st.info("We sent a code to your email. Enter it to continue.")
        proof = st.text_input("Email code", max_chars=8, key=f"proof_{key}")
        body = {"action": action, "otp": proof}
    else:
        st.info("Enter your current passphrase to continue.")
        proof = st.text_input("Passphrase", type="password", key=f"proof_{key}")
        body = {"action": action, "passphrase": proof}
    if st.button("Confirm", key=f"confirm_{key}"):
        checked = call("post", "/api/stepup/verify", body)
        if checked.status_code == 200:
            del st.session_state[pending]
            run()
        elif checked.status_code == 429:
            st.error(f"Too many attempts. Try again in {checked.headers.get('Retry-After', 'a while')} seconds.")
        else:
            st.error(detail_text(checked))


# Recovery key from a passphrase set here, shown once
recovery = st.session_state.get("settings_recovery_key")
if recovery:
    st.warning("Save this recovery key now. It is not shown again.")
    st.code(recovery)
    if st.button("I saved it"):
        del st.session_state["settings_recovery_key"]
        st.rerun()

tab_profile, tab_security, tab_data = st.tabs(["Profile", "Login & security", "Data"])
with tab_profile:
    profile_panel.render()

res = call("get", "/api/settings/")
if res.status_code == 403:
    for tab in (tab_security, tab_data):
        with tab:
            st.info("Only the owner of this installation can change the settings.")
    st.stop()
if res.status_code != 200:
    st.error("Could not load the settings.")
    st.stop()
current = res.json()

with tab_security:

    # ---- Login ----
    st.subheader("Login")
    if current["passphrase_set"]:
        passphrase_login = st.checkbox("Passphrase login", value=current["login"]["passphrase"])
    else:
        passphrase_login = False
        st.caption("Passphrase login is off. Set a passphrase below to turn it on.")
    if current["encrypted"]:
        st.caption("Your data is encrypted, so login is passphrase only.")
        email_login = False
    else:
        email_login = st.checkbox("Email OTP login", value=current["login"]["email_otp"])


    def save_login():
        out = call("post", "/api/settings/login-methods", {
            "passphrase_login": passphrase_login, "email_otp_login": email_login,
        })
        if out.status_code == 200:
            st.success("Login methods updated.")
        else:
            st.error(detail_text(out))


    if not current["encrypted"]:
        verified("change_login_methods", "Save login methods", "login", save_login)

    # ---- Passphrase ----
    st.subheader("Passphrase")
    if current["passphrase_set"]:
        with st.form("change_passphrase"):
            old = st.text_input("Current passphrase", type="password")
            new = st.text_input("New passphrase (at least 10 characters)", type="password")
            if st.form_submit_button("Change passphrase"):
                out = call("post", "/api/vault/change-passphrase", {
                    "current_passphrase": old, "new_passphrase": new,
                })
                if out.status_code == 200:
                    st.success("Passphrase changed.")
                elif out.status_code == 429:
                    st.error(f"Too many attempts. Try again in {out.headers.get('Retry-After', 'a while')} seconds.")
                else:
                    st.error(detail_text(out))
    else:
        first = st.text_input("Choose a passphrase (at least 10 characters)", type="password")
        again = st.text_input("Repeat the passphrase", type="password")

        def save_first():
            if first != again:
                st.error("The two passphrases are different.")
                return
            out = call("post", "/api/settings/passphrase", {"passphrase": first})
            if out.status_code == 200:
                st.session_state["settings_recovery_key"] = out.json()["recovery_key"]
                st.rerun()
            else:
                st.error(detail_text(out))

        verified("change_login_methods", "Set passphrase", "first", save_first)

    # ---- Email ----
    st.subheader("Email")
    st.write(f"Current email: `{current['email']}`")
    st.caption("Change it in the Profile tab. It asks for a code first.")

    # ---- Token store ----
    st.subheader("Where logins are remembered")
    names = {"redis": "Cloud Redis", "localkv": "Local file"}
    target = st.selectbox(
        "Token store", list(names), format_func=names.get,
        index=list(names).index(current["token_store"]),
    )
    if st.button("Switch token store"):
        out = call("post", "/api/settings/token-store", {"token_store": target})
        if out.status_code == 200:
            for key in ["access_token", "refresh_token", "logged_in"]:
                st.session_state.pop(key, None)
            st.success("Switched. Please log in again.")
        else:
            st.error(detail_text(out))



with tab_data:
    # ---- Data ----
    st.subheader("Data")
    storage = {"env": "Database from the .env file", "sqlite": "Local SQLite file",
               "sqlcipher": "Local encrypted file"}[current["data_storage"]]
    st.write(f"Storage: **{storage}**")
    st.caption("To move to another storage, export your data here, change the setup, then import it back.")

    # ---- Export ----
    st.subheader("Export your data")
    st.caption("A JSON file with your profile, goal and daily records. It asks for a code first.")


    export_kind = st.radio(
        "Format",
        ["json", "fhir"],
        format_func=lambda v: {
            "json": "HealthTally JSON (everything)",
            "fhir": "FHIR Bundle (vital signs only, for other health apps)",
        }[v],
        key="export_kind",
    )


    def run_export():
        out = call("get", f"/api/exchange/export/{export_kind}")
        if out.status_code == 200:
            st.session_state["export_bytes"] = out.content
            st.session_state["export_name"] = (
                "healthtally-export.json" if export_kind == "json" else "healthtally-fhir.json"
            )
            st.rerun()
        else:
            st.error(detail_text(out))


    verified("export", "Prepare export", "export", run_export)
    if st.session_state.get("export_bytes"):
        st.download_button(
            "Download file",
            st.session_state["export_bytes"],
            file_name=st.session_state.get("export_name", "healthtally-export.json"),
            mime="application/json",
        )
        st.caption("Keep this file private: it holds your health data unencrypted.")

    # ---- Import ----
    st.subheader("Import data")
    import_kind = st.radio(
        "File type",
        ["json", "fhir"],
        format_func=lambda v: {"json": "HealthTally JSON", "fhir": "FHIR Bundle"}[v],
        key="import_kind",
    )
    uploaded = st.file_uploader("File (up to 20 MB)", type=["json"])
    conflict = st.radio(
        "If a day already has a record",
        ["skip", "overwrite"],
        format_func=lambda v: {"skip": "Keep my current record", "overwrite": "Replace it with the file"}[v],
    )
    with_profile = (
        st.checkbox("Also replace my profile and goal with the ones in the file")
        if import_kind == "json" else False
    )
    if import_kind == "fhir":
        st.caption("A FHIR file only carries vital signs. Your daily log and profile are never changed.")


    def run_import():
        try:
            body = json.loads(uploaded.getvalue())
        except ValueError:
            st.error("That file is not valid JSON.")
            return
        query = f"on_conflict={conflict}"
        if import_kind == "json":
            query += f"&apply_profile={str(with_profile).lower()}"
        out = call("post", f"/api/exchange/import/{import_kind}?{query}", body)
        if out.status_code == 200:
            r = out.json()
            st.success(f"Imported: {r['created']} new, {r['updated']} replaced, {r['skipped']} skipped.")
        elif out.status_code == 422:
            st.error(f"The file does not look like a valid {import_kind.upper()} file. Nothing was imported.")
        else:
            st.error(detail_text(out))


    if uploaded is not None:
        verified("import", "Import file", "import", run_import)
