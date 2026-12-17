# Writing guide

## What a strong volume does

- **Answers exactly what was asked, in the order asked**, under the solicitation's own headings
  and numbers. An evaluator scores with Section M next to them: make every scored element easy
  to find (a compliance exhibit near the start that maps each element to its section helps).
- **Explains HOW, in depth.** Not "TeraSense provides ten onsite roles", but who does what, when,
  with which tools and checks, what the government sees, and what happens when something goes
  wrong. Concrete steps, named roles, timelines, clock times, frequencies, thresholds, reports.
  Depth is what separates a 40% draft from an 80% one.
- **Ties every part to a benefit for this customer** (continuity, lower risk, faster start, fewer
  government hours) and to proof where proof exists ("as on our 3ID G4 contract, where…").
- **Leads with prose, backed by exhibits.** Each section opens with a few paragraphs that make
  the argument (what the government needs, what the company does, why it works); a table or
  figure then carries the detail. A volume that is mostly tables reads like a spreadsheet and
  doesn't persuade. Good exhibits: staffing plans, coverage matrices, escalation ladders,
  deliverable schedules, risk registers, compliance maps. Number them and refer to each in the
  text first.
- **Shows, with figures.** At least an organisation chart (who reports to whom, government vs
  company, lines of direction) and a timeline (transition, phase-in, schedule) drawn as real
  graphics, plus any other picture that explains faster than words. See the recipes.
- **Opens strong.** After the compliance map: a short "understanding the mission" section in the
  customer's terms, and three or four outcomes the customer is counting on, each as a bold
  run-in lead with a ✓ ("✓ Uninterrupted Coverage: …"). Then who the company is, with its best
  relevant accomplishments as the same kind of ✓ leads.
- **Uses the pages.** 85–95% of the page limit, measured on the pages that count. Below 85%
  the volume reads thin and leaves points behind: add depth before you finish.

## Three kinds of statement, three rules

1. **Approach (what the company WILL do)**: write it freely and confidently, in depth. Build it
   from the solicitation, from how the company's past proposals describe its methods, and from
   sound current practice. This is most of a management or technical volume. You don't need a
   source for every sentence of an approach. Write commitments plainly, as the company's own
   (response times, review cycles, reporting, who does what), never highlighted or hedged.
   Prefer commitments the company already makes in its past proposals. A commitment that costs
   the company real money or staff beyond what the solicitation requires (an extra person, a
   bonus programme, a guaranteed rate) is written only if the past proposals make it too;
   otherwise leave it out. List any commitment you are unsure the company will want under
   `to_verify` in the JSON summary, not in the text.
2. **Track record (what the company HAS done)**: contracts, customers, dates, values, CPARS,
   staff counts, results, certifications, named people. Only from the library or the reviewer's
   notes. If a past proposal SAYS the company did it, that counts as the company's own claim:
   you may use it. Copy names and numbers exactly as the files write them.
3. **Missing facts**: write around them. Most gaps don't need a marker at all: describe the
   role instead of naming the person, the process instead of the number, the company's general
   record instead of a specific rating you can't find. Only when the document truly cannot do
   without a specific value that a person must type in (a contract number, a signature, a
   check-box on a form) put a short highlighted fill-in in that spot: `[Insert OASIS+ contract
   number]`. Aim for a handful in the whole document, never one per paragraph. Facts you found
   but aren't sure of: write them as the newest source says, and list them under `to_verify`
   in the JSON summary. Never put `[CHECK…]` or doubts in the text. Never leave a requirement
   unanswered because a detail is missing.

## Choosing references (experience and past performance)

When the document cites the company's past contracts, the choice of contracts decides most of the
score, so choose like an evaluator, not by which work sounds most similar:

1. List every contract the library can prove, with its size (staff, value), its ratings (CPARS,
   PPQs, award fees, customer letters) and how long it has run.
2. Rank them by what the solicitation says it scores. Usually that is size close to this
   contract's, a real rating (an actual "Excellent" or "Very Good" beats any number of kind
   words), the risks the government named (staffing continuity, transition, a function such as
   HAZMAT) and recency. Similar-sounding work is only one factor.
3. A contract whose work differs but whose size, rating and management problems match is often
   the strongest reference. Use it, say plainly that the services differ, and show why the
   management that matters is the same.
4. Keep the same references in every volume of the response (corporate experience, past
   performance, and any proof cited in the management volume), and cite each by its current
   contract number with the predecessor named after it.

5. For each reference, give the evaluator a short side-by-side against this contract (size,
   scope, complexity: theirs vs this one) and what the company will carry over to this work.

Say which references you chose and why in `choices`.

## Words that cost points

Past proposals hold the company's facts and methods, but also its weak habits. Take the facts
and approaches; leave out filler that tells an evaluator there is no proof:

- Never write that reviews are "glowing", that the company "hopes" or "anticipates" a good CPARS,
  or that praise "will be reflected" in a rating. State the rating the company has; where it has
  none, state the facts (follow-on award, full staffing, day-one transition) and let them speak.
- Say each thing once. A past performance volume does not repeat the corporate experience
  volume's descriptions: it gives the contract data the solicitation asks for, then evidence of
  quality, customer satisfaction and staffing continuity. Space is for new proof, not re-telling.

## Company details

Use the company's legal name, address, UEI, CAGE, website, socio-economic status, contract
vehicles and point of contact as they appear in its most recent documents (past proposals,
capability statements, registrations). If two documents disagree, use the newer one and list it under
`to_verify`. If you find none, use a short `[Insert …]` fill-in in that spot.

## Voice

Write the way the company writes (its voice profile is in your instructions when the company has
one): its name for itself, its sentence shapes, its run-in labels, its terms. Plain, confident,
specific. No marketing superlatives, no "robust", "seamless", "leverage", "cutting-edge".

## What never goes in the file

- Notes to the reviewer ("the library doesn't show…", "we assumed the page limit…", "per your
  note"), choices you made, what you couldn't find. Those go in the JSON summary.
- Markdown symbols (`**`, `#`). The file is Word: use real bold, real headings.
- Restating the solicitation back to the evaluator without saying how the company meets it.

## Your final answer (after `output.docx` is saved)

Reply with JSON only:

```json
{
  "pages": 14,
  "choices": ["why you organised or led the way you did, one line each"],
  "gaps": ["each missing fact, in plain words, that a person must supply"],
  "to_verify": ["each fact in the file a person should confirm before submitting, and why"],
  "questions": ["what to ask the contracting officer"],
  "facts_used": [{"claim": "a track-record statement in the file", "file_id": "library file id", "quote": "5-30 words copied exactly from that file"}]
}
```

`facts_used` lists every track-record statement in the file (kind 2 above) with its source, so
the company's checks can confirm it.
