#!/usr/bin/env python3
"""Inspect an input case before building: source, template, constraints, contract."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p2d.case import load_case  # noqa: E402
from p2d.extract import extract_paper, save_digest  # noqa: E402
from p2d.util import ensure_dir  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Inspect a paper2deck case.")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--case", default=None)
    parser.add_argument("--digest", action="store_true", help="Also extract the paper and write paper_digest.json.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    case = load_case(Path(args.input), Path(args.output), Path(args.case) if args.case else None)
    payload = case.to_dict()
    if args.digest and case.paper:
        ensure_dir(Path(args.output))
        paper = extract_paper(case.paper, Path(args.output) / "assets")
        payload["paper_summary"] = {
            "title": paper.title,
            "authors": paper.authors,
            "pages": paper.page_count,
            "sections": [{"key": s.key, "heading": s.heading, "page": s.start_page} for s in paper.sections],
            "figures": [{"label": f.label, "page": f.page, "asset": bool(f.asset)} for f in paper.figures],
            "warnings": paper.warnings,
        }
        save_digest(paper, Path(args.output))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
