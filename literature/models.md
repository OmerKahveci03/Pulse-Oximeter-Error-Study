# Models

What the proposal already lists, and what to add, with the justification for each. Keys
refer to [papers.md](papers.md). "General method" marks a standard technique that is not
yet tied to a paper in this list.

## Aim 1: association between clinical variables and device error

Outcome: device error = SpO2 − SaO2 (continuous). Each patient contributes many pairs.

| Model | Status | Why |
|---|---|---|
| Linear regression | In proposal | Baseline. Treats pairs as independent, which they are not, so report it as a naive baseline only |
| Linear mixed-effects model (random intercept per patient) | In proposal | Handles repeated pairs per patient (`[BlandAltman2007]`). Can also nest patient within ICU stay |
| Bland–Altman analysis for repeated measures | **Add** | The standard way to report agreement between two methods (`[BlandAltman2007]`). Gives mean bias and limits of agreement, overall and by race. It is descriptive and comes before the regression models |
| Mixed effects with a random slope or variance by group | **Add** | `[Valbuena2022]` points to more device *noise* in Black patients, not only bias. Letting the error variance differ by race (a heteroscedastic mixed model) tests that directly. The sepsis study's bias vs precision split supports the same idea |
| Generalized estimating equations (GEE) | **Add** (general method) | A population-averaged alternative to the mixed model, with robust standard errors. A useful sensitivity check that the conclusions don't depend on the random-effects assumptions |
| Mixed-effects logistic regression (GLMM) on hidden hypoxemia | **Add** | Links Aim 1 and Aim 2: association with the binary outcome, accounting for repeated pairs. Most papers report odds of occult hypoxemia (`[Mettler2024]`, `[Wong2021]`) |
| Quantile regression | Optional (general method) | Hidden hypoxemia lives in the tail of the error distribution. Quantile regression shows whether a factor shifts the tail more than the mean |

**As implemented in p08 (2026-11-25):**
- Covariates: the published candidates missing in at most 30% of the primary cohort
  (`[Mettler2024]`'s rule), which excludes lactate, albumin and bilirubin. pO2 is left out
  because it nearly determines SaO2.
- The mixed-effects logistic model is replaced by **GEE logistic regression**
  (population-averaged odds ratios): statsmodels has no frequentist mixed logistic model.
- The heteroscedastic mixed model is approximated by comparing the spread of the mixed
  model's residuals across race groups (Brown–Forsythe test).
- Primary analysis: complete cases. Sensitivity: missing-value indicators (`[Wong2021]`).
- `covid_admission` is a covariate (`[Fawzy2022]`); sensitivity cohorts are the Wong cohort
  and the primary cohort without COVID admissions (see README for why not 30 minutes).
- The random split (p07) is stratified by ever having hidden hypoxemia and ever having a
  COVID-19 admission.

## Aim 2: predicting hidden hypoxemia (SpO2 ≥ 88% and SaO2 < 88%)

| Model | Status | Why |
|---|---|---|
| Logistic regression | In proposal | Interpretable baseline |
| Penalized logistic regression (LASSO / elastic net) | **Add** (general method) | Same model with built-in variable selection. Matters if the variable list grows |
| SVM | In proposal | — |
| Random forest | In proposal | Used in `[SaO2Prediction2025]` |
| Gradient boosting | In proposal | Best model in `[Sato2025]`, also used in `[SaO2Prediction2025]`. Try **XGBoost** and/or **LightGBM** specifically |
| Regress SaO2 (or the error), then threshold | **Add** | `[SaO2Prediction2025]` predicts SaO2 and then derives hidden hypoxemia. Uses the whole continuous signal rather than a rare binary label, so it is worth comparing against the direct classifiers |
| Simple neural network (MLP) | Optional (general method) | A common comparison model for tabular data. Unlikely to beat gradient boosting, but reviewers may expect it |
| SpO2-only baseline | **Add** | E.g. flag every pair with SpO2 in 88–92%. The other models must beat this to be useful |

**As implemented in p09 (updated 2026-11-27 to the course requirements):**
- Positive class: hidden hypoxemia. Unit: one SpO2–SaO2 pair. Index time: the ABG draw.
- Data: the primary cohort, all races. Predictors: only columns with role `bedside` (known
  before the ABG); never `from_abg`, `after_abg` (e.g. COVID-19 discharge codes) or outcomes.
- Models: a training-prevalence reference, the SpO2-only logistic baseline, logistic
  regression (the interpretable model), elastic net, random forest, XGBoost, and
  `xgboost_sao2` (`[SaO2Prediction2025]`: predicts SaO2, then P(SaO2 < 88%), 0 when
  SpO2 < 88%). Each learned model is fit without and with race: the planned sensitivity
  analysis.
- Selection in development data only (train + validation): each setting is scored by
  5-fold cross-validation by patient; best mean fold AUPRC kept. The threshold (80% of
  development cases flagged; reasoned, no paper fixes a target) comes from that setting's
  out-of-fold predictions. Then refit on all of development; the test set is used once.
  The selected model is the learned variant with the best development AUPRC.
- Test metrics: AUROC, AUPRC (average precision), Brier, calibration slope and curve,
  confusion matrix, sensitivity, specificity, PPV; 95% CIs by bootstrapping test patients;
  overall and by race group. Random split primary, temporal split secondary.
- Interpretation: logistic coefficients per 1 SD (White reference), permutation importance
  of the selected model on test, three explained test examples (logistic contributions),
  error patterns of the selected model, and race groups within development (out-of-fold),
  where there are more cases than in test.
- First real run (2026-11-25, before these changes): XGBoost AUROC 0.90, AUPRC 0.26 vs
  SpO2-only 0.85 / 0.10; race adds nothing. Most of the error is within-patient noise
  (Aim 1), which likely caps how well hidden hypoxemia can be predicted.

## Evaluation practices the literature points to

- **Split by patient, not by pair.** Otherwise the same patient's pairs land in both the
  training and test sets, and performance looks better than it is.
- **Report calibration, not just AUROC.** `[Sato2025]` reports a calibration slope.
  Hidden hypoxemia is rare (about 5–7% in `[Wong2021]`), so also report AUPRC, sensitivity
  and positive predictive value.
- **External or temporal validation.** `[Sato2025]` saw a large drop on its MIMIC-IV
  validation set, by one summary's account. A temporal split within MIMIC-IV
  (`anchor_year_group`) is feasible.
  - **Decision (2026-11-23):** the primary split is **random by patient** (`subject_id`),
    to keep enough hidden hypoxemia cases in each set (~2% of pairs). The **temporal split**
    (train on earlier `anchor_year_group`s, test on later ones) is a secondary robustness
    check. MIMIC shifts each patient's dates, so `anchor_year_group` is the only real-time
    information. It is coarse (3-year groups), and 2020–2022 includes COVID, which confounds
    a drop in performance on the latest group.
- **Fairness by race.** Report performance for each racial group (`[Martins2024]`,
  `[Wong2021]`).
- **Interpretability.** Use SHAP for the tree models (`[SaO2Prediction2025]`).
- **Class imbalance.** Use class weights or threshold tuning rather than resampling, so
  calibration stays intact (general method).
