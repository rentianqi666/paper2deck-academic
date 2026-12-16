"""Page-level evidence mapping and numeric/citation fidelity checks."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from .extract import Paper
from .util import (
    NUMBER_RE,
    canonical_number,
    clip_text,
    normalize_text,
    numeric_tokens,
    text_key,
    write_json,
    write_text,
)


def _find_number(paper: Paper, token: str) -> Optional[dict[str, Any]]:
    value, unit = canonical_number(token)
    candidates = []
    for item in paper.numeric_index:
        item_value, item_unit = canonical_number(item["token"])
        if item_value == value and (not unit or not item_unit or unit == item_unit):
            candidates.append(item)
    if candidates:
        # Prefer a results/analysis sentence over a setup mention.
        candidates.sort(key=lambda item: (item.get("section") not in {"results", "analysis"}, item.get("page", 0)))
        return candidates[0]
    # Fall back to a page containing the raw numeric value.
    if value:
        for page in paper.pages:
            if re.search(r"(?<![\d.])" + re.escape(value) + r"(?![\d])", page.text.replace(",", "")):
                return {"token": token, "sentence": clip_text(page.text[:500], 300), "page": page.number, "section": "page"}
    return None


def _figure_labels(paper: Paper) -> dict[str, Any]:
    return {f.label.lower(): f for f in paper.figures}


def _section_labels(paper: Paper) -> set[str]:
    return {s.heading.lower() for s in paper.sections} | {s.key for s in paper.sections}


def _find_quote_bbox(paper: Paper, quote: str, page: Optional[int]) -> Optional[dict[str, Any]]:
    """Locate the text block that contains a quoted sentence, when geometry exists."""
    key = text_key(quote)
    if not key or len(key) < 12:
        return None
    pages = [p for p in paper.pages if p.number == page] + [p for p in paper.pages if p.number != page]
    for current in pages:
        for block in current.blocks:
            if not block.bbox:
                continue
            block_key = text_key(block.text)
            if not block_key:
                continue
            if key in block_key or block_key in key:
                return {"page": current.number, "bbox": list(block.bbox)}
    return None


def build_evidence_map(plan: dict[str, Any], paper: Paper, output_dir: Path) -> dict[str, Any]:
    paper_key = text_key(paper.full_text)
    figure_map = _figure_labels(paper)
    section_labels = _section_labels(paper)
    slide_entries = []
    total_warnings = []
    total_errors = []

    for index, slide in enumerate(plan.get("slides", []), start=1):
        sources = []
        warnings = []
        errors = []
        for item in slide.get("evidence", []):
            if not item:
                continue
            kind = item.get("kind", "page")
            label = item.get("label", "")
            page = item.get("page")
            quote = item.get("quote", "")
            source = {
                "kind": kind,
                "label": label,
                "page": page,
                "source_file": paper.source.name,
                "source_page": page,
                "quote": quote,
                "quote_bbox": None,
                "verified": True,
                "support_type": "context_only" if kind == "page" else "direct",
                "figure_label": label if kind in {"figure", "table"} else None,
                "figure_bbox": None,
                "value": None,
                "unit": None,
                "condition": None,
                "scope": slide.get("title", ""),
                "uncertainty": None,
                "note": "",
            }
            if kind in {"figure", "table"}:
                figure = figure_map.get(label.lower())
                if not figure:
                    errors.append(f"unknown {kind} label: {label}")
                    source["verified"] = False
                else:
                    source["asset"] = figure.asset
                    source["caption"] = figure.caption
                    source["figure_bbox"] = list(figure.bbox) if figure.bbox else None
                    source["figure_page"] = figure.page
                    if figure.page != page:
                        warnings.append(f"{label} page {page} != detected page {figure.page}")
                        source["note"] = f"caption detected on page {figure.page}"
            elif kind == "section":
                if label.lower() not in section_labels:
                    warnings.append(f"section label not found: {label}")
                    source["verified"] = False
                    source["support_type"] = "unverified"
                if quote and text_key(quote) and text_key(quote) not in paper_key:
                    # Allow quotes that are a caption or a heading.
                    if not any(text_key(quote) in text_key(f.quote) for f in paper.figures):
                        warnings.append(f"section quote not found verbatim on p.{page}")
                        source["note"] = "quote not found verbatim; check page/caption"
                        source["support_type"] = "indirect"
            elif kind == "number":
                found = _find_number(paper, label)
                if not found:
                    errors.append(f"number not found in paper: {label}")
                    source["verified"] = False
                    source["support_type"] = "unverified"
                else:
                    source["page"] = found.get("page", page)
                    source["source_page"] = source["page"]
                    source["quote"] = found.get("sentence", quote)
                    source["condition"] = clip_text(found.get("sentence", ""), 300)
                    value, unit = canonical_number(label)
                    source["value"] = value
                    source["unit"] = unit
            elif kind == "page":
                if isinstance(page, int) and not (1 <= page <= paper.page_count):
                    errors.append(f"page {page} outside 1..{paper.page_count}")
                    source["verified"] = False
                    source["support_type"] = "unverified"
            if not source["verified"]:
                source["support_type"] = "unverified"
            if kind == "figure" or kind == "table":
                source["condition"] = source.get("caption", "")
            if source.get("note"):
                source["uncertainty"] = source["note"]
                if source["support_type"] == "direct":
                    source["support_type"] = "indirect"
            quote_bbox = _find_quote_bbox(paper, source.get("quote", ""), source.get("source_page"))
            if quote_bbox:
                source["quote_bbox"] = quote_bbox["bbox"]
                source["quote_bbox_page"] = quote_bbox["page"]
            sources.append(source)

        # Every numeric token on the slide must be traceable.
        text = slide.get("title", "") + " " + " ".join(slide.get("bullets", []))
        numbers = []
        for token in numeric_tokens(text):
            found = _find_number(paper, token)
            slide_value, slide_unit = canonical_number(token)
            found_unit = canonical_number(found["token"])[1] if found else ""
            unit_verified = bool(found) and (not slide_unit or not found_unit or slide_unit == found_unit)
            numbers.append(
                {
                    "token": token,
                    "value": slide_value,
                    "unit": slide_unit,
                    "verified": bool(found),
                    "unit_verified": unit_verified,
                    "page": found.get("page") if found else None,
                    "source_file": paper.source.name,
                    "source_quote": clip_text(found.get("sentence", ""), 260) if found else "",
                    "condition": clip_text(found.get("sentence", ""), 260) if found else "",
                    "support_type": "direct" if found else "unverified",
                }
            )
            if not found:
                warnings.append(f"number not traced: {token}")

        # Figure/table labels mentioned in prose must exist.
        for match in re.finditer(r"\b(Figure|Fig\.?|Table)\s*([0-9]{1,2}[A-Za-z]?)\b", text):
            label = f"{'Table' if match.group(1).lower().startswith('table') else 'Figure'} {match.group(2)}"
            if label.lower() not in figure_map:
                warnings.append(f"prose mentions missing {label}")

        entry = {
            "slide": index,
            "slide_id": f"slide_{index:02d}",
            "claim_id": f"claim_{index:02d}",
            "kind": slide.get("kind"),
            "title": slide.get("title"),
            "claim": slide.get("claim"),
            "sources": sources,
            "numbers": numbers,
            "speaker_notes": slide.get("notes", ""),
            "warnings": warnings,
            "errors": errors,
            "support_types": _count_sources(sources),
        }
        slide_entries.append(entry)
        total_warnings.extend(f"slide {index}: {w}" for w in warnings)
        total_errors.extend(f"slide {index}: {e}" for e in errors)

    result = {
        "schema_version": "paper2deck-evidence/v1",
        "case_id": plan.get("case_id"),
        "paper": {
            "source": paper.source.name,
            "title": paper.title,
            "page_count": paper.page_count,
            "figure_count": len(paper.figures),
        },
        "summary": {
            "slides": len(slide_entries),
            "sourced_slides": sum(1 for entry in slide_entries if entry["sources"]),
            "verified_numbers": sum(1 for entry in slide_entries for n in entry["numbers"] if n["verified"]),
            "unverified_numbers": sum(1 for entry in slide_entries for n in entry["numbers"] if not n["verified"]),
            "warnings": len(total_warnings),
            "errors": len(total_errors),
            "support_types": _count_sources([s for entry in slide_entries for s in entry["sources"]]),
            "sources_with_bbox": sum(
                1 for entry in slide_entries for s in entry["sources"] if s.get("quote_bbox") or s.get("figure_bbox")
            ),
        },
        "slides": slide_entries,
        "warnings": total_warnings,
        "errors": total_errors,
    }
    write_json(output_dir / "evidence_map.json", result)
    write_text(output_dir / "evidence_map.md", _evidence_markdown(result))
    return result


def _count_sources(sources: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {"direct": 0, "indirect": 0, "context_only": 0, "unverified": 0}
    for source in sources:
        key = str(source.get("support_type") or "unverified")
        counts[key] = counts.get(key, 0) + 1
    return counts


def _evidence_markdown(evidence: dict[str, Any]) -> str:
    lines = [
        f"# Evidence map — {evidence.get('case_id', 'case')}",
        "",
        f"Paper: **{evidence['paper']['title'] or 'untitled'}** · {evidence['paper']['page_count']} pages · "
        f"{evidence['paper']['figure_count']} figures/tables",
        "",
        "Every slide is mapped to a page, section, figure/table, or numeric source in the provided PDF. "
        "Quotes are verbatim from the extraction unless marked otherwise.",
        "",
        f"Support types: {evidence.get('summary', {}).get('support_types', {})} · "
        f"sources with bbox geometry: {evidence.get('summary', {}).get('sources_with_bbox', 0)}",
        "",
    ]
    for entry in evidence["slides"]:
        lines.append(f"## Slide {entry['slide']:02d} — {entry['title']}")
        lines.append("")
        lines.append(f"- Claim: {entry.get('claim') or entry['title']}")
        if entry["sources"]:
            for source in entry["sources"]:
                lines.append(
                    f"- {source['kind'].title()}: **{source['label']}** (p. {source['page']})"
                    + (f" · {source.get('support_type', 'unverified')}")
                    + (f" — {source['quote']}" if source.get("quote") else "")
                )
        else:
            lines.append("- No explicit source attached.")
        if entry["numbers"]:
            verified = [n for n in entry["numbers"] if n["verified"]]
            unverified = [n for n in entry["numbers"] if not n["verified"]]
            if verified:
                lines.append("- Numbers: " + "; ".join(f"{n['token']} (p. {n['page']})" for n in verified))
            if unverified:
                lines.append("- Unverified numbers: " + ", ".join(n["token"] for n in unverified))
        if entry["warnings"] or entry["errors"]:
            for warning in entry["warnings"]:
                lines.append(f"- Check: {warning}")
            for error in entry["errors"]:
                lines.append(f"- Error: {error}")
        lines.append("")
    return "\n".join(lines)


def build_speaker_notes(plan: dict[str, Any], output_dir: Path) -> Path:
    lines = [f"# Speaker notes — {plan.get('deck_title', '')}", ""]
    for index, slide in enumerate(plan.get("slides", []), start=1):
        lines.append(f"## Slide {index:02d} — {slide.get('title', '')}")
        lines.append("")
        lines.append(slide.get("notes", "").strip() or "(no notes)")
        lines.append("")
    path = output_dir / "speaker_notes.md"
    write_text(path, "\n".join(lines))
    return path
