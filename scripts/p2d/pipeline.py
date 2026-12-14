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

    if args.plan:
        plan = read_json(Path(args.plan).resolve(), None)
        if not isinstance(plan, dict):
            plan = build_plan(paper, case)
            warnings.append(f"custom plan could not be read: {args.plan}")
        else:
            plan.setdefault("case_id", case.case_id)
            plan.setdefault("language", case.language)
            plan.setdefault("slides", [])
            plan.setdefault("uncertainty", [])
            errors = validate_plan(plan, paper)
            if errors:
                warnings.extend(f"custom plan: {error}" for error in errors)
    else:
        plan = build_plan(paper, case)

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
    deck_path = output_dir / f"{case.case_id}.pptx"
    template_report = output_dir / "template_report.json"
    builder = DeckBuilder(plan, case, deck_path, template_report)
    try:
        build_log = builder.build()
        warnings.extend(build_log.get("warnings", []))
    except Exception as exc:
        warnings.append(f"template build failed ({exc}); retrying with a clean fallback theme")
        fallback_case = CaseSpec(**{**case.__dict__, "template": None, "starting_deck": None, "mode": "fallback"})
        builder = DeckBuilder(plan, fallback_case, deck_path, template_report)
        build_log = builder.build()
        warnings.extend(build_log.get("warnings", []))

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
