#!/usr/bin/env python3
"""Re-run post-build validation on an existing output directory."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p2d.util import read_json  # noqa: E402
from p2d.validate import validate_outputs  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Validate a paper2deck output directory.")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--case-id", default=None)
    args = parser.parse_args(argv)
    output = Path(args.output)
    result = read_json(output / "result.json", {}) or {}
    case_id = args.case_id or result.get("case_id") or "case"
    output_contract = result.get("output_contract")
    template_info = read_json(output / "template_report.json", None)
    render_report = read_json(output / "render_report.json", None)
    evidence = read_json(output / "evidence_map.json", None)
    report = validate_outputs(output, case_id, output_contract, template_info, render_report, evidence)
    print(json.dumps({"status": report["status"], "errors": report["errors"], "warnings": report["warnings"]}, ensure_ascii=False, indent=2))
    return 0 if report["status"] != "fail" else 1


if __name__ == "__main__":
    raise SystemExit(main())
