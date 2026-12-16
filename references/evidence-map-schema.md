# Evidence map schema (`paper2deck-evidence/v1`)

`evidence_map.json` is the deck's audit trail. It is deliberately redundant with
the slide itself: a reviewer can read a slide's claim, its source page, the exact
quote, and every number without opening the PDF.

```json
{
  "schema_version": "paper2deck-evidence/v1",
  "case_id": "case-1",
  "paper": {
    "source": "paper.pdf",
    "title": "Paper title",
    "page_count": 15,
    "figure_count": 7
  },
  "summary": {
    "slides": 10,
    "sourced_slides": 10,
    "verified_numbers": 12,
    "unverified_numbers": 0,
    "warnings": 0,
    "errors": 0,
    "support_types": {"direct": 10, "indirect": 2, "context_only": 1, "unverified": 0},
    "sources_with_bbox": 4
  },
  "slides": [
    {
      "slide": 5,
      "slide_id": "slide_05",
      "claim_id": "claim_05",
      "kind": "results",
      "title": "Results: 28.4 BLEU on WMT 2014 EN-DE",
      "claim": "The method improves the main metric.",
      "sources": [
        {
          "kind": "table",
          "label": "Table 2",
          "page": 8,
          "source_file": "paper.pdf",
          "source_page": 8,
          "quote": "Table 2: ...",
          "quote_bbox": null,
          "figure_label": "Table 2",
          "figure_bbox": [50, 120, 560, 420],
          "value": null,
          "unit": null,
          "condition": "Caption ...",
          "scope": "Results: 28.4 BLEU on WMT 2014 EN-DE",
          "uncertainty": null,
          "verified": true,
          "support_type": "direct",
          "note": "",
          "asset": "assets/table-2.png",
          "caption": "..."
        }
      ],
      "numbers": [
        {
          "token": "28.4 BLEU",
          "value": "28.4",
          "unit": "bleu",
          "verified": true,
          "unit_verified": true,
          "page": 8,
          "source_file": "paper.pdf",
          "source_quote": "Our model achieves 28.4 BLEU ...",
          "condition": "Our model achieves 28.4 BLEU ...",
          "support_type": "direct"
        }
      ],
      "speaker_notes": "...",
      "warnings": [],
      "errors": []
    }
  ],
  "warnings": [],
  "errors": []
}
```

## Checks performed

| Check | Behavior |
|---|---|
| Figure/table label exists | Error if a slide cites a label that is not in the paper index |
| Page in range | Error if a source page is outside `1..page_count` |
| Section quote | Warning if the quote is not found verbatim (captions/headings allowed) |
| Number trace | Every numeric token on a slide is looked up; unverified numbers are warnings |
| Prose figure ref | `Figure N`/`Table N` mentioned in a bullet must exist |
| Slide coverage | Every slide must have at least one source |
| Support type | Direct/indirect/context-only/unverified is recorded per source |

Errors block `complete` status; warnings are allowed but listed in
`validation.json` and `run_report.md`.
