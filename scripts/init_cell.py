"""Initialize a new Water Container cell."""

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from kernel.db import init_all


def main():
    print("Initializing Water Container cell...")

    # Create directories
    (BASE_DIR / "db").mkdir(exist_ok=True)
    (BASE_DIR / "lab").mkdir(exist_ok=True)
    (BASE_DIR / "golden" / "tests").mkdir(parents=True, exist_ok=True)

    # Initialize databases
    init_all()
    print("  Databases initialized")

    # Verify DNA exists
    dna_path = BASE_DIR / "dna" / "cell.yaml"
    if dna_path.exists():
        import yaml
        with open(dna_path) as f:
            dna = yaml.safe_load(f)
        print(f"  Cell: {dna['identity']['name']} v{dna['identity']['version']}")
    else:
        print("  WARNING: dna/cell.yaml not found!")

    # Run golden tests
    from kernel.golden import run_golden_tests
    results = run_golden_tests()
    print(f"  Golden tests: {results['passed']}/{results['total']} passed")

    if results["failed"] > 0:
        print(f"  FAILURES: {results['errors']}")
    else:
        print("\nCell initialized successfully. Run with:")
        print("  uvicorn api.app:app --reload")


if __name__ == "__main__":
    main()
