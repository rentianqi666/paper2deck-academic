"""Discover the case contract, source paper, template, and output directory."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .util import (
    detect_language,
    ensure_dir,
    one_line,
    read_json,
    safe_float,
    safe_int,
    which,
    write_json,
)


@dataclass
class CaseSpec:
    case_id: str
    root: Path
    case_json: Optional[Path]
    raw: dict[str, Any]
    paper: Optional[Path]
    template: Optional[Path]
    starting_deck: Optional[Path]
    support_files: list[Path] = field(default_factory=list)
    audience: str = "academic peers"
    duration_min: Optional[float] = None
    slide_min: Optional[int] = None
    slide_max: Optional[int] = None
    language: str = "en"
    title_hint: str = ""
    required_points: list[str] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)
    output_contract: Any = None
    output_dir: Optional[Path] = None
    warnings: list[str] = field(default_factory=list)
    mode: str = "template"

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "root": str(self.root),
            "case_json": str(self.case_json) if self.case_json else None,
            "paper": str(self.paper) if self.paper else None,
            "template": str(self.template) if self.template else None,
            "starting_deck": str(self.starting_deck) if self.starting_deck else None,
            "support_files": [str(p) for p in self.support_files],
            "audience": self.audience,
            "duration_min": self.duration_min,
            "slide_min": self.slide_min,
            "slide_max": self.slide_max,
            "language": self.language,
            "title_hint": self.title_hint,
            "required_points": self.required_points,
            "forbidden": self.forbidden,
            "output_contract": self.output_contract,
            "output_dir": str(self.output_dir) if self.output_dir else None,
            "mode": self.mode,
            "warnings": self.warnings,
        }


PAPER_EXTS = {".pdf", ".docx", ".tex", ".md", ".txt"}
DECK_EXTS = {".pptx", ".potx", ".ppt"}
ALL_EXTS = PAPER_EXTS | DECK_EXTS | {".png", ".jpg", ".jpeg", ".csv", ".xlsx", ".bib"}


def _walk_files(root: Path, max_depth: int = 4) -> list[Path]:
    root = root.resolve()
    out: list[Path] = []
    if not root.exists():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        if len(rel.parts) > max_depth:
            dirnames[:] = []
            continue
        dirnames[:] = [
            name
            for name in dirnames
            if not name.startswith(".")
            and name not in {"__pycache__", "node_modules", "output", "preview", "assets"}
            and not name.lower().startswith("output_")
        ]
        for filename in filenames:
            if filename.startswith("."):
                continue
            path = Path(dirpath) / filename
            if path.suffix.lower() in ALL_EXTS:
                out.append(path)
    return out


def _looks_like_case(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    keys = {str(k).lower() for k in data.keys()}
    signals = {
        "case_id",
        "caseid",
        "paper",
        "paper_path",
        "pdf",
        "template",
        "template_path",
        "output_contract",
        "constraints",
        "starting_deck",
    }
    return bool(keys & signals)


def _first_json_candidate(root: Path) -> tuple[Optional[Path], dict[str, Any]]:
    named = ["case.json", "input.json", "task.json", "request.json", "case_spec.json"]
    for name in named:
        path = root / name
        data = read_json(path)
        if isinstance(data, dict):
            return path, data
    for path in sorted(root.glob("*.json")):
        if path.name.lower() in {"challenge.json", "config.json", "package.json"}:
            continue
        data = read_json(path)
        if _looks_like_case(data):
            return path, data
    return None, {}


def _find_value_for_keys(data: Any, keys: tuple[str, ...], *, depth: int = 4) -> Any:
    """Recursively find the first value whose key contains one of the aliases."""
    if depth <= 0:
        return None
    if isinstance(data, dict):
        for key, value in data.items():
            low = str(key).lower()
            if any(alias in low for alias in keys):
                if isinstance(value, (str, list, dict)):
                    return value
        for value in data.values():
            if isinstance(value, dict):
                found = _find_value_for_keys(value, keys, depth=depth - 1)
                if found is not None:
                    return found
    return None


def _path_from_value(value: Any, base: Path) -> Optional[Path]:
    if isinstance(value, str):
        candidate = Path(value)
        if not candidate.is_absolute():
            for root in (base, base / "input", base.parent):
                if (root / candidate).exists():
                    return (root / candidate).resolve()
        if candidate.exists():
            return candidate.resolve()
    if isinstance(value, dict):
        for key in ("path", "file", "filename", "source", "src", "url"):
            if key in value:
                return _path_from_value(value[key], base)
    if isinstance(value, list):
        for item in value:
            found = _path_from_value(item, base)
            if found:
                return found
    return None


def _find_supporting_paper(root: Path, files: list[Path]) -> Optional[Path]:
    candidates = [p for p in files if p.suffix.lower() in PAPER_EXTS]
    if not candidates:
        return None
    # Prefer PDFs, then by size (the paper is usually the largest source).
    candidates.sort(key=lambda p: (p.suffix.lower() != ".pdf", -p.stat().st_size))
    return candidates[0]


def _deck_stats(path: Path) -> dict[str, Any]:
    try:
        from pptx import Presentation

        prs = Presentation(str(path))
        layouts = []
        for master in prs.slide_masters:
            layouts.extend([layout.name for layout in master.slide_layouts])
        return {
            "slides": len(prs.slides),
            "layouts": layouts,
            "width": prs.slide_width,
            "height": prs.slide_height,
        }
    except Exception as exc:
        return {"slides": 0, "layouts": [], "error": str(exc)}


def _choose_decks(
    root: Path, files: list[Path], data: dict[str, Any]
) -> tuple[Optional[Path], Optional[Path], list[str]]:
    warnings: list[str] = []
    template = _path_from_value(_find_value_for_keys(data, ("template", "master", "layout")), root)
    starting = _path_from_value(
        _find_value_for_keys(data, ("starting_deck", "start_deck", "seed_deck", "draft_deck", "starting")),
        root,
    )
    decks = [p for p in files if p.suffix.lower() in DECK_EXTS]
    if template and template.suffix.lower() not in DECK_EXTS:
        warnings.append(f"template path is not a deck: {template}")
        template = None
    if starting and starting.suffix.lower() not in DECK_EXTS:
        warnings.append(f"starting deck path is not a deck: {starting}")
        starting = None

    if template is None and starting is None:
        stats = [(p, _deck_stats(p)) for p in decks]
        if len(stats) == 1:
            path, info = stats[0]
            if info.get("slides", 0) >= 3 and info.get("layouts"):
                # A single multi-slide deck is likely a starting deck; still usable as template.
                starting = path
                template = path
                warnings.append("only one multi-slide deck found; treating it as template + starting deck")
            else:
                template = path
        elif len(stats) > 1:
            # Prefer names that look like a template; otherwise the deck with most layouts.
            def score(item: tuple[Path, dict[str, Any]]) -> tuple[int, int, int]:
                path, info = item
                name = path.name.lower()
                name_score = 2 if "template" in name or "master" in name else 0
                name_score += 1 if "start" in name or "draft" in name or "seed" in name else 0
                return (name_score, len(info.get("layouts", [])), -len(info.get("layouts", [])))

            stats.sort(key=score, reverse=True)
            template = stats[0][0]
            for path, info in stats[1:]:
                if info.get("slides", 0) >= 1:
                    starting = path
                    break
            if starting is None and stats[0][1].get("slides", 0) >= 3:
                starting = stats[0][0]

    if template and starting and template.resolve() == starting.resolve():
        mode = "edit"
    elif starting:
        mode = "edit"
    elif template:
        mode = "template"
    else:
        mode = "fallback"
        warnings.append("no PPTX template or starting deck found; a clean fallback theme will be used")
    return template, starting, warnings


def _parse_constraints_from_text(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not text:
        return out
    lower = text.lower()
    # Slide limits: "at most 12 slides", "12 页以内", "10-12 slides"
    m = re.search(r"(?:at\s+most|no\s+more\s+than|max(?:imum)?|up\s+to|≤|不超过|最多|上限)\s*(\d{1,2})\s*(?:slides?|pages?|页)", lower)
    if m:
        out["slide_max"] = int(m.group(1))
    m = re.search(r"(\d{1,2})\s*[-–—]\s*(\d{1,2})\s*(?:slides?|pages?|页)", lower)
    if m:
        out.setdefault("slide_min", int(m.group(1)))
        out.setdefault("slide_max", int(m.group(2)))
    m = re.search(r"(?:exactly|正好|恰好)\s*(\d{1,2})\s*(?:slides?|pages?|页)", lower)
    if m:
        out["slide_min"] = out["slide_max"] = int(m.group(1))
    m = re.search(r"(?:at\s+least|min(?:imum)?|至少)\s*(\d{1,2})\s*(?:slides?|pages?|页)", lower)
    if m:
        out.setdefault("slide_min", int(m.group(1)))
    # Duration
    m = re.search(r"(\d{1,3})\s*(?:[-–—]\s*(\d{1,3}))?\s*(?:minutes?|mins?|分钟)", lower)
    if m:
        out["duration_min"] = float(m.group(2) or m.group(1))
    # Audience
    m = re.search(r"(?:audience|听众|面向)\s*[:：]\s*([^\n.;。；]{3,120})", text, flags=re.I)
    if m and "audience" not in out:
        out["audience"] = m.group(1).strip()
    # Language
    if re.search(r"(?:in|用|使用)\s*(?:chinese|中文|普通话)", lower):
        out["language"] = "zh"
    elif re.search(r"(?:in|用|使用)\s*(?:english|英文|英语)", lower):
        out["language"] = "en"
    return out


def _merge_constraints(data: dict[str, Any], task_text: str) -> dict[str, Any]:
    constraints: dict[str, Any] = {}
    for key in ("constraints", "requirements", "spec", "settings"):
        value = data.get(key)
        if isinstance(value, dict):
            constraints.update(value)
    nested = _find_value_for_keys(data, ("constraint", "requirement", "audience", "duration", "slide_count"))
    if isinstance(nested, dict):
        for key, value in nested.items():
            constraints.setdefault(key, value)
    constraints.update(_parse_constraints_from_text(task_text))

    audience = (
        data.get("audience")
        or constraints.get("audience")
        or constraints.get("target_audience")
        or constraints.get("listeners")
    )
    duration = (
        data.get("duration_min")
        or data.get("duration")
        or data.get("minutes")
        or constraints.get("duration_min")
        or constraints.get("duration")
        or constraints.get("minutes")
        or constraints.get("time_limit")
    )
    slide_max = (
        data.get("slide_max")
        or data.get("max_slides")
        or data.get("slide_count")
        or data.get("slides")
        or constraints.get("slide_max")
        or constraints.get("max_slides")
        or constraints.get("slide_count")
        or constraints.get("slides")
        or constraints.get("num_slides")
    )
    slide_min = (
        data.get("slide_min")
        or data.get("min_slides")
        or constraints.get("slide_min")
        or constraints.get("min_slides")
    )
    language = data.get("language") or data.get("lang") or constraints.get("language")
    required = (
        data.get("required_sections")
        or data.get("must_include")
        or data.get("key_points")
        or constraints.get("required_sections")
        or constraints.get("must_include")
    )
    forbidden = data.get("must_not") or data.get("forbidden") or constraints.get("must_not")

    if isinstance(required, str):
        required = [required]
    if isinstance(required, dict):
        required = [f"{k}: {v}" for k, v in required.items()]
    if isinstance(forbidden, str):
        forbidden = [forbidden]

    return {
        "audience": one_line(str(audience)) if audience else "academic peers",
        "duration_min": safe_float(duration),
        "slide_max": safe_int(slide_max),
        "slide_min": safe_int(slide_min),
        "language": str(language).lower()[:2] if language else None,
        "required_points": [one_line(str(x)) for x in (required or []) if one_line(str(x))],
        "forbidden": [one_line(str(x)) for x in (forbidden or []) if one_line(str(x))],
        "raw": constraints,
    }


def load_case(
    input_dir: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    case_json: Optional[Path] = None,
) -> CaseSpec:
    if input_dir is None:
        input_dir = Path("/input") if Path("/input").exists() else Path.cwd()
    input_dir = Path(input_dir).resolve()
    ensure_dir(input_dir)

    if case_json is None:
        case_path, data = _first_json_candidate(input_dir)
    else:
        case_path = Path(case_json).resolve()
        data = read_json(case_path, {}) or {}

    if not isinstance(data, dict):
        data = {}

    files = _walk_files(input_dir)
    paper = _path_from_value(
        _find_value_for_keys(data, ("paper", "pdf", "article", "manuscript", "source_document")),
        input_dir,
    )
    if paper and paper.suffix.lower() not in PAPER_EXTS:
        paper = None
    if paper is None:
        paper = _find_supporting_paper(input_dir, files)

    template, starting, warnings = _choose_decks(input_dir, files, data)

    task_md = ""
    for name in ("task.md", "instruction.md", "README.md"):
        path = input_dir / name
        if path.exists():
            try:
                task_md = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                task_md = ""
            break

    merged = _merge_constraints(data, task_md)

    raw_text = ""
    if paper and paper.suffix.lower() in {".md", ".txt"}:
        try:
            raw_text = paper.read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            raw_text = ""
    language = merged["language"]
    if language not in {"zh", "en"}:
        language = detect_language(raw_text) if raw_text else (data.get("language") or "en")
        language = str(language).lower()[:2]
        if language not in {"zh", "en"}:
            language = "en"

    title_hint = ""
    for key in ("paper_title", "title", "deck_title", "presentation_title"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            title_hint = one_line(value)
            break

    output_contract = data.get("output_contract") or data.get("outputContract") or data.get("contract")
    if output_contract is None:
        # A few organizers put the contract in a sibling file.
        for name in ("output_contract.json", "contract.json"):
            contract_path = input_dir / name
            if contract_path.exists():
                output_contract = read_json(contract_path)
                break

    case_id = ""
    for key in ("case_id", "caseId", "case", "id"):
        value = data.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            case_id = str(value).strip()
            break
    if not case_id:
        case_id = input_dir.name if input_dir.name not in {"input", "app"} else "case"
        case_id = re.sub(r"[^A-Za-z0-9_.-]+", "-", case_id).strip("-") or "case"

    if output_dir is None:
        output_dir = Path("/app/output") if Path("/app").exists() else Path.cwd() / "output"
    output_dir = Path(output_dir).resolve()
    ensure_dir(output_dir)

    support = [
        p
        for p in files
        if p not in {paper, template, starting}
        and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".csv", ".xlsx", ".bib", ".md", ".txt"}
    ][:20]

    if paper is None:
        warnings.append("no paper source found under the input directory")
    if output_contract is None:
        warnings.append("no explicit output_contract found; the standard paper2deck result schema will be used")

    return CaseSpec(
        case_id=case_id,
        root=input_dir,
        case_json=case_path,
        raw=data,
        paper=paper,
        template=template,
        starting_deck=starting,
        support_files=support,
        audience=merged["audience"],
        duration_min=merged["duration_min"],
        slide_min=merged["slide_min"],
        slide_max=merged["slide_max"],
        language=language,
        title_hint=title_hint,
        required_points=merged["required_points"],
        forbidden=merged["forbidden"],
        output_contract=output_contract,
        output_dir=output_dir,
        warnings=warnings,
        mode="edit" if starting else ("template" if template else "fallback"),
    )


def write_case_snapshot(case: CaseSpec, output_dir: Path) -> None:
    write_json(output_dir / "case_spec.json", case.to_dict())
