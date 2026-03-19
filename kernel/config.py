"""Load and manage the cell's DNA configuration."""

from pathlib import Path
from typing import Any

import yaml

BASE_DIR = Path(__file__).resolve().parent.parent
DNA_DIR = BASE_DIR / "dna"


def load_dna() -> dict[str, Any]:
    with open(DNA_DIR / "cell.yaml") as f:
        return yaml.safe_load(f)


def load_schema(filename: str) -> dict[str, Any]:
    with open(DNA_DIR / filename) as f:
        return yaml.safe_load(f)


def get_capability(dna: dict, name: str) -> dict | None:
    for cap in dna.get("capabilities", []):
        if cap["name"] == name:
            return cap
    return None


def get_transform_path(capability: dict) -> Path:
    return DNA_DIR / capability["script"]
