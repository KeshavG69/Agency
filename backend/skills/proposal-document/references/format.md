# Format: learn it from the company, by looking

There is no fixed house format. Every company lays out its proposals its own way, and the
government reader should see THIS company's way. You learn it by looking at the company's own
past proposals as pages (`view_library_file`), not by reading their text: text loses the cover,
the logo, the colours, the header and footer, the table styling and the figures.

The solicitation's formatting rules (page limit, font, size, margins, required markings, what
counts against the limit) always win over what you learn.

## 1. Look before you lay out

1. From `list_library_files`, pick the company's most recent past proposals, preferring the
   same kind of document (a management volume for a management volume, an RFI response for an
   RFI). Prefer the .docx or .pdf the company actually submitted.
   **Learn the format only from the company's OWN branded proposals.** A file written on a
   customer's or consortium's template ("WHITE PAPER TEMPLATE", a government form, a prime's
   volume the company wrote a section of) shows someone else's format: use its content, never its
   look. The sign of a company's own proposal is its own logo on the cover and its own name in
   the header or footer. If the first file you view isn't that, view another; keep going until
   you have seen at least one.
2. `view_library_file` on one or two of them: the cover and the first pages (`1-4`), then a
   few body pages with a table and a figure (look at the page list in the contents, or try a
   middle range such as `8-12`). Look at the last pages too if they hold forms or appendices.
3. Write down for yourself the format you see, specifically enough to build it:
   - **Cover**: what is on it, in what order; the logo and any customer/agency images; title
     and volume wording; the SUBMITTED TO / SUBMITTED BY block; the legend and where it sits.
   - **Front matter**: cover letter? contents? list of figures and tables? how they are numbered.
   - **Running header and footer**: what text sits left, centre and right; logo in the header?
     rules (lines) under or over them; page-number wording ("Volume I – Page 3").
   - **Type**: body font and size, justified or left, spacing; heading colours, sizes, numbering
     style ("1.0", "2.1"), any coloured rule or bar under headings.
   - **Colour**: the brand colours (often from the logo) and where each is used.
   - **Tables**: caption wording ("Table 3:" or "Exhibit 3:") and where it sits; header-row fill
     and text colour; borders; body text size; banded rows.
   - **Figures**: what kinds (org chart, timeline, process flow), their style and colours, how
     captions look.
   - **Signature devices**: ✓ or ▪ lead-ins, bold run-in labels, call-out boxes, "Keys to
     Success" tables, win-theme boxes: whatever the company does repeatedly.
4. Build the document in that format with python-docx (`python-docx-recipes.md` has the
   mechanics; replace its placeholder colours and fonts with what you learned).
5. **Look at your own result** with `view_my_document`: cover, a body page with a table, each
   figure, the last page. Compare it with the company's pages. Fix what doesn't match or looks
   wrong (unreadable figure text, a table header stranded at a page bottom, overlapping boxes,
   a missing logo) and rebuild. Do this at least once.

## 2. Logo and images

The company's logo is usually inside its past proposals. `library_file_images` on a .docx or
.pptx proposal saves every picture into the working directory and shows you a small preview of
each, so you can tell which file is the logo (and which are customer insignia you must not
reuse on a different customer's proposal). Place it where the company places it. Never reuse
a signature image: leave a signature line for the signer.

Every document carries the company's logo. A logo found in one file that belongs to someone
else (a consortium manager, a prime, a teammate, an agency) is never the company's: don't use
it, and don't stop there. Run `library_file_images` on other proposals the company wrote itself
until you find its own. Only if none of its files holds one, leave the logo out and say so in
`gaps`.

## Filling a government form

When the solicitation supplies the form for this document (see SKILL.md step 3a):

- Start from the government's file: `open_bid_file` saves it under `bid/`. In `run_python`,
  open it with python-docx (`Document("bid/<name>.docx")`), fill it, and save as
  `output.docx`. Never rebuild it from scratch: the evaluator compares it with the original.
- Fill every field and table cell the company's files support; put the answer in the cell
  beside or under the label. A field only a person can answer (a signature, a date of a
  background investigation, a price) is a short highlighted `[Insert …]` fill-in in that cell.
- Keep the form's headers, footers, markings (CUI banners, "Attachment 2" captions), numbering
  and order. Delete the form's own instruction text only where the form says to; leave
  examples rows only if the form says to keep them.
- Repeat a block the form is built to repeat (one résumé block per key person, one row per
  assertion) by copying its rows or paragraphs, not by inventing a new layout.
- No company logo or cover on a government form unless the form has a place for one.
- A form in Excel (pricing workbooks) is out of scope: say so in `gaps`.
- Then LOOK at the result with `view_my_document` next to the original form's pages: the
  columns must still fit (shorten long answers in narrow columns rather than letting one
  word sit per line).

## 3. What every submitted volume needs, whatever the look

- Everything the solicitation requires, under its headings and numbering, inside its page
  limit. Work out exactly what counts against the limit: many solicitations leave the cover,
  cover letter, contents and required forms out. Front matter that doesn't count is free: use
  it the way the company's proposals do.
- If the body must fit a page limit, number the body from Page 1 in its own section, so the
  limit is plainly met (front matter in i, ii, … or unnumbered). Never explain page counting
  inside the document.
- Real page numbers in the contents and in any compliance map: build once, read the
  `heading_pages` that `run_python` reports, then rebuild with the right numbers.
- The required markings: the solicitation's own (e.g. a source-selection footer) and the
  proposal-data legend (FAR 52.215-1(e)) when the company uses it and the solicitation allows.
  Standard legend text: "This proposal includes data that shall not be disclosed outside the
  Government and shall not be duplicated, used, or disclosed—in whole or in part—for any
  purpose other than to evaluate this proposal. If, however, a contract is awarded to this
  offeror as a result of—or in connection with—the submission of this data, the Government
  shall have the right to duplicate, use, or disclose the data to the extent provided in the
  resulting contract. This restriction does not limit the Government's right to use information
  contained in this data if it is obtained from another source without restriction. The data
  subject to this restriction are contained in all sheets of this proposal that are marked with
  the legend."
- A cover / transmittal letter on the first volume of every response (Volume 1, or the only
  document), unless the solicitation forbids one. It sits right after the cover and almost never
  counts against the page limit (check), so it costs nothing and is the first thing the
  contracting officer reads. Contents: date, ATTN contracting officer and
  specialist, REF solicitation, what is submitted (every volume), amendments acknowledged by
  number and date, the statements the solicitation asks for (no conflicts of interest, terms
  accepted, no exceptions, offer validity, subcontracting), the authorised negotiator's details,
  signature block.
- Required forms (representations, certifications, attachments) in an appendix, typed out with
  their boxes (☐ / ☒), with the answers the company's files support filled in. A box only an
  authorised official can tick is a fill-in.
- Figures drawn as real graphics, with text big enough to read on the printed page (check with
  `view_my_document`).
- Every table and figure numbered and referred to in the text before it appears.
- The few `[Insert …]` fill-ins bold with yellow highlight. Nothing else highlighted.

## 4. Only if the company has no proposals to look at

Then use a plain, conservative government-proposal layout: Times New Roman 12 pt (or what the
solicitation sets), 1-inch margins, navy headings, a simple cover with the SUBMITTED TO / BY
block, a running header with the company name and solicitation number, "Page N" in the footer,
tables with a dark header row. Say in the JSON summary that no company format was available.
