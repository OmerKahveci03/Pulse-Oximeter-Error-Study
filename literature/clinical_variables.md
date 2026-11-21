# Clinical variables for p04

Candidate variables to carry from the curated MIMIC-IV data into the blood gas study
cohort. Keys in **Evidence** refer to [papers.md](papers.md).

**Item IDs are hints from memory of MIMIC-IV.** Verify each one against `d_items` /
`d_labitems` before use. p04 already looks up SpO2 and SaO2 item IDs by label, and the
same approach should be used here.

**Timing:** following `[Matos2024]`, take each covariate's most recent value at or before
the ABG time, and keep a column for how long before the ABG it was recorded. That lets the
data quality step report how fresh each covariate is.

## Priority 1: core to both aims

| Variable | MIMIC-IV source | Evidence | Notes |
|---|---|---|---|
| SpO2 | `chartevents`, "O2 saturation pulseoxymetry" (220277) | all | Already extracted |
| SaO2 (arterial) | `labevents`, blood gas "Oxygen Saturation" (50817) on an arterial specimen | all | Already extracted. Device error = SpO2 − SaO2 |
| Race / ethnicity | `admissions.race` | Sjoding2020, Wong2021, Valbuena2022, Fawzy2022, Gottlieb2022 | Already extracted via `encounters`. Self-reported race stands in for skin tone; see FDA2025 for the limitation |
| Age | `patients.anchor_age`, `anchor_year` | Martins2024, Sato2025 | Needs the `patients` table (not extracted yet) |
| Sex | `patients.gender` | Martins2024, Sato2025 | Needs `patients` |
| Lactate | `labevents`, "Lactate" (50813) | Martins2024; ECMO and sepsis studies | In your proposal. Evidence is mixed on bias, more consistent on precision |
| Temperature | `chartevents`, Temperature °F (223761) / °C (223762) | Two-centre study; Martins2024 | In your proposal. **Units need harmonizing** (°F vs °C) |
| Hemoglobin | `labevents` (51222, or blood gas 50811) | Mettler2024, Martins2024 | Lower hemoglobin was linked to occult hypoxemia |
| Respiratory rate | `chartevents` (220210) | Mettler2024, Martins2024 | |
| PaCO2 | `labevents`, blood gas pCO2 (50818) | Mettler2024 | Comes from the same ABG specimen as SaO2 |
| Creatinine | `labevents` (50912) | Mettler2024, Martins2024 | |
| Vasopressor use | `inputevents`: norepinephrine (221906), epinephrine (221289), phenylephrine (221749), vasopressin (222315), dopamine (221662) | Sato2025; ECMO studies | Running at the ABG time (yes/no), or dose. Needs `inputevents` |

## Priority 2: strengthen adjustment and the prediction model

| Variable | MIMIC-IV source | Evidence | Notes |
|---|---|---|---|
| Heart rate | `chartevents` (220045) | Martins2024, Sato2025 | |
| Blood pressure / MAP | `chartevents`: arterial MAP (220052), non-invasive MAP (220181) | Martins2024, Sato2025 | A proxy for perfusion |
| FiO2 / supplemental oxygen | `chartevents`, Inspired O2 Fraction (223835) | Gottlieb2022; COVID ICU study | Also lets you compute PaO2/FiO2 |
| PaO2 | `labevents`, blood gas pO2 (50821) | COVID ICU study (via PaO2/FiO2) | Same ABG specimen |
| pH | `labevents`, blood gas pH (50820) | Sepsis ED study (acidosis) | Same ABG specimen |
| Mechanical ventilation | `chartevents` ventilator settings, or `procedureevents` | Sato2025; COVID ICU study | Define the ventilation status at the ABG time |
| SOFA score | Derived from several tables (MIMIC-code concepts) | Wong2021, Martins2024 | Larger task; the respiratory and cardiovascular parts alone may be enough |
| Albumin | `labevents` (50862) | Martins2024 | |
| BMI | `chartevents`: weight (226512), height (226730), or `omr` | Sato2025 | Height and weight are often missing |

## Priority 3: known physical sources of error (check how much data exists)

| Variable | MIMIC-IV source | Evidence | Notes |
|---|---|---|---|
| Carboxyhemoglobin | `labevents`, blood gas (50805) | Narrative reviews (dyshemoglobins) | Rarely measured, but a high value makes SpO2 read falsely high |
| Methemoglobin | `labevents`, blood gas (50814) | Narrative reviews | Same issue |
| Total bilirubin | `labevents` (50885) | Narrative reviews | Evidence says little effect; include only for completeness |

## Outcomes and context (for the write-up, not as predictors)

| Variable | MIMIC-IV source | Evidence |
|---|---|---|
| In-hospital mortality | `admissions.hospital_expire_flag` | Wong2021 |
| ICU stay and care unit | `icustays` | — (useful as a grouping level for the mixed models) |
| Comorbidities | `diagnoses_icd` | Martins2024, Mettler2024 |

## Not available in MIMIC-IV (state as limitations)
Skin tone (Monk scale), oximeter model and sensor site, perfusion index, nail polish,
motion artifact. The FDA2025 guidance and the two-centre study treat several of these as
important.

## Status in p04
Extracted by p04 (`PATIENT_TABLES` and `EVENT_TABLES` in `src/p04_extract_study_cohort.py`):
the Priority 1 and 2 variables except **SOFA** (needs a derived-score step) and **ventilator
mode** (only the `procedureevents` invasive and non-invasive ventilation intervals are
extracted). Priority 3 (dyshemoglobins, bilirubin) is extracted, and outcome tables
`patients`, `icustays` and `diagnoses_icd` are copied for cohort patients.

Each run records the exact item IDs behind every variable in
`blood_gas_study/metrics/variable_itemids.csv`, and how many cohort patients have each
variable in `variable_coverage.csv`.
