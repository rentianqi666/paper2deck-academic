# paper2deck-academic

An agent-callable Skill that turns a research paper into a **claim-first,
evidence-traced, editable** academic slide deck.

It is designed for the common failure mode of paper-to-PPT agents: a deck that
looks like slides but cannot survive a real research talk. Every slide keeps a
page-level source, figure/table labels are preserved, numbers are traced back to
the paper, speaker notes are separate from bullets, and the result includes a
rendered PDF/PNG preview plus a machine-checkable `result.json`.

## Quick start

```bash
# 1) extract evidence + a draft plan/worksheet
python scripts/paper2deck.py --stage extract --input /input --output /app/output

# 2) rewrite /app/output/plan.json: claim-first titles, grounded bullets, notes

# 3) build + render + validate
python scripts/paper2deck.py --stage build --input /input --output /app/output \
  --plan /app/output/plan.json
python scripts/validate_deck.py --output /app/output
```

The two-stage path is the default because the task compares a Skill Agent with a
base Agent: the LLM should write the narrative, while the script owns evidence,
template constraints, rendering, and validation. A one-command fallback
`--stage auto` still exists and is marked `plan_source: auto_fallback`.

With no arguments the CLI reads `/input` and writes `/app/output`. Inputs are
discovered from `case.json`; if it is absent, the largest PDF is the paper and
the PPTX with the most layouts is the template.

## What it produces

```
/app/output/
├── <case_id>.pptx                  editable deck
├── <case_id>.pdf                   rendered PDF
├── preview/
│   ├── slide-01.png ...            per-slide previews
│   └── contact-sheet.png           one-page visual check
├── plan.json                       slide claims, bullets, evidence, notes
├── paper_digest.json               compact extracted paper structure
├── plan_request.json               constraints + allowed evidence catalog
├── plan_worksheet.md               slide-by-slide claim worksheet
├── evidence_map.json / .md         page-level evidence + fidelity checks
├── speaker_notes.md                notes in presentation order
├── result.json                     status, artifacts, sources, uncertainty
├── source_manifest.json            paper/template hashes + figure assets
├── render_report.json              converter, pages, fonts, geometry checks
├── validation.json                 pass/warn/fail checks
└── run_report.md                   human-readable summary and limits
```

## How it works

1. **Case discovery** (`p2d/case.py`): finds the paper, template, starting deck,
   audience/time/slide cap, and the original `output_contract`.
2. **Extraction** (`p2d/extract.py`): PDF text blocks (PyMuPDF → Poppler → pypdf),
   section headings, figure/table captions, numeric claims, page hashes.
3. **Planning** (`p2d/plan.py`): `--stage extract` produces the evidence catalog
   and draft; the LLM rewrites claim-first titles/bullets/notes; the rule
   planner remains a safe fallback.
4. **Deck building** (`p2d/deck.py`): uses template layouts/placeholders, writes
   all four geometry values, preserves master/footer/theme, records the layout
   inventory. A starting deck is edited in place (page count/order/roles
   preserved) instead of being deleted. No template → clean 16:9 fallback.
5. **Rendering** (`p2d/render.py`): LibreOffice (or PowerPoint COM on Windows) →
   PDF → PNG + contact sheet; page-count, font, and bounds checks.
6. **Evidence + validation** (`p2d/evidence.py`, `p2d/contract_utils.py`,
   `p2d/validate.py`): numeric trace, support types, JSON-Schema/nested-path
   contract checks, value semantics, notes/title/placeholder checks.

## Template behavior

- Picks layouts by placeholder ownership, not by hard-coded layout index.
- Preserves the template's slide size, masters, layouts, theme, footer, logo, and
  slide-number placeholders.
- In template/edit mode, preserves the placeholder's theme font, color,
  alignment, vertical anchor, and body geometry; only a visual page shrinks
  the body column to make room for the figure.
- When a starting deck is supplied, switches to `edit` mode: keeps page count,
  page order, page roles, sample-page graphics, and fills the existing
  placeholders by role. Exact role matches are reserved first.
- If a placeholder inherits `<a:off>`/`<a:ext>`, the builder writes explicit
  offsets and extents; this avoids the zero-width text column that PowerPoint
  renders when only one geometry value is set.

## Narrative planning (default)

`--stage extract` creates `plan_request.json` (constraints + allowed evidence)
and `plan_worksheet.md`. Rewrite `plan.json`, then build:

```bash
python scripts/paper2deck.py --stage build --input /input --output /app/output \
  --plan /app/output/plan.json
```

Schema: [`references/slide-plan-schema.md`](references/slide-plan-schema.md).
Prompt template and examples: [`references/llm-planning.md`](references/llm-planning.md).
The automatic planner is only the fallback: it is extractive and cannot replace
the LLM's structural rewrite.

## Requirements

Required: Python 3.9+, `python-pptx`, `pypdf`, `Pillow`.

Optional: `PyMuPDF` (best figure crops), Poppler (`pdftotext`/`pdftoppm`),
`tesseract` + language data (OCR fallback), LibreOffice (`soffice`), or Microsoft
PowerPoint on Windows.

```bash
python -m pip install -r requirements.txt
```

The Skill does not need network access at run time.

## Testing

The repository includes a synthetic, clearly-labelled example:

```bash
python scripts/paper2deck.py --input examples --output /tmp/demo-output
```

The local regression suite used during authoring covers: English PDF, Chinese
text, DOCX, LaTeX source, template-only, template + starting deck, slide caps
3–20, blank PDF, and encrypted/scanned-PDF failure paths. These are sanity
checks, not official benchmark results.

## Known limits

- Auto-planning is the fallback and does not translate; write a `plan.json` for
  the normal narrative or a translated version.
- Figure crops are page-region images and may include adjacent whitespace.
- Rendering checks are structural, not a human aesthetic review.
- No renderer → editable PPTX is still produced, but status is `partial`.

## License

MIT. See [`LICENSE`](LICENSE).
