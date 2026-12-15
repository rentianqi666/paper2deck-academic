"""Build an evidence-first slide plan from an extracted paper."""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from .case import CaseSpec
from .extract import Figure, Paper, Section
from .util import (
    clip_text,
    count_cjk,
    jaccard,
    normalize_text,
    one_line,
    remove_citations,
    sentence_split,
    short_title,
    text_key,
    unique,
)


SCHEMA_VERSION = "paper2deck-plan/v1"

SECTION_LABELS = {
    "abstract": ("Abstract", "摘要"),
    "intro": ("Introduction", "引言"),
    "related": ("Related work", "相关工作"),
    "method": ("Method", "方法"),
    "setup": ("Experimental setup", "实验设置"),
    "results": ("Results", "结果"),
    "analysis": ("Analysis", "分析"),
    "limitations": ("Limitations", "局限"),
    "conclusion": ("Conclusion", "结论"),
    "references": ("References", "参考文献"),
    "appendix": ("Appendix", "附录"),
}


def _label(key: str, language: str) -> str:
    pair = SECTION_LABELS.get(key, (key.replace("_", " ").title(), key))
    return pair[1] if language == "zh" else pair[0]


def _dedupe_sentences(sentences: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for sentence in sentences:
        sentence = one_line(sentence)
        if len(sentence) < 12:
            continue
        key = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", sentence.lower())[:120]
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(sentence)
    return out


def _all_sentences(paper: Paper, keys: Optional[tuple[str, ...]] = None) -> list[str]:
    out: list[str] = []
    for section in paper.sections:
        if keys and section.key not in keys:
            continue
        out.extend(section.sentences or [s for p in section.paragraphs for s in sentence_split(p)])
    return _dedupe_sentences(out)


def _section_paragraphs(paper: Paper, keys: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for section in paper.sections:
        if section.key in keys:
            out.extend(section.paragraphs)
    return out


def _family_sentences(paper: Paper, key: str) -> list[str]:
    """Sentences from a parent section and its immediate child subsections."""
    parent = paper.section(key)
    if not parent:
        return []
    out: list[str] = []
    for section in paper.sections:
        if section is parent:
            out.extend(section.sentences)
            continue
        if section.key in {"references", "appendix"}:
            continue
        if parent.start_page <= section.start_page <= parent.end_page + 1 and section.level >= 2:
            out.extend(section.sentences[:4])
    return _dedupe_sentences(out)


def _clean_sentence(sentence: str) -> str:
    sentence = remove_citations(sentence)
    sentence = re.sub(r"^(?:In this (?:paper|work|section),?\s*)", "", sentence, flags=re.I)
    sentence = re.sub(r"^(?:Here,?\s*)", "", sentence, flags=re.I)
    sentence = re.sub(r"^(?:Moreover|Furthermore|Additionally|However|Thus|Therefore|Hence),?\s*", "", sentence, flags=re.I)
    sentence = re.sub(r"\s+([,.;:!?])", r"\1", sentence)
    sentence = re.sub(r"([,;:])(?=\S)", r"\1 ", sentence)
    sentence = re.sub(r"\s+", " ", sentence).strip(" ,;:")
    return sentence


def _bullet(sentence: str, max_chars: int = 180) -> str:
    sentence = _clean_sentence(sentence)
    if not sentence:
        return ""
    # Drop a trailing parenthetical citation fragment.
    sentence = re.sub(r"\s*\([^)]{0,80}\)\s*$", "", sentence)
    if len(sentence) > max_chars:
        if count_cjk(sentence) >= 20:
            for sep in ("。", "；", "，", ",", ";"):
                idx = sentence.rfind(sep, 0, max_chars)
                if idx >= int(max_chars * 0.55):
                    sentence = sentence[:idx].rstrip(" ,;，；") + ("。" if sep in {"。", "；"} else "，")
                    break
        if len(sentence) > max_chars and count_cjk(sentence) >= 20:
            sentence = clip_text(sentence, max_chars - 1, "…")
    if len(sentence) > max_chars:
        # Prefer a clause boundary over a hard cut.
        for sep in ("; ", " — ", " - ", ": "):
            if sep in sentence:
                head = sentence.split(sep, 1)[0].strip()
                if 35 <= len(head) <= max_chars:
                    sentence = head
                    break
        if len(sentence) > max_chars:
            for sep in (", which ", ", and ", ", but "):
                if sep in sentence:
                    head = sentence.split(sep, 1)[0].strip()
                    if 35 <= len(head) <= max_chars:
                        sentence = head + "."
                        break
        if len(sentence) > max_chars:
            sentence = clip_text(sentence, max_chars - 1, "…")
    sentence = sentence.rstrip(" ,;:")
    if not sentence.endswith((".", "!", "?", "…", "。", "！", "？")):
        sentence += "."
    return sentence[:1].upper() + sentence[1:]


def _title_clause(text: str, limit: int = 78) -> str:
    """Clip a claim to a title-sized clause without ending on a stopword."""
    text = clip_text(text, limit)
    stop = {
        "a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with",
        "by", "from", "that", "which", "as", "at", "is", "are", "was", "were",
        "be", "been", "into", "than", "then", "this", "these", "those", "its",
    }
    words = text.split()
    while words and words[-1].strip(" ,;:.").lower() in stop:
        words.pop()
    return " ".join(words).rstrip(" ,;:.") or text


def _claim_from_bullet(bullet: str, limit: int = 82) -> str:
    """Turn an extracted sentence into a compact claim-like title."""
    text = one_line(bullet).rstrip(".")
    text = re.sub(r"^We propose\b", "The paper proposes", text, flags=re.I)
    text = re.sub(r"^We present\b", "The paper presents", text, flags=re.I)
    text = re.sub(r"^We presented\b", "The paper presents", text, flags=re.I)
    text = re.sub(r"^We show\b", "The paper shows", text, flags=re.I)
    text = re.sub(r"^We introduce\b", "The paper introduces", text, flags=re.I)
    text = re.sub(r"^Our model achieves\b", "The model reaches", text, flags=re.I)
    text = re.sub(r"^We trained on\b", "Training uses", text, flags=re.I)
    text = re.sub(r"^This section describes\b.*", "", text, flags=re.I)
    replacements = [
        (r"\bare based on\b", "rely on"),
        (r"\bis based on\b", "relies on"),
        (r"\bfollows this overall architecture using\b", "uses"),
        (r"\bis composed of\b", "consists of"),
        (r"\bwere trained on\b", "training uses"),
        (r"\bWe trained on\b", "training uses"),
        (r"\bachieves\b", "reaches"),
        (r"\bthat include\b", "with"),
    ]
    for pattern, replacement in replacements:
        text = re.sub(pattern, replacement, text, flags=re.I)
    text = re.sub(r"^The dominant\s+", "", text, flags=re.I)
    text = _title_clause(text, limit)
    return (text[:1].upper() + text[1:]) if text else text


def _readable_bullet(text: str) -> bool:
    """Reject table dumps and sentence fragments that should not be bullet text."""
    text = one_line(text)
    if len(text) < 8:
        return False
    if count_cjk(text) >= 8:
        # Chinese bullets do not need an English verb; reject only table-like
        # strings dominated by numbers.
        words = re.findall(r"[\u4e00-\u9fff]|[A-Za-z0-9]+", text)
        numeric = len(re.findall(r"\d+(?:\.\d+)?", text))
        if numeric / max(1, len(words)) > 0.5:
            return False
        return True
    words = re.findall(r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff.'\-]*", text)
    if len(words) < 3:
        return False
    has_verb = bool(
        re.search(
            r"\b(is|are|was|were|has|have|had|can|could|does|do|did|shows?|proposes?|presents?|"
            r"achieves?|outperforms?|improves?|reduces?|increases?|uses?|enables?|allows?|"
            r"requires?|remains?|based|trained|evaluated|compared|reports?|finds?|demonstrates?|"
            r"consists?|contains?|includes?|provides?|yields?|gives?|reaches?)\b"
            r"|\b\w+ed\b",
            text,
            re.I,
        )
    )
    if re.match(r"^This (?:section|paper|chapter|work) (?:describes|presents|introduces)\b", text, re.I):
        return False
    if ":" in text or "：" in text:
        return len(words) >= 2
    numeric = len(re.findall(r"\d+(?:\.\d+)?", text))
    if numeric and numeric / max(1, len(words)) > 0.42 and not has_verb:
        return False
    if re.search(r"\b(WSJ|F1|BLEU|Table|Figure)\b", text) and len(words) < 9 and not has_verb:
        return False
    return has_verb


def _contribution_sentences(paper: Paper) -> list[str]:
    patterns = (
        r"\bwe (?:propose|present|introduce|develop|design|construct|release|show|demonstrate|find|establish|provide)\b",
        r"\bour (?:main )?(?:contribution|work|approach|method|model|results?)\b",
        r"\bthis (?:paper|work) (?:proposes|presents|introduces|makes|shows)\b",
        r"\bcontributions?\b",
    )
    candidates: list[str] = []
    for sentence in _all_sentences(paper, ("abstract", "intro", "conclusion")):
        if any(re.search(pattern, sentence, re.I) for pattern in patterns) or re.search(
            r"(?:本文|本工作|我们)(?:提出|设计|构建|开发|贡献)|主要贡献|我们的(?:方法|模型|工作)", sentence
        ):
            candidates.append(sentence)
    if not candidates:
        candidates = _all_sentences(paper, ("abstract", "intro"))[:4]
    return _dedupe_sentences(candidates)[:5]


def _method_name(paper: Paper) -> str:
    text = " ".join([paper.abstract] + _all_sentences(paper, ("intro", "method"))[:20])
    patterns = [
        r"(?:提出|设计|开发|构建|称为|命名为)[^。；\n]{0,30}?([A-Z][A-Za-z0-9\-]{2,30})",
        r"(?:方法|模型|框架|系统)\s*(?:名为|称为|叫做)?\s*([A-Z][A-Za-z0-9\-]{2,30})",
        r"(?:we|the authors)\s+(?:propose|present|introduce|develop|design)\s+(?:a|an|the)?\s*(?:new\s+)?(?:simple\s+)?(?:network\s+)?(?:architecture|method|model|framework|approach)?\s*(?:called|named|dubbed)?\s*([A-Z][A-Za-z0-9\-]{2,30})",
        r"(?:called|named|dubbed)\s+([A-Z][A-Za-z0-9\-]{2,30})",
        r"\b(the\s+[A-Z][A-Za-z0-9\-]{2,30})\b",
    ]
    for pattern in patterns:
        matches = re.findall(pattern, text)
        for match in matches:
            candidate = match[1] if isinstance(match, tuple) else match
            candidate = candidate.strip()
            if candidate.lower() in {"the", "this", "our", "we", "figure", "table", "section"}:
                continue
            if len(candidate) >= 3 and not candidate.isupper():
                return candidate
    # Fall back to the title head.
    title = re.split(r"[:?]", paper.title, 1)[0].strip()
    if 3 <= len(title.split()) <= 9:
        return title
    return "the proposed method"


def _research_question(paper: Paper, method: str) -> str:
    sentences = _all_sentences(paper, ("abstract", "intro"))[:30]
    for sentence in sentences:
        if sentence.strip().endswith(("?", "？")):
            return _clean_sentence(sentence)
    for sentence in sentences:
        match = re.search(r"\b(?:whether|if)\b(.{15,160})", sentence, re.I)
        if match:
            return "Can " + match.group(1).strip().rstrip(".") + "?"
    # Derive a question from an explicit "without / dispensing with" phrase.
    text = " ".join(sentences)
    match = re.search(r"\b(?:without|dispensing with|free of|no need for)\s+([a-z][a-z \-]{3,60})", text, re.I)
    if match:
        target = match.group(1).strip(" .,;:")
        return f"Can the task be solved without {target}?"
    title = paper.title or "the paper"
    return f"How does {method} improve results on the task studied in \u201c{short_title(title, 60)}\u201d?"


def _result_numbers(paper: Paper) -> list[dict[str, Any]]:
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in paper.numeric_index:
        sentence = item["sentence"].lower()
        score = 0.0
        if re.search(r"improv|outperform|better|achiev|state-of-the-art|sota|new record|surpass", sentence):
            score += 5.0
        elif re.search(r"score|accuracy|bleu|f1|reduce|increase|gain", sentence):
            score += 2.0
        if re.search(r"worse|drops?|degrad|fails?|lower than|inferior|not improve", sentence):
            score -= 6.0
        if re.search(r"%|bleu|f1|accuracy|auc|score|improve|reduc", item["token"], re.I):
            score += 2.0
        if item["section"] in {"results", "analysis"}:
            score += 1.5
        if item["section"] == "setup":
            score -= 1.0
        if re.search(r"table|figure|fig\.|tab\.", sentence):
            score += 0.8
        if re.search(r"year|19\d{2}|20\d{2}", sentence):
            score -= 2.0
        if re.search(r"hyperparameter|learning rate|dropout|batch size|warmup|layers?|heads?", sentence):
            score -= 1.5
        scored.append((score, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for score, item in scored if score > 0][:20]


def _headline_result(paper: Paper) -> tuple[str, Optional[dict[str, Any]]]:
    numbers = _result_numbers(paper)
    if not numbers:
        return "Results reported in the paper", None
    # Prefer an explicitly positive, metric-bearing sentence and, among those,
    # the largest absolute metric (28.4 BLEU beats a "2 BLEU improvement").
    positive = [
        item
        for item in numbers
        if re.search(r"achiev|outperform|improv|state-of-the-art|sota|better", item["sentence"], re.I)
        and re.search(r"%|bleu|f1|accuracy|auc|score", item["token"], re.I)
    ]
    if positive:
        def metric_value(item: dict[str, Any]) -> float:
            match = re.search(r"(\d+(?:\.\d+)?)", item["token"])
            return float(match.group(1)) if match else 0.0

        best = max(positive, key=metric_value)
    else:
        best = numbers[0]
    sentence = _clean_sentence(best["sentence"])
    # Try a compact "number + metric + task" phrase.
    token = best["token"]
    metric_match = re.search(r"([0-9.]+)\s*(%|BLEU|F1|accuracy|AUC|score)", sentence, re.I)
    if metric_match:
        unit = metric_match.group(2)
        joiner = "" if unit == "%" else " "
        base = f"{metric_match.group(1)}{joiner}{unit}"
        context_match = re.search(r"\bon\s+(?:the\s+)?([A-Z][^,.;]{3,80})", sentence)
        if context_match:
            return f"{base} on {clip_text(context_match.group(1), 55)}", best
        return f"{base} in the main evaluation", best
    return clip_text(sentence, 90), best


def _pick_by_patterns(sentences: list[str], patterns: Iterable[str], limit: int = 4) -> list[str]:
    picked = []
    for sentence in sentences:
        if any(re.search(pattern, sentence, re.I) for pattern in patterns):
            picked.append(sentence)
        if len(picked) >= limit:
            break
    return picked


def _topic_sentences(section: Optional[Section], limit: int = 4) -> list[str]:
    if not section:
        return []
    out = []
    for paragraph in section.paragraphs:
        sentences = sentence_split(paragraph)
        if sentences:
            out.append(sentences[0])
        if len(out) >= limit:
            break
    if len(out) < limit:
        for sentence in section.sentences:
            if sentence not in out:
                out.append(sentence)
            if len(out) >= limit:
                break
    return out


def _visual_for(paper: Paper, kind: str, used: set[str]) -> Optional[Figure]:
    figures = [f for f in paper.figures if f.caption]
    if not figures:
        return None
    keywords = {
        "motivation": ("figure 1", "overview", "teaser", "challenge", "example"),
        "method": ("architecture", "framework", "overview", "model", "pipeline", "approach", "diagram"),
        "method_detail": ("architecture", "component", "module", "layer", "attention"),
        "setup": ("dataset", "statistics", "benchmark", "setup", "corpus"),
        "results": ("result", "performance", "comparison", "bleu", "accuracy", "score", "main"),
        "results_detail": ("result", "performance", "comparison", "bleu", "accuracy", "score"),
        "ablation": ("ablation", "variation", "component", "analysis", "worse", "better"),
        "analysis": ("attention", "visualization", "analysis", "example", "case study"),
        "limitations": (),
        "conclusion": (),
    }.get(kind, ())

    def score(figure: Figure) -> float:
        value = 0.0
        label = figure.label.lower()
        caption = figure.caption.lower()
        if label in used:
            value -= 2.5
        for idx, keyword in enumerate(keywords):
            if keyword in caption or keyword == label:
                value += 4.0 - idx * 0.25
        if kind in {"results", "results_detail", "ablation"} and figure.kind == "table":
            value += 2.0
        if kind in {"method", "method_detail"} and figure.kind == "table":
            value -= 3.0
        if kind in {"method", "motivation", "analysis"} and figure.kind == "figure":
            value += 1.0
        if kind == "method" and any(word in caption for word in ("architecture", "overview", "framework", "pipeline")):
            value += 4.0
        if kind == "setup" and figure.kind == "figure":
            value -= 1.0
        if figure.asset:
            value += 1.0
        return value

    ranked = sorted(figures, key=score, reverse=True)
    if not ranked:
        return None
    if score(ranked[0]) <= 0:
        return None
    return ranked[0]


def _visual_dict(figure: Optional[Figure]) -> Optional[dict[str, Any]]:
    if not figure:
        return None
    return {
        "label": figure.label,
        "kind": figure.kind,
        "asset": figure.asset,
        "caption": figure.caption,
        "page": figure.page,
        "quote": figure.quote,
    }


def _evidence_section(paper: Paper, key: str, page: Optional[int] = None) -> Optional[dict[str, Any]]:
    section = paper.section(key)
    if not section:
        return None
    quote = section.sentences[0] if section.sentences else (section.paragraphs[0] if section.paragraphs else "")
    if not quote:
        # Parent sections often contain only a one-line introduction; use the
        # first child subsection as the evidence quote.
        for candidate in paper.sections:
            if candidate is section or candidate.key in {"references", "appendix"}:
                continue
            if section.start_page <= candidate.start_page <= section.end_page + 1 and candidate.sentences:
                quote = candidate.sentences[0]
                break
    quote = quote or section.heading
    return {
        "kind": "section",
        "label": section.heading,
        "page": page or section.start_page,
        "quote": clip_text(quote, 240),
    }


def _evidence_for_bullet(paper: Paper, bullet: str) -> Optional[dict[str, Any]]:
    """Find the sentence that actually supports an auto-plan bullet."""
    key = text_key(bullet)
    if len(key) < 18:
        return None
    best = None
    best_len = 0
    for section in paper.sections:
        if section.key in {"references", "appendix"}:
            continue
        for sentence in section.sentences:
            sentence_key = text_key(sentence)
            if not sentence_key:
                continue
            if key in sentence_key or sentence_key in key:
                if len(sentence_key) > best_len:
                    best = (section, sentence)
                    best_len = len(sentence_key)
    if best is not None:
        section, sentence = best
        return {
            "kind": "section",
            "label": section.heading,
            "page": section.start_page,
            "quote": clip_text(sentence, 240),
        }
    for figure in paper.figures:
        figure_key = text_key(figure.quote or figure.caption)
        if key and (key in figure_key or figure_key in key):
            return {
                "kind": figure.kind,
                "label": figure.label,
                "page": figure.page,
                "quote": clip_text(figure.quote or figure.caption, 240),
            }
    return None


def _number_evidence(paper: Paper, bullets: list[str]) -> list[dict[str, Any]]:
    from .util import NUMBER_RE

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for bullet in bullets:
        for match in NUMBER_RE.finditer(bullet):
            token = match.group(0).strip()
            if token in seen:
                continue
            seen.add(token)
            candidates = [item for item in paper.numeric_index if item["token"].lower() == token.lower()]
            if not candidates:
                # Fall back to any page containing the numeric value.
                value = re.sub(r"[^0-9.]", "", token)
                for page in paper.pages:
                    if value and value in page.text:
                        out.append(
                            {
                                "kind": "number",
                                "label": token,
                                "page": page.number,
                                "quote": clip_text(page.text[:500], 240),
                            }
                        )
                        break
                continue
            item = candidates[0]
            out.append(
                {
                    "kind": "number",
                    "label": token,
                    "page": item["page"],
                    "quote": clip_text(item["sentence"], 240),
                }
            )
    return out


def _notes(
    language: str,
    kind: str,
    claim: str,
    evidence: list[dict[str, Any]],
    index: int,
    total: int,
) -> str:
    source = evidence[0] if evidence else None
    source_text = ""
    if source:
        source_text = f"{source.get('label', '')} (p. {source.get('page', '?')})"
    if language == "zh":
        transition = "开场：先向听众说明本页要回答的问题。" if index == 1 else f"过渡：从上一页转到本页——{claim}"
        key = f"强调：{claim}"
        qa = f"可能被问：这个结论的证据在哪里？可回到 {source_text}，原句见讲稿附录。"
        scope = "边界：只陈述论文明确给出的结论；未验证的数字不要补充。"
    else:
        transition = "Open by framing the question this slide answers." if index == 1 else f"Transition: connect the previous slide to this one — {claim}"
        key = f"Key point: {claim}"
        qa = f"If asked for evidence: point to {source_text}; the exact quote is in the evidence map."
        scope = "Scope: only claims stated in the paper; do not add numbers that are not on the cited page."
    return "\n".join([transition, key, qa, scope])


def _finalize_notes(slides: list[dict[str, Any]], language: str, total: int) -> None:
    """Replace formulaic notes with evidence-aware transition/qualification text."""
    for index, slide in enumerate(slides):
        prev_title = slides[index - 1].get("title", "") if index > 0 else ""
        next_title = slides[index + 1].get("title", "") if index + 1 < len(slides) else ""
        claim = slide.get("title", "")
        evidence = [item for item in slide.get("evidence", []) if item]
        source = evidence[0] if evidence else {}
        label = source.get("label", "source")
        page = source.get("page", "?")
        quote = clip_text(source.get("quote", ""), 150)
        kind = slide.get("kind", "content")
        if language == "zh":
            transition = "开场：先说明本页要回答的问题。" if index == 0 else f"过渡：从「{clip_text(prev_title, 50)}」转到本页——{claim}。"
            explanation = f"证据：{label}（p. {page}）原文：{quote}" if quote else f"证据：{label}（p. {page}）。"
            if kind == "results":
                qualification = "限定：只引用来源页上的数字、单位与比较对象；不把本页结果外推到未测试任务。"
            elif kind == "limitations":
                qualification = "限定：这些是作者明确承认的边界，不把未测试设置说成结论。"
            elif kind == "method":
                qualification = "限定：方法细节来自论文；未在本页展开公式或实现细节。"
            else:
                qualification = "限定：本页只陈述能在来源页核对的事实；冲突时回到 evidence_map.json。"
            nxt = f"下一页：{clip_text(next_title, 60)}。" if next_title else "收束：进入提问与补充证据。"
        else:
            transition = "Open by framing the question this slide answers." if index == 0 else f"Transition: from {clip_text(prev_title, 60)} to {claim}."
            explanation = f"Evidence: {label} (p. {page}) — {quote}" if quote else f"Evidence: {label} (p. {page})."
            if kind == "results":
                qualification = "Qualification: keep the exact metric, unit, and comparison from the cited page; do not generalize beyond the tested setting."
            elif kind == "limitations":
                qualification = "Qualification: these are limits the paper states; do not present untested settings as conclusions."
            elif kind == "method":
                qualification = "Qualification: the method description follows the paper; formulas and implementation details are not expanded here."
            else:
                qualification = "Qualification: only facts verifiable on the cited page are claimed; resolve conflicts through evidence_map.json."
            nxt = f"Next: {clip_text(next_title, 70)}." if next_title else "Close and open the floor for questions."
        slide["notes"] = "\n".join([transition, explanation, qualification, nxt])


def _slide(
    kind: str,
    title: str,
    bullets: list[str],
    evidence: list[dict[str, Any]],
    visual: Optional[dict[str, Any]],
    notes: str,
    claim: Optional[str] = None,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "layout": "title" if kind == "title" else ("section" if kind == "section" else "content"),
        "title": one_line(title),
        "bullets": [one_line(b) for b in bullets if one_line(b)],
        "visual": visual,
        "evidence": evidence,
        "notes": notes.strip(),
        "claim": one_line(claim or title),
    }


def build_plan(paper: Paper, case: CaseSpec) -> dict[str, Any]:
    language = case.language if case.language in {"zh", "en"} else paper.language
    def T(zh: str, en: str) -> str:
        return zh if language == "zh" else en

    method = _method_name(paper)
    title = case.title_hint or paper.title or f"Research briefing: {case.case_id}"
    subtitle_parts = []
    if paper.authors:
        subtitle_parts.append(clip_text(paper.authors, 120))
    if paper.venue:
        subtitle_parts.append(paper.venue)
    if not subtitle_parts:
        subtitle_parts.append(T(f"听众：{case.audience}", f"Audience: {case.audience}"))
    subtitle = " · ".join(unique(subtitle_parts))

    # Slide budget: title + references reserve two slots.
    max_slides = case.slide_max
    if max_slides is None:
        if case.duration_min:
            max_slides = max(6, min(20, int(round(case.duration_min / 1.4)) + 2))
        else:
            max_slides = 12
    max_slides = max(3, min(30, int(max_slides)))
    reserve_references = max_slides >= 6
    content_slots = max(1, max_slides - 1 - 1 - (1 if reserve_references else 0))

    priority = [
        "motivation",
        "question",
        "contributions",
        "method",
        "method_detail",
        "setup",
        "results",
        "ablation",
        "analysis",
        "limitations",
        "results_detail",
        "backup",
        "conclusion",
    ]
    # Build every candidate slide first; selection happens after we know which
    # candidates actually received content from this paper.
    selected: list[str] = list(priority)
    order = {kind: idx for idx, kind in enumerate(priority)}

    slides: list[dict[str, Any]] = []
    slides.append(
        {
            "kind": "title",
            "layout": "title",
            "title": title,
            "subtitle": subtitle,
            "bullets": [],
            "visual": None,
            "evidence": [
                {
                    "kind": "page",
                    "label": "Title page",
                    "page": 1,
                    "quote": clip_text(paper.title or title, 200),
                }
            ],
            "notes": (
                f"开场：用一句话说明这篇论文研究什么问题，并给出汇报路线。\n"
                f"论文题目：{paper.title or title}\n"
                f"作者/来源：{paper.authors or '未提取'}\n"
                f"提示：本 deck 共 {max_slides} 页，每页都带证据映射。"
                if language == "zh"
                else f"Open with the research problem in one sentence and preview the route of the talk.\n"
                f"Paper: {paper.title or title}\n"
                f"Authors/source: {paper.authors or 'not extracted'}\n"
                f"Note: this deck has {max_slides} slides; every slide carries an evidence mapping."
            ),
            "claim": title,
        }
    )

    abstract_sents = _dedupe_sentences(sentence_split(paper.abstract))[:18]
    intro_sents = _all_sentences(paper, ("intro",))[:24]
    method_section = paper.section("method")
    setup_section = paper.section("setup")
    results_section = paper.section("results")
    analysis_section = paper.section("analysis")
    limitations_section = paper.section("limitations")
    conclusion_section = paper.section("conclusion")
    used_visuals: set[str] = set()

    def add_slide(kind: str, claim_title: str, bullets: list[str], evidence: list[dict[str, Any]], visual: Optional[Figure]) -> None:
        bullets = unique([b for b in bullets if b and _readable_bullet(b)])[:4]
        if not bullets and not visual:
            return
        bullet_sources = []
        for bullet in bullets:
            bullet_evidence = _evidence_for_bullet(paper, bullet)
            if bullet_evidence:
                bullet_sources.append(bullet_evidence)
        evidence = bullet_sources + list(evidence)
        visual_dict = _visual_dict(visual)
        if visual:
            used_visuals.add(visual.label.lower())
            evidence = evidence + [
                {
                    "kind": visual.kind,
                    "label": visual.label,
                    "page": visual.page,
                    "quote": clip_text(visual.quote or visual.caption, 260),
                }
            ]
        evidence = evidence + _number_evidence(paper, bullets)
        # De-duplicate evidence.
        unique_evidence = []
        seen = set()
        for item in evidence:
            if not item:
                continue
            key = (
                item.get("kind"),
                item.get("label"),
                item.get("page"),
                text_key(item.get("quote", ""))[:80],
            )
            if key in seen:
                continue
            seen.add(key)
            unique_evidence.append(item)
        notes = _notes(language, kind, claim_title, unique_evidence, len(slides) + 1, max_slides)
        slides.append(_slide(kind, claim_title, bullets, unique_evidence, visual_dict, notes, claim_title))

    # Motivation
    if "motivation" in selected:
        candidates = _pick_by_patterns(
            abstract_sents + intro_sents,
            (
                r"\bproblem\b",
                r"\bchallenge\b",
                r"\bhowever\b",
                r"\blimitation\b",
                r"\bexpensive\b",
                r"\bdifficult\b",
                r"\bdominant\b",
                r"\bbottleneck\b",
            ),
            limit=5,
        )
        if not candidates:
            candidates = abstract_sents[:2] + intro_sents[:2]
        bullets = [_bullet(s) for s in candidates[:3]]
        problem = bullets[0].rstrip(".") if bullets else f"The paper studies {short_title(title, 70)}"
        motivation_claim = _claim_from_bullet(problem, 90)
        add_slide(
            "motivation",
            T(motivation_claim, motivation_claim),
            bullets,
            [_evidence_section(paper, "intro") or _evidence_section(paper, "abstract")],
            _visual_for(paper, "motivation", used_visuals),
        )

    # Research question
    if "question" in selected:
        q = _research_question(paper, method)
        bullets = [
            _bullet(q),
            _bullet(T(f"论文范围：{clip_text(paper.abstract, 150)}", f"The paper's scope: {clip_text(paper.abstract, 130)}")) if paper.abstract else "",
            _bullet(T(f"研究对象：{method}", f"Method studied: {method}")),
        ]
        add_slide(
            "question",
            T(
                f"{clip_text(q.rstrip('?？'), 75)}？",
                f"{clip_text(q.rstrip('?？'), 85)}?",
            ),
            [b for b in bullets if b],
            [_evidence_section(paper, "abstract"), _evidence_section(paper, "intro")],
            None,
        )

    # Contributions
    if "contributions" in selected:
        contributions = _contribution_sentences(paper)
        bullets = [_bullet(s) for s in contributions[:3]]
        if len(bullets) < 2:
            bullets.append(_bullet(f"The paper introduces {method} and evaluates it on the target task."))
        add_slide(
            "contributions",
            T(
                _claim_from_bullet(bullets[0], 88) if bullets else f"论文贡献：{clip_text(method, 50)}",
                _claim_from_bullet(bullets[0], 88) if bullets else f"What the paper contributes: {clip_text(method, 55)}",
            ),
            bullets,
            [_evidence_section(paper, "intro"), _evidence_section(paper, "abstract")],
            None,
        )

    # Method
    if "method" in selected:
        method_sents = []
        for section in paper.sections:
            if section.key == "method":
                method_sents.extend(section.sentences)
            elif (
                method_section
                and section.level >= 2
                and method_section.start_page <= section.start_page <= method_section.end_page + 1
                and section.key not in {"references", "appendix"}
            ):
                method_sents.extend(section.sentences[:3])
        method_sents = _dedupe_sentences(method_sents)
        preferred = [
            s
            for s in method_sents
            if method.lower() in s.lower()
            or re.search(r"\b(?:we|our)\b", s, re.I)
            or re.search(r"\b(?:composed|consists?|stack|employs?|uses?|contains?)\b", s, re.I)
        ]
        preferred = [
            s
            for s in preferred
            if not re.search(r"most competitive|previous work|prior work|existing models|state-of-the-art models", s, re.I)
        ]
        topic = [
            s
            for s in _topic_sentences(method_section, 2)
            if not re.search(r"most competitive|previous work|prior work|existing models|state-of-the-art models", s, re.I)
        ]
        bullets = [_bullet(s) for s in preferred[:3]] + [_bullet(s) for s in topic[:1]]
        bullets = unique([b for b in bullets if b])
        if len(bullets) < 2:
            bullets += [_bullet(s) for s in abstract_sents if "propose" in s.lower() or "method" in s.lower()][:2]
        method_claim = _claim_from_bullet(bullets[0], 88) if bullets else f"{method}"
        add_slide(
            "method",
            T(method_claim, method_claim),
            bullets,
            [_evidence_section(paper, "method"), _evidence_section(paper, "abstract")],
            _visual_for(paper, "method", used_visuals),
        )

    # Method detail (subsections)
    if "method_detail" in selected:
        subsections = [
            s
            for s in paper.sections
            if s.level >= 2 and s.key not in {"references", "appendix", "abstract"}
            and (method_section and method_section.start_page <= s.start_page <= method_section.end_page + 1)
        ]
        bullets = []
        for section in subsections[:3]:
            first = section.sentences[0] if section.sentences else (section.paragraphs[0] if section.paragraphs else "")
            if first:
                bullets.append(_bullet(f"{section.heading}: {first}"))
        if bullets:
            components = ", ".join(section.heading for section in subsections[:3])
            method_detail_claim = T(
                f"{method} 组合 {components}" if components else f"{method} 的关键组成",
                f"{method} combines {components}" if components else f"How {method} works",
            )
            add_slide(
                "method_detail",
                method_detail_claim,
                bullets,
                [_evidence_section(paper, "method")],
                _visual_for(paper, "method_detail", used_visuals),
            )

    # Setup
    if "setup" in selected:
        setup_sents = _family_sentences(paper, "setup")[:20]
        candidates = _pick_by_patterns(
            setup_sents,
            (r"dataset", r"metric", r"baseline", r"evaluate", r"compare", r"train", r"benchmark", r"implementation"),
            limit=5,
        )
        if not candidates:
            candidates = setup_sents[:3]
        bullets = [b for b in (_bullet(s) for s in candidates[:3]) if b and _readable_bullet(b)]
        if not bullets:
            bullets = [
                "The paper reports its evaluation protocol, datasets, and comparison baselines in the experimental section.",
                "Metrics and implementation details are taken from the source PDF, not reconstructed.",
            ]
        setup_claim = _claim_from_bullet(bullets[0], 92) if bullets else T("实验设置", "Evaluation setup")
        add_slide(
            "setup",
            T(setup_claim, setup_claim),
            bullets,
            [_evidence_section(paper, "setup")],
            _visual_for(paper, "setup", used_visuals),
        )

    # Results
    if "results" in selected:
        headline, best = _headline_result(paper)
        result_sents = _result_numbers(paper)
        bullets = []
        for item in result_sents[:4]:
            bullets.append(_bullet(item["sentence"]))
        if not bullets:
            bullets = [_bullet(s) for s in _all_sentences(paper, ("results", "abstract"))[:3]]
        headline_claim = clip_text(headline.replace(" in the main evaluation", ""), 88)
        add_slide(
            "results",
            T(headline_claim, headline_claim),
            bullets,
            [_evidence_section(paper, "results")],
            _visual_for(paper, "results", used_visuals),
        )

    # Ablation
    if "ablation" in selected:
        analysis_sents = _all_sentences(paper, ("analysis", "results"))
        candidates = _pick_by_patterns(
            analysis_sents,
            (r"ablation", r"variant", r"component", r"remove", r"without", r"contribution of", r"worse", r"drop"),
            limit=4,
        )
        if candidates:
            ablation_claim = _claim_from_bullet(_bullet(candidates[0]), 88)
            add_slide(
                "ablation",
                T(ablation_claim, ablation_claim),
                [_bullet(s) for s in candidates[:3]],
                [_evidence_section(paper, "analysis"), _evidence_section(paper, "results")],
                _visual_for(paper, "ablation", used_visuals),
            )

    # Analysis
    if "analysis" in selected:
        candidates = _all_sentences(paper, ("analysis",))[:5]
        if candidates:
            analysis_claim = _claim_from_bullet(_bullet(candidates[0]), 88)
            add_slide(
                "analysis",
                T(analysis_claim, analysis_claim),
                [_bullet(s) for s in candidates[:3]],
                [_evidence_section(paper, "analysis")],
                _visual_for(paper, "analysis", used_visuals),
            )

    # Limitations
    if "limitations" in selected:
        candidates = _all_sentences(paper, ("limitations",))
        if not candidates:
            future = _pick_by_patterns(
                _all_sentences(paper, ("conclusion", "analysis")),
                (r"future work", r"plan to", r"remains? (?:unclear|open|unknown)", r"cannot", r"does not"),
                limit=1,
            )
            candidates = [
                "The paper does not report a dedicated limitations section; scope is inferred from the evaluation setting.",
                "Claims are limited to the datasets, metrics, and model sizes actually evaluated in the paper.",
            ] + future
        limitation_claim = _claim_from_bullet(_bullet(candidates[0]), 88)
        add_slide(
            "limitations",
            T(limitation_claim, limitation_claim),
            [_bullet(s) for s in candidates[:3]],
            [_evidence_section(paper, "limitations") or _evidence_section(paper, "conclusion")],
            None,
        )

    # Results detail
    if "results_detail" in selected:
        existing = set()
        for slide in slides:
            if slide.get("kind") == "results":
                existing.update(slide.get("bullets", []))
        candidates = _family_sentences(paper, "results")
        bullets = []
        for sentence in candidates:
            candidate = _bullet(sentence)
            if candidate and candidate not in existing:
                bullets.append(candidate)
            if len(bullets) >= 3:
                break
        if not bullets:
            bullets = [_bullet(item["sentence"]) for item in _result_numbers(paper)[4:8]]
        if bullets:
            detail_claim = _claim_from_bullet(bullets[0], 88)
            add_slide(
                "results_detail",
                T(detail_claim, detail_claim),
                bullets[:3],
                [_evidence_section(paper, "results"), _evidence_section(paper, "analysis")],
                _visual_for(paper, "results_detail", used_visuals),
            )

    # Conclusion
    if "backup" in selected:
        bullets = []
        for figure in paper.figures[:4]:
            bullets.append(_bullet(f"{figure.label} (p. {figure.page}): {clip_text(figure.caption, 110)}", 170))
        if bullets:
            add_slide(
                "backup",
                T("备用：图表索引", "Backup: figure and table index"),
                bullets,
                [
                    {
                        "kind": figure.kind,
                        "label": figure.label,
                        "page": figure.page,
                        "quote": clip_text(figure.quote or figure.caption, 240),
                    }
                    for figure in paper.figures[:4]
                ],
                None,
            )

    if "conclusion" in selected or len(slides) < max_slides - 1:
        candidates = _all_sentences(paper, ("conclusion",))
        if not candidates:
            candidates = _all_sentences(paper, ("abstract",))[-2:]
        if not candidates:
            candidates = [f"{method} is the paper's main contribution, evaluated on the reported tasks."]
        conclusion_claim = _claim_from_bullet(_bullet(candidates[0]), 88)
        add_slide(
            "conclusion",
            T(conclusion_claim, conclusion_claim),
            [_bullet(s) for s in candidates[:3]],
            [_evidence_section(paper, "conclusion") or _evidence_section(paper, "abstract")],
            None,
        )

    # References / provenance
    reference_lines = []
    if paper.title:
        authors = paper.authors or T("作者未提取", "Authors not extracted")
        venue = paper.venue or T("提供的源 PDF", "Provided source PDF")
        reference_lines.append(_bullet(f"{authors}. {paper.title}. {venue}.", 180))
    # Keep the reference slide to the paper itself plus provenance. Raw
    # reference-list extraction is often concatenated by PDF line order and is
    # not reliable enough to present as an exact citation.
    reference_lines.append(
        _bullet(
            T(
                f"本 deck 的页码均指向提供的 PDF（共 {paper.page_count} 页）；图表编号沿用论文原编号。",
                f"Page references in this deck point to the provided PDF ({paper.page_count} pages); figure/table labels follow the paper.",
            )
        )
    )
    slides.append(
        _slide(
            "references",
            T("参考文献与来源", "References and provenance"),
            reference_lines[:4],
            [
                {
                    "kind": "page",
                    "label": "Source PDF",
                    "page": 1,
                    "quote": clip_text(paper.title or title, 200),
                }
            ],
            None,
            _notes(language, "references", "Every slide is traceable to the source PDF.", [], len(slides) + 1, max_slides),
        )
    )

    # Select the narrative spine: title + required content + references.
    title_slide = slides[0]
    reference_slide = next((s for s in slides if s["kind"] == "references"), None)
    content_slides = [s for s in slides if s["kind"] not in {"title", "references"}]
    # Remove facts already stated on an earlier slide; a duplicate bullet makes
    # a deck feel padded and weakens the page-level claim.
    seen_bullets: set[str] = set()
    deduped_content = []
    for slide in content_slides:
        if slide.get("kind") == "conclusion":
            # The closing slide is allowed to restate the main takeaway.
            deduped_content.append(slide)
            continue
        kept = []
        for bullet in slide.get("bullets", []):
            key = text_key(bullet)[:140]
            if key and key in seen_bullets:
                continue
            if key:
                seen_bullets.add(key)
            kept.append(bullet)
        slide["bullets"] = kept
        if kept or slide.get("visual"):
            deduped_content.append(slide)
    content_slides = deduped_content
    if not content_slides:
        content_slides = [
            _slide(
                "motivation",
                "Summary of the paper",
                [_bullet(s) for s in abstract_sents[:3]] or ["The source could not be structured into sections."],
                [_evidence_section(paper, "abstract")],
                None,
                "Summarize the paper's problem, method, and main result.",
            )
        ]

    required_kinds = ["results", "motivation", "method", "question", "contributions", "setup", "method_detail"]
    chosen: list[dict[str, Any]] = []
    for kind in required_kinds:
        candidate = next((s for s in content_slides if s["kind"] == kind), None)
        if candidate and candidate not in chosen and len(chosen) < content_slots:
            chosen.append(candidate)
    for kind in priority:
        if len(chosen) >= content_slots:
            break
        candidate = next((s for s in content_slides if s["kind"] == kind and s not in chosen), None)
        if candidate:
            chosen.append(candidate)
    # Keep narrative order, with the conclusion last.
    chosen.sort(key=lambda s: order.get(s["kind"], 99))
    chosen = [s for s in chosen if s["kind"] != "conclusion"]
    conclusion_slide = next((s for s in content_slides if s["kind"] == "conclusion"), None)
    slides = [title_slide] + chosen
    if conclusion_slide and len(slides) < max_slides:
        slides.append(conclusion_slide)
    if reference_slide and reserve_references and len(slides) < max_slides:
        slides.append(reference_slide)
    # Hard cap, with the title and conclusion protected.
    if len(slides) > max_slides:
        slides = slides[:max_slides]
    if max_slides <= 2 and len(slides) > max_slides:
        slides = slides[:max_slides]

    # Add uncertainty and provenance.
    uncertainty: list[str] = []
    if not paper.sections:
        uncertainty.append("No section structure could be extracted; slide ordering is based on the available text.")
    if not paper.figures:
        uncertainty.append("No figure/table captions were detected; slides rely on text evidence only.")
    if not any(f.asset for f in paper.figures):
        uncertainty.append("No figure image could be rendered; figure references remain textual.")
    if paper.page_count <= 1 and paper.source_type == ".pdf":
        uncertainty.append("The PDF appears to have a single page; section coverage may be incomplete.")
    if not paper.title:
        uncertainty.append("The paper title could not be extracted from the source; a case-level title was used.")
    if case.slide_max and len(slides) > case.slide_max:
        uncertainty.append(f"Slide cap {case.slide_max} could not be met exactly; {len(slides)} slides were produced.")
    uncertainty.append(
        "Figure/table assets are page-region crops from the source PDF; re-check the caption/page if a crop includes neighboring text."
    )
    uncertainty.append(
        "The automatic narrative is extractive; claim wording and speaker emphasis should be reviewed against the cited page."
    )

    _finalize_notes(slides, language, max_slides)

    plan = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case.case_id,
        "deck_title": title,
        "deck_short_title": short_title(title, 58),
        "subtitle": subtitle,
        "language": language,
        "audience": case.audience,
        "duration_min": case.duration_min,
        "slide_count": len(slides),
        "max_slides": max_slides,
        "slides": slides,
        "dropped": [kind for kind in priority if kind not in {s["kind"] for s in slides}],
        "uncertainty": uncertainty,
        "source": {
            "paper": paper.source.name,
            "source_type": paper.source_type,
            "page_count": paper.page_count,
            "backend": paper.backend,
        },
        "method_name": method,
    }
    return plan


def validate_plan(plan: dict[str, Any], paper: Optional[Paper] = None) -> list[str]:
    errors: list[str] = []
    if not isinstance(plan, dict):
        return ["plan is not a JSON object"]
    if not plan.get("slides"):
        errors.append("plan has no slides")
        return errors
    for index, slide in enumerate(plan["slides"], start=1):
        if not slide.get("title"):
            errors.append(f"slide {index}: missing title")
        if not slide.get("notes"):
            errors.append(f"slide {index}: missing speaker notes")
        if not slide.get("evidence"):
            errors.append(f"slide {index}: missing evidence")
        if len(slide.get("bullets", [])) > 5:
            errors.append(f"slide {index}: too many bullets ({len(slide.get('bullets', []))})")
        if not slide.get("claim"):
            errors.append(f"slide {index}: missing claim")
    if paper:
        labels = {f.label.lower() for f in paper.figures}
        for index, slide in enumerate(plan["slides"], start=1):
            for item in slide.get("evidence", []):
                if item.get("kind") in {"figure", "table"}:
                    if item.get("label", "").lower() not in labels:
                        errors.append(f"slide {index}: unknown figure/table {item.get('label')}")
                page = item.get("page")
                if isinstance(page, int) and page > max(1, paper.page_count):
                    errors.append(f"slide {index}: evidence page {page} > page count {paper.page_count}")
    return errors
