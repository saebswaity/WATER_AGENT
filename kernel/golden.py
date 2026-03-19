"""Golden test runner — the regression safety net."""

import json
from pathlib import Path
from typing import Any

from kernel.config import load_dna, get_capability, DNA_DIR, BASE_DIR
from kernel.validator import validate, ValidationError

GOLDEN_DIR = BASE_DIR / "golden" / "tests"


def load_golden_tests() -> list[dict]:
    """Load all golden test fixtures from disk."""
    if not GOLDEN_DIR.exists():
        return []
    tests = []
    for f in sorted(GOLDEN_DIR.glob("*.json")):
        with open(f) as fh:
            tests.append(json.load(fh))
    return tests


def run_transform(transform_path: Path, function_name: str, input_data: dict) -> dict:
    """Run a transform function and return the output."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("transform_module", str(transform_path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fn = getattr(module, function_name)
    return fn(input_data)


def run_golden_tests(transform_path: Path | None = None, function_name: str = "transform") -> dict:
    """Run all golden tests against a transform. Returns results summary."""
    dna = load_dna()

    if transform_path is None:
        cap = get_capability(dna, "transform_invoice")
        transform_path = DNA_DIR / cap["script"]
        function_name = cap["function"]

    tests = load_golden_tests()
    if not tests:
        return {"total": 0, "passed": 0, "failed": 0, "errors": []}

    from kernel.config import load_schema
    cap = get_capability(dna, "transform_invoice")
    out_schema = load_schema(cap["output_schema"])

    passed = 0
    failed = 0
    errors = []

    for test in tests:
        test_id = test["id"]
        try:
            output = run_transform(transform_path, function_name, test["input"])

            # Always validate against output schema
            validate(output, out_schema)

            match_mode = test.get("match_mode", "exact")
            expected = test.get("expected_output")

            if match_mode == "exact" and expected:
                # Compare ignoring processed_at and raw_payload (dynamic fields)
                out_compare = {k: v for k, v in output.items() if k not in ("processed_at", "raw_payload")}
                exp_compare = {k: v for k, v in expected.items() if k not in ("processed_at", "raw_payload")}
                if out_compare != exp_compare:
                    failed += 1
                    errors.append({"test": test_id, "error": "Output mismatch", "expected": exp_compare, "got": out_compare})
                    continue
            elif match_mode == "subset" and expected:
                for k, v in expected.items():
                    if k in ("processed_at", "raw_payload"):
                        continue
                    if output.get(k) != v:
                        failed += 1
                        errors.append({"test": test_id, "error": f"Subset mismatch on key '{k}'"})
                        break
                else:
                    passed += 1
                    continue
                continue

            passed += 1

        except Exception as e:
            failed += 1
            errors.append({"test": test_id, "error": str(e)})

    return {"total": len(tests), "passed": passed, "failed": failed, "errors": errors}


def save_golden_test(test_id: str, description: str, input_data: dict, expected_output: dict, match_mode: str = "exact") -> Path:
    """Save a new golden test fixture."""
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    existing = list(GOLDEN_DIR.glob("*.json"))
    num = len(existing) + 1
    filename = f"{num:03d}_{test_id}.json"
    path = GOLDEN_DIR / filename

    test = {
        "id": test_id,
        "description": description,
        "created_from_healing": True,
        "input": input_data,
        "expected_output": expected_output,
        "match_mode": match_mode,
    }

    with open(path, "w") as f:
        json.dump(test, f, indent=2)

    return path
