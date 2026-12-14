# Pre-submit checklist

## Contract

- [ ] `result.json` exists, parses, and has `case_id`, `status`, `summary`.
- [ ] Every file listed in the case `output_contract.files` exists.
- [ ] Every field listed in `output_contract.fields` is present at the top
      level or under `result.json.artifacts`.
- [ ] `artifacts.pptx`, `artifacts.pdf`, `artifacts.evidence_map`,
      `artifacts.speaker_notes` are non-null.

## Deck

- [ ] PPTX opens with python-pptx.
- [ ] Slide count is within the case cap.
- [ ] Every slide has a title.
- [ ] Every slide has speaker notes.
- [ ] No “TODO/TBD/Lorem ipsum/Click to add” text.
- [ ] Title/body text does not overlap (check contact sheet).
- [ ] Images are inside the slide canvas.

## Evidence

- [ ] Every slide has at least one source.
- [ ] Figure/table labels exist in the paper.
- [ ] Every number on a slide is verified, or listed as unverified.
- [ ] Page numbers are within the PDF page count.
- [ ] `evidence_map.json` has zero errors.

## Render

- [ ] PDF exists and page count equals slide count.
- [ ] `preview/slide-*.png` count equals slide count.
- [ ] `preview/contact-sheet.png` is non-empty and not blank.
- [ ] `render_report.json` status is `ok` (or `partial` with a named reason).

## Text package

- [ ] No `.pptx`, `.pdf`, `.png`, `.pyc`, or `__pycache__` in the submitted
      Skill directory.
- [ ] No API keys, tokens, or credentials.
- [ ] `GITHUB_URL.txt` opens without login and points to this work.
- [ ] Skill file count ≤ 50, each ≤ 500 KB, total ≤ 2 MB.
