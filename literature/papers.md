# Papers

Found by web search on 2026-11-21. **Verified** says what was actually read: "abstract"
means the abstract or secondary summaries only. Check the full text before quoting
numbers in the report.

## Definitions and pairing windows at a glance

| Key | Data | Hidden / occult hypoxemia definition |
|---|---|---|
| Sjoding2020 | U. Michigan + multicenter ICU | SaO2 < 88% with SpO2 92–96% |
| Wong2021 | eICU, MIMIC-III, MIMIC-IV, Emory, Grady | SpO2 ≥ 88% with SaO2 < 88% (**same as this project**) |
| Valbuena2022 | Veterans Health Administration, general wards | SaO2 < 88% with SpO2 ≥ 92% |
| Fawzy2022 | Johns Hopkins, COVID-19 | Studied overestimation and treatment delay |
| Gottlieb2022 | MIMIC-IV | Studied SpO2 − SaO2 discrepancy and oxygen delivery |
| Matos2024 (BOLD) | eICU, MIMIC-III, MIMIC-IV; saturations 70–100% only | Dataset, no single definition |
| Mettler2024 | eICU (discovery), MIMIC-IV (validation) | SaO2 70–89% with SpO2 92–98% (controls: SaO2 ≥ 90%) |
| Sato2025 | eICU (development), MIMIC-IV (validation) | Predicted SpO2 overestimating SaO2 by ≥ 3% |

## Saturation ranges applied (checked 2026-11-22)

Read from each paper's Methods. BOLD (Nature, login wall) and Mettler2024 (medRxiv, 403)
could not be read in full.

| Key | Range applied | Reason given | Section |
|---|---|---|---|
| Gottlieb2022 (MIMIC-IV, ICU) | Blood-gas saturation removed if < 70% or > 100%; no SpO2 range | "To avoid aberrant values as well as likely venous blood gas values, which are not directly distinguished from arterial blood gas values under some laboratory codes" | Methods, Hemoglobin Oxygen Saturation |
| Valbuena2022 (VA, general wards) | SaO2 and SpO2 < 70% removed; SaO2 "temperature corrected or calculated" removed | "to reduce the possibility of mislabeling a venous blood gas as an arterial blood gas or data entry error"; such values "seemed unlikely to be accurate in patients who were not critically ill" | Methods, Primary outcome |
| Matos2024 (BOLD) | SpO2 and SaO2 70–100% | Not read (summary only) | — |
| Sato2025 (eICU, MIMIC-IV) | SpO2 80–100%, SaO2 50–100%, and \|SpO2 − SaO2\| ≤ 20 points; 4,789 "outliers" excluded, undefined | None given | Methods, Study samples |
| Sjoding2020 | No range; ABGs restricted to co-oximetry (those reporting carboxy- and methemoglobin) | Ensures SaO2 was measured, not calculated | Letter text |
| Fawzy2022 | No range filter; SpO2 88–96% only as a sensitivity analysis | — | Results |
| Device validation (ISO 80601-2-61:2011, adopted by FDA 2013 guidance) | Accuracy (ARMS ≤ 4% ISO, ≤ 3% FDA) is tested over SaO2 70–100% | Range of the accuracy claim | FDA 510(k) guidance; ISO standard not yet saved |

## How pairs were matched (checked 2026-11-21)

Most full texts sit behind bot checks, so "not found" means not visible in what could be
read, not necessarily absent from the paper.

| Key | Window | Direction | Anchor / which pairs kept | Source of this detail |
|---|---|---|---|---|
| Wong2021 | 5 min | **SpO2 before the ABG**: "Each ABG-measured Sao2 was matched with the closest Spo2 value recorded within the previous 5 minutes" | ABG; first ABG per hospital encounter only | Full methods (jamanetwork.com) |
| Matos2024 (BOLD) | 5 min, written [−5, 0]; extended version [−90, 0] | **SpO2 before the ABG** | First pair per hospitalization | Search summary of the Nature paper and PhysioNet page |
| Sjoding2020 | 10 min | "within 10 minutes of each other"; details are in the supplementary appendix (not read) | ABGs with co-oximetry only | Letter text |
| Valbuena2022 | 10 min; checked again at 5 and 2 min | "within 10 minutes of each other" | Not found | Abstract and summaries |
| Fawzy2022 | 10 min | "concurrent (within 10 minutes)" | Not found | Abstract |
| Sato2025 | 10 min | "within 10 minutes of each other", no direction | Not stated | Full methods (journals.plos.org) |
| Mettler2024 | Not found | Not found | Earliest pair per patient | Abstract |
| Gottlieb2022 | Not found | Not found | Not found | Abstract |

---

## Core: pulse oximetry bias and hidden hypoxemia

### [Sjoding2020] Racial Bias in Pulse Oximetry Measurement
- **Citation:** Sjoding MW, Dickson RP, Iwashyna TJ, Gay SE, Valley TS. *N Engl J Med*
  2020;383(25):2477–2478.
- **Link:** https://pmc.ncbi.nlm.nih.gov/articles/PMC7808260/
- **Data:** University of Michigan inpatients on supplemental oxygen (2020), plus a
  multicenter ICU cohort from 178 hospitals (2014–2015).
- **Findings:** Black patients had roughly three times the rate of occult hypoxemia of
  White patients. Summaries give different exact percentages, so take them from the letter itself.
- **Implications for this project:** This is the paper that started the field and
  motivates the research question. Its narrower SpO2 range (92–96%) is a good
  sensitivity-analysis definition.
- **Verified:** abstract and secondary summaries.

### [Wong2021] Discrepancies Between Pulse Oximetry and Arterial Oxygen Saturation by Race and Ethnicity, and Association With Organ Dysfunction and Mortality
- **Citation:** Wong AI, et al. *JAMA Netw Open* 2021;4(11):e2131674.
  doi:10.1001/jamanetworkopen.2021.31674
- **Link:** https://doi.org/10.1001/jamanetworkopen.2021.31674
- **Data:** 87,971 patients from 5 databases, including MIMIC-III and MIMIC-IV. Each
  patient contributed their first ABG with an SpO2 ≥ 88% within 5 minutes before it.
- **Findings:** For a given SpO2, SaO2 varied more among Black patients, followed by
  Hispanic, Asian and White patients. Hidden hypoxemia occurred in every group: Black 6.8%,
  Hispanic 6.0%, Asian 4.8%, White 4.9%. It was associated with higher SOFA scores and
  higher in-hospital mortality.
- **Implications for this project:** This is the closest template. It uses MIMIC-IV, the
  **same hidden hypoxemia definition**, and a 5-minute window with SpO2 taken *before* the
  ABG. It also supports SOFA and mortality as variables.
- **Verified:** abstract.

### [Valbuena2022] Racial bias and reproducibility in pulse oximetry among medical and surgical inpatients in general care in the Veterans Health Administration 2013–19
- **Citation:** Valbuena VSM, et al. *BMJ* 2022;378:e069775.
- **Link:** https://pmc.ncbi.nlm.nih.gov/articles/PMC9254870/
- **Data:** VA general-care (non-ICU) inpatients, 2013–2019.
- **Findings:** Occult hypoxemia occurred in 15.6% of White, 19.6% of Black and 16.2% of
  Hispanic veterans. A normal ABG predicted later normal readings for White patients but
  not for Black patients, which suggests more device noise in addition to bias.
- **Implications for this project:** Supports race as a variable, and supports modeling
  variance as well as the mean. A mixed-effects model with patient random effects captures
  how the error varies within a patient.
- **Verified:** abstract and secondary summaries.

### [Fawzy2022] Racial and Ethnic Discrepancy in Pulse Oximetry and Delayed Identification of Treatment Eligibility Among Patients With COVID-19
- **Citation:** Fawzy A, et al. *JAMA Intern Med* 2022;182(7):730–738.
- **Link:** https://pmc.ncbi.nlm.nih.gov/articles/PMC9257583/
- **Data:** 7,126 COVID-19 patients at Johns Hopkins hospitals; 1,216 had SpO2 and an
  ABG within 10 minutes of each other.
- **Findings:** Compared with White patients, pulse oximetry overestimated saturation by
  a further 1.2% in Black patients, 1.1% in non-Black Hispanic patients and 1.7% in Asian
  patients. This delayed recognition of treatment eligibility.
- **Implications for this project:** Gives clinical consequences of the error, which is
  useful in the significance section. Note it is a non-ICU, COVID-only population.
- **Verified:** abstract and press summaries.

### [Gottlieb2022] Assessment of Racial and Ethnic Differences in Oxygen Supplementation Among Patients in the ICU
- **Citation:** Gottlieb ER, Ziegler J, Morley K, Rush B, Celi LA. *JAMA Intern Med*
  2022. doi:10.1001/jamainternmed.2022.2587
- **Link:** https://pmc.ncbi.nlm.nih.gov/articles/PMC9274443/
- **Data:** MIMIC-IV, 3,069 ICU patients (2008–2019).
- **Findings:** For a given SaO2, SpO2 read higher in Asian, Black and Hispanic patients
  than in White patients, and those patients received less supplemental oxygen. After
  controlling for the SpO2 − SaO2 gap, race was no longer associated with oxygen delivery.
- **Implications for this project:** A direct MIMIC-IV precedent. Supports supplemental
  oxygen (FiO2 / oxygen delivery) as a variable and as an outcome of device error.
- **Verified:** abstract and press summaries.

---

## Datasets and cohort construction

### [Matos2024] BOLD: Blood-gas and Oximetry Linked Dataset
- **Citation:** Matos J, et al. *Sci Data* 2024;11:535. doi:10.1038/s41597-024-03225-z
- **Links:** https://pmc.ncbi.nlm.nih.gov/articles/PMC11126612/ ·
  PhysioNet (credentialed): https://physionet.org/content/blood-gas-oximetry/
- **Data:** 49,099 SpO2–SaO2 pairs within 5 minutes, saturations 70–100% only. 4,921 pairs
  come from MIMIC-IV. Covariates are taken from the time of the ABG, with a time-delta
  column for how old each value is.
- **Implications for this project:**
  - Gives an established, citable cohort definition: a 5-minute window and a 70–100%
    plausibility range. This is useful when you document the cleaning rules after the
    data quality check.
  - Taking covariates at the ABG time and recording their age is a good pattern for p04.
  - BOLD's MIMIC-IV pair count is a sanity check for the size of our cohort.
  - Its public codebase can be compared against our pairing logic.
- **Verified:** abstract and PhysioNet page.

### [Martins2024] Evaluating the Impact of Pulse Oximetry Bias in Machine Learning under Counterfactual Thinking
- **Citation:** Martins I, et al. arXiv:2408.04396 (2024). Preprint, not peer reviewed.
- **Link:** https://arxiv.org/html/2408.04396v1
- **Data:** BOLD.
- **Variables used:** age, sex, comorbidities, blood pressure, heart rate, respiratory rate,
  temperature, albumin, lactate, creatinine, hemoglobin, and SOFA (overall, respiratory and
  cardiovascular). Missing vitals and labs were imputed as the midpoint of the normal range.
- **Implications for this project:** Gives a ready-made, citable feature set built on the
  same kind of data, and shows how pulse oximetry bias carries over into ML models.
- **Verified:** search snippets only.

---

## Clinical factors behind the error

### [Mettler2024] Clinical factors associated with racial differences in the prevalence of occult hypoxemia: a retrospective case-control study
- **Citation:** Mettler SK, et al. medRxiv 2024.03.28.24305036. Preprint, not peer reviewed.
- **Link:** https://www.medrxiv.org/content/10.1101/2024.03.28.24305036v1
- **Data:** 57,879 pairs; eICU for discovery and MIMIC-IV for validation.
- **Findings:** Higher respiratory rate, PaCO2 and creatinine, and lower hemoglobin, were
  associated with higher odds of occult hypoxemia. Routine clinical markers explained 9.2%
  (eICU) and 44.4% (MIMIC-IV) of the racial effect.
- **Implications for this project:** The strongest evidence for which labs and vitals to
  pull. It also argues for adjusting for clinical factors before attributing the error to race.
- **Verified:** abstract.

### Smaller studies of individual factors (collected from one search; read before citing)
These came up together in a single search. They are mostly small, single-centre studies,
and their findings conflict:
Keys used in `config/study_variables.yml`: `[TwoCentre]`, `[SepsisED]`, `[CovidICU]`,
`[PerfusionIndex]`, `[Reviews]`, `[ECMO]`.

- `[TwoCentre]` Two-centre observational study: temperature, oximeter model and skin colour predicted
  bias. https://ourarchive.otago.ac.nz/esploro/outputs/journalArticle/A-two-centre-observational-study-of/9926515256801891
- `[SepsisED]` Sepsis/septic shock in the ED: acidosis, hyperlactatemia, anemia and vasoactive drugs did
  not change accuracy (bias) but worsened precision (spread).
  https://www.ncbi.nlm.nih.gov/pmc/articles/PMC2876142/
- `[CovidICU]` COVID-19 ICU: the PaO2/FiO2 ratio and mechanical ventilation were associated with the
  size of the SpO2 − SaO2 gap. https://link.springer.com/article/10.1007/s10877-022-00959-2
- `[PerfusionIndex]` ICU perfusion index: a higher perfusion index only marginally improved agreement.
  https://link.springer.com/article/10.1007/s10877-019-00371-3
- `[Reviews]` Narrative review of factors: dyshemoglobins, anemia, bilirubin, and bias that grows at low
  SaO2. https://pmc.ncbi.nlm.nih.gov/articles/PMC4504215/ ·
  https://ccforum.biomedcentral.com/articles/10.1186/s13054-015-0984-8
- `[ECMO]` ECMO cohorts: higher vasopressor doses widened the SpO2–SaO2 gap.
  https://pmc.ncbi.nlm.nih.gov/articles/PMC10959762/

**Implication for this project:** "Accuracy (mean bias) vs precision (variance)" is a
recurring distinction. Aim 1 can report both: fixed effects for bias, and the residual or
random-effect variance for precision.

---

## Prediction models

### [Sato2025] Development and validation of a bedside-available machine learning model to predict discrepancies between SaO2 and SpO2
- **Citation:** Sato et al. *PLOS ONE* 2025. doi:10.1371/journal.pone.0334350
- **Link:** https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0334350
- **Data:** Developed on eICU and validated on MIMIC-IV (v2.2).
- **Outcome:** SpO2 overestimating SaO2 by 3% or more.
- **Features:** age, sex, BMI, race, vital signs, ventilator use and vasopressor use.
- **Findings:** XGBoost was the best of three ML models (AUROC 0.73, calibration slope 0.90).
  Summaries disagree on how it did in MIMIC-IV: one reports an AUROC of 0.56, another says
  performance was stable under a temporal split. Check the full text.
- **Implications for this project:** The closest analogue to Aim 2. It supports gradient
  boosting, and it is a warning to report calibration and external or temporal validation
  rather than AUROC alone.
- **Verified:** abstract.

### [SaO2Prediction2025] AI-Driven SaO2 prediction from pulse oximetry and electronic health records
- **Citation:** *BioData Mining* 2025. doi:10.1186/s13040-025-00511-3. Authors not yet recorded.
- **Link:** https://link.springer.com/article/10.1186/s13040-025-00511-3
- **Data:** BOLD (eICU, MIMIC-III and MIMIC-IV pooled; n = 49,093).
- **Approach:** Linear regression, random forest and XGBoost **regress SaO2**, and hidden
  hypoxemia (SaO2 < 88% with SpO2 > 88%) is then derived from the prediction. SHAP was used
  for feature importance.
- **Findings:** Black race, and the Midwest and Northeast US regions (from the eICU sites),
  were associated with hidden hypoxemia.
- **Implications for this project:** Offers an alternative framing for Aim 2: predict SaO2
  (or the error) and threshold it, rather than classifying directly. Also supports SHAP for
  interpreting the models.
- **Verified:** search snippets only.

---

## Methods references

### [BlandAltman2007] Agreement between methods of measurement with multiple observations per individual
- **Citation:** Bland JM, Altman DG. *J Biopharm Stat* 2007;17(4):571–582.
- **Link:** https://www-users.york.ac.uk/~mb55/meas/bland2007.pdf
- **Implications for this project:** Each patient contributes many pairs, so the pairs are
  not independent. This is the standard reference for Bland–Altman analysis with repeated
  measures, and it is the methodological justification for the mixed-effects model in Aim 1.

### [FDA2025] Pulse Oximeters for Medical Purposes: draft guidance
- **Citation:** U.S. FDA, draft guidance, January 7, 2025 (docket FDA-2023-N-4976).
- **Link:** https://www.fda.gov/regulatory-information/search-fda-guidance-documents/pulse-oximeters-medical-purposes-non-clinical-and-clinical-performance-testing-labeling-and
- **Implications for this project:** Regulatory context for the significance section. FDA
  acknowledges accuracy differences by skin pigmentation and recommends the Monk Skin Tone
  scale. MIMIC has no skin tone, so race is a proxy, which is a limitation to state.
  Check whether the guidance has been finalized.
- **Verified:** FDA press release and summaries.

---

## Covariate timing details (checked 2026-11-21)

Collected for [clinical_variables.md](clinical_variables.md#timing-relative-to-the-paired-measurement).

- **Wong2021** (full methods read):
  - Baseline: SOFA, respiratory SOFA and cardiovascular SOFA "at the time of ABG measurement".
  - Baseline labs: "the last serum lactate and serum creatinine levels in a 7-day window
    before the ABG measurement".
  - Outcomes: SOFA and CVSOFA "measured 24 hours after the baseline ABG measurement"; lab
    outcomes from "the first value in a 7-day window starting 24 hours after the ABG".
  - Missing covariates: "flagged with a separate binary variable".
  - Timing for vitals, vasopressors, ventilation and FiO2: not stated in the main text
    (eAppendix 1 not read).
- **Sato2025** (full methods read):
  - "MBP, RR, and HR measurements were needed within 10 minutes of the SaO₂ reading, and
    body temperature should be recorded within 3 hours of the SaO₂ measurement". No direction stated.
  - Invasive ventilation, vasopressor use and BMI are yes/no or single values with no timing stated.
  - How several values in a window were handled: not stated.
  - "Any records with missing data were excluded."
- **Matos2024 (BOLD)** (search summaries of the Nature paper, PhysioNet page and medRxiv
  preprint; full text not read):
  - Each covariate is the latest value before the ABG, with a time-delta column.
  - Volatile labs such as lactate: at most 4 h before the SaO2.
  - Labs drawn daily (e.g. a basic metabolic panel): 24 h.
  - The authors chose 5 minutes for the SpO2 window because error rose sharply for some
    demographic groups at 60 minutes or more.
  - Confirm against the paper's Table 1 before citing.
- **Mettler2024** (abstract and search summaries):
  - Covariates: age, gender, race, BMI, heart rate, respiratory rate, systolic BP, temperature,
    PaCO2, arterial pH, hemoglobin, MCV, WBC, platelets, Na, K, creatinine, glucose.
  - Covariates were chosen partly for missing less than 30% of the time.
  - Timing window: not found.

## To find next
- Full texts of Wong2021, Mettler2024 and Sato2025: exact feature lists and cleaning rules.
- Whether BOLD includes vasopressors, and how it times them.
- Papers using GEE or mixed models specifically on SpO2 − SaO2 error.
- Work on pairing direction (SpO2 before vs after the ABG) and window-size sensitivity.
