"""Build an editable PPTX deck from a paper2deck plan."""

from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import Any, Optional

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.util import Emu, Inches, Pt
from pptx.oxml.ns import qn

from .case import CaseSpec
from .util import count_cjk, ensure_dir, one_line, run_command, which, write_json


NAVY = RGBColor(0x0F, 0x20, 0x38)
TEAL = RGBColor(0x0E, 0x7C, 0x86)
INK = RGBColor(0x1D, 0x27, 0x33)
GRAY = RGBColor(0x5B, 0x67, 0x70)
LIGHT = RGBColor(0xF2, 0xF5, 0xF7)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
ACCENT_SOFT = RGBColor(0xD9, 0xEE, 0xF0)


def _ph_name(shape) -> str:
    try:
        value = str(shape.placeholder_format.type).split(".")[-1]
        return value.split(" ")[0].strip()
    except Exception:
        return "NONE"


def _set_east_asian_font(run, typeface: str) -> None:
    try:
        rpr = run._r.get_or_add_rPr()
        ea = rpr.find(qn("a:ea"))
        if ea is None:
            from pptx.oxml.xmlchemy import OxmlElement

            ea = OxmlElement("a:ea")
            rpr.append(ea)
        ea.set("typeface", typeface)
        cs = rpr.find(qn("a:cs"))
        if cs is None:
            from pptx.oxml.xmlchemy import OxmlElement

            cs = OxmlElement("a:cs")
            rpr.append(cs)
        cs.set("typeface", typeface)
    except Exception:
        pass


_FONT_CACHE: Optional[list[str]] = None


def _installed_fonts() -> list[str]:
    global _FONT_CACHE
    if _FONT_CACHE is not None:
        return _FONT_CACHE
    names: list[str] = []
    fc_list = which("fc-list")
    if fc_list:
        result = run_command([fc_list, "-f", "%{family}\n"], timeout=15)
        if result.get("ok"):
            for line in result.get("stdout", "").splitlines():
                for name in line.split(","):
                    name = name.strip()
                    if name:
                        names.append(name)
    _FONT_CACHE = names
    return names


def _font_name(language: str) -> str:
    installed = {name.lower(): name for name in _installed_fonts()}
    candidates = (
        ["Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Zen Hei", "Microsoft YaHei", "PingFang SC", "Arial Unicode MS"]
        if language == "zh"
        else ["Arial", "Liberation Sans", "Helvetica", "DejaVu Sans", "Noto Sans"]
    )
    for candidate in candidates:
        if candidate.lower() in installed:
            return installed[candidate.lower()]
    # No font discovery available (e.g. Windows): keep the conventional names.
    return candidates[0]


def _background_is_dark(slide) -> bool:
    candidates = []
    try:
        candidates.append(slide.background)
    except Exception:
        pass
    try:
        candidates.append(slide.slide_layout.background)
    except Exception:
        pass
    try:
        candidates.append(slide.slide_layout.slide_master.background)
    except Exception:
        pass
    for background in candidates:
        try:
            fill = background.fill
            if fill.type is None:
                continue
            rgb = fill.fore_color.rgb
            luminance = (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255.0
            return luminance < 0.5
        except Exception:
            continue
    return False


def _set_run(
    run,
    size: float,
    *,
    bold: Optional[bool] = None,
    color: Optional[RGBColor] = None,
    font: Optional[str] = None,
) -> None:
    run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    if font:
        run.font.name = font
        _set_east_asian_font(run, font)


def _clear_text_frame(text_frame) -> None:
    text_frame.clear()
    # Remove all but the first paragraph so old runs cannot leak through.
    while len(text_frame.paragraphs) > 1:
        p = text_frame.paragraphs[-1]._p
        p.getparent().remove(p)
    text_frame.word_wrap = True


def _set_paragraph_spacing(paragraph, before: float = 0, after: float = 6, line: float = 1.0) -> None:
    paragraph.space_before = Pt(before)
    paragraph.space_after = Pt(after)
    paragraph.line_spacing = line


def _hanging_indent(paragraph, marL_in: float = 0.28, indent_in: float = -0.22) -> None:
    try:
        ppr = paragraph._p.get_or_add_pPr()
        ppr.set("marL", str(int(Inches(marL_in))))
        ppr.set("indent", str(int(Inches(indent_in))))
    except Exception:
        pass


def _estimate_lines(text: str, width_in: float, font_pt: float, language: str) -> int:
    width_pt = max(24.0, width_in * 72.0)
    cjk = count_cjk(text)
    if language == "zh" or cjk > len(text) * 0.3:
        char_width = font_pt * 0.98
    else:
        char_width = font_pt * 0.62
    chars_per_line = max(6, int(width_pt / max(1.0, char_width)))
    # Explicit newlines count as separate lines.
    lines = 0
    for segment in text.split("\n"):
        lines += max(1, math.ceil(len(segment) / chars_per_line))
    return lines


def _fit_bullets(
    bullets: list[str],
    width_in: float,
    height_in: float,
    base_pt: float,
    language: str,
    min_pt: float = 13.0,
) -> tuple[float, list[str]]:
    bullets = list(bullets)
    for size in range(int(base_pt), int(min_pt) - 1, -1):
        total = 0
        for bullet in bullets:
            total += _estimate_lines("• " + bullet, width_in, size, language)
        total += max(0, len(bullets) - 1) * 0.45
        if total * size * 1.22 / 72.0 <= height_in:
            return float(size), bullets
    # Drop trailing bullets before truncating text.
    while len(bullets) > 1:
        bullets = bullets[:-1]
        for size in range(int(base_pt), int(min_pt) - 1, -1):
            total = sum(_estimate_lines("• " + b, width_in, size, language) for b in bullets)
            total += max(0, len(bullets) - 1) * 0.45
            if total * size * 1.22 / 72.0 <= height_in:
                return float(size), bullets
    return min_pt, bullets


def _fit_title(title: str, width_in: float, height_in: float, language: str, base: float = 30.0) -> float:
    max_lines = 3 if height_in >= 1.02 else 2
    for size in (base, base - 2, base - 4, 24, 22, 20):
        if size < 20:
            break
        lines = _estimate_lines(title, width_in, size, language)
        if lines <= max_lines and lines * size * 1.22 / 72.0 <= height_in:
            return size
    return 20.0


ROLE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("title", ("title", "cover", "封面", "题目", "报告题目")),
    ("context", ("background", "motivation", "introduction", "problem", "question", "背景", "动机", "问题", "引言")),
    ("method", ("method", "approach", "architecture", "framework", "model", "方法", "架构", "模型", "设计")),
    ("results", ("result", "evaluation", "performance", "结果", "性能", "效果")),
    ("setup", ("setup", "experiment", "dataset", "实验", "设置", "数据", "评测")),
    ("discussion", ("analysis", "discussion", "limitation", "分析", "讨论", "局限", "不足")),
    ("conclusion", ("conclusion", "summary", "takeaway", "结论", "总结", "展望")),
    ("backup", ("reference", "appendix", "backup", "致谢", "谢谢", "参考文献", "附录", "备份")),
]


PLAN_ROLE_MAP = {
    "title": "title",
    "motivation": "context",
    "question": "context",
    "contributions": "context",
    "method": "method",
    "method_detail": "method",
    "setup": "setup",
    "results": "results",
    "results_detail": "results",
    "ablation": "results",
    "analysis": "discussion",
    "limitations": "discussion",
    "conclusion": "conclusion",
    "references": "backup",
    "backup": "backup",
}


def _slide_role(slide, index: int) -> str:
    """Infer the page role of a starting-deck slide without trusting its order."""
    try:
        title = slide.shapes.title.text if slide.shapes.title is not None else ""
    except Exception:
        title = ""
    try:
        layout_name = slide.slide_layout.name or ""
    except Exception:
        layout_name = ""
    sample = " ".join(
        shape.text for shape in slide.shapes
        if getattr(shape, "has_text_frame", False)
    )
    low_title = title.lower()
    low_layout = layout_name.lower()
    if index == 0 and ("title slide" in low_layout or not low_title):
        return "title"
    if "title slide" in low_layout or "封面" in layout_name:
        return "title"
    for role, keywords in ROLE_KEYWORDS:
        if any(keyword in low_title for keyword in keywords):
            return role
    for role, keywords in ROLE_KEYWORDS:
        if any(keyword in low_layout for keyword in keywords):
            return role
    # Very small decks often use only title/content layouts; fall back to order.
    if index == 0:
        return "title"
    if index == 1:
        return "context"
    return "generic"


def _plan_role(slide: dict[str, Any]) -> str:
    return PLAN_ROLE_MAP.get(str(slide.get("kind", "")), "context")


class DeckBuilder:
    def __init__(
        self,
        plan: dict[str, Any],
        case: CaseSpec,
        output_path: Path,
        template_info_path: Optional[Path] = None,
    ) -> None:
        self.plan = plan
        self.case = case
        self.output_path = output_path
        self.template_info_path = template_info_path
        self.language = plan.get("language", "en")
        self.font = _font_name(self.language)
        self.prs: Optional[Presentation] = None
        self.template_info: dict[str, Any] = {}
        self.warnings: list[str] = []
        self.preserved_title_slide = False
        self._source_path: Optional[Path] = None
        self._mode = "fallback"
        self._starting_roles: list[str] = []

    # ------------------------------------------------------------------
    # Opening and template handling
    # ------------------------------------------------------------------
    def open(self) -> None:
        source = self.case.starting_deck or self.case.template
        if source and source.exists():
            self._source_path = source
            self.prs = Presentation(str(source))
            if self.case.starting_deck and len(self.prs.slides) > 0:
                slide_count = len(self.prs.slides)
                explicit_count = self.case.slide_max
                looks_like_skeleton = slide_count >= 3 or (
                    explicit_count is not None and slide_count >= int(explicit_count)
                )
                if looks_like_skeleton:
                    self._mode = "edit"
                    self._starting_roles = [_slide_role(slide, idx) for idx, slide in enumerate(self.prs.slides)]
                else:
                    # A one/two-slide "starting" file is usually a cover or
                    # design reference, not a fixed page skeleton.
                    self._mode = "template"
            else:
                self._mode = "template"
        else:
            self._mode = "fallback"
            self.prs = Presentation()
            self.prs.slide_width = Inches(13.333)
            self.prs.slide_height = Inches(7.5)

        self.template_info = self._inspect_template(source)
        if self.template_info_path:
            write_json(self.template_info_path, self.template_info)

        if self._mode == "template":
            self._delete_all_slides()
        # Fallback template has no slides, but be defensive.
        if self._mode == "fallback":
            self._delete_all_slides()

    def _inspect_template(self, source: Optional[Path]) -> dict[str, Any]:
        assert self.prs is not None
        layouts = []
        for master_index, master in enumerate(self.prs.slide_masters):
            for layout in master.slide_layouts:
                placeholders = []
                for shape in layout.placeholders:
                    placeholders.append(_ph_name(shape))
                layouts.append(
                    {
                        "name": layout.name,
                        "master": master_index,
                        "placeholders": placeholders,
                    }
                )
        return {
            "mode": self._mode,
            "source": str(source) if source else None,
            "slide_width": self.prs.slide_width,
            "slide_height": self.prs.slide_height,
            "slide_width_in": round(self.prs.slide_width / 914400, 3),
            "slide_height_in": round(self.prs.slide_height / 914400, 3),
            "masters": len(self.prs.slide_masters),
            "layouts": layouts,
            "slides_before": len(self.prs.slides),
            "layout_count": len(layouts),
            "starting_slide_roles": list(self._starting_roles),
        }

    def _delete_all_slides(self) -> None:
        assert self.prs is not None
        sld_id_lst = self.prs.slides._sldIdLst
        for sld_id in list(sld_id_lst):
            r_id = sld_id.rId
            try:
                self.prs.part.drop_rel(r_id)
            except Exception:
                pass
            sld_id_lst.remove(sld_id)

    def _delete_slides_from(self, start: int) -> None:
        assert self.prs is not None
        sld_id_lst = self.prs.slides._sldIdLst
        ids = list(sld_id_lst)
        for sld_id in ids[start:]:
            r_id = sld_id.rId
            try:
                self.prs.part.drop_rel(r_id)
            except Exception:
                pass
            sld_id_lst.remove(sld_id)

    def _preserve_or_clear_starting_deck(self) -> None:
        assert self.prs is not None
        first = self.prs.slides[0]
        has_title = False
        try:
            has_title = first.shapes.title is not None
        except Exception:
            has_title = False
        if has_title and len(first.shapes) <= 12:
            self.preserved_title_slide = True
            # Remove sample body copy that is not in a placeholder; keep
            # decorative shapes, logos, and the title/subtitle placeholders.
            for shape in list(first.shapes):
                try:
                    if shape.is_placeholder:
                        continue
                except Exception:
                    continue
                if shape.has_text_frame and len(shape.text.strip()) > 30:
                    sp = shape._element
                    sp.getparent().remove(sp)
            self._delete_slides_from(1)
        else:
            self._delete_all_slides()

    # ------------------------------------------------------------------
    # Layout selection
    # ------------------------------------------------------------------
    def _all_layouts(self) -> list[Any]:
        assert self.prs is not None
        layouts = []
        for master in self.prs.slide_masters:
            layouts.extend(master.slide_layouts)
        return layouts

    def _layout_by_kind(self, kind: str):
        assert self.prs is not None
        best = None
        best_score = -100.0
        for layout in self._all_layouts():
            types = []
            for shape in layout.placeholders:
                types.append(_ph_name(shape))
            name = (layout.name or "").lower()
            score = 0.0
            if kind == "title":
                if "TITLE" in types or "CENTER_TITLE" in types:
                    score += 4
                if "SUBTITLE" in types:
                    score += 4
                if "title slide" in name or "cover" in name:
                    score += 6
                if "section" in name:
                    score -= 2
            elif kind == "section":
                if "SECTION_HEADER" in types:
                    score += 10
                if "section" in name:
                    score += 4
            elif kind == "visual":
                if "PICTURE" in types:
                    score += 8
                if "TITLE" in types:
                    score += 3
                if "BODY" in types or "OBJECT" in types:
                    score += 2
            else:
                if "TITLE" in types or "CENTER_TITLE" in types:
                    score += 4
                if "BODY" in types or "OBJECT" in types:
                    score += 5
                if "title and content" in name:
                    score += 4
                if "two content" in name or "comparison" in name:
                    score -= 1
            if "blank" in name:
                score -= 1
            if score > best_score:
                best_score = score
                best = layout
        if best is None:
            layouts = self._all_layouts()
            best = layouts[0] if layouts else self.prs.slide_layouts[0]
        return best

    def _placeholders(self, slide) -> tuple[Optional[Any], Optional[Any], list[Any]]:
        title = None
        body = None
        others = []
        for shape in slide.placeholders:
            ph_type = _ph_name(shape)
            if title is None and ph_type in {"TITLE", "CENTER_TITLE"}:
                title = shape
            elif body is None and ph_type in {"BODY", "OBJECT", "TEXT"}:
                body = shape
            elif ph_type in {"SUBTITLE"}:
                others.append(shape)
        if title is None:
            try:
                title = slide.shapes.title
            except Exception:
                title = None
        return title, body, others

    # ------------------------------------------------------------------
    # Slide filling
    # ------------------------------------------------------------------
    def _set_title(self, slide, text: str, kind: str = "content") -> None:
        assert self.prs is not None
        title_shape, _, _ = self._placeholders(slide)
        template_style = self._mode in {"template", "edit"} and title_shape is not None
        slide_w_in = self.prs.slide_width / 914400
        slide_h_in = self.prs.slide_height / 914400
        if title_shape is not None:
            width_in = max(2.0, title_shape.width / 914400)
            height_in = max(0.5, title_shape.height / 914400)
            base = 34.0 if kind == "title" else 28.0
            original_size = None
            try:
                runs = title_shape.text_frame.paragraphs[0].runs
                if runs and runs[0].font.size is not None:
                    original_size = runs[0].font.size.pt
            except Exception:
                original_size = None
            if template_style and original_size:
                base = max(20.0, min(base, original_size))
            size = _fit_title(text, width_in, height_in, self.language, base)
            text_frame = title_shape.text_frame
            _clear_text_frame(text_frame)
            if self._mode == "fallback":
                text_frame.vertical_anchor = MSO_ANCHOR.TOP
            p = text_frame.paragraphs[0]
            p.text = text
            if self._mode == "fallback" or title_shape is None:
                p.alignment = PP_ALIGN.LEFT
            _set_paragraph_spacing(p, after=4)
            color = WHITE if (self._mode == "fallback" and kind == "title") else None
            for run in p.runs:
                if template_style:
                    # Preserve the template's theme font/color/bold; only cap
                    # the size so a long claim still fits the placeholder.
                    run.font.size = Pt(size)
                else:
                    _set_run(run, size, bold=True, color=color, font=self.font)
        else:
            # No title placeholder: add a textbox in a safe area.
            left = Inches(0.6)
            top = Inches(0.35)
            width = Inches(slide_w_in - 1.2)
            height = Inches(0.95 if kind != "title" else 1.4)
            box = slide.shapes.add_textbox(left, top, width, height)
            tf = box.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.text = text
            size = _fit_title(text, width / 914400, height / 914400, self.language, 30.0)
            for run in p.runs:
                color = WHITE if (self._mode == "fallback" and kind == "title") else NAVY
                _set_run(run, size, bold=True, color=color, font=self.font)

    def _set_bullets(self, slide, bullets: list[str], kind: str = "content", visual: bool = False) -> None:
        assert self.prs is not None
        title_shape, body_shape, _ = self._placeholders(slide)
        slide_w_in = self.prs.slide_width / 914400
        slide_h_in = self.prs.slide_height / 914400
        if body_shape is not None:
            left_in = body_shape.left / 914400
            top_in = body_shape.top / 914400
            width_in = body_shape.width / 914400
            height_in = body_shape.height / 914400
            original_body_size = None
            try:
                runs = body_shape.text_frame.paragraphs[0].runs
                if runs and runs[0].font.size is not None:
                    original_body_size = runs[0].font.size.pt
            except Exception:
                original_body_size = None
            if width_in < 0.5:
                width_in = slide_w_in - 1.3
                try:
                    body_shape.width = Inches(width_in)
                except Exception:
                    pass
            using_placeholder = True
            template_style = self._mode in {"template", "edit"}
        else:
            left_in = 0.65
            top_in = 1.6
            width_in = slide_w_in - 1.3
            height_in = slide_h_in - 2.1
            body_shape = slide.shapes.add_textbox(Inches(left_in), Inches(top_in), Inches(width_in), Inches(height_in))
            using_placeholder = False
            template_style = False
            original_body_size = None

        if visual:
            # Keep a text column and reserve the right half for the figure.
            if width_in > slide_w_in * 0.55:
                width_in = slide_w_in * 0.46
                try:
                    body_shape.width = Inches(width_in)
                except Exception:
                    pass
        else:
            # Use the full content width only in the fallback theme. A template
            # body placeholder is part of the designed layout; expanding it
            # would silently override the template.
            if self._mode == "fallback":
                width_in = max(width_in, slide_w_in - 1.25)
        # Write all four geometry values explicitly and in this order. A
        # placeholder may inherit <a:off>/<a:ext> from its layout; changing only
        # one value can leave a transform with an offset but no extent, which
        # renders as a zero-width text column in PowerPoint.
        if height_in < 1.0:
            height_in = max(1.0, slide_h_in - top_in - 0.6)
        try:
            body_shape.left = Inches(left_in)
            body_shape.top = Inches(top_in)
            body_shape.width = Inches(width_in)
            body_shape.height = Inches(height_in)
        except Exception:
            pass
        base = (original_body_size or (19.0 if len(bullets) <= 3 else 17.0)) if template_style else (19.0 if len(bullets) <= 3 else 17.0)
        size, fitted = _fit_bullets(bullets, width_in, height_in, base, self.language)
        text_frame = body_shape.text_frame
        _clear_text_frame(text_frame)
        if self._mode == "fallback":
            text_frame.vertical_anchor = MSO_ANCHOR.TOP
        first = True
        for bullet in fitted:
            p = text_frame.paragraphs[0] if first else text_frame.add_paragraph()
            first = False
            p.text = ("" if using_placeholder else "• ") + bullet
            p.level = 0
            p.alignment = PP_ALIGN.LEFT
            _set_paragraph_spacing(p, before=0, after=7, line=1.02)
            _hanging_indent(p)
            for run in p.runs:
                if using_placeholder and template_style:
                    run.font.size = Pt(size)
                else:
                    _set_run(run, size, bold=False, font=self.font)

    def _add_picture(self, slide, visual: dict[str, Any], kind: str) -> None:
        assert self.prs is not None
        asset = visual.get("asset")
        slide_w = self.prs.slide_width
        slide_h = self.prs.slide_height
        slide_w_in = slide_w / 914400
        slide_h_in = slide_h / 914400
        title_shape, body_shape, _ = self._placeholders(slide)
        top_limit = (title_shape.top + title_shape.height) / 914400 + 0.12 if title_shape is not None else 1.35
        bottom_limit = slide_h_in - 0.55
        right_limit = slide_w_in - 0.55
        has_image = bool(asset and Path(asset).exists())
        picture_placeholder = next(
            (shape for shape in slide.placeholders if _ph_name(shape) == "PICTURE"),
            None,
        )
        if has_image:
            try:
                from PIL import Image

                with Image.open(asset) as image:
                    iw, ih = image.size
                aspect = iw / max(1, ih)
            except Exception:
                aspect = 1.6
            pic = None
            if picture_placeholder is not None:
                try:
                    pic = picture_placeholder.insert_picture(asset)
                except Exception:
                    pic = None
            if pic is None:
                if aspect >= 1.75:
                    # Wide figure: text on top, image bottom.
                    img_w = slide_w_in - 1.1
                    img_h = min((bottom_limit - top_limit) * 0.52, img_w / aspect)
                    left = Inches((slide_w_in - img_w) / 2)
                    top = Inches(bottom_limit - img_h - 0.25)
                else:
                    img_h = min(bottom_limit - top_limit - 0.3, 4.9)
                    img_w = img_h * aspect
                    max_w = slide_w_in * 0.48
                    if img_w > max_w:
                        img_w = max_w
                        img_h = img_w / aspect
                    left = Inches(slide_w_in - 0.55 - img_w)
                    top = Inches(top_limit)
                try:
                    pic = slide.shapes.add_picture(asset, left, top, width=Inches(img_w), height=Inches(img_h))
                    # Keep the image inside the safe area.
                    if pic.top + pic.height > Inches(bottom_limit):
                        pic.top = Inches(bottom_limit) - pic.height
                except Exception as exc:
                    self.warnings.append(f"could not insert {asset}: {exc}")
                    has_image = False

        if not has_image:
            # Evidence card instead of pretending there is a figure.
            left = Inches(slide_w_in * 0.58)
            top = Inches(top_limit + 0.2)
            width = Inches(slide_w_in * 0.36)
            height = Inches(min(3.8, bottom_limit - top_limit - 0.4))
            card = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
            card.fill.solid()
            card.fill.fore_color.rgb = LIGHT
            card.line.color.rgb = ACCENT_SOFT
            tf = card.text_frame
            tf.word_wrap = True
            tf.vertical_anchor = MSO_ANCHOR.TOP
            tf.margin_left = Inches(0.16)
            tf.margin_right = Inches(0.16)
            tf.margin_top = Inches(0.14)
            tf.margin_bottom = Inches(0.14)
            p = tf.paragraphs[0]
            p.text = f"{visual.get('label', 'Evidence')} · p. {visual.get('page', '?')}"
            for run in p.runs:
                _set_run(run, 13, bold=True, color=TEAL, font=self.font)
            p2 = tf.add_paragraph()
            p2.text = visual.get("caption", "See the source PDF for the exact figure or table.")
            for run in p2.runs:
                _set_run(run, 11, bold=False, color=INK, font=self.font)
        else:
            card = None

        # Caption under the visual.
        caption = f"{visual.get('label', 'Evidence')} · p. {visual.get('page', '?')}"
        if visual.get("caption"):
            caption += " · " + one_line(visual["caption"])[:110]
        cap_top = top_limit if has_image else top_limit + 0.2
        if has_image:
            # Place the caption just below the image.
            try:
                cap_top = pic.top / 914400 + pic.height / 914400 + 0.04
            except Exception:
                cap_top = bottom_limit - 0.3
        elif card is not None:
            cap_top = card.top / 914400 + card.height / 914400 + 0.04
        if not has_image and card is not None:
            # The evidence card already carries the label, page, and caption;
            # a second caption line would duplicate it.
            return
        box = slide.shapes.add_textbox(Inches(0.55), Inches(min(cap_top, bottom_limit - 0.2)), Inches(slide_w_in - 1.1), Inches(0.26))
        tf = box.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = caption
        for run in p.runs:
            _set_run(run, 9, bold=False, color=GRAY, font=self.font)

    def _add_footer(self, slide, index: int) -> None:
        assert self.prs is not None
        if self._mode != "fallback":
            # Update an existing slide-number placeholder, but do not invent a
            # footer that the template did not define.
            for shape in slide.placeholders:
                ph_type = _ph_name(shape)
                if ph_type == "SLIDE_NUMBER":
                    tf = shape.text_frame
                    _clear_text_frame(tf)
                    p = tf.paragraphs[0]
                    p.text = str(index)
                    for run in p.runs:
                        _set_run(run, 10, bold=False, color=GRAY, font=self.font)
            return
        slide_w_in = self.prs.slide_width / 914400
        slide_h_in = self.prs.slide_height / 914400
        box = slide.shapes.add_textbox(Inches(0.55), Inches(slide_h_in - 0.38), Inches(slide_w_in - 1.5), Inches(0.24))
        tf = box.text_frame
        tf.word_wrap = False
        p = tf.paragraphs[0]
        p.text = one_line(self.plan.get("deck_short_title", ""))[:80]
        for run in p.runs:
            _set_run(run, 9, bold=False, color=GRAY, font=self.font)
        num = slide.shapes.add_textbox(Inches(slide_w_in - 0.85), Inches(slide_h_in - 0.38), Inches(0.45), Inches(0.24))
        tf = num.text_frame
        p = tf.paragraphs[0]
        p.text = str(index)
        p.alignment = PP_ALIGN.RIGHT
        for run in p.runs:
            _set_run(run, 9, bold=False, color=GRAY, font=self.font)

    def _fallback_background(self, slide, title: bool = False) -> None:
        assert self.prs is not None
        w = self.prs.slide_width
        h = self.prs.slide_height
        bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, w, h)
        bg.line.fill.background()
        bg.fill.solid()
        bg.fill.fore_color.rgb = NAVY if title else WHITE
        # Move to back by reordering the shape tree.
        sp = bg._element
        sp.getparent().remove(sp)
        slide.shapes._spTree.insert(2, sp)
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, w, Inches(0.09))
        bar.line.fill.background()
        bar.fill.solid()
        bar.fill.fore_color.rgb = TEAL

    def _fill_title_slide(self, slide, slide_plan: dict[str, Any], index: int) -> None:
        # A preserved cover may still carry sample body text from the starting
        # deck; clear it without touching footer/date/slide-number placeholders.
        for shape in slide.placeholders:
            ph_type = _ph_name(shape)
            if ph_type in {"BODY", "OBJECT", "TEXT"}:
                try:
                    _clear_text_frame(shape.text_frame)
                except Exception:
                    pass
        self._set_title(slide, slide_plan.get("title", ""), kind="title")
        subtitle = slide_plan.get("subtitle", "")
        if subtitle:
            _, _, others = self._placeholders(slide)
            subtitle_shape = next((s for s in others if s is not None), None)
            if subtitle_shape is not None:
                tf = subtitle_shape.text_frame
                original_size = None
                try:
                    runs = tf.paragraphs[0].runs
                    if runs and runs[0].font.size is not None:
                        original_size = runs[0].font.size.pt
                except Exception:
                    original_size = None
                _clear_text_frame(tf)
                p = tf.paragraphs[0]
                p.text = subtitle
                if self._mode == "fallback":
                    p.alignment = PP_ALIGN.LEFT
                for run in p.runs:
                    if self._mode == "fallback":
                        subtitle_color = WHITE if _background_is_dark(slide) or self._mode == "fallback" else GRAY
                        _set_run(run, 17, bold=False, color=subtitle_color, font=self.font)
                    else:
                        # Keep the template's subtitle font/color/alignment.
                        run.font.size = Pt(original_size or 17)
                if self._mode == "fallback":
                    try:
                        subtitle_shape.left = Inches(0.75)
                        subtitle_shape.top = Inches(3.55)
                        subtitle_shape.width = Inches(10.5)
                        subtitle_shape.height = Inches(0.8)
                    except Exception:
                        pass
            else:
                box = slide.shapes.add_textbox(Inches(0.65), Inches(2.35), Inches(10.5), Inches(0.9))
                tf = box.text_frame
                tf.word_wrap = True
                p = tf.paragraphs[0]
                p.text = subtitle
                subtitle_color = WHITE if (self._mode == "fallback" or _background_is_dark(slide)) else GRAY
                for run in p.runs:
                    _set_run(run, 17, bold=False, color=subtitle_color, font=self.font)
        if self._mode == "fallback":
            # Subtitle on the dark cover needs a light colour.
            for shape in slide.shapes:
                if shape.has_text_frame and shape != slide.shapes.title:
                    for p in shape.text_frame.paragraphs:
                        for run in p.runs:
                            if run.font.size and run.font.size.pt >= 14:
                                run.font.color.rgb = RGBColor(0xD9, 0xE2, 0xEC)

    def _fill_content_slide(self, slide, slide_plan: dict[str, Any], index: int) -> None:
        self._set_title(slide, slide_plan.get("title", ""), kind="content")
        visual = slide_plan.get("visual")
        self._set_bullets(slide, slide_plan.get("bullets", []), visual=bool(visual))
        if visual:
            self._add_picture(slide, visual, slide_plan.get("kind", "content"))
        self._add_footer(slide, index)

    def _set_notes(self, slide, notes: str) -> None:
        try:
            slide.notes_slide.notes_text_frame.text = notes
        except Exception as exc:
            self.warnings.append(f"speaker notes could not be written: {exc}")

    def _clear_slide_sample(self, slide) -> None:
        """Clear sample copy from a starting-deck slide without touching design."""
        for shape in list(slide.shapes):
            try:
                if shape.is_placeholder:
                    ph_type = _ph_name(shape)
                    if ph_type in {"TITLE", "CENTER_TITLE", "BODY", "OBJECT", "TEXT", "SUBTITLE"}:
                        _clear_text_frame(shape.text_frame)
                    continue
            except Exception:
                continue
            # Long non-placeholder text boxes are usually sample copy. Keep
            # short labels and decorative artwork.
            if getattr(shape, "has_text_frame", False) and len(shape.text.strip()) > 40:
                element = shape._element
                element.getparent().remove(element)

    def _set_backup_slide(self, slide, index: int, last: bool) -> None:
        title = ("谢谢 / 提问" if last else "备用") if self.language == "zh" else ("Thank you / Questions" if last else "Backup")
        note = (
            "备用页：答案与补充证据见 evidence_map.json 和论文原文。"
            if self.language == "zh"
            else "Backup slide: additional evidence is in evidence_map.json and the source PDF."
        )
        self._set_title(slide, title, kind="content")
        self._set_bullets(slide, [note], visual=False)
        self._add_footer(slide, index)
        self._set_notes(slide, note)

    def _build_from_starting_deck(self, slides_plan: list[dict[str, Any]]) -> dict[str, Any]:
        assert self.prs is not None
        skeleton = list(self.prs.slides)
        target = len(skeleton)
        plans = list(slides_plan)[:target]
        # Preserve the fixed skeleton count. If the plan is longer, prefer
        # keeping the conclusion over the last lower-priority content slide.
        if len(slides_plan) > target and target > 0:
            conclusion = next((slide for slide in slides_plan if slide.get("kind") == "conclusion"), None)
            if conclusion is not None and not any(slide.get("kind") == "conclusion" for slide in plans):
                plans[-1] = conclusion

        roles = [_slide_role(slide, idx) for idx, slide in enumerate(skeleton)]
        assignments: list[Optional[dict[str, Any]]] = [None] * target
        used: set[int] = set()

        unmatched: list[dict[str, Any]] = []
        # First pass: exact role matches only. This prevents an early
        # "contributions" slide from stealing the only method slot.
        for plan_slide in plans:
            role = _plan_role(plan_slide)
            candidates = [idx for idx in range(target) if idx not in used and roles[idx] == role]
            if candidates:
                idx = candidates[0]
                assignments[idx] = plan_slide
                used.add(idx)
            else:
                unmatched.append(plan_slide)
        # Second pass: place overflow content into genuinely unused skeleton
        # slides, preferring generic/backup pages before structural roles.
        fallback_order = ["generic", "backup", "discussion", "context", "setup", "method", "results", "conclusion", "title"]
        for plan_slide in unmatched:
            idx = None
            for fallback in fallback_order:
                candidates = [i for i in range(target) if i not in used and roles[i] == fallback]
                if candidates:
                    idx = candidates[0]
                    break
            if idx is None:
                for i in range(target):
                    if i not in used:
                        idx = i
                        break
            if idx is None:
                break
            assignments[idx] = plan_slide
            used.add(idx)

        mapping = []
        for idx, slide in enumerate(skeleton):
            plan_slide = assignments[idx]
            self._clear_slide_sample(slide)
            if plan_slide is None:
                last = idx == target - 1
                self._set_backup_slide(slide, idx + 1, last)
                mapping.append({"slide": idx + 1, "role": roles[idx], "kind": "backup" if not last else "closing", "title": None})
                continue
            if idx == 0 and plan_slide.get("kind") == "title":
                self._fill_title_slide(slide, plan_slide, idx + 1)
            elif plan_slide.get("kind") == "title":
                self._fill_title_slide(slide, plan_slide, idx + 1)
            else:
                self._fill_content_slide(slide, plan_slide, idx + 1)
            self._set_notes(slide, plan_slide.get("notes", ""))
            mapping.append(
                {
                    "slide": idx + 1,
                    "role": roles[idx],
                    "kind": plan_slide.get("kind"),
                    "plan_role": _plan_role(plan_slide),
                    "title": plan_slide.get("title"),
                    "matched": roles[idx] == _plan_role(plan_slide),
                }
            )
        self.template_info["edit_mapping"] = mapping
        self.template_info["slides_after"] = len(self.prs.slides)
        ensure_dir(self.output_path.parent)
        self.prs.save(str(self.output_path))
        if self.template_info_path:
            write_json(self.template_info_path, self.template_info)
        return {
            "path": str(self.output_path),
            "slides": len(self.prs.slides),
            "mode": self._mode,
            "template": self.template_info,
            "warnings": self.warnings,
            "bytes": self.output_path.stat().st_size if self.output_path.exists() else 0,
        }

    # ------------------------------------------------------------------
    # Public build
    # ------------------------------------------------------------------
    def build(self) -> dict[str, Any]:
        self.open()
        assert self.prs is not None
        slides_plan = self.plan.get("slides", [])
        if self._mode == "edit":
            return self._build_from_starting_deck(slides_plan)
        for index, slide_plan in enumerate(slides_plan, start=1):
            if index == 1 and self.preserved_title_slide and self.prs.slides:
                slide = self.prs.slides[0]
            else:
                kind = slide_plan.get("kind", "content")
                layout_kind = "title" if kind == "title" else ("section" if kind == "section" else "content")
                layout = self._layout_by_kind(layout_kind)
                slide = self.prs.slides.add_slide(layout)
            if self._mode == "fallback":
                self._fallback_background(slide, title=(index == 1))
            if slide_plan.get("kind") == "title":
                self._fill_title_slide(slide, slide_plan, index)
            else:
                self._fill_content_slide(slide, slide_plan, index)
            self._set_notes(slide, slide_plan.get("notes", ""))

        ensure_dir(self.output_path.parent)
        self.prs.save(str(self.output_path))
        return {
            "path": str(self.output_path),
            "slides": len(self.prs.slides),
            "mode": self._mode,
            "template": self.template_info,
            "warnings": self.warnings,
            "bytes": self.output_path.stat().st_size if self.output_path.exists() else 0,
        }
