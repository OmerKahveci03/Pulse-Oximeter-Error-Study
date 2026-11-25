"""
Shared bookkeeping for the pipeline steps: skip a step whose inputs have not changed.

A step's fingerprint records
- the content (sha256) of the files that define it: its own script and any config it reads;
- the size and modification time of its input data files (hashing large parquet files
  would be slow, and a rewritten file always gets a new modification time);
- any extra settings passed by name (e.g. a pairing window).

Each step saves its fingerprint as run_settings.json AFTER writing its outputs, so a
missing or different fingerprint means the outputs are stale or incomplete.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Iterable
from pathlib import Path


def fingerprint(hashed: Iterable[Path | str], inputs: Iterable[Path | str] = (), **settings: object) -> dict[str, object]:
    """ What a step's outputs depend on (see the module docstring). """
    return {
        "hashed": {Path(path).name: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in hashed},
        "inputs": {Path(path).as_posix(): [Path(path).stat().st_size, Path(path).stat().st_mtime_ns]
                   for path in inputs},
        "settings": settings,
    }


def saved_fingerprint(settings_fp: Path) -> dict[str, object] | None:
    """ The fingerprint saved by the last completed run, or None. """
    return json.loads(settings_fp.read_text(encoding="utf-8")) if settings_fp.exists() else None


def is_current(settings_fp: Path, current: dict[str, object]) -> bool:
    """ True when the last completed run used exactly these code, inputs and settings. """
    return saved_fingerprint(settings_fp) == current


def save_fingerprint(settings_fp: Path, current: dict[str, object]) -> None:
    """ Mark a run as complete. Call only after every output is written. """
    settings_fp.parent.mkdir(parents=True, exist_ok=True)
    settings_fp.write_text(json.dumps(current, indent=2), encoding="utf-8")


def delete(path: Path) -> None:
    """ Delete a file or folder, saying so in the log. """
    print(f"Deleting {path}", flush=True)
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()
