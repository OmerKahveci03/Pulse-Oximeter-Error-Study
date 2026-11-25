# Clinical variables for p04

Candidate variables to carry from the curated MIMIC-IV data into the blood gas study
cohort. Keys in **Evidence** refer to [papers.md](papers.md).

**Item IDs are hints from memory of MIMIC-IV.** Verify each one against `d_items` /
`d_labitems` before use. p04 already looks up SpO2 and SaO2 item IDs by label, and the
same approach should be used here.

**Timing:** see [Timing relative to the paired measurement](#timing-relative-to-the-paired-measurement)
below for how close each variable must be to the SpO2–SaO2 pair to count.

## Timing relative to the paired measurement

**Status: proposed, not yet applied.** The windows below are recorded as `window` in
[`config/study_variables.yml`](../config/study_variables.yml). p04 extracts every value for
cohort patients with no time filter, on purpose (audit first, clean later). These rules are
for the step that builds the analysis table from the pairs.

Hemoglobin is split into two variables: `hemoglobin_blood_gas`, from the same ABG specimen,
and `hemoglobin`, the hematology lab within 24 h. They're told apart by the `d_labitems`
category.

### Rules that apply to every variable
1. **Anchor on the ABG time** (the SaO2 `charttime`, i.e. when the specimen was drawn). The
   SpO2 is already matched to the ABG, so every covariate is timed against the ABG.
   *Basis:* `[Wong2021]` times SOFA "at the time of ABG measurement"; `[Matos2024]` times all
   covariates from the ABG.
2. **Look back only: use values strictly before the ABG (decided 2026-11-25).** A value
   recorded after the draw can reflect treatment changed in response to the result, the same
   reason SpO2 is taken before the ABG. A value charted in the same minute (e.g. a lab drawn
   with the ABG) was not yet known either, nor is a discharge diagnosis code (so the COVID-19
   flag is an Aim 1 covariate only). The SpO2 itself may share the ABG's minute. *Basis:* `[Matos2024]` uses the most recent value before the ABG;
   `[Wong2021]` takes baseline labs "before the ABG measurement". `[Sato2025]` says only
   "within N minutes of the SaO2 reading", with no direction.
3. **Take the most recent value in the window, and keep its time gap.** Saving the gap
   (minutes before the ABG) as a column lets any window be tightened later without
   re-extracting, the same as the pairing window. *Basis:* `[Matos2024]`'s per-covariate time-delta column.
4. **Same hospital stay** (`hadm_id`) as the ABG. A value from another admission is never
   used, whatever the window.
5. **Missing within the window means missing.** Don't fill in values in this step. Record
   coverage at each window, then decide imputation separately. `[Martins2024]` used
   normal-range midpoints; `[Wong2021]` flagged missing covariates with a binary indicator.

### Per-variable windows

**Confidence** says how strongly the window is supported:
- **Sourced:** taken from a paper whose methods we read in full.
- **Sourced (summary):** from a search summary only; confirm in the full text before citing.
- **Reasoned:** no paper found, so it's justified by what the variable is. Choose the final
  value from the pair-level coverage data.

| Variable(s) | Window, before the ABG | Evidence | Confidence |
|---|---|---|---|
| SpO2 (the pair) | Closest SpO2 ≤ 10 min, every pair (primary); ≤ 5 min, first pair per admission, and ≤ 30 min as sensitivity analyses | `[Sjoding2020]`, `[Valbuena2022]`, `[Fawzy2022]`, `[Sato2025]`: 10 min. `[Wong2021]` "closest Spo2 value recorded within the previous 5 minutes"; `[Matos2024]` [−5, 0] min | Sourced |
| pCO2, pO2, pH, blood gas hemoglobin, carboxyhemoglobin, methemoglobin | **Same ABG specimen** (`specimen_id`): no window needed | Measured on the same blood sample as the SaO2 | Reasoned (by definition) |
| Lactate | Same ABG specimen if available; otherwise most recent ≤ 4 h | `[Matos2024]`: volatile labs such as lactate ≤ 4 h before the SaO2 | Sourced (summary) |
| Heart rate, respiratory rate, mean arterial pressure | Most recent ≤ 10 min | `[Sato2025]`: "MBP, RR, and HR measurements were needed within 10 minutes of the SaO₂ reading" | Sourced (we add "before"; Sato doesn't state a direction) |
| Temperature | Most recent ≤ 3 h | `[Sato2025]`: "body temperature should be recorded within 3 hours of the SaO₂ measurement" | Sourced (direction added as above) |
| Creatinine, albumin, total bilirubin, hematology hemoglobin | Most recent ≤ 24 h | `[Matos2024]`: labs drawn daily (e.g. basic metabolic panel) use a 24 h window. `[Wong2021]` used "the last serum lactate and serum creatinine levels in a 7-day window before the ABG" (use as a wider sensitivity window) | Sourced (summary) |
| FiO2 | Most recent setting ≤ 4 h | No paper found. Settings stay in effect until changed, but a stale value may not reflect current support. `[Gottlieb2022]` studied oxygen delivery, not covariate timing | Reasoned |
| Vasopressors (any; each drug) | **Running at the ABG time**: `starttime ≤ ABG ≤ endtime` | `[Sato2025]` uses vasopressor yes/no but doesn't state timing. An infusion interval is either active at the draw or not | Reasoned |
| Invasive / non-invasive ventilation | **Interval active at the ABG time** | `[Sato2025]` uses invasive ventilation yes/no, timing not stated | Reasoned |
| Weight, height (BMI) | Latest value earlier in the same admission; the admission weight is recorded once | `[Sato2025]` uses BMI with no timing stated. Changes slowly | Reasoned |
| Age, sex, race | Fixed per patient (age from `anchor_age` at the ABG year) | — | — |
| SOFA (not yet extracted) | At the time of the ABG | `[Wong2021]`: "compared at the time of ABG measurement by ... organ failure scores (SOFA, RSOFA, CVSOFA)" | Sourced |

### Outcome windows (after the ABG; for secondary analyses)
| Outcome | Window | Evidence |
|---|---|---|
| Organ dysfunction | SOFA and CVSOFA 24 h after the ABG | `[Wong2021]`: "SOFA and CVSOFA scores measured 24 hours after the baseline ABG measurement" |
| Lab change (lactate, creatinine) | First value in a 7-day window starting 24 h after the ABG, compared with the last value in the 7 days before | `[Wong2021]` |
| In-hospital mortality | Rest of the admission (`hospital_expire_flag`) | `[Wong2021]` |

### Saturation range
**p05 drops any SpO2 or SaO2 outside 70–100%** (`SATURATION_RANGE`), recorded in
`cleaning_changes.csv`. Before this rule the p06 table had SaO2 1.1% and SpO2 2.0%.

*Basis (sourced):*
- `[Gottlieb2022]` (MIMIC-IV, ICU) removed blood-gas saturations < 70% or > 100% "to avoid
  aberrant values as well as likely venous blood gas values, which are not directly
  distinguished from arterial blood gas values under some laboratory codes".
- `[Valbuena2022]` removed SaO2 and SpO2 < 70% to reduce "mislabeling a venous blood gas as
  an arterial blood gas or data entry error".
- `[Matos2024]` (BOLD) keeps only saturations 70–100%.
- Oximeter accuracy is tested only over SaO2 70–100% (ISO 80601-2-61, adopted by FDA's 2013
  guidance), so SpO2 below 70% is outside the devices' validated range. The ISO standard
  still needs a saved reference.

*Cost:* genuine SaO2 values below 70% in very sick patients are dropped too. Report the
number dropped (from `cleaning_changes.csv`) as a limitation. `[Sato2025]`'s looser SaO2
floor (50%) and its cap on |SpO2 − SaO2| (20 points) are not used: neither has a stated
reason, and capping the error would cut off the outcome's tail.
See [papers.md](papers.md#saturation-ranges-applied-checked-2026-11-22).

### Plausible value ranges (p05 `VITAL_RANGES`; p06)
Values outside these are dropped in p05 (or set to missing in p06) and counted in
`cleaning_changes.csv`. Ranges come from a paper where one exists.

| Variable | Range | Evidence | Confidence |
|---|---|---|---|
| SpO2, SaO2 | 70–100% | `[Gottlieb2022]`, `[Valbuena2022]` (see Saturation range above) | Sourced |
| Heart rate | 30–140 bpm | `[Sato2025]`, Methods, Study samples | Sourced |
| Respiratory rate | 5–50 /min | `[Sato2025]` | Sourced |
| Mean arterial pressure | 50–180 mmHg | `[Sato2025]` | Sourced |
| Temperature | 32–42 °C | `[Sato2025]` | Sourced |
| BMI (p06) | 15–50 kg/m², else missing | `[Sato2025]` | Sourced |
| Age (p06) | Capped at 91 | MIMIC-IV documentation: ages over 89 are top-coded as 91 | Sourced (dataset) |
| FiO2, weight, height, labs, vasopressor rates | Wide limits that remove only impossible values (e.g. FiO2 21–100%) | No paper found | Reasoned; replace if a source turns up |

Sato2025 applied its ranges as cohort exclusions, so real extremes (e.g. HR > 140 in septic
shock) are lost along with artifacts. Report the number of values dropped as a limitation.

**Vital-sign window stays at Sato2025's 10 minutes**, although vitals are charted about hourly
and ~61% of pairs have no HR, RR or MAP that recent. Widening it would need a paper that uses
a longer window. Until then, handle the missingness at the modeling step (Sato2025 excluded
incomplete records; `[Martins2024]` imputed normal-range midpoints; `[Wong2021]` used missing
indicators).

### Still to decide, using pair-level coverage
- Final windows for the "Reasoned" rows, and whether the 24 h lab window loses too many pairs.
- Whether to require *all* Priority 1 covariates for a pair to enter a model, as
  `[Sato2025]` did (it excluded any record with missing data), or to keep pairs with missing values.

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
The variables, their source tables, labels and timing windows are defined in
[`config/study_variables.yml`](../config/study_variables.yml), the single source of
truth that p04 reads. This file explains *why*; the YAML says *what*. Change windows in
the YAML and keep this file's rationale in step.

Extracted by p04:
the Priority 1 and 2 variables except **SOFA** (needs a derived-score step) and **ventilator
mode** (only the `procedureevents` invasive and non-invasive ventilation intervals are
extracted). Priority 3 (dyshemoglobins, bilirubin) is extracted, and outcome tables
`patients`, `icustays` and `diagnoses_icd` are copied for cohort patients.

Each run records the exact item IDs behind every variable in
`blood_gas_study/metrics/variable_itemids.csv`, and how many cohort patients have each
variable in `variable_coverage.csv`.
