"""Render a PPTX to PDF/PNG and record reproducible render evidence."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from .util import ensure_dir, run_command, sha256_file, which, write_json


def _find_soffice() -> Optional[str]:
    explicit = os.environ.get("P2D_SOFFICE")
    if explicit and Path(explicit).exists():
        return explicit
    found = which("soffice", "libreoffice", "soffice.bin")
    if found:
        return found
    candidates = [
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/libreoffice",
        "/usr/bin/soffice",
        "/opt/libreoffice/program/soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    return None


def _convert_with_soffice(pptx: Path, out_dir: Path) -> dict[str, Any]:
    soffice = _find_soffice()
    if not soffice:
        return {"ok": False, "error": "LibreOffice/soffice not found"}
    profile = out_dir / ".lo_profile"
    ensure_dir(profile)
    env = os.environ.copy()
    env["HOME"] = str(profile)
    env["TMPDIR"] = str(profile)
    env["TMP"] = str(profile)
    command = [
        soffice,
        "--headless",
        "--norestore",
        "--nologo",
        "--nodefault",
        "--nolockcheck",
        f"-env:UserInstallation=file://{profile.resolve().as_posix()}",
        "--convert-to",
        "pdf",
        "--outdir",
        str(out_dir),
        str(pptx),
    ]
    started = time.time()
    result = run_command(command, timeout=240, env=env)
    pdf = out_dir / (pptx.stem + ".pdf")
    return {
        "ok": bool(result["ok"] and pdf.exists()),
        "tool": "libreoffice",
        "command": command,
        "stdout": result["stdout"],
        "stderr": result["stderr"],
        "seconds": round(time.time() - started, 2),
        "pdf": str(pdf) if pdf.exists() else None,
        "error": None if pdf.exists() else (result["stderr"] or result["stdout"] or "pdf not produced"),
    }


def _convert_with_powerpoint(pptx: Path, out_dir: Path) -> dict[str, Any]:
    if os.name != "nt":
        return {"ok": False, "error": "PowerPoint COM is only available on Windows"}
    powershell = which("pwsh", "powershell")
    if not powershell:
        return {"ok": False, "error": "PowerShell not found"}
    pdf = out_dir / (pptx.stem + ".pdf")
    script = out_dir / "_pptx_to_pdf.ps1"
    script.write_text(
        "\n".join(
            [
                "param([string]$InPath,[string]$OutPath)",
                "$ErrorActionPreference='Stop'",
                "$app = New-Object -ComObject PowerPoint.Application",
                "$app.DisplayAlerts = 1",
                "$pres = $app.Presentations.Open($InPath, $true, $false, $false)",
                "$pres.SaveAs($OutPath, 32)",
                "$pres.Close()",
                "$app.Quit()",
            ]
        ),
        encoding="utf-8",
    )
    started = time.time()
    result = run_command(
        [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-InPath",
            str(pptx),
            "-OutPath",
            str(pdf),
        ],
        timeout=240,
    )
    return {
        "ok": bool(result["ok"] and pdf.exists()),
        "tool": "powerpoint-com",
        "stdout": result["stdout"],
        "stderr": result["stderr"],
        "seconds": round(time.time() - started, 2),
        "pdf": str(pdf) if pdf.exists() else None,
        "error": None if pdf.exists() else (result["stderr"] or "pdf not produced"),
    }


def convert_to_pdf(pptx: Path, out_dir: Path) -> dict[str, Any]:
    ensure_dir(out_dir)
    attempts = []
    for converter in (_convert_with_soffice, _convert_with_powerpoint):
        result = converter(pptx, out_dir)
        attempts.append({k: v for k, v in result.items() if k != "command"})
        if result.get("ok"):
            result["attempts"] = attempts
            return result
    return {
        "ok": False,
        "tool": None,
        "pdf": None,
        "error": "no working PPTX-to-PDF renderer",
        "attempts": attempts,
    }


def _fitz():
    try:
        import fitz  # type: ignore

        return fitz
    except Exception:
        return None


def pdf_page_count(pdf: Path) -> int:
    fitz = _fitz()
    if fitz:
        try:
            with fitz.open(str(pdf)) as doc:
                return len(doc)
        except Exception:
            pass
    try:
        from pypdf import PdfReader

        return len(PdfReader(str(pdf)).pages)
    except Exception:
        return 0


def _pdf_to_png_fitz(pdf: Path, out_dir: Path, dpi: int = 120) -> list[Path]:
    fitz = _fitz()
    if not fitz:
        return []
    paths: list[Path] = []
    try:
        with fitz.open(str(pdf)) as doc:
            zoom = dpi / 72.0
            for index, page in enumerate(doc, start=1):
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                path = out_dir / f"slide-{index:02d}.png"
                pix.save(str(path))
                paths.append(path)
    except Exception:
        return paths
    return paths


def _pdf_to_png_poppler(pdf: Path, out_dir: Path, dpi: int = 120) -> list[Path]:
    pdftoppm = which("pdftoppm")
    if not pdftoppm:
        return []
    prefix = out_dir / "_page"
    result = run_command([pdftoppm, "-png", "-r", str(dpi), str(pdf), str(prefix)], timeout=240)
    if not result["ok"]:
        return []
    generated = sorted(out_dir.glob("_page-*.png"))
    paths: list[Path] = []
    for index, path in enumerate(generated, start=1):
        target = out_dir / f"slide-{index:02d}.png"
        try:
            if target.exists():
                target.unlink()
            path.rename(target)
            paths.append(target)
        except Exception:
            continue
    return paths


def _export_png_powerpoint(pptx: Path, out_dir: Path) -> list[Path]:
    if os.name != "nt":
        return []
    powershell = which("pwsh", "powershell")
    if not powershell:
        return []
    script = out_dir / "_pptx_to_png.ps1"
    script.write_text(
        "\n".join(
            [
                "param([string]$InPath,[string]$OutDir)",
                "$ErrorActionPreference='Stop'",
                "$app = New-Object -ComObject PowerPoint.Application",
                "$app.DisplayAlerts = 1",
                "$pres = $app.Presentations.Open($InPath, $true, $false, $false)",
                "$pres.Export($OutDir, 'PNG', 1600, 900)",
                "$pres.Close()",
                "$app.Quit()",
            ]
        ),
        encoding="utf-8",
    )
    result = run_command(
        [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-InPath", str(pptx), "-OutDir", str(out_dir)],
        timeout=240,
    )
    if not result["ok"]:
        return []
    # PowerPoint names files by the UI language (Slide1.PNG, 幻灯片1.PNG, ...).
    candidates = sorted(
        [p for p in out_dir.glob("*.PNG") if re.search(r"\d+", p.stem) and not p.name.lower().startswith("slide-")],
        key=lambda p: int(re.search(r"(\d+)", p.stem).group(1)),
    )
    paths: list[Path] = []
    for index, path in enumerate(candidates, start=1):
        target = out_dir / f"slide-{index:02d}.png"
        try:
            if target.exists():
                target.unlink()
            path.rename(target)
            paths.append(target)
        except Exception:
            continue
    for path in out_dir.glob("*.PNG"):
        if path.name.lower().startswith("slide-"):
            continue
        try:
            path.unlink()
        except Exception:
            pass
    return paths


def pdf_to_pngs(pdf: Optional[Path], pptx: Path, out_dir: Path, dpi: int = 120) -> tuple[list[Path], str]:
    ensure_dir(out_dir)
    if pdf and pdf.exists():
        paths = _pdf_to_png_fitz(pdf, out_dir, dpi)
        if paths:
            return paths, "pymupdf"
        paths = _pdf_to_png_poppler(pdf, out_dir, dpi)
        if paths:
            return paths, "pdftoppm"
    paths = _export_png_powerpoint(pptx, out_dir)
    if paths:
        return paths, "powerpoint-export"
    return [], "none"


def _contact_sheet(paths: list[Path], output: Path) -> Optional[Path]:
    if not paths:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont

        thumb_w = 420
        thumb_h = 236
        pad = 14
        label_h = 22
        cols = 3
        rows = (len(paths) + cols - 1) // cols
        width = cols * thumb_w + (cols + 1) * pad
        height = rows * (thumb_h + label_h) + (rows + 1) * pad
        sheet = Image.new("RGB", (width, height), (245, 247, 249))
        draw = ImageDraw.Draw(sheet)
        try:
            font = ImageFont.truetype("arial.ttf", 14)
        except Exception:
            font = ImageFont.load_default()
        for index, path in enumerate(paths):
            row, col = divmod(index, cols)
            x = pad + col * (thumb_w + pad)
            y = pad + row * (thumb_h + label_h + pad)
            try:
                image = Image.open(path).convert("RGB")
                image.thumbnail((thumb_w, thumb_h), Image.LANCZOS)
                sheet.paste(image, (x + (thumb_w - image.width) // 2, y + (thumb_h - image.height) // 2))
            except Exception:
                continue
            draw.rectangle([x, y, x + thumb_w, y + thumb_h], outline=(210, 216, 222), width=1)
            draw.text((x + 4, y + thumb_h + 3), f"Slide {index + 1:02d}", fill=(55, 65, 75), font=font)
        sheet.save(output, "PNG", optimize=True)
        return output
    except Exception:
        return None


def _pdf_fonts(pdf: Path) -> list[dict[str, Any]]:
    fitz = _fitz()
    if not fitz:
        return []
    fonts: dict[str, dict[str, Any]] = {}
    try:
        with fitz.open(str(pdf)) as doc:
            for page in doc:
                for item in page.get_fonts(full=True):
                    # (xref, ext, type, basefont, name, encoding)
                    if len(item) < 5:
                        continue
                    name = str(item[3] or item[4])
                    ext = str(item[1] or "")
                    fonts[name] = {
                        "name": name,
                        "ext": ext,
                        "embedded": bool(ext and ext not in {"n/a", "none"}),
                    }
    except Exception:
        return []
    return sorted(fonts.values(), key=lambda f: f["name"])


def _pdf_text_health(pdf: Path) -> dict[str, Any]:
    fitz = _fitz()
    if not fitz:
        return {"available": False}
    pages = []
    try:
        with fitz.open(str(pdf)) as doc:
            for index, page in enumerate(doc, start=1):
                try:
                    text = page.get_text("text") or ""
                except Exception:
                    text = ""
                pages.append({"page": index, "chars": len(text.strip()), "has_text": len(text.strip()) >= 5})
    except Exception as exc:
        return {"available": False, "error": str(exc)}
    return {"available": True, "pages": pages, "pages_with_text": sum(1 for p in pages if p["has_text"])}


def _shape_bounds_check(pptx: Path) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    try:
        from pptx import Presentation

        prs = Presentation(str(pptx))
        width = prs.slide_width
        height = prs.slide_height
        for index, slide in enumerate(prs.slides, start=1):
            for shape in slide.shapes:
                try:
                    left, top, w, h = shape.left, shape.top, shape.width, shape.height
                except Exception:
                    continue
                if left is None or top is None or w is None or h is None:
                    continue
                if left < -10000 or top < -10000 or left + w > width + 10000 or top + h > height + 10000:
                    issues.append(
                        {
                            "slide": index,
                            "shape": shape.name,
                            "left_in": round(left / 914400, 2),
                            "top_in": round(top / 914400, 2),
                            "right_in": round((left + w) / 914400, 2),
                            "bottom_in": round((top + h) / 914400, 2),
                            "slide_width_in": round(width / 914400, 2),
                            "slide_height_in": round(height / 914400, 2),
                        }
                    )
    except Exception:
        return issues
    return issues


def render_deck(pptx: Path, output_dir: Path, slide_count: int) -> dict[str, Any]:
    """Convert PPTX to PDF and PNG previews; always return a report."""
    pdf_dir = ensure_dir(output_dir / "render")
    preview_dir = ensure_dir(output_dir / "preview")
    conversion = convert_to_pdf(pptx, pdf_dir)
    pdf = Path(conversion["pdf"]) if conversion.get("pdf") else None
    page_count = pdf_page_count(pdf) if pdf else 0
    previews, preview_tool = pdf_to_pngs(pdf, pptx, preview_dir)
    contact = _contact_sheet(previews, preview_dir / "contact-sheet.png")
    text_health = _pdf_text_health(pdf) if pdf else {"available": False}
    fonts = _pdf_fonts(pdf) if pdf else []
    bounds = _shape_bounds_check(pptx)
    warnings: list[str] = []
    if not pdf:
        warnings.append("PDF export failed; PPTX is still editable but no rendered preview was produced.")
    if pdf and page_count != slide_count:
        warnings.append(f"PDF page count {page_count} != PPTX slide count {slide_count}.")
    if previews and len(previews) != slide_count:
        warnings.append(f"Preview count {len(previews)} != slide count {slide_count}.")
    if bounds:
        warnings.append(f"{len(bounds)} shape(s) extend outside the slide canvas.")
    nonembedded = [f["name"] for f in fonts if not f.get("embedded")]
    if nonembedded:
        warnings.append("Fonts not embedded: " + ", ".join(nonembedded[:8]))
    status = "ok" if pdf and previews and page_count == slide_count else ("partial" if pdf or previews else "unavailable")
    report = {
        "status": status,
        "pptx": str(pptx),
        "pptx_sha256": sha256_file(pptx) if pptx.exists() else None,
        "pdf": str(pdf) if pdf else None,
        "pdf_sha256": sha256_file(pdf) if pdf else None,
        "page_count": page_count,
        "slide_count": slide_count,
        "previews": [str(p) for p in previews],
        "preview_count": len(previews),
        "preview_tool": preview_tool,
        "contact_sheet": str(contact) if contact else None,
        "conversion": {k: v for k, v in conversion.items() if k not in {"command", "stdout"}},
        "text_health": text_health,
        "fonts": fonts,
        "shape_bounds_issues": bounds,
        "warnings": warnings,
    }
    write_json(output_dir / "render_report.json", report)
    return report
