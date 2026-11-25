# Literature

Working space for the literature behind this project: which papers we draw on, and
how they justify the variables we extract and the models we try.

| File | What it holds |
|---|---|
| [papers.md](papers.md) | One entry per paper: citation, link, data, pairing window, hidden hypoxemia definition, variables, findings, and why it matters here |
| [clinical_variables.md](clinical_variables.md) | Candidate variables for p04, with their MIMIC-IV source and the papers that support them |
| [models.md](models.md) | Models for Aim 1 (association) and Aim 2 (prediction), with justification |

## Conventions

- Every variable and model choice should point to at least one entry in `papers.md`
  by its key (e.g. `[Wong2021]`).
- Each paper records **how it was verified**. "Abstract" means only the abstract or
  secondary summaries were read; check the full text before quoting numbers in the report.
- Keep the project's own decisions (e.g. our pairing window) in the "Implications for
  this project" notes, so the rationale survives next to its source.

## Project decisions informed so far

- **Hidden hypoxemia definition:** SpO2 ≥ 88% with SaO2 < 88%, as in `[Wong2021]`.
  Other papers use narrower SpO2 ranges (see the comparison table in `papers.md`); a
  sensitivity analysis with the `[Sjoding2020]` definition is easy to justify.
- **Pairing window** (see the primary cohort decision below): 5 minutes is the most common choice in MIMIC-based work
  (`[Wong2021]`, `[Matos2024]`); 10 minutes in `[Sjoding2020]`, `[Valbuena2022]`,
  `[Fawzy2022]` and `[Sato2025]`. No paper found uses 30 minutes as its window
  (`[Wong2021]` used it only as a first pass before narrowing to 5), so treat 30 minutes
  as a sensitivity analysis at most.
- **Pairing direction (decided 2026-11-21): SpO2 before the ABG, anchored on the ABG.**
  Each arterial SaO2 is paired with the closest SpO2 at or before it, within the window,
  as in `[Wong2021]` and `[Matos2024]`. These are the only papers found that state a
  direction, and none pairs the ABG before the SpO2. Rationale: an SpO2 reading taken after
  the draw can reflect treatment changed in response to the ABG result, and anchoring on
  the ABG gives at most one SpO2 per ABG. p04 used to pair the other way round; this was
  fixed in `find_batch_cohort`. A symmetric ±10-minute window is the natural sensitivity
  analysis (the "within 10 minutes of each other" papers above).
- **Covariate timing (proposed 2026-11-21):** every covariate is timed against the ABG,
  looking back only, taking the most recent value in the same admission and keeping its
  time gap. Per-variable windows, each with its evidence and confidence, are in
  [clinical_variables.md](clinical_variables.md#timing-relative-to-the-paired-measurement).
- **Primary cohort (decided 2026-11-23): every pair with the SpO2 at most 10 minutes
  before the ABG**, as in `[Sjoding2020]`, `[Valbuena2022]`, `[Fawzy2022]` and `[Sato2025]`.
  Repeated pairs per patient are handled by the mixed-effects models (Aim 1) and by
  splitting by patient (Aim 2). `[Wong2021]`'s stricter cohort (first pair per admission,
  5 minutes; also `[Matos2024]`) cut the cohort to 6,017 pairs with 129 hidden hypoxemia
  cases, too few for Aim 2 and for comparisons between race groups; it is kept as a
  sensitivity analysis. Counts are in p07's `exclusion_flow.csv`.
- **No 30-minute sensitivity analysis (decided 2026-11-25).** Vitals must be within 10 minutes
  before the ABG (`[Sato2025]`) and are charted with SpO2, so pairs whose SpO2 is more than
  10 minutes before the ABG almost always lack them. Under complete cases the 30-minute
  cohort shrank to the primary cohort (10,617 vs 10,498 pairs) and repeated its results.
- **COVID-19 (decided 2026-11-25).** About 2% of patients (ICD-10 U07.1) hold about 28% of
  hidden hypoxemia cases (rate 10.3% vs 1.7%), which explains the rise in 2020–2022
  (`[Fawzy2022]`). `covid_admission` is a covariate, the primary cohort without COVID
  admissions is a sensitivity analysis, and the random split is stratified by it.
