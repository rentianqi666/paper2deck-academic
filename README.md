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
python scripts/paper2deck.py --input /input --output /app/output
python scripts/validate_deck.py --output /app/output
```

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
3. **Planning** (`p2d/plan.py`): claim-first outline with required core sections,
   slide cap, visual selection, page/quote evidence, and speaker notes.
4. **Deck building** (`p2d/deck.py`): uses template layouts/placeholders, writes
   all four geometry values, preserves master/footer/theme, records the layout
   inventory. No template → clean 16:9 academic fallback.
5. **Rendering** (`p2d/render.py`): LibreOffice (or PowerPoint COM on Windows) →
   PDF → PNG + contact sheet; page-count, font, and bounds checks.
6. **Evidence + validation** (`p2d/evidence.py`, `p2d/validate.py`): numeric
   trace, citation/label checks, notes/title/placeholder checks, contract checks.

## Template behavior

- Picks layouts by placeholder ownership, not by hard-coded layout index.
- Preserves the template's slide size, masters, layouts, theme, footer, logo, and
  slide-number placeholders.
- When a starting deck is supplied, keeps its cover design, removes sample body
  copy, and rebuilds the content pages.
- If a placeholder inherits `<a:off>`/`<a:ext>`, the builder writes explicit
  offsets and extents; this avoids the zero-width text column that PowerPoint
  renders when only one geometry value is set.

## Optional plan refinement

The automatic plan is deliberately extractive: it prefers a grounded fact over a
prettier sentence that might be unsupported. To improve narrative quality, edit
`plan.json` and rebuild:

```bash
python scripts/paper2deck.py --input /input --output /app/output --plan /app/output/plan.json
```

Schema: [`references/slide-plan-schema.md`](references/slide-plan-schema.md).

## Requirements

Required: Python 3.9+, `python-pptx`, `pypdf`, `Pillow`.

Optional: `PyMuPDF` (best figure crops), Poppler (`pdftotext`/`pdftoppm`),
LibreOffice (`soffice`), or Microsoft PowerPoint on Windows.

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

- Auto-planning is extractive and does not translate; write a `plan.json` for a
  translated or more polished narrative.
- Figure crops are page-region images and may include adjacent whitespace.
- Rendering checks are structural, not a human aesthetic review.
- No renderer → editable PPTX is still produced, but status is `partial`.

## License

MIT. See [`LICENSE`](LICENSE).
