"""Read the repository's simple path config and resolve its directories."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re


PATH_KEYS = ("status_dir", "env_dir", "raw_dir", "curated_dir", "lookup_dir", "summary_dir")
VARIABLES = ("HPG_GROUP_NAME", "USER")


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


def load_paths(config_file: str | Path | None = None) -> dict[str, Path]:
    """Resolve base children and curated children to absolute paths."""
    config = Path(config_file or Path(__file__).resolve().parents[1] / "config.yml").resolve()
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
            values[key] = _scalar(raw)

    env_values: dict[str, str] = {}
    env_file = config.parent / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^\s*(HPG_GROUP_NAME|USER)\s*=\s*(.*)$", line)
            if match:
                env_values[match.group(1)] = _scalar(match.group(2))

    def expand(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in VARIABLES:
            raise ValueError(f"Unsupported path variable: ${{{name}}}")
        value = env_values.get(name) or os.environ.get(name, "")
        if not value or value.startswith("your_"):
            raise ValueError(f"Set {name} in .env before resolving config.yml paths")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            raise ValueError(f"Invalid characters in {name}")
        return value

    if not values.get("base_dir"):
        raise ValueError("config.yml must define paths.base_dir")
    base_text = re.sub(r"\$\{([^}]+)\}", expand, values["base_dir"])
    base = Path(base_text)
    if not base.is_absolute():
        base = config.parent / base
    paths = {"base_dir": base.resolve()}

    for key in PATH_KEYS:
        if not values.get(key):
            raise ValueError(f"config.yml must define paths.{key}")
        parent = paths["curated_dir"] if key in ("lookup_dir", "summary_dir") else paths["base_dir"]
        child = Path(values[key])
        paths[key] = (child if child.is_absolute() else parent / child).resolve()
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config_file", type=Path)
    parser.add_argument("keys", nargs="+", choices=("base_dir", *PATH_KEYS))
    args = parser.parse_args()
    try:
        paths = load_paths(args.config_file)
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    for key in args.keys:
        print(paths[key])


if __name__ == "__main__":
    main()
