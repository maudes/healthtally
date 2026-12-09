# Writes demo/demo-data.json: a profile and ~45 days of made-up records, in
# the HealthTally export format. Import it on the Settings page.
import json
import random
from datetime import date, timedelta
from pathlib import Path

from backend.schemas.exchange import ExportFile

random.seed(7)
today = date.today()
DAYS = 45
MEALS = [
    "Oatmeal, salad, grilled fish",
    "Eggs, rice, stir-fried vegetables",
    "Toast, vegetable soup, chicken breast",
    "Congee, tofu, greens",
    "Noodle soup, boiled egg, fruit",
]
NOTES = ["", "", "Slept well", "Short walk after dinner", "Felt tired in the afternoon", "Skipped breakfast"]
records = []
for i in range(DAYS, 0, -1):
    d = today - timedelta(days=i)
    if i in (12, 27):  # two days with no record at all
        continue
    weekend = d.weekday() >= 5
    drift = (DAYS - i) / DAYS  # blood pressure eases slowly over the period
    pre = random.randint(84, 106)
    vital = {
        "systolic_bp": round(132 - 10 * drift + random.gauss(0, 4)),
        "diastolic_bp": round(86 - 6 * drift + random.gauss(0, 3)),
        "pre_glucose": pre,
        "post_glucose": pre + random.randint(25, 55),
        "heart_rate": round(76 - 5 * drift + random.gauss(0, 4)),
        "temperature_celsius": round(random.uniform(36.2, 37.0), 1),
        "spo2": random.choice([96, 97, 97, 98, 98, 99]),
    }
    if i % 9 == 0:  # some days only a few readings
        vital["post_glucose"] = None
        vital["temperature_celsius"] = None
    records.append({
        "record_date": d.isoformat(),
        "vital_sign": vital,
        "daily_log": {
            "steps": random.randint(7000, 13000) if weekend else random.randint(3000, 9000),
            "medication": random.random() > 0.1,
            "meals_text": random.choice(MEALS),
            "appetite_level": random.randint(2, 5),
            "bowel_status": random.choice(["normal", "normal", "normal", "loose", "constipated"]),
            "mood_rate": random.randint(2, 5),
            "notes": random.choice(NOTES),
        },
    })

data = {
    "format": "healthtally-export",
    "version": 1,
    "profile": {"name": "Demo User", "birthday": "1990-05-17", "height_cm": 165.0,
                "weight_kg": 58.5, "body_fat_percent": 24.0, "gender": "Female"},
    "goal": {"goal_text": "Walk 8000 steps a day and keep blood pressure under 130/85."},
    "records": records,
}
ExportFile.model_validate(data)  # same check the importer runs
out = Path(__file__).with_name("demo-data.json")
out.write_text(json.dumps(data, indent=2), encoding="utf-8")
print(f"wrote {out} ({len(records)} days)")
