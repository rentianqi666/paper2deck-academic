# Examples

These files are a **synthetic** demonstration, not a formal test case and not a
paper result. `demo_paper.md` explicitly says its numbers are invented for
testing; never present them as science.

Run the automatic pipeline:

```bash
python scripts/paper2deck.py --input examples --output /tmp/paper2deck-demo
```

Run the reviewed-plan path:

```bash
python scripts/paper2deck.py --input examples --output /tmp/paper2deck-demo \
  --plan examples/demo_plan.json
```

The demo uses the clean fallback theme because it has no PPTX template. A
template-constrained case follows the same interface: add `template` and/or
`starting_deck` paths to `case.json`.

`demo_plan.json` shows the intended narrative quality bar: one claim per slide,
2–4 short bullets, a page-level source, and notes that add transition, emphasis,
likely question, and scope.
