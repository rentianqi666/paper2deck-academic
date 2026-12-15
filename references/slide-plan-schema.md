# Slide plan schema (`paper2deck-plan/v1`)

`plan.json` is the reviewable intermediate between extraction and deck building.
The automatic plan uses the same schema, so a reviewer can edit only the slides
that need a better claim without touching code.

```json
{
  "schema_version": "paper2deck-plan/v1",
  "case_id": "case-1",
  "deck_title": "Paper title",
  "deck_short_title": "Short title for the footer",
  "subtitle": "Authors · venue",
  "language": "en",
  "audience": "machine learning researchers",
  "duration_min": 15,
  "slide_count": 10,
  "max_slides": 10,
  "plan_source": "custom_or_llm",
  "slides": [
    {
      "kind": "title",
      "layout": "title",
      "title": "Paper title",
      "subtitle": "Authors · venue",
      "bullets": [],
      "visual": null,
      "evidence": [
        {"kind": "page", "label": "Title page", "page": 1, "quote": "Paper title"}
      ],
      "notes": "Open with the problem; preview the route.",
      "claim": "Paper title"
    },
    {
      "kind": "results",
      "layout": "content",
      "title": "Results: 28.4 BLEU on WMT 2014 EN-DE",
      "bullets": [
        "The model reaches 28.4 BLEU, improving over the previous best result.",
        "On EN-FR it reaches 41.8 BLEU as a single model."
      ],
      "visual": {
        "label": "Table 2",
        "kind": "table",
        "asset": "/app/output/assets/table-2.png",
        "caption": "Main translation results.",
        "page": 8,
        "quote": "Table 2: Main translation results."
      },
      "evidence": [
        {"kind": "section", "label": "Results", "page": 8, "quote": "..."},
        {"kind": "table", "label": "Table 2", "page": 8, "quote": "..."},
        {"kind": "number", "label": "28.4 BLEU", "page": 8, "quote": "..."}
      ],
      "notes": "Transition: ...\nKey point: ...\nIf asked: ... (Table 2, p. 8).\nScope: ...",
      "claim": "The method improves the main metric over the strongest baseline."
    }
  ],
  "dropped": ["ablation"],
  "uncertainty": ["No separate limitations section was found."],
  "source": {
    "paper": "paper.pdf",
    "source_type": ".pdf",
    "page_count": 15,
    "backend": "pymupdf"
  }
}
```

## Required fields

| Field | Meaning |
|---|---|
| `case_id` | Must match the output `result.json` case id |
| `slides[]` | Ordered slides |
| `slides[].kind` | `title`, `motivation`, `question`, `contributions`, `method`, `method_detail`, `setup`, `results`, `results_detail`, `ablation`, `analysis`, `limitations`, `backup`, `conclusion`, `references` |
| `slides[].title` | Page-level claim, not a generic section label |
| `slides[].claim` | One-sentence claim; may equal the title |
| `slides[].bullets` | 0–4 short bullets; title slide may have zero |
| `slides[].visual` | `null` or `{label, kind, asset, caption, page, quote}` |
| `slides[].evidence` | At least one source with a page |
| `slides[].notes` | Speaker notes distinct from bullets |
| `plan_source` | `custom_or_llm`, `auto_draft`, or `auto_fallback` |

## Evidence item

```json
{"kind": "section|page|figure|table|number", "label": "Figure 2", "page": 5, "quote": "..."}
```

- `figure`/`table` labels must exist in the paper's extracted captions.
- `number` labels must appear in the paper's numeric index or page text.
- `section` labels should match the detected heading or key.
- `page` must be within `1..page_count`.

## Speaker-note style

Use four short lines:

```
Transition: connect the previous slide to this claim.
Key point: what the audience should remember.
If asked: the exact source and page to quote.
Scope: what this slide does NOT claim.
```

Chinese decks can use `过渡 / 强调 / 可能被问 / 边界`.

## Editing rules

1. Do not add a number that is not in `paper_digest.json` or `evidence_map.json`.
2. Do not rename a figure/table to a number that does not exist.
3. Keep `bullets` under ~180 characters; the builder will fit/drop overflow.
4. A visual with no asset is allowed and becomes an evidence card.
5. Rebuild with `--plan`; the validator re-checks all evidence and numbers.

## Title patterns

A title is a claim, not a section label. Use one of:

- `Recurrent encoders serialize computation and limit parallel training`
- `The Transformer reaches 28.4 BLEU on WMT 2014 EN-DE`
- `Cross-lingual transfer is untested in the current experiments`

Avoid `Method: …`, `Results: …`, `Why it matters: …`, and truncated paper
sentences ending in a dangling preposition.
