from __future__ import annotations

import argparse
from pathlib import Path

from lifeops.release_validation import run_validation


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local Phase 5 release validation")
    parser.add_argument(
        "--output-dir",
        default=None,
        help="artifact directory (default: tests/phase5_results)",
    )
    args = parser.parse_args()

    report = run_validation(Path(args.output_dir) if args.output_dir else None)
    totals = report["totals"]
    print(f"Phase 5 status: {report['status']}")
    print(
        "Normal: "
        f"{totals['normal_passed']}/{totals['normal_cases']}  "
        f"Adversarial/fault: "
        f"{totals['adversarial_fault_passed']}/{totals['adversarial_fault_cases']}"
    )
    print(f"Field accuracy: {report['field_extraction']['exact_matches']}/{report['field_extraction']['checked_fields']}")
    print(f"Model calls: {report['model']['calls']}")
    if totals["failures"]:
        print("Failures: " + ", ".join(totals["failures"]))
    return 0 if report["status"] == "LOCAL_VALIDATION_PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
