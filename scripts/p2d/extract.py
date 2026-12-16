"""Extract paper structure, figures, tables, and numeric evidence."""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .util import (
    clip_text,
    count_cjk,
    detect_language,
    ensure_dir,
    normalize_text,
    one_line,
    remove_citations,
    run_command,
    sentence_split,
    text_key,
    unique,
    which,
    write_json,
)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class Block:
    text: str
    page: int
    bbox: Optional[tuple[float, float, float, float]] = None
    size: float = 0.0
    bold: bool = False
    role: str = "body"
    column: int = 0


@dataclass
class Page:
    number: int
    width: float
    height: float
    blocks: list[Block] = field(default_factory=list)
    text: str = ""


@dataclass
class Figure:
    label: str
    kind: str
    number: str
    caption: str
    page: int
    bbox: Optional[tuple[float, float, float, float]] = None
    asset: Optional[str] = None
    width: int = 0
    height: int = 0
    quote: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "kind": self.kind,
            "number": self.number,
            "caption": self.caption,
            "page": self.page,
            "bbox": list(self.bbox) if self.bbox else None,
            "asset": self.asset,
            "width": self.width,
            "height": self.height,
            "quote": self.quote,
        }


@dataclass
class Section:
    key: str
    heading: str
    level: int
    start_page: int
    end_page: int
    paragraphs: list[str] = field(default_factory=list)
    sentences: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "heading": self.heading,
            "level": self.level,
            "start_page": self.start_page,
            "end_page": self.end_page,
            "paragraphs": self.paragraphs[:40],
            "sentences": self.sentences[:80],
        }


@dataclass
class Paper:
    source: Path
    source_type: str
    title: str = ""
    authors: str = ""
    venue: str = ""
    abstract: str = ""
    sections: list[Section] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)
    pages: list[Page] = field(default_factory=list)
    page_count: int = 0
    language: str = "en"
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    numeric_index: list[dict[str, Any]] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    backend: str = ""

    @property
    def full_text(self) -> str:
        return "\n\n".join(page.text for page in self.pages)

    def section(self, key: str) -> Optional[Section]:
        for section in self.sections:
            if section.key == key:
                return section
        return None

    def section_any(self, keys: tuple[str, ...]) -> Optional[Section]:
        for key in keys:
            section = self.section(key)
            if section:
                return section
        return None

    def figure(self, label: str) -> Optional[Figure]:
        target = label.lower().replace(" ", "")
        for figure in self.figures:
            if figure.label.lower().replace(" ", "") == target:
                return figure
        return None

    def to_digest(self) -> dict[str, Any]:
        return {
            "source": self.source.name,
            "source_type": self.source_type,
            "backend": self.backend,
            "title": self.title,
            "authors": self.authors,
            "venue": self.venue,
            "abstract": self.abstract,
            "language": self.language,
            "page_count": self.page_count,
            "sections": [section.to_dict() for section in self.sections],
            "figures": [figure.to_dict() for figure in self.figures],
            "numeric_index": self.numeric_index,
            "references": self.references,
            "warnings": self.warnings,
            "metadata": self.metadata,
        }


# ---------------------------------------------------------------------------
# Regexes
# ---------------------------------------------------------------------------

CAPTION_RE = re.compile(
    r"^\s*(?P<kind>Figure|Fig\.?|Table)\s*(?P<num>[0-9]{1,2}[A-Za-z]?)\s*(?P<sep>[:.\-—]?)\s*(?P<caption>.+)$",
    re.IGNORECASE,
)
SECTION_NUM_RE = re.compile(r"^\s*(?P<num>\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+(?P<title>[A-Z\u4e00-\u9fff][^\n]{1,100})$")
KNOWN_HEADINGS = {
    "abstract", "introduction", "related work", "background", "literature review",
    "method", "methods", "methodology", "approach", "model", "framework",
    "experiments", "experiment", "experimental setup", "evaluation", "results",
    "result", "discussion", "analysis", "ablation", "ablation study",
    "limitations", "limitation", "conclusion", "conclusions", "future work",
    "references", "bibliography", "appendix", "supplementary material",
}
HEADING_MAP: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^abstract$", re.I), "abstract"),
    (re.compile(r"^(摘要|概要|内容摘要)$"), "abstract"),
    (re.compile(r"^(introduction|overview)$", re.I), "intro"),
    (re.compile(r"^(引言|介绍|绪论|前言)$"), "intro"),
    (re.compile(r"^(related|background|literature)", re.I), "related"),
    (re.compile(r"^(相关工作|研究背景|文献综述|背景)$"), "related"),
    (re.compile(r"^(method|methodology|approach|model|framework|architecture|proposed)", re.I), "method"),
    (re.compile(r"^(方法|方法学|模型|框架|架构|本文方法|提出的方法)"), "method"),
    (re.compile(r"^(experiment|evaluation|setup|dataset|benchmark|training|implementation|hyperparameter|compute)", re.I), "setup"),
    (re.compile(r"^(实验|实验设置|数据集|评测|评估|训练|实现)"), "setup"),
    (re.compile(r"^(result|finding|performance|main result)", re.I), "results"),
    (re.compile(r"^(结果|实验结果|主要结果|发现)"), "results"),
    (re.compile(r"^(ablation|analysis|discussion|sensitivity|case study)", re.I), "analysis"),
    (re.compile(r"^(消融|分析|讨论|敏感性|案例研究)"), "analysis"),
    (re.compile(r"^limitation", re.I), "limitations"),
    (re.compile(r"^(局限|限制|不足)"), "limitations"),
    (re.compile(r"^(conclusion|summary|takeaway|concluding)", re.I), "conclusion"),
    (re.compile(r"^(结论|总结|结语|展望)"), "conclusion"),
    (re.compile(r"^(reference|bibliography)", re.I), "references"),
    (re.compile(r"^(参考文献|引用)"), "references"),
    (re.compile(r"^(appendix|supplementary)", re.I), "appendix"),
    (re.compile(r"^(附录|补充材料)"), "appendix"),
]


def _section_key(heading: str) -> str:
    raw = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", one_line(heading)).strip()
    for pattern, key in HEADING_MAP:
        if pattern.search(raw):
            return key
    low = raw.lower()
    return re.sub(r"[^a-z0-9]+", "_", low).strip("_")[:40] or "body"


def _is_heading(text: str, size: float, body_size: float, bold: bool) -> bool:
    text = one_line(text)
    if not text or len(text) > 140:
        return False
    if CAPTION_RE.match(text):
        return False
    if re.search(r"@|https?://|\bdoi\b", text, re.I):
        return False
    low = text.lower().strip(" .:0123456789")
    if low in KNOWN_HEADINGS:
        return True
    if size >= body_size * 1.12 and len(text) <= 100:
        if bold or size >= body_size * 1.28:
            return True
    if SECTION_NUM_RE.match(text) and len(text) <= 100:
        return True
    if re.match(r"^\d+(?:\.\d+)*\.?\s+[A-Z\u4e00-\u9fff]", text) and len(text) <= 100:
        return True
    return False


def _join_lines(lines: list[str]) -> str:
    out = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if not out:
            out = line
        elif out.endswith("-") and line[:1].islower():
            # Keep the hyphen: many PDF line breaks occur inside compounds
            # (e.g. "English-\nto-German"); removing it creates fake words.
            out = out + line
        else:
            out += " " + line
    return normalize_text(out)


def _median(values: list[float]) -> float:
    if not values:
        return 10.0
    values = sorted(values)
    return values[len(values) // 2]


def _column_for(block: Block, page_width: float) -> int:
    if block.bbox is None:
        return 0
    x0, _, x1, _ = block.bbox
    width = max(1.0, x1 - x0)
    if width > page_width * 0.62:
        return 0
    mid = page_width / 2
    if x0 >= mid * 0.9:
        return 2
    if x1 <= mid * 1.1:
        return 1
    return 0


def _sort_blocks(blocks: list[Block], page_width: float) -> list[Block]:
    for block in blocks:
        block.column = _column_for(block, page_width)
    return sorted(blocks, key=lambda b: (b.column, b.bbox[1] if b.bbox else 0, b.bbox[0] if b.bbox else 0))


def _drop_headers_footers(pages: list[Page]) -> None:
    if not pages:
        return
    counts: dict[str, set[int]] = {}
    for page in pages:
        for block in page.blocks:
            if block.bbox is None:
                continue
            y0, y1 = block.bbox[1], block.bbox[3]
            if y0 < page.height * 0.075 or y1 > page.height * 0.93:
                key = text_key(block.text)
                if key and len(key) <= 80:
                    counts.setdefault(key, set()).add(page.number)
    repeated = {key for key, pageset in counts.items() if len(pageset) >= max(3, int(len(pages) * 0.25))}
    for page in pages:
        kept = []
        for block in page.blocks:
            if block.bbox is None:
                kept.append(block)
                continue
            y0, y1 = block.bbox[1], block.bbox[3]
            in_margin = y0 < page.height * 0.075 or y1 > page.height * 0.93
            key = text_key(block.text)
            if in_margin and (key in repeated or re.fullmatch(r"\d{1,4}", block.text.strip())):
                continue
            if re.match(r"^arxiv:\s*\d{4}\.\d{4,5}", block.text.strip(), re.I):
                continue
            kept.append(block)
        page.blocks = kept


def _dedupe_blocks(blocks: list[Block]) -> list[Block]:
    seen: set[str] = set()
    out = []
    for block in blocks:
        key = text_key(block.text)
        if len(key) > 40 and key in seen:
            continue
        if len(key) > 40:
            seen.add(key)
        out.append(block)
    return out


# ---------------------------------------------------------------------------
# PDF backends
# ---------------------------------------------------------------------------

def _extract_pdf_fitz(path: Path, assets_dir: Optional[Path]) -> Paper:
    import fitz  # type: ignore

    doc = fitz.open(str(path))
    pages: list[Page] = []
    for index, page in enumerate(doc):
        width = float(page.rect.width)
        height = float(page.rect.height)
        blocks: list[Block] = []
        try:
            data = page.get_text("dict")
        except Exception:
            data = {"blocks": []}
        for raw in data.get("blocks", []):
            if raw.get("type") != 0:
                continue
            lines = raw.get("lines", [])
            texts: list[str] = []
            sizes: list[float] = []
            bolds: list[int] = 0
            bbox: Optional[tuple[float, float, float, float]] = None
            for line in lines:
                spans = line.get("spans", [])
                line_text = "".join(span.get("text", "") for span in spans).strip()
                if line_text:
                    texts.append(line_text)
                for span in spans:
                    if span.get("text", "").strip():
                        sizes.append(float(span.get("size", 0)))
                        flags = int(span.get("flags", 0))
                        font = str(span.get("font", "")).lower()
                        if flags & 16 or "bold" in font or "black" in font:
                            bolds += 1
                line_bbox = line.get("bbox")
                if line_bbox:
                    if bbox is None:
                        bbox = tuple(float(x) for x in line_bbox)
                    else:
                        bbox = (
                            min(bbox[0], line_bbox[0]),
                            min(bbox[1], line_bbox[1]),
                            max(bbox[2], line_bbox[2]),
                            max(bbox[3], line_bbox[3]),
                        )
            text = _join_lines(texts)
            if not text:
                continue
            blocks.append(
                Block(
                    text=text,
                    page=index + 1,
                    bbox=bbox,
                    size=max(sizes) if sizes else 0.0,
                    bold=bolds > 0,
                )
            )
        page_text = "\n".join(block.text for block in _sort_blocks(blocks, width))
        pages.append(Page(number=index + 1, width=width, height=height, blocks=blocks, text=page_text))

    doc.close()
    _drop_headers_footers(pages)
    for page in pages:
        page.blocks = _sort_blocks(_dedupe_blocks(page.blocks), page.width)
        page.text = "\n".join(block.text for block in page.blocks)

    paper = _structure_from_pages(path, ".pdf", pages)
    paper.backend = "pymupdf"
    paper.metadata = {"fitz_version": getattr(fitz, "__doc__", "")[:80]}
    if assets_dir is not None:
        _export_figures_fitz(path, paper, assets_dir)
    return paper


def _extract_pdf_pypdf(path: Path, assets_dir: Optional[Path]) -> Paper:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:
            raise RuntimeError(f"encrypted PDF and empty password failed: {exc}") from exc
    pages: list[Page] = []
    for index, page in enumerate(reader.pages):
        try:
            width = float(page.mediabox.width)
            height = float(page.mediabox.height)
        except Exception:
            width, height = 612.0, 792.0
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        text = normalize_text(text)
        blocks = _pypdf_blocks(text, index + 1)
        pages.append(Page(number=index + 1, width=width, height=height, blocks=blocks, text="\n".join(b.text for b in blocks)))

    paper = _structure_from_pages(path, ".pdf", pages)
    paper.backend = "pypdf"
    if assets_dir is not None:
        _export_images_pypdf(path, paper, assets_dir)
    return paper


def _pypdf_blocks(text: str, page_number: int) -> list[Block]:
    """Rebuild line/paragraph blocks when only plain text extraction is available.

    pypdf keeps line breaks but often drops blank lines, so headings would be
    swallowed into one giant block. This splitter recognises numbered and
    well-known headings, groups body lines into paragraphs, and marks the
    title-like line on page 1 with a large synthetic font size.
    """
    lines = [line.strip() for line in text.splitlines()]
    blocks: list[Block] = []
    paragraph: list[str] = []
    first_page_candidates: list[int] = []
    seen_heading = False

    def flush() -> None:
        nonlocal paragraph
        if paragraph:
            text_value = _join_lines(paragraph)
            if text_value:
                blocks.append(Block(text=text_value, page=page_number, size=10.0))
            paragraph = []

    for line in lines:
        if not line:
            flush()
            continue
        if _pypdf_is_heading(line):
            flush()
            blocks.append(Block(text=line, page=page_number, size=16.0, bold=True, role="heading"))
            seen_heading = True
            continue
        if page_number == 1 and not seen_heading:
            # Front matter: keep title, authors, and affiliations as separate
            # blocks so the title heuristic can see them.
            flush()
            blocks.append(Block(text=line, page=page_number, size=10.0))
            continue
        if CAPTION_RE.match(line) and len(line) < 500:
            # Captions are often a single line in pypdf output.
            flush()
            blocks.append(Block(text=line, page=page_number, size=9.0, role="caption"))
            continue
        paragraph.append(line)
        if page_number == 1 and len(first_page_candidates) < 8:
            low = line.lower()
            if (
                3 <= len(line.split()) <= 18
                and 8 <= len(line) <= 220
                and "@" not in line
                and not re.search(r"university|institute|department|google|research|brain|laborator|inc\.", low)
                and not line.endswith((".", ";", ","))
                and not re.match(r"^(provided|reproduce|scholarly|permission|copyright|arxiv|doi|https?://)", low)
                and sum(1 for word in line.split() if word[:1].isupper() or word.lower() in {"is", "all", "you", "need", "of", "for", "and", "the", "to", "a", "an"}) >= max(3, len(line.split()) - 1)
            ):
                first_page_candidates.append(len(blocks))
    flush()

    # Mark the best title candidate on page 1.
    if page_number == 1 and blocks:
        candidates = []
        for idx, block in enumerate(blocks[:20]):
            if block.role in {"heading", "caption"}:
                continue
            low = block.text.lower()
            if any(token in low for token in ("abstract", "introduction", "keywords", "equal contribution")):
                continue
            if re.search(r"@|university|institute|department|google|research|brain|http", low):
                continue
            if 2 <= len(block.text.split()) <= 20 and 8 <= len(block.text) <= 220:
                # Prefer a title-case line with no final period.
                title_case = sum(1 for word in block.text.split() if word[:1].isupper())
                candidates.append((title_case, len(block.text), idx))
        if candidates:
            candidates.sort(reverse=True)
            idx = candidates[0][2]
            blocks[idx].size = 24.0
            blocks[idx].bold = True
    return blocks


def _pypdf_is_heading(line: str) -> bool:
    text = one_line(line)
    if not text or len(text) > 120:
        return False
    low = text.lower().strip(" .:0123456789")
    if low in KNOWN_HEADINGS:
        return True
    if re.match(r"^\d{1,2}(?:\.\d{1,2}){0,3}\.?\s+[A-Z\u4e00-\u9fff]", text) and len(text) <= 100:
        return True
    if re.match(r"^(abstract|introduction|related work|background|method|methods|approach|experiments?|results?|discussion|conclusions?|references|acknowledg)", text, re.I) and len(text) <= 40:
        return True
    return False


def _extract_pdf_poppler(path: Path, assets_dir: Optional[Path]) -> Paper:
    """Fallback using pdftotext -bbox-layout and pdftoppm."""
    import subprocess
    import tempfile
    import xml.etree.ElementTree as ET

    from .util import run_command, which

    pdftotext = which("pdftotext")
    if not pdftotext:
        raise RuntimeError("pdftotext not found")
    with tempfile.TemporaryDirectory() as tmp:
        xml_path = Path(tmp) / "paper.xml"
        result = run_command([pdftotext, "-bbox-layout", str(path), str(xml_path)], timeout=120)
        if not result["ok"] or not xml_path.exists():
            raise RuntimeError(f"pdftotext failed: {result['stderr'][:300]}")
        root = ET.parse(str(xml_path)).getroot()
        pages: list[Page] = []
        ns = ""
        for elem in root.iter():
            if elem.tag.endswith("page"):
                width = float(elem.attrib.get("width", 612))
                height = float(elem.attrib.get("height", 792))
                blocks: list[Block] = []
                for flow in elem:
                    lines = []
                    bbox: Optional[tuple[float, float, float, float]] = None
                    for line in flow.iter():
                        if not line.tag.endswith("line"):
                            continue
                        words = [w.text or "" for w in line if w.tag.endswith("word")]
                        if not words:
                            continue
                        lines.append(" ".join(words))
                        try:
                            lb = (
                                float(line.attrib.get("xMin", 0)),
                                float(line.attrib.get("yMin", 0)),
                                float(line.attrib.get("xMax", 0)),
                                float(line.attrib.get("yMax", 0)),
                            )
                            if bbox is None:
                                bbox = lb
                            else:
                                bbox = (min(bbox[0], lb[0]), min(bbox[1], lb[1]), max(bbox[2], lb[2]), max(bbox[3], lb[3]))
                        except Exception:
                            pass
                    text = _join_lines(lines)
                    if text:
                        blocks.append(Block(text=text, page=len(pages) + 1, bbox=bbox, size=10.0))
                pages.append(Page(number=len(pages) + 1, width=width, height=height, blocks=blocks, text=""))
        _drop_headers_footers(pages)
        for page in pages:
            page.blocks = _sort_blocks(_dedupe_blocks(page.blocks), page.width)
            page.text = "\n".join(b.text for b in page.blocks)
    paper = _structure_from_pages(path, ".pdf", pages)
    paper.backend = "poppler"
    if assets_dir is not None:
        _export_figures_poppler(path, paper, assets_dir)
    return paper


def _extract_docx(path: Path, assets_dir: Optional[Path]) -> Paper:
    from docx import Document

    document = Document(str(path))
    pages = [Page(number=1, width=612, height=792)]
    blocks: list[Block] = []
    for paragraph in document.paragraphs:
        text = one_line(paragraph.text)
        if not text:
            continue
        style = (paragraph.style.name or "").lower() if paragraph.style else ""
        size = 10.0
        bold = "title" in style or "heading" in style or "bold" in style
        if "title" in style:
            size = 20.0
        elif "heading 1" in style:
            size = 16.0
        elif "heading" in style:
            size = 13.0
        blocks.append(Block(text=text, page=1, size=size, bold=bold))
    pages[0].blocks = blocks
    pages[0].text = "\n".join(b.text for b in blocks)
    paper = _structure_from_pages(path, ".docx", pages)
    paper.backend = "python-docx"
    if assets_dir is not None:
        _export_images_docx(path, paper, assets_dir)
    return paper


def _extract_text(path: Path, assets_dir: Optional[Path]) -> Paper:
    text = path.read_text(encoding="utf-8", errors="replace")
    pages: list[Page] = []
    current: list[str] = []
    page_no = 1
    for line in text.splitlines():
        if re.match(r"^\s*(?:---\s*)?(?:page|p\.)\s*\d+\s*(?:---)?\s*$", line, re.I):
            if current:
                page_text = "\n".join(current).strip()
                pages.append(Page(number=page_no, width=612, height=792, text=page_text))
                page_no += 1
                current = []
            continue
        current.append(line)
    if current:
        pages.append(Page(number=page_no, width=612, height=792, text="\n".join(current).strip()))
    if not pages:
        pages = [Page(number=1, width=612, height=792, text=text)]

    for page in pages:
        blocks: list[Block] = []
        paragraph: list[str] = []

        def flush() -> None:
            nonlocal paragraph
            if paragraph:
                text_value = one_line(" ".join(paragraph))
                if text_value:
                    blocks.append(Block(text=text_value, page=page.number, size=10.0))
                paragraph = []

        for raw_line in page.text.splitlines():
            line = raw_line.strip().lstrip("\ufeff")
            if not line:
                flush()
                continue
            if re.match(r"^#{1,4}\s+", line):
                flush()
                clean = re.sub(r"^#{1,4}\s+", "", line).strip()
                is_title = page.number == 1 and not blocks
                blocks.append(
                    Block(
                        text=clean,
                        page=page.number,
                        size=24.0 if is_title else 16.0,
                        bold=True,
                        role="heading" if not is_title else "title",
                    )
                )
                continue
            paragraph.append(line)
        flush()
        page.blocks = blocks
        page.text = "\n".join(b.text for b in blocks)
    paper = _structure_from_pages(path, path.suffix.lower(), pages)
    paper.backend = "text"
    return paper


def _extract_tex(path: Path, assets_dir: Optional[Path]) -> Paper:
    text = path.read_text(encoding="utf-8", errors="replace")
    # Remove comments, keep section/caption structure.
    text = re.sub(r"(?<!\\)%.*", "", text)
    body = text
    title = ""
    m = re.search(r"\\title\s*\{(.+?)\}", body, re.S)
    if m:
        title = _plain_tex(m.group(1))
    authors = ""
    m = re.search(r"\\author\s*\{(.+?)\}", body, re.S)
    if m:
        authors = _plain_tex(m.group(1))
    abstract = ""
    m = re.search(r"\\begin\{abstract\}(.+?)\\end\{abstract\}", body, re.S)
    if m:
        abstract = _plain_tex(m.group(1))
    sections: list[Section] = []
    heading_re = re.compile(r"\\(section|subsection|subsubsection)\*?\{([^{}]+)\}")
    matches = list(heading_re.finditer(body))
    for idx, match in enumerate(matches):
        level = {"section": 1, "subsection": 2, "subsubsection": 3}[match.group(1)]
        heading = _plain_tex(match.group(2))
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        raw = body[start:end]
        raw = re.sub(r"\\(begin|end)\{(figure|table|equation|align)\*?\}.*?\\(begin|end)\{\2\*?\}", " ", raw, flags=re.S)
        raw = re.sub(r"\\begin\{(figure|table)\*?\}.*?\\end\{\1\*?\}", " ", raw, flags=re.S)
        paragraphs = [_plain_tex(p) for p in re.split(r"\n\s*\n", raw)]
        paragraphs = [p for p in paragraphs if len(p) > 20]
        sections.append(
            Section(
                key=_section_key(heading),
                heading=heading,
                level=level,
                start_page=1,
                end_page=1,
                paragraphs=paragraphs,
                sentences=[s for p in paragraphs for s in sentence_split(p)],
            )
        )
    figures: list[Figure] = []
    for kind, env in (("figure", "figure"), ("table", "table")):
        for match in re.finditer(r"\\begin\{" + env + r"\*?\}(.+?)\\end\{" + env + r"\*?\}", body, re.S):
            chunk = match.group(1)
            cap = re.search(r"\\caption\s*\{(.+?)\}", chunk, re.S)
            if not cap:
                continue
            caption = _plain_tex(cap.group(1))
            label_match = re.search(r"\\label\{([^}]+)\}", chunk)
            label = label_match.group(1) if label_match else ""
            figures.append(
                Figure(
                    label=f"{kind.title()} {len(figures) + 1}",
                    kind=kind,
                    number=str(len(figures) + 1),
                    caption=caption,
                    page=1,
                    quote=caption,
                )
            )
    pages = [Page(number=1, width=612, height=792, text=_plain_tex(body))]
    paper = Paper(
        source=path,
        source_type=".tex",
        title=title,
        authors=authors,
        abstract=abstract,
        sections=sections,
        figures=figures,
        pages=pages,
        page_count=1,
        language=detect_language(_plain_tex(body)),
        backend="latex-source",
    )
    _finalize_paper(paper)
    return paper


def _plain_tex(text: str) -> str:
    text = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?(?:\{([^{}]*)\})?", lambda m: m.group(1) or " ", text)
    text = text.replace("~", " ").replace("\\%", "%").replace("\\&", "&").replace("\\_", "_")
    text = re.sub(r"\$([^$]+)\$", r"\1", text)
    text = re.sub(r"[{}]", "", text)
    return one_line(text)


def _structure_from_pages(path: Path, source_type: str, pages: list[Page]) -> Paper:
    body_sizes = []
    for page in pages:
        for block in page.blocks:
            if block.size and len(block.text) > 80:
                body_sizes.append(block.size)
    body_size = _median(body_sizes) if body_sizes else 10.0

    # Mark headings and captions.
    for page in pages:
        for block in page.blocks:
            if CAPTION_RE.match(block.text) and _caption_like(block.text, block.size, body_size):
                block.role = "caption"
            elif _is_heading(block.text, block.size, body_size, block.bold):
                block.role = "heading"

    title = _detect_title(pages, body_size)
    authors = _detect_authors(pages, title, body_size)
    abstract, sections = _detect_sections(pages, body_size, title)
    if not abstract:
        abstract = sections[0].paragraphs[0] if sections and sections[0].key == "intro" and sections[0].paragraphs else ""
    figures = _detect_figures(pages, body_size)
    references = _detect_references(sections)

    paper = Paper(
        source=path,
        source_type=source_type,
        title=title,
        authors=authors,
        abstract=abstract,
        sections=sections,
        figures=figures,
        pages=pages,
        page_count=len(pages),
        language=detect_language(" ".join(p.text for p in pages)),
        references=references,
    )
    _finalize_paper(paper)
    return paper


def _caption_like(text: str, size: float, body_size: float) -> bool:
    match = CAPTION_RE.match(text)
    if not match:
        return False
    sep = match.group("sep") or ""
    caption = match.group("caption") or ""
    # Require a separator or a caption-like sentence; avoid "Figure 2 shows ...".
    if sep in {":", ".", "-", "—"}:
        return True
    if size and body_size and size < body_size * 0.98:
        return True
    return not re.match(r"^(shows?|illustrates?|presents?|depicts?|compares?|reports?)\b", caption.strip(), re.I)


def _detect_title(pages: list[Page], body_size: float) -> str:
    if not pages:
        return ""
    page = pages[0]
    candidates = [b for b in page.blocks if b.bbox and b.bbox[1] < page.height * 0.48 and len(b.text) > 8]
    if not candidates:
        candidates = [b for b in page.blocks if len(b.text) > 8][:10]
    if not candidates:
        return ""
    max_size = max((b.size or 0) for b in candidates)
    # Consider all blocks near the largest font size, in reading order.
    top = [b for b in candidates if (b.size or 0) >= max_size * 0.92 and len(b.text) < 300]
    top.sort(key=lambda b: (b.bbox[1] if b.bbox else 0, b.bbox[0] if b.bbox else 0))
    title_parts: list[str] = []
    for block in top[:4]:
        if re.match(r"^(arxiv|published|proceedings|conference|journal|doi|https?://)", block.text, re.I):
            continue
        title_parts.append(block.text)
        if len(" ".join(title_parts)) > 160:
            break
    title = _join_lines(title_parts)
    title = re.sub(r"^arxiv:\s*[0-9.]+v?\d*\s*", "", title, flags=re.I)
    title = re.sub(r"\s*\[[0-9, ]+\]\s*$", "", title)
    return title[:300]


def _detect_authors(pages: list[Page], title: str, body_size: float) -> str:
    if not pages or not title:
        return ""
    page = pages[0]
    title_key = text_key(title)[:80]
    found_title = False
    for block in page.blocks:
        if not block.bbox:
            continue
        key = text_key(block.text)[:80]
        if key and (key in title_key or title_key in key):
            found_title = True
            continue
        if not found_title:
            continue
        if block.bbox[1] > page.height * 0.55:
            break
        text = block.text
        if re.search(r"@|university|institute|department|laborator|inc\.|google|microsoft|meta\b", text, re.I):
            continue
        if len(text) < 4 or len(text) > 300:
            continue
        if re.search(r"[,;]| and |·", text) or re.match(r"^[A-Z][a-z]+ [A-Z]", text):
            return text[:250]
    # Fallback: block immediately after the title block.
    for idx, block in enumerate(page.blocks):
        if title_key and title_key in text_key(block.text):
            if idx + 1 < len(page.blocks):
                candidate = page.blocks[idx + 1].text
                if 4 < len(candidate) < 300 and not re.search(r"abstract|introduction", candidate, re.I):
                    return candidate[:250]
            break
    return ""


def _detect_sections(pages: list[Page], body_size: float, title: str = "") -> tuple[str, list[Section]]:
    sections: list[Section] = []
    current: Optional[Section] = None
    abstract = ""
    for page in pages:
        for block in page.blocks:
            text = block.text.strip()
            if not text:
                continue
            if block.role == "caption":
                continue
            if page.number == 1 and title and text_key(text)[:80] and text_key(text)[:80] in text_key(title):
                # The paper title is not a section heading.
                continue
            if block.role == "heading" or _is_heading(text, block.size, body_size, block.bold):
                heading = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", text).strip(" :")
                key = _section_key(heading)
                if key == "references":
                    current = Section(key="references", heading=heading, level=1, start_page=page.number, end_page=page.number)
                    sections.append(current)
                    continue
                current = Section(
                    key=key,
                    heading=heading,
                    level=1 + len(re.findall(r"\.", text.split()[0])) if text.split() and re.match(r"^\d", text) else 1,
                    start_page=page.number,
                    end_page=page.number,
                )
                sections.append(current)
                if key == "abstract":
                    abstract = ""
                continue
            if current is None:
                if re.match(r"^abstract\b", text, re.I):
                    abstract = re.sub(r"^abstract\s*[:.\-—]?\s*", "", text, flags=re.I)
                    current = Section(key="abstract", heading="Abstract", level=1, start_page=page.number, end_page=page.number)
                    sections.append(current)
                continue
            if len(text) < 12:
                continue
            if re.fullmatch(r"\d{1,4}", text) or re.match(r"^(arxiv|https?://|doi:)", text, re.I):
                continue
            current.paragraphs.append(text)
            current.end_page = page.number
            if current.key == "abstract":
                abstract = (abstract + " " + text).strip()

    # If no abstract heading was found, use the first paragraph that starts with "Abstract".
    if not abstract:
        for page in pages[:3]:
            for block in page.blocks:
                if re.match(r"^abstract\b", block.text, re.I):
                    abstract = re.sub(r"^abstract\s*[:.\-—]?\s*", "", block.text, flags=re.I)
                    break
            if abstract:
                break

    for section in sections:
        if not section.sentences:
            section.sentences = [s for paragraph in section.paragraphs for s in sentence_split(paragraph)]
    # Remove reference entries from narrative sections.
    for section in sections:
        if section.key != "references":
            section.paragraphs = [p for p in section.paragraphs if not re.match(r"^\[\d+\]", p)]
            section.sentences = [s for s in section.sentences if not re.match(r"^\[\d+\]", s)]
    return one_line(abstract), sections


def _detect_references(sections: list[Section]) -> list[str]:
    ref = next((s for s in sections if s.key == "references"), None)
    if not ref:
        return []
    entries: list[str] = []
    for paragraph in ref.paragraphs:
        paragraph = re.sub(r"^\[\d+\]\s*", "", paragraph).strip()
        if len(paragraph) < 15:
            continue
        entries.append(paragraph)
    if not entries:
        for sentence in ref.sentences:
            sentence = re.sub(r"^\[\d+\]\s*", "", sentence).strip()
            if len(sentence) >= 15:
                entries.append(sentence)
    return entries[:40]


def _detect_figures(pages: list[Page], body_size: float = 10.0) -> list[Figure]:
    figures: list[Figure] = []
    for page in pages:
        blocks = page.blocks
        for index, block in enumerate(blocks):
            match = CAPTION_RE.match(block.text)
            if not match:
                continue
            if not _caption_like(block.text, block.size, body_size):
                continue
            kind_raw = match.group("kind").lower()
            kind = "table" if kind_raw.startswith("table") else "figure"
            number = match.group("num")
            label = f"{'Table' if kind == 'table' else 'Figure'} {number}"
            caption = one_line(match.group("caption"))
            caption = re.sub(r"^[.:\-—]\s*", "", caption)
            if len(caption) < 8:
                continue
            quote = one_line(f"{label}. {caption}")
            bbox, region_page = _figure_region(pages, page, index, kind, block)
            figures.append(
                Figure(
                    label=label,
                    kind=kind,
                    number=number,
                    caption=caption[:1200],
                    page=region_page if region_page else page.number,
                    bbox=bbox,
                    quote=quote,
                )
            )
    # Deduplicate by label, keeping the most specific caption.
    by_label: dict[str, Figure] = {}
    for figure in figures:
        key = figure.label.lower()
        if key not in by_label or len(figure.caption) > len(by_label[key].caption):
            by_label[key] = figure
    return sorted(by_label.values(), key=lambda f: (f.page, 0 if f.kind == "figure" else 1, f.number))


def _figure_region(
    pages: list[Page], page: Page, index: int, kind: str, caption_block: Block
) -> tuple[Optional[tuple[float, float, float, float]], int]:
    if caption_block.bbox is None:
        return None, page.number
    cap_box = caption_block.bbox
    blocks = [b for b in page.blocks if b.bbox is not None and b is not caption_block]
    width = page.width
    height = page.height
    margin_x = width * 0.06
    margin_y = height * 0.05

    if kind == "table":
        below = [b for b in blocks if b.bbox[1] >= cap_box[3] - 4]
        end_y = min((b.bbox[1] for b in below), default=height - margin_y)
        start_y = cap_box[3] + 2
        if end_y - start_y < 40:
            above = [b for b in blocks if b.bbox[3] <= cap_box[1] + 2]
            start_y = max((b.bbox[3] for b in above), default=margin_y)
            end_y = cap_box[1] - 2
    else:
        above = [b for b in blocks if b.bbox[3] <= cap_box[1] + 2]
        start_y = max((b.bbox[3] for b in above), default=margin_y)
        end_y = cap_box[1] - 2
        if end_y - start_y < 40:
            below = [b for b in blocks if b.bbox[1] >= cap_box[3] - 4]
            start_y = cap_box[3] + 2
            end_y = min((b.bbox[1] for b in below), default=height - margin_y)

    # If the caption is narrow, it is likely a single column: keep the column width.
    if (cap_box[2] - cap_box[0]) < width * 0.55:
        x0 = max(margin_x, cap_box[0] - 12)
        x1 = min(width - margin_x, cap_box[2] + 12)
    else:
        x0 = margin_x
        x1 = width - margin_x
    start_y = max(margin_y, start_y)
    end_y = min(height - margin_y, end_y)
    if end_y - start_y < 30:
        return None, page.number
    if end_y - start_y > height * 0.82:
        # Avoid capturing a whole page when the block ordering is ambiguous.
        end_y = start_y + height * 0.55
    return (x0, start_y, x1, end_y), page.number


def _finalize_paper(paper: Paper) -> None:
    # Normalize title/abstract and add a synthetic abstract section if needed.
    paper.title = one_line(paper.title)
    paper.abstract = one_line(paper.abstract)
    if paper.abstract and not any(s.key == "abstract" for s in paper.sections):
        paper.sections.insert(
            0,
            Section(
                key="abstract",
                heading="Abstract",
                level=1,
                start_page=1,
                end_page=1,
                paragraphs=[paper.abstract],
                sentences=sentence_split(paper.abstract),
            ),
        )
    if not paper.sections and paper.abstract:
        paper.sections.append(
            Section(
                key="abstract",
                heading="Abstract",
                level=1,
                start_page=1,
                end_page=1,
                paragraphs=[paper.abstract],
                sentences=sentence_split(paper.abstract),
            )
        )
    # Numeric index over section sentences.
    from .util import NUMBER_RE

    seen: set[tuple[str, str, int]] = set()
    for section in paper.sections:
        for sentence in section.sentences:
            for match in NUMBER_RE.finditer(sentence):
                token = match.group(0).strip()
                key = (token.lower(), sentence[:160].lower(), section.start_page)
                if key in seen:
                    continue
                seen.add(key)
                paper.numeric_index.append(
                    {
                        "token": token,
                        "sentence": sentence[:400],
                        "page": section.start_page,
                        "section": section.key,
                    }
                )
    if not paper.language or paper.language not in {"zh", "en"}:
        paper.language = "zh" if count_cjk(paper.full_text) > 100 else "en"


# ---------------------------------------------------------------------------
# Asset export
# ---------------------------------------------------------------------------

def _safe_asset_name(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") + ".png"


def _trim_image(path: Path) -> tuple[int, int]:
    try:
        from PIL import Image, ImageChops

        image = Image.open(path).convert("RGB")
        background = Image.new("RGB", image.size, (255, 255, 255))
        diff = ImageChops.difference(image, background)
        bbox = diff.getbbox()
        if bbox:
            pad = 10
            box = (
                max(0, bbox[0] - pad),
                max(0, bbox[1] - pad),
                min(image.width, bbox[2] + pad),
                min(image.height, bbox[3] + pad),
            )
            image = image.crop(box)
        image.save(path, "PNG", optimize=True)
        return image.width, image.height
    except Exception:
        return 0, 0


def _export_figures_fitz(path: Path, paper: Paper, assets_dir: Path) -> None:
    try:
        import fitz  # type: ignore

        ensure_dir(assets_dir)
        doc = fitz.open(str(path))
        for figure in paper.figures:
            if not figure.bbox:
                continue
            page = doc[figure.page - 1]
            rect = fitz.Rect(*figure.bbox)
            if rect.is_empty or rect.width < 20 or rect.height < 20:
                continue
            zoom = 200 / 72.0
            pix = page.get_pixmap(clip=rect, matrix=fitz.Matrix(zoom, zoom), alpha=False)
            asset = assets_dir / _safe_asset_name(figure.label)
            pix.save(str(asset))
            figure.width, figure.height = _trim_image(asset)
            figure.asset = str(asset)
        doc.close()
    except Exception as exc:
        paper.warnings.append(f"figure export failed: {exc}")


def _export_figures_poppler(path: Path, paper: Paper, assets_dir: Path) -> None:
    import tempfile

    from .util import run_command, which

    pdftoppm = which("pdftoppm")
    if not pdftoppm:
        paper.warnings.append("pdftoppm not found; figures not exported")
        return
    ensure_dir(assets_dir)
    for figure in paper.figures:
        if not figure.bbox:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "page"
            result = run_command(
                [pdftoppm, "-f", str(figure.page), "-l", str(figure.page), "-r", "200", "-png", "-singlefile", str(path), str(prefix)],
                timeout=120,
            )
            image_path = prefix.with_suffix(".png")
            if not result["ok"] or not image_path.exists():
                continue
            try:
                from PIL import Image

                image = Image.open(image_path)
                # bbox is in PDF points; rendered image is at 200/72 scale.
                scale = 200 / 72.0
                x0, y0, x1, y1 = figure.bbox
                image = image.crop((int(x0 * scale), int(y0 * scale), int(x1 * scale), int(y1 * scale)))
                asset = assets_dir / _safe_asset_name(figure.label)
                image.save(asset, "PNG", optimize=True)
                figure.width, figure.height = _trim_image(asset)
                figure.asset = str(asset)
            except Exception:
                continue


def _export_images_pypdf(path: Path, paper: Paper, assets_dir: Path) -> None:
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        ensure_dir(assets_dir)
        for page_index, page in enumerate(reader.pages):
            candidates = []
            try:
                for image in page.images:
                    data = image.data
                    if len(data) > 8000:
                        candidates.append(data)
            except Exception:
                continue
            if not candidates:
                continue
            # Pair the largest image on the page with a figure caption on that page.
            page_figures = [f for f in paper.figures if f.page == page_index + 1 and not f.asset]
            for figure, data in zip(page_figures, sorted(candidates, key=len, reverse=True)):
                asset = assets_dir / _safe_asset_name(figure.label)
                try:
                    asset.write_bytes(data)
                    figure.width, figure.height = _trim_image(asset)
                    figure.asset = str(asset)
                except Exception:
                    continue
    except Exception as exc:
        paper.warnings.append(f"image extraction failed: {exc}")


def _export_images_docx(path: Path, paper: Paper, assets_dir: Path) -> None:
    try:
        import zipfile

        ensure_dir(assets_dir)
        with zipfile.ZipFile(path) as archive:
            media = [name for name in archive.namelist() if name.startswith("word/media/")]
            for idx, name in enumerate(sorted(media)[:20]):
                data = archive.read(name)
                if len(data) < 5000:
                    continue
                asset = assets_dir / f"docx-image-{idx + 1}.png"
                asset.write_bytes(data)
                _trim_image(asset)
        # No reliable caption association; leave figures unassigned.
    except Exception as exc:
        paper.warnings.append(f"docx image extraction failed: {exc}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _ocr_language(tesseract: str) -> str:
    result = run_command([tesseract, "--list-langs"], timeout=20)
    langs = set()
    if result.get("ok"):
        for line in result.get("stdout", "").splitlines():
            line = line.strip()
            if line and not line.lower().startswith("list of available"):
                langs.add(line)
    if "chi_sim" in langs and "eng" in langs:
        return "chi_sim+eng"
    if "chi_sim" in langs:
        return "chi_sim"
    return "eng"


def _ocr_pdf(path: Path) -> Optional[Paper]:
    """OCR fallback for scanned/encrypted PDFs when a tesseract binary exists.

    This is deliberately conservative: it only runs after the normal text
    backends produced little or no text, and it keeps the OCR output in the
    same Paper structure so the evidence/planning layers remain unchanged.
    """
    tesseract = which("tesseract")
    if not tesseract:
        return None
    language = _ocr_language(tesseract)
    images: list[tuple[int, Path, float, float]] = []
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(path))
        tmp = tempfile.mkdtemp(prefix="paper2deck-ocr-")
        tmp_path = Path(tmp)
        for index, page in enumerate(doc):
            if index >= 40:
                break
            pix = page.get_pixmap(matrix=fitz.Matrix(200 / 72, 200 / 72), alpha=False)
            image = tmp_path / f"page-{index + 1:02d}.png"
            pix.save(str(image))
            images.append((index + 1, image, float(page.rect.width), float(page.rect.height)))
        doc.close()
    except Exception:
        images = []
    if not images:
        pdftoppm = which("pdftoppm")
        if pdftoppm:
            import subprocess

            tmp_path = Path(tempfile.mkdtemp(prefix="paper2deck-ocr-"))
            # Discover page count through pdfinfo/pypdf if possible.
            page_count = 0
            try:
                from pypdf import PdfReader

                page_count = len(PdfReader(str(path)).pages)
            except Exception:
                page_count = 0
            for index in range(1, min(page_count, 40) + 1):
                image = tmp_path / f"page-{index:02d}.png"
                result = run_command(
                    [pdftoppm, "-f", str(index), "-l", str(index), "-r", "200", "-png", "-singlefile", str(path), str(image.with_suffix(""))],
                    timeout=120,
                )
                if result.get("ok") and image.exists():
                    images.append((index, image, 612.0, 792.0))
    if not images:
        return None

    pages: list[Page] = []
    for page_number, image, width, height in images:
        result = run_command([tesseract, str(image), "stdout", "-l", language, "--psm", "6"], timeout=120)
        if not result.get("ok"):
            continue
        text = normalize_text(result.get("stdout", ""))
        if len(text.strip()) < 10:
            continue
        blocks = _pypdf_blocks(text, page_number)
        pages.append(
            Page(
                number=page_number,
                width=width,
                height=height,
                blocks=blocks,
                text="\n".join(block.text for block in blocks),
            )
        )
    if not pages:
        return None
    paper = _structure_from_pages(path, ".pdf", pages)
    paper.backend = "ocr"
    paper.warnings.append(
        "OCR fallback was used because the PDF had little/no extractable text; verify numbers and units against the source images."
    )
    return paper


def extract_paper(path: Path, assets_dir: Optional[Path] = None) -> Paper:
    path = Path(path).resolve()
    suffix = path.suffix.lower()
    errors: list[str] = []
    if suffix == ".pdf":
        best: Optional[Paper] = None
        best_len = -1
        for backend in (_extract_pdf_fitz, _extract_pdf_poppler, _extract_pdf_pypdf):
            try:
                candidate = backend(path, assets_dir)
                text_len = len(candidate.full_text.strip())
                if text_len > 120:
                    return candidate
                if text_len > best_len:
                    best = candidate
                    best_len = text_len
            except Exception as exc:
                errors.append(f"{backend.__name__}: {exc}")
        ocr = _ocr_pdf(path)
        if ocr is not None and len(ocr.full_text.strip()) > 120:
            return ocr
        if best is not None:
            return best
        paper = Paper(source=path, source_type=".pdf", backend="none")
        paper.warnings.append("all PDF backends failed: " + " | ".join(errors)[:1200])
        return paper
    if suffix == ".docx":
        return _extract_docx(path, assets_dir)
    if suffix == ".tex":
        return _extract_tex(path, assets_dir)
    if suffix in {".md", ".txt"}:
        return _extract_text(path, assets_dir)
    paper = Paper(source=path, source_type=suffix, backend="none")
    paper.warnings.append(f"unsupported source type: {suffix}")
    return paper


def save_digest(paper: Paper, output_dir: Path, max_sentences: int = 8) -> dict[str, Any]:
    digest = paper.to_digest()
    # Keep the digest compact enough for an agent to read in one request.
    for section in digest["sections"]:
        section["sentences"] = section["sentences"][:max_sentences]
        section["paragraphs"] = section["paragraphs"][:4]
    digest["numeric_index"] = digest["numeric_index"][:120]
    digest["references"] = digest["references"][:20]
    write_json(output_dir / "paper_digest.json", digest)
    return digest
