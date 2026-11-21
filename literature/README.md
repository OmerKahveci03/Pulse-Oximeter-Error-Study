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
- **Pairing window:** 5 minutes is the most common choice in MIMIC-based work
  (`[Wong2021]`, `[Matos2024]`); 10 minutes in `[Sjoding2020]` and `[Fawzy2022]`.
  30 minutes is wider than anything found so far, so treat it as a sensitivity analysis.
- **Pairing direction:** `[Wong2021]` takes the SpO2 reading *before* the ABG. p04
  currently pairs each SpO2 reading with an ABG *before* it. Decide which direction to
  use and cite it.
