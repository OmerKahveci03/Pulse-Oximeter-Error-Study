""" Build the executed-pipeline PDF: for every step, what the script does (its docstring), its
Slurm run log, and the result tables and figures it wrote, each labelled with that script.

Only aggregate outputs are used: logs, summary CSVs and figures. No patient-level file is read.

Usage:
    python build_executed_pdf.py <bundle dir> <results dir>

    bundle dir   copied from HiPerGator: logs/pXX_<job>.out and metrics/*.csv (p04-p06)
    results dir  ignore/results: cohorts/, association/, prediction/ (p07-p09)

Writes executed_pipeline.qmd next to this script and renders it to executed_pipeline.pdf.
"""
import ast
import shutil
import subprocess
import sys
import textwrap
from datetime import date
from pathlib import Path

import pandas as pd

# ==== SETTINGS ====
HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SRC = REPO / "src"
FIGURES = HERE / "figures"
QMD = HERE / "executed_pipeline.qmd"

LOG_WIDTH = 105          # hard-wrap log lines so they fit the page
LOG_HEAD, LOG_TAIL = 120, 80   # very long logs: keep the start and the end
MAX_TABLE_ROWS = 60

# Each step: script, where its outputs live ("bundle" = copied from HiPerGator, or a results
# subfolder), and the outputs to show. A table entry is (file, title, options); options may set
# columns, query (a pandas filter), rows (max rows) and digits.
STEPS: list[dict] = [
    {"step": "p00", "script": "setup/p00_setup_env.sh", "interactive": True,
     "about": "Creates the Conda environment (Python 3.12) from requirements.txt. Run in the terminal "
              "by setup/run_pipeline.sh, so it has no Slurm log; it writes project_status/p00_success.txt."},
    {"step": "p01", "script": "setup/p01_download.sh", "interactive": True,
     "about": "Downloads MIMIC-IV 3.1 from PhysioNet with the user's credentials. Run in the terminal "
              "(it prompts for the PhysioNet password), so it has no Slurm log."},
    {"step": "p02", "script": "src/p02_curate_dataset.py"},
    {"step": "p03", "script": "src/p03_analyze_data.py",
     "note": "Its per-table workbooks are data-quality previews and are not reproduced here."},
    {"step": "p04", "script": "src/p04_extract_study_cohort.py", "where": "bundle", "tables": [
        ("study_metrics.csv", "Study cohort metrics", {"transpose": True}),
        ("variable_coverage.csv", "Coverage of each study variable", {}),
    ]},
    {"step": "p05", "script": "src/p05_clean_data.py", "where": "bundle", "tables": [
        ("cleaning_changes.csv", "Every cleaning change, as a rule and a row count", {"rows": 200}),
    ]},
    {"step": "p06", "script": "src/p06_generate_variables_outcomes.py", "where": "bundle", "tables": [
        ("column_dictionary.csv", "Column dictionary of the analysis table", {"rows": 150}),
    ]},
    {"step": "p07", "script": "src/p07_build_cohorts.py", "where": "cohorts",
     "note": "This is p07's latest run (November 28), made after p08 and p09 only to add the "
             "patients_with_hidden_hypoxemia columns to the cohort flow. The analysis table and the "
             "seeded splits (seed 5720) are unchanged, so p08 and p09 used the same cohorts.",
     "tables": [
        ("exclusion_flow.csv", "Cohort flow", {}),
        ("literature_comparison.csv", "Our cohort sizes vs published MIMIC-IV cohorts", {}),
        ("table_one.csv", "Table 1 (primary cohort, race known, first pair per patient)", {}),
    ]},
    {"step": "p08", "script": "src/p08_error_association.py", "where": "association", "tables": [
        ("bland_altman.csv", "Repeated-measures Bland-Altman, by cohort and race", {}),
        ("covariates.csv", "Candidate covariates and missingness (included if <= 30%)", {}),
        ("fit_sizes.csv", "Pairs and patients in each model fit", {}),
        ("coefficients.csv", "Mixed model, primary cohort: complete cases and missing-value flags",
         {"query": "cohort == 'primary' and model == 'mixed_model' and not term.str.endswith('_missing')",
          "columns": ["analysis", "term", "estimate", "ci_lower", "ci_upper", "p_value", "pairs"]}),
        ("hidden_hypoxemia_rates.csv", "Hidden hypoxemia rates by race", {}),
        ("residual_spread_by_race.csv", "Residual spread by race (Brown-Forsythe)", {}),
        ("covid_check.csv", "Hidden hypoxemia by year group and COVID-19 admission", {}),
    ], "figures": [("saturation_by_spo2.png", "True saturation by displayed SpO2, White and Black patients")]},
    {"step": "p09", "script": "src/p09_hidden_hypoxemia_prediction.py", "where": "prediction", "tables": [
        ("predictors.csv", "Predictors and missingness", {}),
        ("tuning.csv", "Cross-validated tuning on development data", {}),
        ("metrics.csv", "Test-set metrics, random split, overall",
         {"query": "split == 'random' and group == 'Overall'",
          "columns": ["model", "with_race", "auroc", "auprc", "brier", "calibration_slope", "sensitivity",
                      "specificity", "ppv", "selected"]}),
        ("metrics.csv", "Temporal split (test on 2020-2022), overall",
         {"query": "split == 'temporal' and group == 'Overall'",
          "columns": ["model", "with_race", "auroc", "auprc", "calibration_slope", "observed_rate",
                      "mean_predicted"]}),
        ("development_by_race.csv", "Development out-of-fold results by race (selected model)",
         {"query": "model == 'xgboost_sao2' and not with_race",
          "columns": ["group", "pairs", "patients", "cases", "auroc", "auprc", "sensitivity", "ppv"]}),
        ("coefficients.csv", "Logistic regression coefficients (per 1 SD)", {}),
        ("permutation_importance.csv", "Permutation importance (selected model)", {}),
        ("error_patterns.csv", "Error patterns of the selected model on test (medians and percentages)",
         {"columns": ["result", "pairs", "median_spo2", "median_prev_sao2", "median_prev_error",
                      "median_fio2", "median_hemoglobin", "any_vasopressor_pct", "invasive_ventilation_pct",
                      "black_pct"]}),
    ], "figures": [("curves.png", "ROC and precision-recall curves, test set"),
                   ("calibration.png", "Calibration, test set")]},
]


# ==== INPUTS ====
def docstring(script: str) -> str:
    """ The script's module docstring, or "" for shell scripts. """
    path = REPO / script
    if path.suffix != ".py":
        return ""
    return ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""


def find_log(bundle: Path, step: str) -> Path | None:
    """ The step's log in the bundle (the newest if there are several). """
    logs = sorted((bundle / "logs").glob(f"{step}_*.out"), key=lambda p: p.stat().st_mtime)
    return logs[-1] if logs else None


def verbatim(text: str) -> str:
    """ Text as a fenced block, hard-wrapped to the page, keeping its own layout. """
    wrapped = [piece for line in text.splitlines()
               for piece in (textwrap.wrap(line, LOG_WIDTH, subsequent_indent="    ") or [""])]
    return "```\n" + "\n".join(wrapped).replace("```", "'''") + "\n```"


def log_block(path: Path) -> str:
    """ The log, verbatim; very long logs keep their start and end. """
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) > LOG_HEAD + LOG_TAIL:
        skipped = len(lines) - LOG_HEAD - LOG_TAIL
        lines = lines[:LOG_HEAD] + [f"... [{skipped} lines omitted] ..."] + lines[-LOG_TAIL:]
    return verbatim("\n".join(lines))


# ==== TABLES ====
def markdown_table(frame: pd.DataFrame, digits: int = 3) -> str:
    """ A pipe table; numbers rounded, pipes escaped. """
    def cell(value) -> str:
        if pd.isna(value):
            return ""
        if isinstance(value, float):
            return f"{value:.{digits}g}" if abs(value) >= 1000 else f"{round(value, digits)}"
        text = str(value).replace("|", "\\|").replace("\n", " ")
        # Typst reads a cell starting with / - + = # as markup (e.g. "/ 1000"): show it as code
        return f"`{text}`" if text[:1] in "/-+=#" and text[:1] and not text[1:2].isdigit() else text
    def breakable(text: str) -> str:
        """ Allow line breaks after underscores: Typst wraps only at spaces, so long identifiers
        such as prev_hemoglobin_blood_gas_minutes_before_abg would run into the next column. """
        return text.replace("_", "_​")

    cells = [[cell(v) for v in row] for row in frame.itertuples(index=False)]
    # Dash counts set the relative column widths: size each column to its longest entry, within
    # bounds so short columns stay readable and long text columns do not crowd out the rest
    # (a header wraps at its underscores, so only its longest piece needs room)
    def longest_piece(text: str) -> int:
        return max(len(piece) for piece in text.replace("_", " ").split() or [""])

    widths = [max(6, longest_piece(str(name)), min(32, max([len(row[i]) for row in cells] or [0])))
              for i, name in enumerate(frame.columns)]
    header = "| " + " | ".join(breakable(str(c)) for c in frame.columns) + " |"
    rule = "|" + "|".join("-" * width for width in widths) + "|"
    rows = ["| " + " | ".join(breakable(value) for value in row) + " |" for row in cells]
    return "\n".join([header, rule, *rows])


def table_section(path: Path, title: str, options: dict, script: str) -> str:
    if not path.is_file():
        return f"**{title}** (`{path.name}`): *not found in the bundle.*\n"
    frame = pd.read_csv(path)
    if "query" in options:
        frame = frame.query(options["query"], engine="python")
    if "columns" in options:
        frame = frame[options["columns"]]
    if options.get("transpose"):  # one wide row reads better as name/value pairs
        frame = frame.T.reset_index().set_axis(["metric", "value"], axis=1)
    shown = frame.head(options.get("rows", MAX_TABLE_ROWS))
    more = f" First {len(shown)} of {len(frame)} rows." if len(shown) < len(frame) else ""
    return (f"**{title}**\n\n{markdown_table(shown, options.get('digits', 3))}\n\n"
            f": Output of `{script}`: `{path.name}`.{more}\n")


# ==== DOCUMENT ====
def build(bundle: Path, results: Path) -> str:
    parts = [
        "---",
        'title: "Executed pipeline record"',
        'subtitle: "Pulse Oximeter Error and Hidden Hypoxemia in the ICU · CAI 5720 Final Project"',
        'author: "Omer Kahveci"',
        f'date: "{date.today():%B %-d, %Y}"' if sys.platform != "win32" else f'date: "{date.today():%B %d, %Y}"',
        "format:",
        "  typst:",
        "    papersize: us-letter",
        "    fontsize: 9pt",
        "    margin: {x: 1.6cm, y: 1.6cm}",
        "    toc: true",
        "---",
        "",
        "This document records one complete run of the pipeline on HiPerGator (UF), as agreed with the "
        "instructor: MIMIC-IV is credentialed data and cannot be re-run elsewhere. For each step it gives "
        "what the script does (its own docstring), the Slurm log of its last successful run, and the "
        "result tables and figures it wrote. Every table and figure is labelled with the script that "
        "produced it. Only aggregate outputs appear; no patient-level data is included. The code itself "
        "is in the submitted repository (src/ and setup/); run order and versions are in README.md.",
        "",
    ]
    for step in STEPS:
        script = step["script"]
        parts += [f"# {step['step']}: `{script}`", ""]
        if step.get("about"):
            parts += [step["about"], ""]
        elif docstring(script):
            parts += ["## What the script does (its docstring)", "", verbatim(docstring(script)), ""]
        if step.get("note"):
            parts += [f"*{step['note']}*", ""]

        if step.get("interactive"):
            continue
        log = find_log(bundle, step["step"])
        parts += ["## Run log", ""]
        parts += [log_block(log), "", f"*Log file: `logs/{log.name}`.*", ""] if log else \
                 ["*No log for this step in the bundle.*", ""]

        where = step.get("where")
        if not where:
            continue
        folder = bundle / "metrics" if where == "bundle" else results / where
        parts += ["## Outputs", ""]
        for file, title, options in step.get("tables", []):
            parts += [table_section(folder / file, title, options, script), ""]
        for file, caption in step.get("figures", []):
            source = folder / file
            if not source.is_file():
                parts += [f"*Figure `{file}` not found.*", ""]
                continue
            FIGURES.mkdir(exist_ok=True)
            shutil.copy2(source, FIGURES / file)
            parts += [f"![{caption}. Output of `{script}`: `{file}`.](figures/{file}){{width=95%}}", ""]
    return "\n".join(parts)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    bundle_dir, results_dir = Path(sys.argv[1]), Path(sys.argv[2])
    QMD.write_text(build(bundle_dir, results_dir), encoding="utf-8")
    print(f"Wrote {QMD}")
    subprocess.run(["quarto", "render", str(QMD)], check=True, cwd=HERE)
