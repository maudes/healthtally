# The profile form, shown in the Profile tab of the Settings page.
from datetime import date, datetime

import streamlit as st
from common import api, end_session

PROFILE_PATH = "/api/profile/me"


# Age calculator
def calculate_age(birthday_str: str) -> int:
    try:
        birthday = datetime.fromisoformat(birthday_str)
        today = datetime.today()
        return today.year - birthday.year - ((today.month, today.day) < (birthday.month, birthday.day))
    except Exception:
        return 0


def calculate_bmi(height: float, weight: float) -> float:
    if height <= 0 or weight <= 0:
        return 0.0
    return round(weight / ((height / 100) ** 2), 1)


def render():
    res = api("get", PROFILE_PATH)
    if res.status_code != 200:
        try:
            why = res.json().get("detail", "")
        except ValueError:
            why = ""
        st.error(f"Failed to load the profile (HTTP {res.status_code}). {why}")
        return
    profile_data = res.json()

    ### Profile Content ###
    profile = profile_data.get("profile", {})
    birthday_str = profile.get("birthday")
    height_cm = profile.get("height_cm", 0.0)
    weight_kg = profile.get("weight_kg", 0.0)
    age_value = calculate_age(birthday_str) if birthday_str else 0
    bmi_value = calculate_bmi(height_cm, weight_kg) if height_cm and weight_kg else 0.0

    # Extra check: changing the email asks for a code sent to the current email
    pending = st.session_state.get("pending_update")
    if pending:
        by_passphrase = pending.get("method") == "passphrase"
        if by_passphrase:
            st.info("To change your email, enter your passphrase.")
            code = st.text_input("Passphrase", type="password", key="stepup_code")
        else:
            st.info("To change your email, enter the code we just sent to your current email.")
            code = st.text_input("Verification code", max_chars=8, key="stepup_code")
        confirm_col, cancel_col = st.columns(2)
        if confirm_col.button("Confirm change"):
            check = api(
                "post",
                "/api/stepup/verify",
                json={"action": pending["action"], ("passphrase" if by_passphrase else "otp"): code},
            )
            if check.status_code == 200:
                retry = api("put", PROFILE_PATH, json=pending["payload"])
                st.session_state.pop("pending_update", None)
                if retry.status_code == 200:
                    end_session("Profile updated. Please log in again with your new email.")
                    st.rerun()
                else:
                    st.error(f"Update failed: {retry.json().get('detail', 'Unknown error')}")
            else:
                st.error(check.json().get("detail", "Verification failed"))
        if cancel_col.button("Cancel"):
            st.session_state.pop("pending_update", None)
            st.rerun()

    with st.form("profile_form"):
        email = st.text_input("Email", value=profile_data.get("email", ""))
        name = st.text_input("Name", value=profile.get("name", "User"))
        birthday = st.date_input(
            "Birthday",
            value=datetime.fromisoformat(birthday_str).date() if birthday_str else date.today(),
            min_value=date(1900, 1, 1),
            max_value=date.today()
        )
        age = st.number_input("Age", value=age_value, min_value=0, disabled=True)
        gender = st.selectbox(
            "Gender",
            ["Male", "Female", "Other"],
            index=["Male", "Female", "Other"].index(profile.get("gender", "Other"))
        )
        height_cm = st.number_input("Height (cm)", value=profile.get("height_cm") or 0.0, min_value=0.0)
        weight_kg = st.number_input("Weight (kg)", value=profile.get("weight_kg") or 0.0, min_value=0.0)
        bmi = st.number_input("BMI", value=bmi_value, min_value=0.0, disabled=True)
        if not bmi == 0.0:
            if bmi < 18.5:
                st.markdown(f"<span style='color:red'>⚠️ Underweight — Please pay attention to your nutrition.</span>", unsafe_allow_html=True)
            elif bmi < 24:
                st.markdown(f"<span style='color:black'>✅ Normal — Keep up the healthy lifestyle!</span>", unsafe_allow_html=True)
            elif bmi < 27:
                st.markdown(f"<span style='color:orange'>⚠️ Slightly Overweight — Time to move more and stay active!</span>", unsafe_allow_html=True)
            else:
                st.markdown(f"<span style='color:red'>❗ Obese — Consider improving your diet and exercise habits</span>", unsafe_allow_html=True)
        
        body_fat = st.number_input(
            "Body Fat (%)",
            value=profile.get("body_fat_percent") or 0.0,
            min_value=0.0
        )

        submitted = st.form_submit_button("Update Profile")
        if submitted:
            payload = {
                "email": email,
                "name": name,
                "birthday": birthday.isoformat(),
                "gender": gender,
                "height_cm": height_cm,
                "weight_kg": weight_kg,
                "body_fat_percent": body_fat
            }
            update_res = api("put", PROFILE_PATH, json=payload)
            if update_res.status_code == 200:
                st.success("Profile updated successfully.")
                st.rerun()
            elif (
                update_res.status_code == 403
                and isinstance(update_res.json().get("detail"), dict)
                and "step_up" in update_res.json()["detail"]
            ):
                action = update_res.json()["detail"]["step_up"]["action"]
                asked = api("post", "/api/stepup/request", json={"action": action})
                if asked.status_code == 200:
                    st.session_state["pending_update"] = {"action": action, "payload": payload, "method": asked.json().get("method")}
                    st.rerun()
                else:
                    st.error(f"Could not send the code: {asked.json().get('detail', 'Unknown error')}")
            else:
                st.error(f"Update failed: {update_res.json().get('detail', 'Unknown error')}")


    # Danger Zone: Delete Account
    st.markdown("---")
    st.subheader("Danger Zone")

    confirm = st.button("Delete My Account")
    if confirm:
        delete_res = api("delete", PROFILE_PATH)
        if delete_res.status_code == 200:
            end_session("Your account has been deleted.")
            st.rerun()

        else:
            st.error(f"Delete failed: {delete_res.json().get('detail', 'Unknown error')}")
