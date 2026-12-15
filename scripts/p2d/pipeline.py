"""End-to-end paper2deck pipeline used by the CLI and the Skill."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Optional

from .case import CaseSpec, load_case, write_case_snapshot
from .contract import build_result
from .deck import DeckBuilder
from .evidence import build_evidence_map, build_speaker_notes
from .extract import extract_paper, save_digest
from .plan import build_plan, validate_plan
from .render import render_deck
from .util import (
    ensure_dir,
    log,
    read_json,
    relpath,
    sha256_file,
    write_json,
    write_text,
)
from .validate import validate_outputs


def _write_initial_result(case: CaseSpec, output_dir: Path, status: str = "running") -> None:
    write_json(
        output_dir / "result.json",
        {
            "case_id": case.case_id,
            "status": status,
            "summary": "paper2deck run in progress",
            "artifacts": {},
            "uncertainty": [],
            "output_contract": case.output_contract,
        },
    )


def _source_manifest(case: CaseSpec, paper, output_dir: Path) -> dict[str, Any]:
    manifest = {
        "schema_version": "paper2deck-source/v1",
        "case_id": case.case_id,
        "paper": {
            "path": str(paper.source),
            "name": paper.source.name,
            "sha256": sha256_file(paper.source) if paper.source.exists() else None,
            "pages": paper.page_count,
            "backend": paper.backend,
            "source_type": paper.source_type,
        },
        "template": None,
        "starting_deck": None,
        "figures": [],
        "case_json": str(case.case_json) if case.case_json else None,
    }
    if case.template:
        manifest["template"] = {
            "path": str(case.template),
            "name": case.template.name,
            "sha256": sha256_file(case.template),
        }
    if case.starting_deck:
        manifest["starting_deck"] = {
            "path": str(case.starting_deck),
            "name": case.starting_deck.name,
            "sha256": sha256_file(case.starting_deck),
        }
    for figure in paper.figures:
        manifest["figures"].append(
            {
                "label": figure.label,
                "kind": figure.kind,
                "page": figure.page,
                "caption": figure.caption[:500],
                "asset": relpath(Path(figure.asset), output_dir) if figure.asset else None,
                "asset_sha256": sha256_file(Path(figure.asset)) if figure.asset and Path(figure.asset).exists() else None,
            }
        )
    write_json(output_dir / "source_manifest.json", manifest)
    return manifest


def _run_report(
    case: CaseSpec,
    paper,
    plan: dict[str, Any],
    output_dir: Path,
    *,
    status: str,
    render: Optional[dict[str, Any]],
    validation: Optional[dict[str, Any]],
    evidence: Optional[dict[str, Any]],
    warnings: list[str],
    seconds: float,
) -> None:
    lines = [
        f"# Run report — {case.case_id}",
        "",
        f"- Status: **{status}**",
        f"- Paper: `{paper.source.name}` ({paper.page_count} pages, backend `{paper.backend}`)",
        f"- Template: `{case.template.name}`" if case.template else "- Template: none (clean fallback theme)",
        f"- Starting deck: `{case.starting_deck.name}`" if case.starting_deck else "- Starting deck: none",
        f"- Mode: `{case.mode}`",
        f"- Plan source: `{plan.get('plan_source', 'unknown')}`",
        f"- Slides: {len(plan.get('slides', []))} (cap {plan.get('max_slides')})",
        f"- Runtime: {seconds:.1f}s",
        "",
        "## Artifacts",
        "",
    ]
    for path in sorted(output_dir.glob("*.pptx")) + sorted((output_dir / "render").glob("*.pdf")):
        lines.append(f"- `{relpath(path, output_dir)}` ({path.stat().st_size / 1024:.1f} KB)")
    previews = sorted((output_dir / "preview").glob("slide-*.png"))
    if previews:
        lines.append(f"- `preview/` ({len(previews)} PNGs + contact sheet)")
    for name in ("evidence_map.json", "evidence_map.md", "speaker_notes.md", "result.json", "validation.json"):
        path = output_dir / name
        if path.exists():
            lines.append(f"- `{name}`")
    lines += [
        "",
        "## Render",
        "",
    ]
    if render:
        lines.append(f"- Status: `{render.get('status')}`")
        lines.append(f"- Converter: `{render.get('conversion', {}).get('tool')}`")
        lines.append(f"- PDF pages: {render.get('page_count')} / slides {render.get('slide_count')}")
        lines.append(f"- Preview tool: `{render.get('preview_tool')}`")
        if render.get("warnings"):
            for warning in render["warnings"]:
                lines.append(f"- Warning: {warning}")
    else:
        lines.append("- Rendering skipped.")
    lines += ["", "## Validation", ""]
    if validation:
        lines.append(f"- Status: `{validation.get('status')}`")
        for error in validation.get("errors", []):
            lines.append(f"- Error: {error}")
        for warning in validation.get("warnings", []):
            lines.append(f"- Warning: {warning}")
    else:
        lines.append("- Validation not run.")
    lines += ["", "## Evidence", ""]
    if evidence:
        summary = evidence.get("summary", {})
        lines.append(f"- Slides with a source: {summary.get('sourced_slides')} / {summary.get('slides')}")
        lines.append(f"- Verified numbers: {summary.get('verified_numbers')}")
        lines.append(f"- Unverified numbers: {summary.get('unverified_numbers')}")
        lines.append(f"- Evidence errors: {summary.get('errors')}")
        lines.append(f"- Evidence warnings: {summary.get('warnings')}")
    else:
        lines.append("- Evidence map not built.")
    lines += ["", "## Limitations and uncertainty", ""]
    uncertainty = list(plan.get("uncertainty", [])) + list(paper.warnings) + list(warnings)
    if uncertainty:
        for item in dict.fromkeys(uncertainty):
            lines.append(f"- {item}")
    else:
        lines.append("- None recorded.")
    lines += ["", "## Reproduce", ""]
    lines.append("```bash")
    lines.append(f"python scripts/paper2deck.py --input {case.root} --output {output_dir}")
    lines.append("```")
    write_text(output_dir / "run_report.md", "\n".join(lines))


def _minimal_error_deck(case: CaseSpec, output_path: Path, message: str) -> bool:
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt

        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        box = slide.shapes.add_textbox(Inches(0.8), Inches(2.2), Inches(11.7), Inches(2.0))
        tf = box.text_frame
        tf.word_wrap = True
        tf.text = "Unable to build the deck from the supplied source"
        tf.paragraphs[0].runs[0].font.size = Pt(30)
        tf.paragraphs[0].runs[0].font.bold = True
        note = slide.shapes.add_textbox(Inches(0.8), Inches(4.2), Inches(11.7), Inches(1.6))
        note.text_frame.word_wrap = True
        note.text_frame.text = message
        ensure_dir(output_path.parent)
        prs.save(str(output_path))
        return True
    except Exception:
        return False


def _contract_names(output_contract: Any) -> list[str]:
    names: list[str] = []
    if isinstance(output_contract, list):
        names.extend(item for item in output_contract if isinstance(item, str))
    elif isinstance(output_contract, dict):
        for key in ("files", "required_files", "artifacts", "deliverables", "outputs", "required_outputs"):
            value = output_contract.get(key)
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        names.append(item)
                    elif isinstance(item, dict):
                        for k in ("path", "name", "file"):
                            if isinstance(item.get(k), str):
                                names.append(item[k])
                                break
            elif isinstance(value, dict):
                for item in value.values():
                    if isinstance(item, str):
                        names.append(item)
                    elif isinstance(item, dict):
                        for k in ("path", "name", "file"):
                            if isinstance(item.get(k), str):
                                names.append(item[k])
                                break
    return [name for name in names if Path(name).suffix.lower() in {".pptx", ".pdf", ".json", ".md", ".png"}]


def _publish_aliases(case: CaseSpec, output_dir: Path, deck: Path, pdf: Optional[Path]) -> None:
    """Make the canonical artifacts available under the contract's file names."""
    targets: list[tuple[str, Path]] = []
    if pdf:
        targets.append((f"{case.case_id}.pdf", pdf))
    targets.append((f"{case.case_id}.pptx", deck))
    for name in _contract_names(case.output_contract):
        suffix = Path(name).suffix.lower()
        if suffix == ".pdf" and pdf:
            targets.append((name, pdf))
        elif suffix == ".pptx":
            targets.append((name, deck))
    for name, source in targets:
        if not source or not source.exists():
            continue
        target = output_dir / name
        try:
            if target.resolve() == source.resolve():
                continue
        except Exception:
            pass
        ensure_dir(target.parent)
        shutil.copy2(source, target)


def _build_plan_request(case: CaseSpec, paper, plan: dict[str, Any]) -> dict[str, Any]:
    """Machine-readable brief for the LLM planning pass."""
    evidence_catalog: list[dict[str, Any]] = []
    seen: set[tuple[str, str, Any]] = set()
    for slide in plan.get("slides", []):
        for item in slide.get("evidence", []) or []:
            key = (str(item.get("kind")), str(item.get("label")), item.get("page"))
            if key in seen:
                continue
            seen.add(key)
            evidence_catalog.append(
                {
                    "id": f"E{len(evidence_catalog) + 1:02d}",
                    "kind": item.get("kind"),
                    "label": item.get("label"),
                    "page": item.get("page"),
                    "quote": item.get("quote", ""),
                }
            )
    return {
        "schema_version": "paper2deck-plan-request/v1",
        "case_id": case.case_id,
        "stage": "narrative_planning",
        "instructions": [
            "Write one defensible, audience-facing claim per slide; the title is the claim, not a section label.",
            "Use 2-4 short bullets per content slide; do not paste whole paper paragraphs.",
            "Select figures/tables only from the supplied catalog; keep their exact labels and pages.",
            "Use only numbers and units that appear in paper_digest.json / evidence_catalog; never invent facts.",
            "Speaker notes must explain transition, evidence, qualification, and next-slide link; do not repeat bullets.",
            "Respect the audience, duration, slide cap, language, and required points.",
            "If evidence is insufficient, say so in uncertainty rather than inventing a claim.",
        ],
        "constraints": {
            "audience": case.audience,
            "duration_min": case.duration_min,
            "slide_min": case.slide_min,
            "slide_max": plan.get("max_slides") or case.slide_max,
            "language": plan.get("language"),
            "required_points": case.required_points,
            "forbidden": case.forbidden,
        },
        "paper": {
            "source": paper.source.name,
            "title": paper.title,
            "authors": paper.authors,
            "page_count": paper.page_count,
            "backend": paper.backend,
        },
        "figures": [figure.to_dict() for figure in paper.figures],
        "evidence_catalog": evidence_catalog,
        "recommended_slide_count": plan.get("slide_count"),
        "draft_plan_path": "plan.json",
        "schema": "references/slide-plan-schema.md",
        "output": "Rewrite /app/output/plan.json in place, then run --stage build --plan /app/output/plan.json.",
    }


def _write_plan_worksheet(case: CaseSpec, plan: dict[str, Any], output_dir: Path) -> Path:
    lines = [
        f"# Planning worksheet — {case.case_id}",
        "",
        "The default path is **extract → LLM narrative → build**. The draft below",
        "is only a fallback. Rewrite it into claim-first slides before building.",
        "",
        f"- Audience: {case.audience}",
        f"- Duration: {case.duration_min} min",
        f"- Slide cap: {plan.get('max_slides')}",
        f"- Language: {plan.get('language')}",
        f"- Paper: {plan.get('deck_title')}",
        "",
        "Rules: one claim per slide; 2–4 short bullets; every bullet has a source;",
        "numbers/units/figure labels must exist in the digest; notes = transition +",
        "evidence explanation + qualification + next slide.",
        "",
        "| # | kind | current draft title | evidence | to rewrite |",
        "|-|-|-|-|-|",
    ]
    for idx, slide in enumerate(plan.get("slides", []), start=1):
        evidence = "; ".join(
            f"{item.get('label')} (p.{item.get('page')})"
            for item in slide.get("evidence", [])[:3]
            if item
        )
        lines.append(
            f"| {idx} | {slide.get('kind')} | {slide.get('title', '').replace('|', '/')} | {evidence.replace('|', '/')} | title / bullets / notes |"
        )
    lines += [
        "",
        "## Claim patterns",
        "",
        "- Motivation: `<observed limitation> constrains <goal>`",
        "- Method: `<method> combines <mechanism> to <goal>`",
        "- Results: `<metric> reaches <value> on <dataset> (vs <baseline>)`",
        "- Limitation: `<claim> is bounded by <condition>`",
        "- Conclusion: `<main trade-off or takeaway>`",
        "",
        "Do not write ‘Method: …’, ‘Results: …’, or a truncated paper sentence as the title.",
    ]
    path = output_dir / "plan_worksheet.md"
    write_text(path, "\n".join(lines))
    return path


def run(args: argparse.Namespace) -> int:
    started = time.time()
    input_dir = Path(args.input).resolve() if args.input else None
    case = load_case(input_dir, Path(args.output).resolve() if args.output else None, Path(args.case).resolve() if args.case else None)
    if args.max_slides:
        case.slide_max = int(args.max_slides)
    if args.language:
        case.language = str(args.language).lower()[:2]
    if args.audience:
        case.audience = args.audience
    output_dir = ensure_dir(case.output_dir or Path.cwd() / "output")
    assets_dir = ensure_dir(Path(args.assets_dir).resolve() if args.assets_dir else output_dir / "assets")
    warnings: list[str] = list(case.warnings)
    write_case_snapshot(case, output_dir)
    _write_initial_result(case, output_dir)

    if not case.paper:
        message = "No paper source (PDF/DOCX/TEX/TXT) was found under the input directory."
        deck_path = output_dir / f"{case.case_id}.pptx"
        _minimal_error_deck(case, deck_path, message)
        plan = {
            "case_id": case.case_id,
            "deck_title": case.title_hint or f"Case {case.case_id}",
            "language": case.language,
            "slides": [],
            "uncertainty": [message],
        }
        build_result(
            case,
            type("P", (), {"source": case.root / "missing.pdf", "source_type": "none", "page_count": 0, "figures": [], "warnings": [message], "backend": "none"})(),
            plan,
            output_dir,
            status="failed",
            pptx=deck_path,
            warnings=warnings,
            error=message,
        )
        print(json.dumps({"status": "failed", "case_id": case.case_id, "error": message}, ensure_ascii=False, indent=2))
        return 2

    log(f"[paper2deck] paper={case.paper}")
    paper = extract_paper(case.paper, assets_dir)
    warnings.extend(paper.warnings)
    save_digest(paper, output_dir)

    if args.stage == "extract" or args.extract_only:
        draft = build_plan(paper, case)
        draft["plan_source"] = "auto_draft"
        write_json(output_dir / "plan.json", draft)
        request = _build_plan_request(case, paper, draft)
        write_json(output_dir / "plan_request.json", request)
        worksheet = _write_plan_worksheet(case, draft, output_dir)
        write_json(
            output_dir / "result.json",
            {
                "case_id": case.case_id,
                "status": "extracted",
                "summary": "Extraction and evidence catalog complete; plan.json is a draft for the LLM narrative pass.",
                "artifacts": {
                    "paper_digest": "paper_digest.json",
                    "plan": "plan.json",
                    "plan_request": "plan_request.json",
                    "plan_worksheet": worksheet.name,
                },
                "uncertainty": warnings,
                "output_contract": case.output_contract,
            },
        )
        print(
            json.dumps(
                {
                    "status": "extracted",
                    "case_id": case.case_id,
                    "plan": str(output_dir / "plan.json"),
                    "plan_request": str(output_dir / "plan_request.json"),
                    "worksheet": str(worksheet),
                    "next": "Rewrite plan.json with claim-first titles/notes, then run --stage build --plan plan.json.",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    plan_path = Path(args.plan).resolve() if args.plan else None
    if plan_path is None and args.stage == "build" and (output_dir / "plan.json").exists():
        plan_path = output_dir / "plan.json"
    if plan_path:
        plan = read_json(plan_path, None)
        if not isinstance(plan, dict):
            plan = build_plan(paper, case)
            plan["plan_source"] = "auto_fallback"
            warnings.append(f"custom plan could not be read: {plan_path}")
        else:
            plan.setdefault("case_id", case.case_id)
            plan.setdefault("language", case.language)
            plan.setdefault("slides", [])
            plan.setdefault("uncertainty", [])
            plan["plan_source"] = "custom_or_llm"
            errors = validate_plan(plan, paper)
            if errors:
                warnings.extend(f"custom plan: {error}" for error in errors)
            critical = any(
                "plan has no slides" in error
                or "missing title" in error
                or "missing speaker notes" in error
                or "missing evidence" in error
                for error in errors
            )
            if critical:
                warnings.append("Custom plan is structurally incomplete; using the automatic plan as a safe fallback.")
                plan = build_plan(paper, case)
                plan["plan_source"] = "auto_fallback"
            elif case.slide_max and len(plan.get("slides", [])) > int(case.slide_max):
                kept = list(plan["slides"])[: int(case.slide_max)]
                conclusion = next((s for s in plan["slides"] if s.get("kind") == "conclusion"), None)
                if conclusion is not None and not any(s.get("kind") == "conclusion" for s in kept):
                    kept[-1] = conclusion
                plan["slides"] = kept
                plan["slide_count"] = len(kept)
                warnings.append(
                    f"Custom plan had more than {case.slide_max} slides; kept the cap and protected the conclusion."
                )
    else:
        plan = build_plan(paper, case)
        plan["plan_source"] = "auto_fallback"
        warnings.append("No plan was supplied; used the rule-based fallback plan.")

    # A paper with no text cannot support a claim-first deck; produce a minimal
    # honest artifact rather than inventing content.
    if not any(section.sentences for section in paper.sections) and not paper.abstract and not paper.title:
        message = "The source was found but no text could be extracted (encrypted, scanned without OCR, or unsupported layout)."
        deck_path = output_dir / f"{case.case_id}.pptx"
        _minimal_error_deck(case, deck_path, message)
        plan = {
            "case_id": case.case_id,
            "deck_title": case.title_hint or f"Case {case.case_id}",
            "language": case.language,
            "slides": [],
            "uncertainty": [message],
        }
        build_result(
            case,
            paper,
            plan,
            output_dir,
            status="failed",
            pptx=deck_path,
            warnings=warnings,
            error=message,
        )
        print(json.dumps({"status": "failed", "case_id": case.case_id, "error": message}, ensure_ascii=False, indent=2))
        return 2

    write_json(output_dir / "plan.json", plan)
    write_json(output_dir / "plan_request.json", _build_plan_request(case, paper, plan))
    _write_plan_worksheet(case, plan, output_dir)
    deck_path = output_dir / f"{case.case_id}.pptx"
    template_report = output_dir / "template_report.json"
    builder = DeckBuilder(plan, case, deck_path, template_report)
    try:
        build_log = builder.build()
        warnings.extend(build_log.get("warnings", []))
        case.mode = build_log.get("mode", case.mode)
    except Exception as exc:
        warnings.append(f"template build failed ({exc}); retrying with a clean fallback theme")
        fallback_case = CaseSpec(**{**case.__dict__, "template": None, "starting_deck": None, "mode": "fallback"})
        builder = DeckBuilder(plan, fallback_case, deck_path, template_report)
        build_log = builder.build()
        warnings.extend(build_log.get("warnings", []))
        case.mode = build_log.get("mode", "fallback")

    render_report = None
    if not args.no_render:
        try:
            render_report = render_deck(deck_path, output_dir, len(plan.get("slides", [])))
            warnings.extend(render_report.get("warnings", []))
        except Exception as exc:
            warnings.append(f"rendering failed: {exc}")
    else:
        warnings.append("rendering was skipped by --no-render")

    evidence = build_evidence_map(plan, paper, output_dir)
    notes_path = build_speaker_notes(plan, output_dir)
    manifest = _source_manifest(case, paper, output_dir)

    pdf_path = Path(render_report["pdf"]) if render_report and render_report.get("pdf") else None
    _publish_aliases(case, output_dir, deck_path, pdf_path)
    canonical_pdf = output_dir / f"{case.case_id}.pdf"
    if canonical_pdf.exists():
        pdf_path = canonical_pdf
    previews = [Path(p) for p in render_report.get("previews", [])] if render_report else []
    status = "complete"
    if not pdf_path or not previews:
        status = "partial"
    if evidence.get("summary", {}).get("errors"):
        status = "partial"

    build_result(
        case,
        paper,
        plan,
        output_dir,
        status=status,
        pptx=deck_path,
        pdf=pdf_path,
        previews=previews,
        evidence_map=output_dir / "evidence_map.json",
        speaker_notes=notes_path,
        render_report=output_dir / "render_report.json",
        template_report=template_report,
        warnings=warnings,
    )

    validation = validate_outputs(
        output_dir,
        case.case_id,
        case.output_contract,
        template_info=builder.template_info,
        render_report=render_report,
        evidence=evidence,
    )
    if validation.get("status") == "fail":
        status = "partial"
    partial_reasons = (
        list(validation.get("errors", []))
        if validation.get("status") == "fail"
        else (list(warnings)[:20] if status == "partial" else [])
    )

    result = build_result(
        case,
        paper,
        plan,
        output_dir,
        status=status,
        pptx=deck_path,
        pdf=pdf_path,
        previews=previews,
        evidence_map=output_dir / "evidence_map.json",
        speaker_notes=notes_path,
        render_report=output_dir / "render_report.json",
        template_report=template_report,
        validation=validation,
        warnings=warnings,
        partial_reason=partial_reasons,
    )

    _run_report(
        case,
        paper,
        plan,
        output_dir,
        status=status,
        render=render_report,
        validation=validation,
        evidence=evidence,
        warnings=warnings,
        seconds=time.time() - started,
    )

    summary = {
        "status": status,
        "case_id": case.case_id,
        "output_dir": str(output_dir),
        "slides": len(plan.get("slides", [])),
        "pptx": str(deck_path),
        "pdf": str(pdf_path) if pdf_path else None,
        "previews": len(previews),
        "evidence_errors": evidence.get("summary", {}).get("errors"),
        "evidence_warnings": evidence.get("summary", {}).get("warnings"),
        "validation": validation.get("status"),
        "plan_source": plan.get("plan_source"),
        "mode": case.mode,
        "warnings": warnings[:20],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.strict and validation.get("status") == "fail":
        return 1
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="paper2deck",
        description="Convert a research paper into an editable, evidence-traced academic slide deck.",
    )
    parser.add_argument("--input", default=None, help="Directory containing case.json and the paper/template (default: /input or cwd).")
    parser.add_argument("--output", default=None, help="Directory for deck, previews, evidence map, and result.json (default: /app/output or ./output).")
    parser.add_argument("--case", default=None, help="Explicit case.json path.")
    parser.add_argument(
        "--stage",
        choices=["auto", "extract", "build"],
        default="auto",
        help="auto = extract+auto plan+build; extract = digest/plan_request only; build = build from --plan.",
    )
    parser.add_argument("--extract-only", action="store_true", help="Alias for --stage extract.")
    parser.add_argument("--plan", default=None, help="Use a reviewed plan.json instead of the automatic plan.")
    parser.add_argument("--assets-dir", default=None, help="Where extracted figure/table images are stored.")
    parser.add_argument("--max-slides", type=int, default=None, help="Override the case slide cap.")
    parser.add_argument("--language", default=None, help="Slide/notes language: en or zh.")
    parser.add_argument("--audience", default=None, help="Audience label for the title slide.")
    parser.add_argument("--no-render", action="store_true", help="Skip PDF/PNG rendering.")
    parser.add_argument("--strict", action="store_true", help="Exit 1 when validation fails.")
    parser.add_argument("--quiet", action="store_true", help="Suppress progress messages.")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as exc:
        log(f"[paper2deck] fatal: {exc}")
        if not args.quiet:
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
