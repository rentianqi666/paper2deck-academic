# Template and layout guide

## What the builder preserves

- slide size (4:3 or 16:9)
- masters, theme, color scheme, fonts
- all layouts and their names
- footer, date, logo, and slide-number placeholders
- title/body placeholder formatting where possible

The builder does **not** rebuild the master. It opens the supplied PPTX/POTX,
deletes sample slides (or keeps the starting cover), and adds slides from the
existing layouts.

## Layout selection

The builder scores layouts by placeholder ownership:

| Slide kind | Preferred placeholders |
|---|---|
| `title` | `CENTER_TITLE`/`TITLE` + `SUBTITLE`, name containing “title slide”/“cover” |
| `section` | `SECTION_HEADER` |
| content | `TITLE` + `BODY`/`OBJECT`, name “title and content” |
| visual | same as content; the image is placed in the free right/bottom area |

It deliberately prefers a normal title+content layout over “picture with
caption” for evidence slides, because the latter often has a small caption text
box that cannot hold 3 bullets.

## Geometry: the `<a:off>`/`<a:ext>` trap

A slide placeholder can inherit its position and size from its layout. If code
sets only `width`, python-pptx may write:

```xml
<a:xfrm><a:ext cx="..." cy="0"/></a:xfrm>
```

with no `<a:off>`. PowerPoint then renders the text at the slide origin with a
zero-height/zero-width column. The builder always writes `left`, `top`, `width`,
and `height` explicitly, in that order, after any resize.

## Starting deck

If `starting_deck` is supplied:

1. Keep the first slide if it has a title placeholder and a compact shape count.
2. Remove non-placeholder sample text boxes longer than 30 characters.
3. Delete the remaining sample slides.
4. Fill the preserved cover with the new title/subtitle.
5. Rebuild content pages from layouts.

This keeps the cover design (background, logo, decorative shapes) while
preventing “SAMPLE TITLE” or lorem ipsum from leaking into the deliverable.

## No template

The fallback theme is a clean 16:9 academic style:

- navy `#0F2038` cover, white content pages
- teal `#0E7C86` accent rule
- left-aligned title, 3-line maximum, body font 17–22 pt
- footer with short title and page number

The fallback is recorded in `template_report.json` and `result.json.uncertainty`
so the evaluator knows the deck was not template-constrained.

## Common template problems

| Problem | Handling |
|---|---|
| Layout has no title placeholder | Add a safe text box at the top |
| Body placeholder has zero size | Restore a safe height from the slide area |
| Only one “Blank” layout | Use blank + text boxes; theme is preserved |
| 4:3 deck | Use the deck's own slide width/height for all geometry |
| Footer/logo on master | Leave it untouched; do not add a duplicate footer |
| Placeholder text in template | Clear only the placeholder being filled; leave sample slides deleted |
