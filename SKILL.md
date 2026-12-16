---
name: paper2deck-academic
description: Convert a research paper (PDF, DOCX, TEX, or text) plus an optional PPTX template into an editable academic slide deck with page-level evidence mapping, speaker notes, rendered PDF/PNG previews, and a machine-checkable result.json. Use for paper-to-presentation, academic talks, journal club, thesis defense, or template-constrained deck tasks.
---

# paper2deck-academic

Turn a paper into a **claim-first, evidence-traced, editable** academic deck. The
skill does the structural rewrite — problem, method, evidence, limitations — and
keeps every slide attached to a page, section, figure, table, or exact quote.

## What it solves

- Papers are continuous prose; slides are discrete claims. This skill maps each
  page to one claim and 2–4 short, grounded bullets.
- Figure/table numbers drift when text is copied. This skill preserves the
  paper's own labels and page numbers and records a page-level evidence map.
- Templates break when placeholders are replaced by free text boxes. This skill
  builds on the supplied master/layouts, preserves the theme, and records the
  layout inventory.
- A deck that cannot be opened or rendered is not a deliverable. This skill
  exports PDF, PNG previews, and a contact sheet, then validates page counts,
  notes, evidence, and numeric fidelity.

## Quick start (two-stage, the normal path)

This task compares a **Skill Agent** with a base Agent. The script should not
replace your language ability with regex-written bullet text. Use the script for
evidence, constraints, template, rendering and validation; use one LLM planning
request for the narrative.

Step 1 — extract evidence and create the planning brief:

```bash
python /skills/weekly-skill/scripts/paper2deck.py \
  --stage extract --input /input --output /app/output
```

This writes:

- `/app/output/paper_digest.json` — sections, figure/table captions, quotes,
  numeric index;
- `/app/output/plan_request.json` — allowed evidence catalog, constraints,
  audience, duration, slide cap, language, required points;
- `/app/output/plan_worksheet.md` — slide-by-slide draft + claim patterns;
- `/app/output/plan.json` — a **draft** plan. It is a starting point, not the
  final answer.

Step 2 — rewrite the narrative (one LLM planning pass):

1. Read `paper_digest.json` and `plan_request.json` (and the worksheet).
2. Edit `/app/output/plan.json`:
   - every content title is a **claim**, not “Method: …” or “Results: …”;
   - 2–4 short bullets per slide;
   - bullets/notes use only evidence in `plan_request.json.evidence_catalog`
     or `paper_digest.json`;
   - notes follow `transition → evidence explanation → qualification → next
     slide` and do not merely repeat the bullets;
   - keep the existing `kind`, `evidence`, `visual`, and page/figure labels.
3. Build:

```bash
python /skills/weekly-skill/scripts/paper2deck.py \
  --stage build --input /input --output /app/output \
  --plan /app/output/plan.json
```

Then run the gate:

```bash
python /skills/weekly-skill/scripts/validate_deck.py --output /app/output
```

`validation.json` must not contain errors. Warnings are acceptable but should be
explained in the final answer.

One-command fallback (only when the request budget or the task forbids a planning
pass):

```bash
python /skills/weekly-skill/scripts/paper2deck.py \
  --input /input --output /app/output
```

The fallback uses the rule-based planner and marks
`result.json.plan_source = "auto_fallback"`. It is safe, but it is not the
preferred path for a quality-scored presentation.

## Input contract

`case.json` is read flexibly. Common keys:

```json
{
  "case_id": "case-1",
  "paper": {"path": "paper.pdf", "title": "..."},
  "template": {"path": "template.pptx"},
  "starting_deck": {"path": "starting_deck.pptx"},
  "audience": "machine learning researchers",
  "duration_min": 15,
  "slide_count": 12,
  "output_contract": {
    "files": ["deck.pptx", "deck.pdf", "result.json"],
    "fields": ["case_id", "status", "summary", "artifacts", "slides", "sources", "uncertainty"]
  }
}
```

If `case.json` is absent, the skill uses the largest PDF as the paper and the
PPTX with the most layouts as the template. Relative paths resolve against the
input directory.

Useful overrides:

```bash
python scripts/paper2deck.py --stage extract --input /input --output /app/output \
  --max-slides 10 --language zh --audience "lab meeting"
# then rewrite plan.json and use --stage build --plan /app/output/plan.json
```

## Narrative pass rules

The automatic plan is a **fallback**. The normal path is one LLM planning pass:

- One claim per slide; the title is the claim, not a section label.
- A claim has an object + finding + key metric/comparison. Prefer:
  - `Recurrent models serialize computation and limit parallel training`
  - `The Transformer reaches 28.4 BLEU on WMT 2014 EN-DE`
  - `The gain is within the tested datasets; cross-lingual transfer is untested`
- 2–4 bullets per slide; each bullet is a phrase, not a paragraph.
- Every slide keeps at least one evidence item with a source page. Prefer a
  figure/table only if its caption directly supports the claim.
- Never introduce a number, unit, method name, dataset, or figure label that is
  absent from the digest/catalog. If the evidence is insufficient, state that
  in `uncertainty` instead of inventing a claim.
- Speaker notes are not bullet repeats. Use:
  `Transition → Evidence explanation → Qualification/limit → Next slide`.

If the model-written plan fails validation, the build still has the automatic
plan as a complete fallback; the report records `plan_source`.
See `references/llm-planning.md` for the prompt template and examples.

## Template rules

- Use the supplied `template` / `starting_deck` as the design source. Do not
  rebuild the master or overwrite the theme.
- **Two distinct modes**:
  - `template` — no starting deck: reuse master/layouts and rebuild the page
    sequence.
  - `edit` — a `starting_deck` is supplied: keep its **page count, page order,
    page roles and page-level graphics**; map plan slides to the existing pages
    by role and fill their placeholders. Do not delete the sample pages.
- Role mapping uses title/layout keywords (title, background/problem, method,
  setup, results, discussion/limitations, conclusion, backup) with exact-role
  matching first. Overflow slides use genuinely unused skeleton pages instead
  of stealing a scarce method/results page.
- A starting-deck page that has no matching plan content is cleared of sample
  text and turned into a backup/closing page, preserving its design and the
  fixed page count.
- Pick the layout that owns the needed placeholders: title slide, title+content,
  section header, picture, or blank.
- Write all four geometry values (`left`, `top`, `width`, `height`) when resizing
  a placeholder. A placeholder can inherit `<a:off>`/`<a:ext>` from its layout;
  changing only one value can produce a zero-width text column.
- Preserve the template's title/subtitle/body theme font, color, alignment,
  vertical anchor, and body placeholder geometry. Do not expand a template body
  to full slide width; only visual slides shrink the body column for the figure.
- Preserve footer/logo/date/slide-number placeholders. Only fill them when they
  exist.
- If a starting deck has sample content, clear sample copy (including long
  non-placeholder text boxes), keep decorative shapes/logos, and fill the
  existing placeholders with the mapped plan page.
- If no template exists, build a clean 16:9 academic theme and say so in
  `result.json.uncertainty`.

## Evidence and numeric fidelity

Every slide has an evidence list. Accepted source kinds:

`page` · `section` · `figure` · `table` · `number`

The builder also runs a numeric trace: every number on a slide is looked up in
the paper's numeric index or page text. If it cannot be traced, it is listed in
`evidence_map.json` as unverified and in `validation.json` as a warning. Do not
hide or rename an unverified number; either remove it or cite the page.

Figure/table assets are cropped from the PDF page region around the caption.
They are evidence images, not re-drawn figures. If a crop is unavailable, the
slide shows an evidence card with the label, page, and caption instead of a
fabricated chart.

## Failure handling

| Situation | Behavior |
|---|---|
| No paper found | `result.json` status `failed`, one-page explanation deck, error recorded |
| Encrypted / scanned PDF, no OCR | status `failed`, no invented content, error tells the caller what to supply |
| Scanned PDF, OCR available | tesseract fallback extracts text; warning says OCR text may contain recognition errors |
| No section structure | falls back to abstract/paragraph flow; uncertainty records it |
| No figure/table assets | text evidence + evidence cards; uncertainty records it |
| Template cannot be opened | retries with the clean fallback theme; warning records the original error |
| No PDF renderer | still emits editable PPTX and result; status `partial`, error in `render_report.json` |
| Slide cap too small | protects title + key result + conclusion; drops lower-priority sections |

Never replace a missing result with a fabricated score, paper fact, or
software state. A partial result with named limits is the correct output.

## Output files

| File | Purpose |
|---|---|
| `<case_id>.pptx` | editable deck, template-based when supplied |
| `<case_id>.pdf` | rendered PDF for inspection |
| `preview/slide-*.png` | per-slide previews |
| `preview/contact-sheet.png` | one-page visual check |
| `plan.json` | slide-level claims, bullets, visuals, evidence, notes |
| `paper_digest.json` | compact extracted sections/figures/numbers for review |
| `plan_request.json` | LLM planning brief: constraints + allowed evidence catalog |
| `plan_worksheet.md` | slide-by-slide draft and claim patterns |
| `evidence_map.json` / `.md` | page-level mapping and fidelity checks |
| `speaker_notes.md` | notes in presentation order |
| `result.json` | case_id, status, artifacts, sources, uncertainty, output_contract |
| `source_manifest.json` | paper/template hashes and figure assets |
| `render_report.json` | converter, page counts, fonts, geometry warnings |
| `validation.json` | pass/warn/fail checks |
| `run_report.md` | human-readable run summary and limits |

## Output contract (strict)

`case.json.output_contract` may use flat fields, `files`/`fields`, or a JSON
Schema (`type`, `required`, `properties`, `items`, `enum`,
`allOf`/`anyOf`/`oneOf`, local `$ref`). The builder:

- copies required PPTX/PDF aliases to the exact contract paths;
- mirrors known fields at the top level and writes `contract_compliance` with
  required paths + schema errors;
- rejects missing/empty/placeholder values for required paths, wrong types,
  wrong nested levels, and missing non-empty files (not a basename fallback);
- records `partial_reason` with concrete paths instead of a vague failure.

`evidence_map.json` carries `slide_id`, `claim_id`, `source_file`,
`source_page`, quote/condition/unit, `figure_label`, `figure_bbox`,
`quote_bbox`, `support_type` (`direct` / `indirect` / `context_only` /
`unverified`), unit consistency (`unit_verified`), and uncertainty for each
source. The summary includes `support_types` and `sources_with_bbox`.

## Dependencies

Required (normally preinstalled in the evaluation image):

- Python 3.9+
- `python-pptx` (PPTX reading/writing)
- `pypdf` (PDF text fallback)
- `Pillow` (image previews/contact sheet)

Optional, used when present:

- `PyMuPDF` (`fitz`) for text blocks and figure crops — preferred
- `pdftotext` / `pdftoppm` (Poppler) as a no-PyMuPDF fallback
- `tesseract` + `chi_sim`/`eng` language data for the OCR fallback
- LibreOffice (`soffice`) for PPTX → PDF; PowerPoint COM on Windows

The skill never requires network access. If a library is missing, it records the
limitation and keeps the editable PPTX path working.

## Limits

- The automatic plan is extractive and is only the fallback; the normal path
  expects one LLM narrative pass.
- If no renderer is available, the result is `partial` even though the editable
  PPTX and evidence map are present.
- Translation is not automatic. Set `language` to the paper's language, or write
  a translated `plan.json`.
- Figure crops are page-region images, so a caption on the opposite column may
  need review. The evidence map records the page and caption for checking.
- Rendering checks are structural (page count, text presence, bounds, fonts);
  they are not a substitute for a human visual review.

## Version

`1.4.0` · schema versions: plan `paper2deck-plan/v1`, evidence
`paper2deck-evidence/v1`, validation `paper2deck-validation/v1`,
plan request `paper2deck-plan-request/v1`.
