#!/usr/bin/env python3
"""Render an existing PPTX into PDF/PNG previews with a manifest."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p2d.render import render_deck  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Render a PPTX to PDF and PNG previews.")
    parser.add_argument("--pptx", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--slides", type=int, required=True)
    args = parser.parse_args(argv)
    report = render_deck(Path(args.pptx), Path(args.output), args.slides)
    print(json.dumps({k: v for k, v in report.items() if k not in {"previews", "text_health", "fonts"}}, ensure_ascii=False, indent=2))
    return 0 if report["status"] in {"ok", "partial"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
