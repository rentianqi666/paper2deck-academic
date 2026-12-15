# LLM narrative planning

The script's rule planner is a fallback. In the normal path the Agent performs
one narrative pass after `--stage extract` and writes `plan.json`.

## Prompt template

```text
You are planning an academic research presentation.
For every slide:
1. Write one defensible, audience-facing claim as the slide title.
2. Explain how this claim advances the overall argument.
3. Select 2–3 pieces of supporting evidence from the supplied paper digest.
4. Prefer figures or tables when they directly support the claim.
5. Write speaker notes that explain the evidence and its significance rather
   than repeat the bullets.

Do not invent facts, numbers, units, figure labels, experimental conditions,
or causal relationships. Every factual claim must be traceable to the supplied
paper digest and source page. Respect the required audience, duration, slide
count, language, and template constraints. If the paper does not support a
claim, state that the evidence is insufficient.
```

## What to read

- `paper_digest.json`: sections, figure/table captions, numeric index, references.
- `plan_request.json`: case constraints + `evidence_catalog` with evidence IDs.
- `plan_worksheet.md`: current draft, slide roles, and claim patterns.

## Output rules

| Requirement | Good | Bad |
|---|---|---|
| Title is a claim | `Recurrent encoders serialize computation and limit parallel training` | `Method: RNN` / `Why it matters: …` |
| Bullets are phrases | `Recurrent encoders process tokens one step at a time` | a 3-line copied paragraph |
| Results include context | `28.4 BLEU on WMT 2014 EN-DE (Table 2, p. 8)` | `28.4` with no dataset/metric |
| Limits are explicit | `Cross-lingual transfer is untested` | `All languages are supported` |
| Notes add value | transition + evidence + qualification + next slide | repeating the bullets |

## Evidence support types

- `direct`: the quoted sentence, figure, or table directly supports the claim.
- `indirect`: the claim needs an interpretation or combination of sources.
- `context_only`: page/background evidence that cannot prove the claim alone.
- `unverified`: cannot be located; do not present it as a formal conclusion.

The builder enriches each `evidence_map.json` source with these fields and
computes a numeric trace for every number on the slide.

## Fallback

If the narrative pass is interrupted or rejected, run the build without a plan
or with the draft; `plan_source` will read `auto_fallback`. The result is still a
complete deck, but the two-stage path is preferred for quality scoring.
