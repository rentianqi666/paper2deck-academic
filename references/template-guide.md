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

## Starting deck (`edit` mode)

If `starting_deck` is supplied with slides, the builder uses **edit mode**:

1. Keep every slide; do not delete the sample pages.
2. Infer each page role from its title/layout (title, background/problem,
   method, setup, results, discussion/limitations, conclusion, backup).
3. Match plan slides to pages by role. Exact role matches are reserved first;
   overflow content uses genuinely unused generic/backup pages instead of
   stealing the only method/results page.
4. Clear sample copy in title/body/subtitle placeholders and long
   non-placeholder text boxes; keep decorative shapes, logos, footers, and
   page-level graphics.
5. Fill the existing placeholders; write the mapping to
   `template_report.json.edit_mapping`.
6. Extra pages with no plan content become cleaned backup/closing pages; the
   fixed page count is preserved.

The build validates `slide_count == slides_before` for `edit` mode.

Use `template` mode (no starting deck) when the design is only a layout/master
source and the page sequence should be rebuilt.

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
