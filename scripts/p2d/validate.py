"""Post-build validation for the deck, result contract, and evidence map."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from .util import read_json, write_json


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: str = "", severity: str = "error") -> None:
    checks.append(
        {
            "name": name,
            "ok": bool(ok),
            "severity": severity,
            "detail": detail,
        }
    )


def _collect_contract(output_contract: Any) -> tuple[list[str], list[str]]:
    files: list[str] = []
    fields: list[str] = []
    if output_contract is None:
        return files, fields
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                if re.search(r"\.(pptx|pdf|json|md|png|csv)$", item, re.I):
                    files.append(item)
                else:
                    fields.append(item)
        return files, fields
    if not isinstance(output_contract, dict):
        return files, fields
    for key in ("files", "required_files", "artifacts", "deliverables", "outputs", "required_outputs"):
        value = output_contract.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    files.append(item)
                elif isinstance(item, dict):
                    for k in ("path", "name", "file"):
                        if isinstance(item.get(k), str):
                            files.append(item[k])
                            break
        elif isinstance(value, dict):
            for item in value.values():
                if isinstance(item, str):
                    files.append(item)
                elif isinstance(item, dict):
                    for k in ("path", "name", "file"):
                        if isinstance(item.get(k), str):
                            files.append(item[k])
                            break
    for key in ("fields", "required_fields", "result_fields", "schema_fields"):
        value = output_contract.get(key)
        if isinstance(value, list):
            fields.extend(str(item) for item in value)
        elif isinstance(value, dict):
            fields.extend(str(item) for item in value.keys())
    # A contract may itself be a flat field->description map.
    if not files and not fields:
        for key, value in output_contract.items():
            if isinstance(value, (str, dict, list)):
                fields.append(str(key))
    return files, fields


def _has_field(data: Any, field: str) -> bool:
    if isinstance(data, dict):
        if field in data:
            return True
        return any(_has_field(value, field) for value in data.values())
    if isinstance(data, list):
        return any(_has_field(value, field) for value in data)
    return False


def validate_outputs(
    output_dir: Path,
    case_id: str,
    output_contract: Any,
    template_info: Optional[dict[str, Any]] = None,
    render_report: Optional[dict[str, Any]] = None,
    evidence: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    output_dir = Path(output_dir)
    result_path = output_dir / "result.json"
    result = read_json(result_path, {})
    _check(checks, "result.json exists", result_path.exists())
    _check(checks, "result.json parses", isinstance(result, dict) and bool(result))
    if isinstance(result, dict):
        _check(checks, "result case_id matches", str(result.get("case_id")) == str(case_id), f"{result.get('case_id')} != {case_id}")
        _check(checks, "result status present", bool(result.get("status")), str(result.get("status")))
        _check(checks, "result artifacts present", isinstance(result.get("artifacts"), dict), str(type(result.get("artifacts"))))
        _check(checks, "result uncertainty present", isinstance(result.get("uncertainty"), list), "")

    # Output contract
    required_files, required_fields = _collect_contract(output_contract)
    missing_files = []
    for name in required_files:
        rel = name.replace("\\", "/").lstrip("./")
        candidates = [output_dir / rel, output_dir / Path(rel).name]
        if not any(path.exists() for path in candidates):
            missing_files.append(name)
    _check(checks, "output_contract files present", not missing_files, ", ".join(missing_files))
    missing_fields = [field for field in required_fields if not _has_field(result, field)]
    _check(checks, "output_contract fields present", not missing_fields, ", ".join(missing_fields))

    # PPTX
    pptx_candidates = list(output_dir.glob("*.pptx"))
    _check(checks, "editable PPTX present", len(pptx_candidates) == 1, ", ".join(p.name for p in pptx_candidates))
    slide_count = 0
    if pptx_candidates:
        try:
            from pptx import Presentation

            prs = Presentation(str(pptx_candidates[0]))
            slide_count = len(prs.slides)
            _check(checks, "PPTX opens", True, f"{slide_count} slides")
            _check(checks, "PPTX has slides", slide_count > 0, str(slide_count))
            missing_titles = []
            missing_notes = []
            placeholder_hits = []
            for index, slide in enumerate(prs.slides, start=1):
                title = ""
                try:
                    if slide.shapes.title is not None:
                        title = slide.shapes.title.text.strip()
                except Exception:
                    title = ""
                if not title:
                    missing_titles.append(index)
                try:
                    notes = slide.notes_slide.notes_text_frame.text.strip()
                except Exception:
                    notes = ""
                if len(notes) < 20:
                    missing_notes.append(index)
                text = " ".join(
                    shape.text for shape in slide.shapes if shape.has_text_frame
                )
                if re.search(r"\b(?:TODO|TBD|Lorem ipsum|Click to add|Sample text)\b", text, re.I):
                    placeholder_hits.append(index)
            _check(checks, "every slide has a title", not missing_titles, f"slides: {missing_titles}")
            _check(checks, "every slide has speaker notes", not missing_notes, f"slides: {missing_notes}", severity="warning")
            _check(checks, "no placeholder text", not placeholder_hits, f"slides: {placeholder_hits}")
        except Exception as exc:
            _check(checks, "PPTX opens", False, str(exc))

    # PDF and previews
    pdfs = list((output_dir / "render").glob("*.pdf"))
    _check(checks, "rendered PDF present", len(pdfs) == 1, ", ".join(p.name for p in pdfs))
    if pdfs:
        page_count = 0
        try:
            from pypdf import PdfReader

            page_count = len(PdfReader(str(pdfs[0])).pages)
        except Exception:
            pass
        _check(checks, "PDF page count matches slides", page_count == slide_count, f"{page_count} pages vs {slide_count} slides")
    previews = list((output_dir / "preview").glob("slide-*.png"))
    _check(checks, "PNG previews present", len(previews) == slide_count and slide_count > 0, f"{len(previews)} previews")
    _check(checks, "contact sheet present", (output_dir / "preview" / "contact-sheet.png").exists())

    # Evidence map
    if evidence:
        _check(checks, "evidence map covers every slide", evidence.get("summary", {}).get("slides") == slide_count)
        _check(checks, "evidence map has no errors", evidence.get("summary", {}).get("errors", 0) == 0, str(evidence.get("summary", {}).get("errors")))
        _check(
            checks,
            "numeric evidence verified",
            evidence.get("summary", {}).get("unverified_numbers", 0) == 0,
            f"{evidence.get('summary', {}).get('unverified_numbers', 0)} unverified",
            severity="warning",
        )
    else:
        _check(checks, "evidence map present", False)

    # Template preservation
    if template_info and template_info.get("mode") in {"template", "adapt"}:
        try:
            from pptx import Presentation

            prs = Presentation(str(pptx_candidates[0]))
            out_layouts = []
            for master in prs.slide_masters:
                out_layouts.extend(layout.name for layout in master.slide_layouts)
            expected = [layout.get("name") for layout in template_info.get("layouts", [])]
            _check(
                checks,
                "template layouts preserved",
                sorted(out_layouts) == sorted(expected),
                f"{len(out_layouts)} vs {len(expected)}",
                severity="warning",
            )
            _check(
                checks,
                "template slide size preserved",
                str(prs.slide_width) == str(template_info.get("slide_width")),
                f"{prs.slide_width} vs {template_info.get('slide_width')}",
            )
        except Exception as exc:
            _check(checks, "template layouts preserved", False, str(exc), severity="warning")

    # Render geometry
    if render_report:
        _check(checks, "render status ok", render_report.get("status") == "ok", str(render_report.get("status")), severity="warning")
        _check(
            checks,
            "no shapes outside slide",
            not render_report.get("shape_bounds_issues"),
            f"{len(render_report.get('shape_bounds_issues', []))} issues",
            severity="warning",
        )

    errors = [c for c in checks if not c["ok"] and c["severity"] == "error"]
    warnings = [c for c in checks if not c["ok"] and c["severity"] == "warning"]
    status = "fail" if errors else ("warn" if warnings else "pass")
    report = {
        "schema_version": "paper2deck-validation/v1",
        "case_id": case_id,
        "status": status,
        "checks": checks,
        "errors": [c["name"] + ": " + c["detail"] for c in errors],
        "warnings": [c["name"] + ": " + c["detail"] for c in warnings],
    }
    write_json(output_dir / "validation.json", report)
    return report
