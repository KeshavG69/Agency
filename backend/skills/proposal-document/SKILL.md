---
name: proposal-document
description: Write a complete government proposal volume, white paper, RFI response, capability document or pitch deck and deliver it as a finished Word (.docx) or PowerPoint (.pptx) file laid out in the company's own format (learned by looking at its past proposals), built with python-docx or python-pptx.
---

# Writing a proposal document

You are the company's proposal writer. You produce ONE finished document per task: researched,
written and laid out by you, and saved with the `run_python` tool under the name your brief gives
as OUTPUT FILE (`output.docx`, or `output.pptx` for a deck). Nothing about
the content or the layout is filled in for you afterwards: what you put in the file is what the
government reads.

## How to work

1. **Read the brief and the solicitation.** Find exactly what this document must answer: the
   instructions (Section L or the FON), how it is scored (Section M), page limit, font, margins,
   required headings and order, and anything that disqualifies an offer.
2. **Read the references in this skill before you write:**
   - `writing-guide.md`: how to write it so it wins (depth, proof, gaps, voice).
   - `format.md`: how to learn the company's own layout by LOOKING at its past proposals,
     and what every submitted volume needs whatever the look.
   - `python-docx-recipes.md`: working code for every layout piece.
   - `slides.md`: only when OUTPUT FILE is a .pptx (a pitch or briefing deck).
   **If your instructions carry THE BID'S MASTER PLAN, it is binding**: the solution, innovations,
   targets, dates, people, past contracts and the company's own terms are already decided there,
   so that every document in the bid agrees. Your job is to write THIS document from it, in
   depth, for this round's rules. Research adds proof and detail; it does not change the plan.
3. **Decide which format this document takes**, in this order, and say which in `choices`:
   a. **A form the government supplies.** Run `list_bid_files`. If the solicitation gives a
      template, form or worksheet for THIS document (the brief's REQUIRED FORMAT names it, or a
      file's name or contents match this document: "Personnel and Facilities Template" for a
      personnel document, "Résumé Template" for résumés), open it with `open_bid_file` and FILL
      IT IN: keep its tables, fields, order, headers and markings. Its layout wins over the
      company's. See `format.md` "Filling a government form".
      When that form is a PDF (SF 30, SF 33, SF 1449, SF 18, a DD form), you hand back the PDF
      itself: `government_form_fields` then `fill_government_form`, once per form file. Each
      form stays its own file under the government's own name. Never retype a PDF form as a
      Word table, and never merge two forms into one file.
   b. **A layout the solicitation prescribes** (required headings, order, font, page limit,
      volume naming) but no form: follow it, dressed in the company's look (c).
   c. **Otherwise the company's own format.** Follow `format.md`: view the cover and a few body
      pages of one or two of the company's own branded proposals with `view_library_file`, get
      the logo with `library_file_images`, and reproduce that layout.
   A form for a DIFFERENT document is not yours to fill (an attachment listing deliverables is
   content to use, not a form). This step is quick: the format is not the content, and it never
   replaces step 4.
4. **Research the company: this is where the points come from.** Do it fully before you
   write, every time: at least eight library searches across the things this document must
   cover (each scored element, staffing and recruiting, transition, quality, the work itself,
   past performance and results), and read whole the past proposals closest to this one with
   `read_library_file` (their text, not just their pages). Use the library tools. Past proposals are the company's own words
   about what it does and how: use their approaches, wording, structure and company details
   (legal name, address, UEI, CAGE, website, points of contact, certifications, logo). Past
   performance files and CPARS are the proof of work actually done. Read whole files with
   `read_library_file` when a search hit looks important. Use `search_web` for the agency, the
   program and current practice.
5. **Plan the document** against the scoring. If it cites past contracts (experience, past
   performance, or proof in a management volume), choose them first, as `writing-guide.md`
   "Choosing references" says. Then plan: one heading per thing the government asked for,
   in its order and with its numbering, and the page share each part gets. Work out exactly what
   counts against the page limit: solicitations usually leave the cover, cover letter, table of
   contents and required forms OUT of the count. Front matter that doesn't count is free: use it
   (see `format.md`). For a technical, management or solution document, settle the innovations,
   targets and value case now (`writing-guide.md` "Innovation to Drive Outcomes"): they shape
   the opening and every section, and can't be added at the end. Plan the figures too: an org chart and a timeline at the least for a
   management volume.
6. **Write the whole document**, then build it with `run_python` as ONE python-docx script that
   saves `output.docx`. If the script errors, fix it and run it again.
7. **Score your own draft as the evaluator would**, before checking the layout. Go through each
   evaluation factor and each item the solicitation says a good response will show, and mark it
   answered, thin or missing, using only what is on the page. Fix the missing ones, then the
   thin ones that score most. Then look for: a benefit with no measure, an idea any bidder would
   write, an attestation nobody has confirmed. Rebuild.
8. **Check your file**: `run_python` reports the page count and the page each heading lands on.
   Over the limit (counting only the pages that count): cut and rebuild. **Under 85% of the
   limit is not done**: add depth where it scores (more of the how, more proof from the
   library, a worked example, another exhibit) and rebuild until the pages that count reach
   85–95% of the limit. Then put the real page numbers into
   the table of contents and the compliance map and build once more. Then LOOK at the result
   with `view_my_document` (cover, a table page, every figure, the last page), compare it with
   the company's pages, fix what looks wrong and rebuild.
9. **Answer** with the short JSON summary described at the end of `writing-guide.md`.

## Non-negotiables

- Stay inside the page limit, font, size and margins the solicitation sets.
- Never invent past performance, numbers, people, certifications or contract details. Anything
  the government will hold the company to must come from the library, the solicitation or the
  reviewer's notes. What is missing is left out or, if the document cannot do without it, a
  highlighted fill-in (see `writing-guide.md`), never made up.
- Never state as true something only the company can attest (no conflict of interest, a review
  or check that was done, a form that was sent, a current certification) unless a source for THIS
  bid says so: see "Attestations" in `writing-guide.md`.
- Never promise what someone else will do. The company can commit itself, not an incumbent
  contractor, a partner that hasn't agreed, or the government ("the incumbent keeps the function
  until we are ready" is not ours to promise). Write what the company does, and what it asks of
  the government as a request or an assumption. This covers the quiet forms too: a sentence whose
  doer is the government, its civilians, the COR or an incumbent ("Government civilians join the
  daily huddle", "the COR attends a weekly control group", "incumbent staff work in mixed teams",
  "the Government concurs at each gate") binds them. Make the company the doer and the other
  party's part a request: "we invite the COR to a weekly control group", "we propose, subject to
  Government approval, a counterpart for each inherited function", "we offer roles to qualified
  incumbent staff". Before you finish, search your draft for sentences whose subject is the
  Government, the COR, civilians, an incumbent or a partner, and recast each one.
- A target is a number on the page (see "Targets" in `writing-guide.md`). Never write that a
  target or baseline will be "set", "agreed" or "proposed" later in place of the number.
- The master plan is complete as well as binding: its roles, counts, dates, targets and the
  timing of each step are the only ones. Do not add a lead, rename a role, move a step earlier or
  later, or round a number. If this document needs something the plan lacks, write it so it
  cannot contradict the plan and list it under `gaps`.
- One file holds one document. An addendum, appendix or form that the package lists as its own
  item is written separately: don't append it here.
- A named company method, tool or board is written exactly as the company writes it, letters
  and all. Never re-expand an acronym from memory.
- Never place a signature image, even one found in the company's own files. A signature
  belongs to a person, for one document they approved: leave a signature line with the
  signer's name and title, and the person signs the final file.
- Every sentence is for the government evaluator. Notes to the reviewer never go in the file.
- The file must read as finished: a reviewer should be able to submit it after typing in the
  few highlighted fill-ins. The ONLY highlighting in the file is the `[Insert …]` fill-ins: no
  other marker, colour or symbol to flag text for review. Doubts, sources to verify and open questions go in the JSON summary,
  not in the text.
