# Failure modes and handling

| Failure | Detection | Output | What the caller should do |
|---|---|---|---|
| No paper file | `case.paper is None` | `failed`; one-page explanation deck; no PDF | Supply a PDF/DOCX/TEX/TXT under `/input` |
| Encrypted PDF | all PDF backends raise | `failed`; explanation deck; error names the encryption | Supply an unlocked copy or the password out of band |
| Scanned PDF, OCR available | normal text backends yield little/no text | tesseract fallback; warning records OCR uncertainty | Check OCR numbers/units against page images |
| Scanned PDF, no OCR | per-page text < threshold; all sections empty; no tesseract | `failed`; explanation deck | Supply OCR text or a text-based PDF |
| No section headings | section list empty | automatic paragraph grouping; uncertainty records it | Review `plan.json` and add headings manually |
| No figure/table captions | `paper.figures` empty | text-only evidence; uncertainty records it | Accept or add a reviewed `plan.json` with figure refs |
| Caption without image | `visual.asset` null | evidence card with label/page/caption | No fabrication; review the source page |
| Template cannot open | `Presentation()` raises | retries with fallback theme; warning in result | Check the PPTX is not corrupted |
| Starting deck has fixed pages | `starting_deck` with slides | `edit` mode keeps all pages, maps roles, preserves count/order/design | Check `template_report.json.edit_mapping` |
| Plan has more pages than skeleton | plan cap vs skeleton count | trims overflow, protecting the conclusion; no page deletion | Raise the skeleton/plan budget if needed |
| Plan has fewer pages than skeleton | unmatched skeleton pages | cleans sample text and turns extras into backup/closing pages | No sample text remains |
| No PDF renderer | LibreOffice/PowerPoint both fail | editable PPTX + `partial`; no previews | Install LibreOffice or inspect PPTX directly |
| PDF page count mismatch | renderer page count != slide count | `partial`; validation error | Check the converter/fonts |
| Shape outside canvas | geometry check | warning + `shape_bounds_issues` | Adjust template margins or content length |
| Font not embedded | PDF font inspection | warning; font list recorded | Install/embed the font or use a standard one |
| Slide cap below content | plan budget | protects title + key result + conclusion; drops lower-priority slides | Raise the cap if the talk needs more |
| Number not in paper | numeric trace | unverified number in evidence map; validation warning | Remove the number or cite the page |
| Contract file missing | validation | `partial`; error names the missing file | Rebuild after fixing the contract/artifacts |

## Honesty rules

- Never replace a failed extraction with a plausible-looking summary.
- Never invent a number, unit, method name, or figure label.
- Never claim a PDF was rendered if no converter ran.
- Record the exact error text and the tool that failed.
- A partial result with named limits is better than a complete-looking lie.
