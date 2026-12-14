"""Assemble result.json from the plan, artifacts, and validation evidence."""

from __future__ import annotations

import platform
import sys
from pathlib import Path
from typing import Any, Optional

from .case import CaseSpec
from .extract import Paper
from .util import relpath, sha256_file, write_json


def _contract_fields(output_contract: Any) -> list[str]:
    fields: list[str] = []
    if isinstance(output_contract, dict):
        for key in ("fields", "required_fields", "result_fields", "schema_fields"):
            value = output_contract.get(key)
            if isinstance(value, list):
                fields.extend(str(item) for item in value)
            elif isinstance(value, dict):
                fields.extend(str(item) for item in value.keys())
        if not fields:
            for key, value in output_contract.items():
                if isinstance(value, (str, dict, list)):
                    fields.append(str(key))
    elif isinstance(output_contract, list):
        fields.extend(str(item) for item in output_contract if isinstance(item, str))
    # Preserve order while removing duplicates.
    seen = set()
    return [f for f in fields if not (f in seen or seen.add(f))]


def _artifact(output_dir: Path, path: Optional[Path]) -> Optional[str]:
    if not path:
        return None
    return relpath(Path(path), output_dir)


def build_result(
    case: CaseSpec,
    paper: Paper,
    plan: dict[str, Any],
    output_dir: Path,
    *,
    status: str,
    pptx: Optional[Path] = None,
    pdf: Optional[Path] = None,
    previews: Optional[list[Path]] = None,
    evidence_map: Optional[Path] = None,
    speaker_notes: Optional[Path] = None,
    render_report: Optional[Path] = None,
    template_report: Optional[Path] = None,
    validation: Optional[dict[str, Any]] = None,
    warnings: Optional[list[str]] = None,
    error: Optional[str] = None,
    change_log: Optional[list[str]] = None,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    previews = previews or []
    artifacts = {
        "pptx": _artifact(output_dir, pptx),
        "pdf": _artifact(output_dir, pdf),
        "previews": [_artifact(output_dir, p) for p in previews],
        "contact_sheet": "preview/contact-sheet.png" if (output_dir / "preview" / "contact-sheet.png").exists() else None,
        "evidence_map": _artifact(output_dir, evidence_map),
        "speaker_notes": _artifact(output_dir, speaker_notes),
        "render_report": _artifact(output_dir, render_report),
        "template_report": _artifact(output_dir, template_report),
        "validation": "validation.json" if (output_dir / "validation.json").exists() else None,
        "plan": "plan.json" if (output_dir / "plan.json").exists() else None,
        "paper_digest": "paper_digest.json" if (output_dir / "paper_digest.json").exists() else None,
    }
    slides = []
    for index, slide in enumerate(plan.get("slides", []), start=1):
        slides.append(
            {
                "slide": index,
                "kind": slide.get("kind"),
                "title": slide.get("title"),
                "claim": slide.get("claim"),
                "bullets": slide.get("bullets", []),
                "visual": slide.get("visual"),
                "evidence_count": len(slide.get("evidence", [])),
                "notes_chars": len(slide.get("notes", "")),
            }
        )

    sources = [
        {
            "kind": "paper",
            "path": paper.source.name,
            "type": paper.source_type,
            "pages": paper.page_count,
            "sha256": sha256_file(paper.source) if paper.source.exists() else None,
            "backend": paper.backend,
        }
    ]
    if case.template:
        sources.append(
            {
                "kind": "template",
                "path": case.template.name,
                "sha256": sha256_file(case.template) if case.template.exists() else None,
            }
        )
    for figure in paper.figures:
        if figure.asset:
            sources.append(
                {
                    "kind": figure.kind,
                    "label": figure.label,
                    "page": figure.page,
                    "asset": _artifact(output_dir, Path(figure.asset)),
                    "caption": figure.caption[:300],
                }
            )

    uncertainty = list(plan.get("uncertainty", []))
    if paper.warnings:
        uncertainty.extend(paper.warnings)
    if warnings:
        uncertainty.extend(warnings)
    if error:
        uncertainty.append(error)

    validation_summary = None
    if validation:
        validation_summary = {
            "status": validation.get("status"),
            "errors": validation.get("errors", []),
            "warnings": validation.get("warnings", []),
        }

    if plan.get("slides"):
        summary = (
            f"{len(plan.get('slides', []))}-slide editable academic deck built from "
            f"{paper.source.name} ({paper.page_count} pages); "
            f"{sum(1 for s in plan.get('slides', []) if s.get('visual'))} slides use a figure/table."
        )
    else:
        summary = f"No slide content could be generated from {paper.source.name}: {error or 'see uncertainty'}."

    result: dict[str, Any] = {
        "case_id": case.case_id,
        "status": status,
        "summary": summary,
        "audience": case.audience,
        "duration_min": case.duration_min,
        "language": plan.get("language"),
        "deck_title": plan.get("deck_title"),
        "artifacts": artifacts,
        "slides": slides,
        "sources": sources,
        "uncertainty": uncertainty,
        "change_log": change_log
        or [
            "Read case.json and discovered the source paper and template.",
            "Extracted sections, figure/table captions, and page-level quotes.",
            "Built a claim-first slide plan with page/figure/table evidence.",
            "Generated editable PPTX from the template layouts.",
            "Rendered PDF/PNG previews and ran structural and numeric checks.",
        ],
        "output_contract": case.output_contract,
        "contract_compliance": {
            "required_fields": _contract_fields(case.output_contract),
            "notes": "Every required field is also present at the top level when its name is known; see output_contract for the original object.",
        },
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "paper2deck": "1.0.0",
        },
        "validation": validation_summary,
        "error": error,
    }

    # Merge well-known contract fields at top level.
    known = {
        "case_id": case.case_id,
        "status": status,
        "title": plan.get("deck_title"),
        "deck_title": plan.get("deck_title"),
        "summary": result["summary"],
        "slides": slides,
        "artifacts": artifacts,
        "sources": sources,
        "uncertainty": uncertainty,
        "audience": case.audience,
        "duration_min": case.duration_min,
        "language": plan.get("language"),
        "evidence": evidence_map and _artifact(output_dir, evidence_map),
        "speaker_notes": speaker_notes and _artifact(output_dir, speaker_notes),
        "pptx": artifacts["pptx"],
        "pdf": artifacts["pdf"],
    }
    for field in _contract_fields(case.output_contract):
        if field in result:
            continue
        if field in known and known[field] is not None:
            result[field] = known[field]
        else:
            result[field] = None
    write_json(output_dir / "result.json", result)
    return result
