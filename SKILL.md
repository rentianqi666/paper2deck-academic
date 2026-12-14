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

## Quick start (the normal path)

```bash
python /skills/weekly-skill/scripts/paper2deck.py \
  --input /input \
  --output /app/output
```

This single command:

1. reads `/input/case.json` (or discovers the paper/template in `/input`);
2. extracts sections, figure/table captions, quotes, and numeric claims;
3. writes an automatic claim-first plan (`/app/output/plan.json`);
4. builds `/app/output/<case_id>.pptx` from the template (or a clean fallback);
5. renders `render/<case_id>.pdf`, `preview/slide-*.png`, and a contact sheet;
6. writes `evidence_map.json`, `speaker_notes.md`, `result.json`,
   `source_manifest.json`, `validation.json`, and `run_report.md`.

Then run the gate:

```bash
python /skills/weekly-skill/scripts/validate_deck.py --output /app/output
```

`validation.json` must not contain errors. Warnings are acceptable but should be
explained in the final answer.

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
python scripts/paper2deck.py --input /input --output /app/output \
  --max-slides 10 --language zh --audience "lab meeting"
```

## Optional two-pass refinement (better narrative, still safe)

The automatic plan is extractive and conservative: it prefers a fact that is
already in the paper over a prettier sentence that might not be. When the agent
has request budget, refine the plan:

1. Run once to get `paper_digest.json` and `plan.json`.
2. Read the digest and edit `plan.json` (schema:
   `references/slide-plan-schema.md`). Keep every number and figure label
   traceable to a page in the digest.
3. Rebuild:

```bash
python scripts/paper2deck.py --input /input --output /app/output \
  --plan /app/output/plan.json
```

Rules for a refined plan:

- One claim per slide; title is the claim, not a section label.
- 2–4 bullets per slide; each bullet is a phrase, not a paragraph.
- Every slide keeps at least one `evidence` item with a page number.
- Never introduce a number, unit, method name, or figure label that is not in
  the digest.
- Keep speaker notes distinct from the bullets: transition, emphasis, likely
  question, and scope/caveat.

If the refined plan is rejected, the automatic plan is still a complete
deliverable.

## Template rules

- Use the supplied `template` / `starting_deck` as the design source. Do not
  rebuild the master or overwrite the theme.
- Pick the layout that owns the needed placeholders: title slide, title+content,
  section header, picture, or blank.
- Write all four geometry values (`left`, `top`, `width`, `height`) when resizing
  a placeholder. A placeholder can inherit `<a:off>`/`<a:ext>` from its layout;
  changing only one value can produce a zero-width text column.
- Preserve footer/logo/date/slide-number placeholders. Only fill them when they
  exist.
- If a starting deck has sample content, keep its cover design, remove sample
  body copy, and rebuild the content pages.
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
| `evidence_map.json` / `.md` | page-level mapping and fidelity checks |
| `speaker_notes.md` | notes in presentation order |
| `result.json` | case_id, status, artifacts, sources, uncertainty, output_contract |
| `source_manifest.json` | paper/template hashes and figure assets |
| `render_report.json` | converter, page counts, fonts, geometry warnings |
| `validation.json` | pass/warn/fail checks |
| `run_report.md` | human-readable run summary and limits |

## Dependencies

Required (normally preinstalled in the evaluation image):

- Python 3.9+
- `python-pptx` (PPTX reading/writing)
- `pypdf` (PDF text fallback)
- `Pillow` (image previews/contact sheet)

Optional, used when present:

- `PyMuPDF` (`fitz`) for text blocks and figure crops — preferred
- `pdftotext` / `pdftoppm` (Poppler) as a no-PyMuPDF fallback
- LibreOffice (`soffice`) for PPTX → PDF; PowerPoint COM on Windows

The skill never requires network access. If a library is missing, it records the
limitation and keeps the editable PPTX path working.

## Limits

- The automatic plan is extractive; it will not invent a better story than the
  paper supports. Use the optional plan pass for polish.
- Translation is not automatic. Set `language` to the paper's language, or write
  a translated `plan.json`.
- Figure crops are page-region images, so a caption on the opposite column may
  need review. The evidence map records the page and caption for checking.
- Rendering checks are structural (page count, text presence, bounds, fonts);
  they are not a substitute for a human visual review.

## Version

`1.0.0` · schema versions: plan `paper2deck-plan/v1`, evidence
`paper2deck-evidence/v1`, validation `paper2deck-validation/v1`.
