# Codes used in the FHIR export and recognised on import.
# Checked on 2026-12-05 against:
#   - HL7 FHIR R4 vital signs / BP profiles and the US Vitals guide
#     (hl7.org/fhir/R4/bp.html, hl7.org/fhir/us/vitals): 85354-9, 8480-6,
#     8462-4, 8867-4 (/min), 59408-5 (%), 8310-5 (Cel or [degF]), mm[Hg]
#   - loinc.org entries 88365-2 "Glucose [Mass/volume] in Blood --pre-meal"
#     and 87422-2 "Glucose [Mass/volume] in Blood --post meal" (both active)
# loinc.org refused automated page reads (HTTP 403), so those two were
# confirmed from its search listing titles only. Re-check against a current
# LOINC release before relying on this table for anything clinical.
from dataclasses import dataclass
from typing import Optional

LOINC = "http://loinc.org"
UCUM = "http://unitsofmeasure.org"
CATEGORY_SYSTEM = "http://terminology.hl7.org/CodeSystem/observation-category"


@dataclass(frozen=True)
class Measure:
    field: str  # column of VitalSign
    code: str  # LOINC
    display: str
    unit: str  # human readable
    ucum: str  # UCUM code
    category: str  # observation-category code
    # Extra LOINC codes accepted on import for the same measurement
    also: tuple = ()


BP_PANEL_CODE = "85354-9"
BP_PANEL_DISPLAY = "Blood pressure panel with all children optional"

SYSTOLIC = Measure("systolic_bp", "8480-6", "Systolic blood pressure",
                   "mmHg", "mm[Hg]", "vital-signs")
DIASTOLIC = Measure("diastolic_bp", "8462-4", "Diastolic blood pressure",
                    "mmHg", "mm[Hg]", "vital-signs")
HEART_RATE = Measure("heart_rate", "8867-4", "Heart rate",
                     "beats/minute", "/min", "vital-signs")
TEMPERATURE = Measure("temperature_celsius", "8310-5", "Body temperature",
                      "°C", "Cel", "vital-signs")
SPO2 = Measure("spo2", "59408-5",
               "Oxygen saturation in Arterial blood by Pulse oximetry",
               "%", "%", "vital-signs", also=("2708-6",))
PRE_GLUCOSE = Measure("pre_glucose", "88365-2",
                      "Glucose [Mass/volume] in Blood --pre-meal",
                      "mg/dL", "mg/dL", "laboratory")
POST_GLUCOSE = Measure("post_glucose", "87422-2",
                       "Glucose [Mass/volume] in Blood --post meal",
                       "mg/dL", "mg/dL", "laboratory")

# Measurements that are one Observation each (blood pressure is a panel)
SINGLE = [HEART_RATE, TEMPERATURE, SPO2, PRE_GLUCOSE, POST_GLUCOSE]
BY_CODE = {
    code: m
    for m in [SYSTOLIC, DIASTOLIC, *SINGLE]
    for code in (m.code, *m.also)
}

# UCUM spellings accepted on import, and how to reach the stored unit
HEART_RATE_UNITS = {"/min", "{beats}/min", "beats/min"}
CELSIUS = {"Cel", "degC"}
FAHRENHEIT = {"[degF]", "degF"}
MG_DL = {"mg/dL"}
MMOL_L = {"mmol/L"}
MMOL_PER_L_TO_MG_PER_DL = 18.016  # glucose


def convert(measure: Measure, value: float, unit: Optional[str]) -> Optional[float]:
    """The value in the unit HealthTally stores, or None if the unit is
    not understood (the observation is then ignored, never guessed)."""
    if measure in (SYSTOLIC, DIASTOLIC):
        return round(value) if unit == "mm[Hg]" else None
    if measure is HEART_RATE:
        return round(value) if unit in HEART_RATE_UNITS else None
    if measure is SPO2:
        return round(value) if unit == "%" else None
    if measure is TEMPERATURE:
        if unit in CELSIUS:
            return round(value, 1)
        if unit in FAHRENHEIT:
            return round((value - 32) * 5 / 9, 1)
        return None
    # glucose
    if unit in MG_DL:
        return round(value)
    if unit in MMOL_L:
        return round(value * MMOL_PER_L_TO_MG_PER_DL)
    return None
