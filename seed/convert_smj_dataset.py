"""Convert seed/smj_jewellery_dataset.py into seed/smj_catalogue.json."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

SEED_DIR = Path(__file__).resolve().parent
SOURCE_PATH = SEED_DIR / "smj_jewellery_dataset.py"
OUTPUT_PATH = SEED_DIR / "smj_catalogue.json"

ALLOWED_FIELDS = ("english_name", "tamil_name", "tanglish_names", "category", "synonyms")


def convert_dataset(source_path: Path = SOURCE_PATH, output_path: Path = OUTPUT_PATH) -> list[dict[str, str]]:
    """Load JEWELLERY_DATASET from source_path, strip non-catalogue fields, and write JSON."""
    if not source_path.exists():
        raise FileNotFoundError(
            f"Missing SMJ dataset source at {source_path}. Place smj_jewellery_dataset.py there first."
        )

    spec = importlib.util.spec_from_file_location("smj_jewellery_dataset", source_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module from {source_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    raw_items = getattr(module, "JEWELLERY_DATASET", None)
    if not isinstance(raw_items, list):
        raise ValueError("JEWELLERY_DATASET must be a list of dicts")

    cleaned: list[dict[str, str]] = []
    for item in raw_items:
        record = {field: str(item.get(field, "") or "").strip() for field in ALLOWED_FIELDS}
        cleaned.append(record)

    output_path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cleaned


if __name__ == "__main__":
    try:
        items = convert_dataset()
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
    print(f"Converted {len(items)} items -> {OUTPUT_PATH}")
