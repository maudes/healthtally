# Plain-language ranges for the values the app records. These are general
# reference ranges for orientation, not medical advice.

# kind -> (low below, high above, unit)
RANGES = {
    "systolic_bp": (90, 140, "mmHg"),
    "diastolic_bp": (60, 90, "mmHg"),
    "pre_glucose": (60, 110, "mg/dL"),
    "post_glucose": (60, 150, "mg/dL"),
    "heart_rate": (50, 100, "bpm"),
    "spo2": (92, None, "%"),
    "temperature_celsius": (35.5, 37.5, "°C"),
}

LABELS = {
    "systolic_bp": "Systolic BP",
    "diastolic_bp": "Diastolic BP",
    "pre_glucose": "Glucose before meal",
    "post_glucose": "Glucose after meal",
    "heart_rate": "Heart rate",
    "spo2": "SpO2",
    "temperature_celsius": "Temperature",
}


def status(kind, value):
    """'low', 'high' or 'normal'; None when there is no value."""
    if value is None:
        return None
    low, high, _ = RANGES[kind]
    if low is not None and value < low:
        return "low"
    if high is not None and value > high:
        return "high"
    return "normal"


def badge(kind, value):
    """A small colored word for a value, in Streamlit markdown."""
    state = status(kind, value)
    return {
        None: ":gray[no data]",
        "normal": ":green[normal]",
        "low": ":orange[low]",
        "high": ":red[high]",
    }[state]
