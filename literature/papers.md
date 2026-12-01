# Papers

Found by web search on 2026-11-21; details checked again on 2026-11-22 and 2026-11-27.
**Verified** says what was actually read: "abstract" means the abstract or secondary
summaries only. Check the full text before quoting numbers that are not marked as read.

## Definitions and pairing windows at a glance

| Key | Data | Hidden / occult hypoxemia definition |
|---|---|---|
| Sjoding2020 | U. Michigan + multicenter ICU | SaO2 < 88% with SpO2 92–96% |
| Wong2021 | eICU, MIMIC-III, MIMIC-IV, Emory, Grady | SpO2 ≥ 88% with SaO2 < 88% (**same as this project**) |
| Valbuena2022 | Veterans Health Administration, general wards | SaO2 < 88% with SpO2 ≥ 92% |
| Fawzy2022 | Johns Hopkins, COVID-19 | Studied overestimation and treatment delay |
| Parr2024 | Meta-analysis, 15 studies, 207,464 inpatients | SaO2 ≤ 88% with SpO2 > 88% at minimum |
| Gottlieb2022 | MIMIC-IV | Studied SpO2 − SaO2 discrepancy and oxygen delivery |
| Matos2024 (BOLD) | eICU, MIMIC-III, MIMIC-IV; saturations 70–100% only | Dataset, no single definition |
| Mettler2024 | eICU (discovery), MIMIC-IV (validation) | SaO2 70–89% with SpO2 92–98% (controls: SaO2 ≥ 90%) |
| Sato2025 | eICU (development), MIMIC-IV (validation) | Predicted SpO2 overestimating SaO2 by ≥ 3% |

## Saturation ranges applied (checked 2026-11-22)

Read from each paper's Methods. BOLD was read on PubMed Central (2026-11-27); Mettler2024
(medRxiv, 403) could not be read in full.

| Key | Range applied | Reason given | Section |
|---|---|---|---|
| Gottlieb2022 (MIMIC-IV, ICU) | Blood-gas saturation removed if < 70% or > 100%; no SpO2 range | "To avoid aberrant values as well as likely venous blood gas values, which are not directly distinguished from arterial blood gas values under some laboratory codes" | Methods, Hemoglobin Oxygen Saturation |
| Valbuena2022 (VA, general wards) | SaO2 and SpO2 < 70% removed; SaO2 "temperature corrected or calculated" removed | "to reduce the possibility of mislabeling a venous blood gas as an arterial blood gas or data entry error"; such values "seemed unlikely to be accurate in patients who were not critically ill" | Methods, Primary outcome |
| Matos2024 (BOLD) | SpO2 and SaO2 70–100%: "A range of 70–100% is set" | Not stated in the parts read | Methods (PMC) |
| Sato2025 (eICU, MIMIC-IV) | SpO2 80–100%, SaO2 50–100%, and \|SpO2 − SaO2\| ≤ 20 points; 4,789 "outliers" excluded, undefined | None given | Methods, Study samples |
| Sjoding2020 | No range; ABGs restricted to co-oximetry (those reporting carboxy- and methemoglobin) | Ensures SaO2 was measured, not calculated | Letter text |
| Fawzy2022 | No range filter; SpO2 88–96% only as a sensitivity analysis | — | Results |
| Device validation (`[ISO80601]`, adopted by the FDA 2013 guidance) | Accuracy (ARMS ≤ 4% ISO, ≤ 3% FDA) is tested over SaO2 70–100% | Range of the accuracy claim | See `[ISO80601]` below |

## How pairs were matched (checked 2026-11-21)

Most full texts sit behind bot checks, so "not found" means not visible in what could be
read, not necessarily absent from the paper.

| Key | Window | Direction | Anchor / which pairs kept | Source of this detail |
|---|---|---|---|---|
| Wong2021 | 5 min | **SpO2 before the ABG**: "Each ABG-measured Sao2 was matched with the closest Spo2 value recorded within the previous 5 minutes" | ABG; first ABG per hospital encounter only | Full methods (jamanetwork.com) |
| Matos2024 (BOLD) | 5 min, written [−5, 0]; extended version [−90, 0] | **SpO2 before the ABG**: "We require each pulse oximetry reading (SpO2) to precede the ABG measurement (SaO2)" | First pair per hospitalization | Full text (PMC) |
| Sjoding2020 | 10 min | "within 10 minutes of each other"; details are in the supplementary appendix (not read) | ABGs with co-oximetry only | Letter text |
| Valbuena2022 | 10 min; checked again at 5 and 2 min | "All pairs of SpO2 and SaO2 values that were measured within 10 minutes" | Every pair | Methods |
| Fawzy2022 | 10 min | Either side: "an SpO2 measured within 10 minutes before or after the corresponding SaO2"; the closest one if several | Every SaO2 with a match | Methods |
| Sato2025 | 10 min | "within 10 minutes of each other", no direction | Not stated | Full methods (journals.plos.org) |
| Mettler2024 | Not found | Not found | Earliest pair per patient | Abstract |
| Gottlieb2022 | Not found | Not found | Not found | Abstract |

---

## Core: pulse oximetry bias and hidden hypoxemia

### [Sjoding2020] Racial Bias in Pulse Oximetry Measurement
- **Citation:** Sjoding MW, Dickson RP, Iwashyna TJ, Gay SE, Valley TS. *N Engl J Med*
  2020;383(25):2477–2478.
- **Link:** https://pmc.ncbi.nlm.nih.gov/articles/PMC7808260/
- **Data:**
  - University of Michigan adult inpatients on supplemental oxygen (January–July 2020):
    10,789 paired measures from 1,333 White and 276 Black patients.
  - Multicenter ICU cohort, 178 hospitals (2014–2015; eICU): 37,308 pairs from 7,342 White
    and 1,050 Black patients.
  - Pairs within 10 minutes; ABGs with co-oximetry only.
- **Findings** (occult hypoxemia per measurement, SaO2 < 88% with SpO2 92–96%, unadjusted):
  - Michigan: Black 88/749 = 11.7% (95% CI 8.5–16.0) vs White 99/2,778 = 3.6% (2.7–4.7).
    Adjusted for age, sex and cardiovascular SOFA: 11.4% (7.6–15.2) vs 3.6% (2.5–4.6).
  - Multicenter: Black 160/939 = 17.0% (12.2–23.3) vs White 546/8,795 = 6.2% (5.4–7.1).
  - Headline: "Black patients had nearly three times the frequency of occult hypoxemia that
    was not detected by pulse oximetry as White patients."
  - The letter itself says the clinical significance "is unknown", but reliance on oximetry
    "to triage patients and adjust supplemental oxygen levels may place Black patients at
    increased risk for hypoxemia".
- **Implications for this project:** This is the paper that started the field and
  motivates the research question. Its narrower SpO2 range (92–96%) is a good
  sensitivity-analysis definition. Its rates are per measurement within SpO2 92–96%, so
  they are higher than rates over all readings ≥ 88% (ours, Wong2021).
- **Verified:** full letter text, author manuscript on PMC (2026-11-28). The article has a
  correction (N Engl J Med 2021;385(26):2496) that was not read; check it before quoting.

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
- **Verified:** Methods (pairing and covariate timing, quoted below); findings from the abstract.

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
- **Verified:** Methods (pairing window, saturation exclusions; quoted in the tables above);
  findings from the abstract.

### [Fawzy2022] Racial and Ethnic Discrepancy in Pulse Oximetry and Delayed Identification of Treatment Eligibility Among Patients With COVID-19
- **Citation:** Fawzy A, et al. *JAMA Intern Med* 2022;182(7):730–738.
- **Link:** https://pmc.ncbi.nlm.nih.gov/articles/PMC9257583/
- **Data:** 7,126 COVID-19 patients at Johns Hopkins hospitals; 1,216 had SpO2 and an
  ABG within 10 minutes of each other.
- **Findings:** Compared with White patients, pulse oximetry overestimated saturation by
  a further 1.2% in Black patients, 1.1% in non-Black Hispanic patients and 1.7% in Asian
  patients. This delayed recognition of treatment eligibility.
- **Implications for this project:** Gives clinical consequences of the error, which is
  useful in the significance section. Note it is a non-ICU, COVID-only population. It also
  supports this project's COVID-19 finding (COVID admissions hold ~28% of the cases).
- **Verified:** Methods (pairing, occult hypoxemia definition, no saturation filter);
  findings from the abstract.

### [Parr2024] Racial and Ethnic Disparities in Occult Hypoxemia Prevalence and Clinical Outcomes Among Hospitalized Patients: A Systematic Review and Meta-analysis
- **Citation:** Parr NJ, Beech EH, Young S, Valley TS. *J Gen Intern Med*
  2024;39(13):2543–2553. doi:10.1007/s11606-024-08852-1. PMID 39020232.
- **Link:** https://pmc.ncbi.nlm.nih.gov/articles/PMC11436614/
- **Data:** 15 studies, 732,505 paired measurements from 207,464 hospitalized patients.
  Occult hypoxemia at minimum SaO2 ≤ 88% with SpO2 > 88%, pairs within ±10 minutes.
- **Findings** (random-effects pooled prevalence, Results and Table 2):
  - Patients with at least one occult hypoxemia reading: Black 9.5% (95% CI 4.7–18.3),
    Asian/Latinx/Indigenous/multiracial/other 8.9% (4.0–18.4), White 6.4% (3.3–11.8).
  - Per measurement: Black 6.0% (3.9–9.3), other groups 3.4% (1.4–8.1), White 2.5% (1.5–4.3).
  - Prevalence ratio vs White: Black 1.67 (1.47–1.90); other groups 1.39 (1.19–1.64).
  - Clinical outcomes were described, not pooled; evidence on outcome disparities was judged
    "insufficient to make firm conclusions". Studies it reports: occult hypoxemia and
    mortality, adjusted OR 1.36 (1.03–1.80) in ICU patients (Henry 2022, N = 26,603);
    recognition of COVID-19 treatment eligibility about 2 h later for Black patients (Fawzy2022).
  - Pooled bias (Discussion, Table 3, separate set of 11 studies): Black patients 1.16 points
    (0.27–2.06) in recent data vs White 0.44 (−0.22 to 1.09).
- **No national or annual count:** the review gives none, and none was found by search on
  2026-11-28. Population figures should be stated as prevalence among monitored inpatients,
  not as patients per year.
- **Limitations stated:** prevalence "moderately inconsistent" across studies (prediction
  interval for Black patients 1.0–52.3%); all prevalence studies at moderate risk of bias;
  no outpatient studies; self-identified race as a proxy.
- **Implications for this project:** The best-sourced statement of how common the problem
  is, for the report's significance section and the opening slide: roughly 1 in 16 White
  and 1 in 10 Black hospitalized patients with paired readings had occult hypoxemia. Ours
  (p07 exclusion_flow.csv, primary cohort with SpO2 ≥ 88%): 2.2% of pairs and 3.9% of
  patients (375 of 9,622), a little below its pooled rates (pairs 2.5% White, 6.0% Black;
  patients 6.4% White, 95% CI 3.3–11.8) but within the White patient-level CI.
- **Verified:** full text on PMC (2026-11-28).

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
- **Verified:** Methods (the 70–100% saturation filter and its reason, quoted above);
  findings from the abstract.

---

## Datasets and cohort construction

### [Matos2024] BOLD: Blood-gas and Oximetry Linked Dataset
- **Citation:** Matos J, Struja T, Gallifant J, Nakayama L, Charpignon ML, Liu X,
  Economou-Zavlanos N, Cardoso JS, Johnson KS, Bhavsar N, Gichoya J, Celi LA, Wong AKI.
  BOLD: Blood-gas and Oximetry Linked Dataset. *Sci Data* 2024;11:535.
  doi:10.1038/s41597-024-03225-z
- **Links:** https://pmc.ncbi.nlm.nih.gov/articles/PMC11126612/ ·
  PhysioNet (credentialed): https://physionet.org/content/blood-gas-oximetry/
- **Data:** 49,099 SpO2–SaO2 pairs (summary breakdown: eICU-CRD 43,438, MIMIC-IV 4,921,
  MIMIC-III 740), SpO2 within 5 minutes before the ABG, saturations 70–100% only.
  Covariates are "referenced from the time of the ABG", each with a time-delta column.
- **Implications for this project:**
  - Gives an established, citable cohort definition: a 5-minute window and a 70–100%
    plausibility range. This is useful when you document the cleaning rules after the
    data quality check.
  - Taking covariates at the ABG time and recording their age is a good pattern for p04.
  - BOLD's MIMIC-IV pair count is a sanity check for the size of our cohort.
  - Its public codebase can be compared against our pairing logic.
- **Verified:** full text on PMC (pairing, range and covariate timing quoted; the pair
  breakdown and some timing windows from a summary of the remaining sections).

### [Martins2024] Evaluating the Impact of Pulse Oximetry Bias in Machine Learning under Counterfactual Thinking
- **Citation:** Martins I, Matos J, Gonçalves T, Celi LA, Wong AKI, Cardoso JS. Evaluating
  the Impact of Pulse Oximetry Bias in Machine Learning under Counterfactual Thinking. In:
  Applications of Medical Artificial Intelligence (AMAI 2024, MICCAI workshop). Lecture
  Notes in Computer Science, vol 15384. Springer; 2025. doi:10.1007/978-3-031-82007-6_21.
  Preprint: arXiv:2408.04396.
- **Link:** https://arxiv.org/html/2408.04396v1
- **Data:** BOLD.
- **Variables used:** age, sex, comorbidities, blood pressure, heart rate, respiratory rate,
  temperature, albumin, lactate, creatinine, hemoglobin, and SOFA (overall, respiratory and
  cardiovascular). Missing vitals and labs were imputed as the midpoint of the normal range.
- **Implications for this project:** Gives a ready-made, citable feature set built on the
  same kind of data, and shows how pulse oximetry bias carries over into ML models.
- **Verified:** citation and authors (2026-11-27); content from search snippets only.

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

- `[TwoCentre]` Ebmeier SJ, Barker M, Bacon M, et al. A two centre observational study of simultaneous
  pulse oximetry and arterial oxygen saturation recordings in intensive care unit patients. *Anaesth
  Intensive Care* 2018;46(3):297–303. doi:10.1177/0310057X1804600307. 404 adult ICU patients; no overall
  bias, limits of agreement ±4.4%; temperature, oximeter model and skin colour predicted bias.
  https://ourarchive.otago.ac.nz/esploro/outputs/journalArticle/A-two-centre-observational-study-of/9926515256801891
  (Verified: citation and abstract, 2026-11-27.)
- `[SepsisED]` Wilson BJ, Cowan HJ, Lord JA, Zuege DJ, Zygun DA. The accuracy of pulse oximetry in emergency
  department patients with severe sepsis and septic shock: a retrospective cohort study. *BMC Emerg Med*
  2010;10:9. doi:10.1186/1471-227X-10-9. Mean SpO2 − SaO2 2.75% (SD 3.1); acidosis, hyperlactatemia, anemia
  and vasoactive drugs did not change accuracy (bias) but worsened precision (spread).
  https://www.ncbi.nlm.nih.gov/pmc/articles/PMC2876142/ (Verified: citation and abstract, 2026-11-27.)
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
- **Citation:** Sato R, Ito N, Kadomatsu S, Hanioka N, Nakajima M, Goto T. Development and
  validation of a bedside-available machine learning model to predict discrepancies between
  SaO2 and SpO2: Exploring factors related to the discrepancies. *PLoS One*
  2025;20(10):e0334350. doi:10.1371/journal.pone.0334350
- **Link:** https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0334350
- **Data:** Developed on eICU 2014–2015 (4,781 admissions, 19,804 data points); validated
  on MIMIC-IV (4,267 admissions, 9,339 data points in the text; Fig 1 says 9,350).
- **Outcome:** "SpO₂ being 3% higher than SaO₂" (SpO2 overestimating SaO2 by ≥ 3 points).
  More common and different from our hidden hypoxemia outcome.
- **Features:** age, sex, BMI, race, vital signs, ventilator use and vasopressor use.
- **Findings:**
  - Internal validation (20% test set): XGBoost AUROC 0.73 (0.71–0.74), calibration slope
    0.90; decision tree 0.60, logistic regression 0.57.
  - **External validation on MIMIC-IV: AUROC 0.56** (no CI given).
  - After refitting on MIMIC-IV 2008–2013 and testing on 2014–2019 (exploratory): AUROC 0.70
    (0.68–0.72), calibration slope 0.85. The Discussion calls this "stable"; the Conclusion
    says "the prediction ability was suboptimal in a different dataset".
- **Implications for this project:** The closest analogue to Aim 2. It supports gradient
  boosting, and it is a warning to report calibration and external or temporal validation
  rather than AUROC alone. Its performance drop across datasets supports our temporal split.
- **Verified:** full text (Methods read 2026-11-22; Results 2026-11-27).

### [SaO2Prediction2025] AI-Driven SaO2 prediction from pulse oximetry and electronic health records
- **Citation:** Woo J, et al. AI-Driven SaO2 prediction from pulse oximetry and electronic
  health records. *BioData Min* 2025;18:90. doi:10.1186/s13040-025-00511-3.
  PMID 41422036; PMCID PMC12752230 (full author list there).
- **Links:** https://pubmed.ncbi.nlm.nih.gov/41422036/ ·
  https://link.springer.com/article/10.1186/s13040-025-00511-3
- **Data:** BOLD (eICU, MIMIC-III and MIMIC-IV pooled; n = 49,093), 64 clinical features.
- **Approach:** Linear regression, random forest and XGBoost **regress SaO2**, and hidden
  hypoxemia (SaO2 < 88% with SpO2 > 88%) is then derived from the prediction. SHAP was used
  for feature importance.
- **Findings:** XGBoost reduced the error (Arms) from 4.1% for pulse oximetry alone to 3.3%;
  in patients with SaO2 < 90%, a weighted linear model reduced it from 10.3% to 8.6%. Black
  race, and the Midwest and Northeast US regions (eICU sites), were associated with hidden
  hypoxemia.
- **Implications for this project:** The source of the `xgboost_sao2` model in p09 (predict
  SaO2, then threshold) and of the random forest comparison. Its modest error reduction is
  consistent with our finding that much of the error is unpredictable.
- **Verified:** title, citation and abstract via PubMed listing and search summaries
  (2026-11-27); full text not read (publisher login).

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
- **Status (checked 2026-11-27):** still a draft ("Not for implementation"); comments
  closed March 10, 2025. When final it will replace the 2013 510(k) guidance, which is the
  version in force. No finalization notice found; check the FDA guidance search before citing.
- **Verified:** FDA guidance page and press release.

### [SRLF2018] Hypoxemia in the ICU: prevalence, treatment, and outcome
- **Citation:** SRLF Trial Group. *Ann Intensive Care* 2018;8:82.
  doi:10.1186/s13613-018-0424-4. PMID 30105416. Correction: *Ann Intensive Care* 2019;9:10
  (not read).
- **Link:** https://pmc.ncbi.nlm.nih.gov/articles/PMC6089859/
- **Data:** 1-day point-prevalence study, 117 ICUs in 7 French-speaking countries, spring
  2016; 1,604 patients (SPECTRUM, NCT02722031).
- **Definition:** hypoxemia = PaO2/FiO2 ≤ 300 mmHg; mild 201–300, moderate 101–200, severe
  ≤ 100 (SpO2/FiO2 via the Rice equation when PaO2 was missing). Not an SaO2 threshold.
- **Findings:**
  - Background: "Hypoxemia is frequent and potentially life-threatening in critically ill
    patients."
  - 54% of patients hypoxemic (95% CI 51–56%).
  - ICU mortality 12% non-hypoxemic vs 27% hypoxemic (Results, Outcomes). By severity
    (Table 3): mild 21.3%, moderate 28.5%, severe 50.7%. The abstract gives 26% for moderate.
  - Adjusted hazard ratio vs mild: moderate 1.38 (1.00–1.90), severe 2.65 (1.69–4.15).
- **Implications for this project:** sourced statement of why low oxygen matters, for the
  opening slide. Associations, and defined by PaO2/FiO2, so say so when quoting it.
- **Verified:** first half of the PMC full text (abstract, background, methods, results
  through Table 5), 2026-11-30.

### [FDAPulseOx] FDA: Pulse Oximeters (device information page)
- **Citation:** U.S. Food and Drug Administration. Pulse Oximeters. Content current as of
  January 6, 2025.
- **Link:** https://www.fda.gov/medical-devices/products-and-medical-procedures/pulse-oximeters
- **Content used:** a pulse oximeter "is usually placed on a fingertip and uses light beams
  to estimate the oxygen saturation of the blood". From its February 2021 safety
  communication: accuracy can be affected by "poor circulation, skin pigmentation, skin
  thickness, skin temperature, current tobacco use, and use of fingernail polish".
- **Not on the page:** red/infrared wavelengths, healthy-volunteer testing, ARMS values. The
  draft guidance PDF (fda.gov/media/184896/download) returned 404 on 2026-11-30.
- **Implications for this project:** plain-language description of the device and its error
  sources for the presentation's opening.
- **Verified:** page read 2026-11-30.

### [ISO80601] ISO 80601-2-61: pulse oximeter equipment, basic safety and essential performance
- **Citation:** International Organization for Standardization. ISO 80601-2-61:2017. Medical
  electrical equipment — Part 2-61: Particular requirements for basic safety and essential
  performance of pulse oximeter equipment. Geneva: ISO; 2017.
- **Link:** https://www.iso.org/standard/67963.html
- **Content used:** SpO2 accuracy (clause 201.12.1.101; human testing in Annex EE.2) is
  established over SaO2 70–100%, with an accuracy root-mean-square (ARMS) limit of 4%.
  The 2011 edition had the same accuracy-testing requirements. The 2017 edition is listed
  as withdrawn: a 2026 edition replaces it (per a vendor white paper; changes testing
  design, not the 70–100% range as far as found).
- **Implications for this project:** The device-validated range behind our 70–100%
  saturation rule, alongside Gottlieb2022 and Valbuena2022.
- **Verified:** ISO catalogue page; clause numbers and the 70–100% range from clinical-trial
  protocols that cite the standard (the standard itself is paywalled).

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
- **Matos2024 (BOLD)** (full text on PMC, 2026-11-27):
  - Read: "All adjunctive ... data are referenced from the time of the ABG", each covariate
    with a time-delta column; temperature is used "if registered up to 8 hours before the
    SaO2 value".
  - From a summary of the remaining sections (confirm before quoting): lactate up to 4 h
    before; labs drawn daily (basic metabolic panel) 24 h; hepatic panel 7 days; SOFA in the
    hour before the ABG (and 24 h after, as an outcome).
  - Earlier summaries said the 5-minute SpO2 window was chosen because error rose sharply at
    60 minutes or more; not seen in the parts read.
  - Vasopressors: not found in the parts read.
- **Mettler2024** (abstract and search summaries):
  - Covariates: age, gender, race, BMI, heart rate, respiratory rate, systolic BP, temperature,
    PaCO2, arterial pH, hemoglobin, MCV, WBC, platelets, Na, K, creatinine, glucose.
  - Covariates were chosen partly for missing less than 30% of the time.
  - Timing window: not found.

## To find next
Resolved on 2026-11-27: Sato2025 full text, BOLD methods, SaO2Prediction2025 and Martins2024
citations, FDA2025 status, the ISO standard. Still open, none blocking (nothing in the
pipeline depends on them):
- Mettler2024 full text (medRxiv blocks automated access): exact covariate timing.
- Wong2021 eAppendix 1 and the Sjoding2020 supplement: vitals and vasopressor timing.
- BOLD: the reason for the 70–100% range, and whether it includes vasopressors.
- Martins2024 and SaO2Prediction2025 full texts (publisher logins).
- Papers using GEE or mixed models specifically on SpO2 − SaO2 error.
- Sjoding2020 correction (N Engl J Med 2021;385(26):2496): what it changed.
- A sourced national or annual count of patients with occult hypoxemia (none found 2026-11-28).
- Work on pairing direction (SpO2 before vs after the ABG) and window-size sensitivity.
