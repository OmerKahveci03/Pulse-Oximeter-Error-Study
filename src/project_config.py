"""Read the repository's path config (config/paths.yml) and resolve every directory.

config/paths.yml is the single source of truth for where pipeline outputs live. Under
`paths:`, each entry is resolved in file order:

- `${HPG_GROUP_NAME}` / `${USER}` expand from .env (or the environment);
- `${<key>}` expands to a path defined ABOVE it, e.g. `"${curated_dir}/blood_gas_study"`;
- a path that is still relative is placed under `base_dir`.
"""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

ENV_VARIABLES = ("HPG_GROUP_NAME", "USER")
REQUIRED_KEYS = (
    "status_dir", "env_dir", "raw_dir", "curated_dir", "lookup_dir", "summary_dir",
    "blood_gas_dir", "blood_gas_metrics_dir", "blood_gas_summary_dir", "cohort_cache_dir",
    "cleaned_dir", "cleaned_metrics_dir", "cleaned_summary_dir", "variables_dir", "variables_summary_dir",
    "cohorts_dir", "association_dir", "prediction_dir",
)


def _scalar(text: str) -> str:
    """Read a quoted or plain YAML scalar with an optional inline comment."""
    text = text.strip()
    if text.startswith(('"', "'")):
        quote = text[0]
        end = text.find(quote, 1)
        if end < 0:
            raise ValueError(f"Unclosed quoted value: {text}")
        if text[end + 1 :].strip() and not text[end + 1 :].lstrip().startswith("#"):
            raise ValueError(f"Unexpected text after quoted value: {text}")
        return text[1:end]
    return text.split(" #", 1)[0].strip()


def _read_entries(config: Path) -> dict[str, str]:
    """The `paths:` entries of the path config, in file order."""
    values: dict[str, str] = {}
    in_paths = False
    for line in config.read_text(encoding="utf-8").splitlines():
        if line.strip() == "paths:":
            in_paths = True
            continue
        if in_paths and line and not line[0].isspace():
            break
        if in_paths and re.match(r"^  [A-Za-z_][A-Za-z_0-9]*\s*:", line):
            key, raw = line.strip().split(":", 1)
            if key in values:
                raise ValueError(f"{config.name} defines paths.{key} twice")
            values[key] = _scalar(raw)
    return values


def load_paths(config_file: str | Path | None = None) -> dict[str, Path]:
    """Resolve every `paths:` entry of config/paths.yml to an absolute path. The file
    lives in <repository>/config/, and .env in the repository root."""
    config = Path(config_file or Path(__file__).resolve().parents[1] / "config" / "paths.yml").resolve()
    repo_dir = config.parent.parent
    values = _read_entries(config)

    env_values: dict[str, str] = {}
    env_file = repo_dir / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^\s*(HPG_GROUP_NAME|USER)\s*=\s*(.*)$", line)
            if match:
                env_values[match.group(1)] = _scalar(match.group(2))

    if not values.get("base_dir"):
        raise ValueError(f"{config.name} must define paths.base_dir")
    paths: dict[str, Path] = {}

    def expand(key: str, text: str) -> str:
        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name in ENV_VARIABLES:
                value = env_values.get(name) or os.environ.get(name, "")
                if not value or value.startswith("your_"):
                    raise ValueError(f"Set {name} in .env before resolving {config.name}")
                if not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
                    raise ValueError(f"Invalid characters in {name}")
                return value
            if name in paths:
                return paths[name].as_posix()
            raise ValueError(f"paths.{key} references ${{{name}}}, which is not an env variable "
                             f"{ENV_VARIABLES} or a path defined above it")
        return re.sub(r"\$\{([^}]+)\}", replace, text)

    for key, raw in values.items():
        if not raw:
            raise ValueError(f"paths.{key} is empty")
        path = Path(expand(key, raw))
        if not path.is_absolute():
            path = (repo_dir if key == "base_dir" else paths["base_dir"]) / path
        paths[key] = path.resolve()

    missing = [key for key in REQUIRED_KEYS if key not in paths]
    if missing:
        raise ValueError(f"{config.name} must define paths.{', paths.'.join(missing)}")
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config_file", type=Path)
    parser.add_argument("keys", nargs="+", help="paths: keys to print, one per line")
    args = parser.parse_args()
    try:
        paths = load_paths(args.config_file)
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    unknown = [key for key in args.keys if key not in paths]
    if unknown:
        parser.exit(2, f"Unknown {args.config_file.name} paths: {unknown}; known: {sorted(paths)}\n")
    for key in args.keys:
        print(paths[key])


if __name__ == "__main__":
    main()
