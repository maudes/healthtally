# Shared by the dashboard pages: API calls with token refresh, and a login
# that survives a browser refresh.
#
# Streamlit forgets everything in st.session_state when the page is reloaded.
# To stay logged in, the browser keeps a random session id in a cookie and
# this process keeps the matching tokens in memory. The cookie never holds a
# token. Restarting the dashboard process logs everyone out.
import secrets

import requests
import streamlit as st
import streamlit.components.v1 as components
from api_config import API_URL

COOKIE = f"ht_session_{st.get_option('server.port')}"  # cookies ignore ports
COOKIE_MAX_AGE = 7 * 24 * 3600
TOKEN_KEYS = ("access_token", "refresh_token")


@st.cache_resource
def _sessions() -> dict:
    return {}


def _cookie_sid():
    return st.context.cookies.get(COOKIE)


def _refresh(refresh_token):
    """A new access token, or None when the refresh token no longer works."""
    try:
        res = requests.post(
            f"{API_URL}/api/auth/token-refresh",
            headers={"Authorization": f"Bearer {refresh_token}"},
            timeout=10,
        )
    except requests.RequestException:
        return None
    return res.json().get("access_token") if res.status_code == 200 else None


def forget():
    """Drop the remembered login (logout, expired session)."""
    store = _sessions()
    for sid in {st.session_state.get("ht_sid"), _cookie_sid()}:
        store.pop(sid, None)


def restore():
    """After a reload: log back in from the session cookie, if it is still good."""
    if st.session_state.get("logged_in"):
        return
    saved = _sessions().get(_cookie_sid())
    if not saved:
        return
    access, refresh = saved["access_token"], saved["refresh_token"]
    try:
        res = requests.get(
            f"{API_URL}/api/profile/me",
            headers={"Authorization": f"Bearer {access}"},
            timeout=10,
        )
        if res.status_code == 401 and refresh:
            access = _refresh(refresh)
            res = requests.get(
                f"{API_URL}/api/profile/me",
                headers={"Authorization": f"Bearer {access}"},
                timeout=10,
            ) if access else res
    except requests.RequestException:
        return  # API not reachable now: keep the cookie, try again next run
    if res.status_code != 200:
        forget()  # expired, revoked, or the vault is locked
        return
    st.session_state.update(
        access_token=access, refresh_token=refresh, logged_in=True,
        ht_sid=_cookie_sid(),
    )


def sync():
    """Keep the remembered tokens in step with this session; call on every run."""
    if not st.session_state.get("logged_in"):
        return
    sid = st.session_state.get("ht_sid")
    if not sid:
        sid = st.session_state["ht_sid"] = secrets.token_urlsafe(32)
    _sessions()[sid] = {key: st.session_state.get(key) for key in TOKEN_KEYS}
    if _cookie_sid() != sid:
        # st.context.cookies only shows what the browser sent when it
        # connected, so this repeats until the next reload. Harmless.
        components.html(
            f"<script>document.cookie = '{COOKIE}={sid}; path=/; "
            f"max-age={COOKIE_MAX_AGE}; SameSite=Strict';</script>",
            height=0,
        )


def end_session(notice=None):
    forget()
    st.session_state.clear()
    if notice:
        st.session_state["notice"] = notice


def api(method, path, json=None, params=None, timeout=60):
    """Call the API as the logged-in user. Refreshes an expired access token
    once; if the session cannot continue, sends the user back to the login."""
    def send():
        return requests.request(
            method, f"{API_URL}{path}",
            headers={"Authorization": f"Bearer {st.session_state.get('access_token')}"},
            json=json, params=params, timeout=timeout,
        )

    res = send()
    if res.status_code == 401 and st.session_state.get("refresh_token"):
        new = _refresh(st.session_state["refresh_token"])
        if not new:
            end_session("Your session expired. Please log in again.")
            st.rerun()
        st.session_state["access_token"] = new
        res = send()
    if res.status_code == 423:
        end_session("The vault locked itself after a period of inactivity. Please log in again.")
        st.rerun()
    return res
