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

### When the form is a PDF

A standard form (SF 30 amendment, SF 33, SF 1449, SF 18, DD 254) arrives as a PDF, usually with
fields to type into. That PDF is the document. A Word table that looks like the form is not the
form, and a contracting officer can reject it.

1. `government_form_fields("<file name>")` lists every field: its page, name, kind, what the
   government already typed there, and the words printed beside it (that is how you tell which
   block "ContNameAdd" is).
2. `fill_government_form("<file name>", {field: text, ...})` writes into those fields and keeps
   the form as its own file, under the government's own file name, every page as it arrived.
   That file is then your document: do not save `output.docx` as well, and do not rebuild,
   merge, split or rename the form with `run_python`.
3. Put in `values` only what identifies the company and is stated by its registration or the
   plan: legal name and address, CAGE, UEI, telephone, and the solicitation's own numbers where
   a block for them is empty. Leave the government's own entries alone.
4. Leave OUT of `values` everything a person answers or attests: the signer's name and title,
   signatures, dates signed, prices, discount terms, ticked boxes. The tool never writes a
   signature and ignores a placeholder: an empty block is right, "[Insert name]" typed into a
   government form is wrong. List each such block in `gaps` by its number and caption ("Block
   15A: name and title of signer"), so the person completing it has the whole list.
5. ONE FILE PER FORM, AS IT CAME. Two amendments are two files: call `fill_government_form`
   once for each, and each is handed back under its own name. Never merge forms into one PDF,
   never rename a form or its fields, never drop its pages. The contracting officer gets back
   the same files that were posted, with the company's blocks completed.
6. When the PDF has no fields (a scan), still hand it back with `fill_government_form(name, {})`,
   and list in `gaps` what to write in each block.
7. In `gaps`, name the form file each block belongs to ("Amendment 0002 file, Block 15A"), so
   the person signing knows which file to open.
