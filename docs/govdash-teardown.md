# GovDash teardown → what Collecct copies, and where Collecct goes more agentic

*Written 2026-11-13. Requested after Rajesh's GovDash demo call.*

**How this was researched.** We have no GovDash login, so **nothing here was checked in a live account**. Every claim is tagged by where it came from:

- **[help]** GovDash's help center (support.govdash.com). This is the most reliable source, because it describes real buttons and states.
- **[mkt]** Marketing pages. Treat these as aspirational.
- **[mock]** Product mock-ups shown on the marketing pages. These are real UI patterns, but with fake data.

"ELENTIX" in the request is read here as contract/project management after award (the "Contract" module Rajesh showed). Nothing in the repo or memory uses that word.

---

## 1. The whole GovDash flow in one picture

GovDash is five modules sitting on one shared record graph, plus an AI layer called **Dash** that works across all of them.

```
01 Discover ─▶ 02 Capture ─▶ 03 Pricer ─▶ 04 Proposal ─▶ 05 Contract
   (find)        (qualify)      (price)       (write)         (deliver)
      ▲                                                          │
      └──────── past performance + recompete dates ◀─────────────┘
                 Data Library / "Enterprise Graph" underneath everything
                 Dash (chat + Pulse + Agents) on top of everything
```

The loop at the end is the strategic point: **every award feeds past performance back into the next bid**, and **contract end dates create the recompete opportunity automatically** ("Recompete Radar": 16 months before the end date) [mkt].

### Module by module

| Module | What it is | Key mechanics |
|---|---|---|
| **Discover** | Opportunity search over SAM.gov, 50 states, GSA eBuy, GovWin, PIEE [mkt] | Search profiles (NAICS/PSC/set-aside/keywords) run by a **scheduled agent** each morning, which builds a short **watchlist** with a fit assessment per pick. It reads the attachments, flags clearance blockers, and learns from 90 days of your rejections [mkt]. |
| **Capture** (= their CRM) | Pipeline of pursuits [help] | Configurable **Capture Phases** (default: Analysis, Intel, Solution, Ready for Proposal, Active Proposal) plus a fixed **Submission Stage** (Not Submitted, In Evaluation, Submitted, Won, Lost, No Bid, Canceled). The board shows only Not Submitted; everything else goes to Archive [help]. Also: Table/Kanban/Gantt views, capture-plan questions (Dash "Suggest Answer"), weighted **PWin** scoring, **gate reviews** with approval chains, teaming (workshare, NDAs, data calls), capability matrix [mkt]. |
| **Pricer** | Pricing workbook [mkt] | Labor categories, staffing per period, wrap rates (fringe/OH/G&A pools), 18 contract types, BOE, Excel cost volume. This is the module Rajesh said produced "crap". |
| **Proposal** | Kanban by colour team (No Phase, Pink, Red, Gold) [mock] | Shred of Sections L/M/C, compliance matrix, outline with **page budgets**, then **Generate Proposal** with a 6-step confirmation (outline, past perf, key personnel, capture answers, **data access ceiling U/CUI**, flow). Generation runs in three stages: Build strategy, Draft sections, Polish and finalize, with a per-section progress panel [help]. Outcome is marked Won/Lost/No Bid, then archived. **A won proposal does NOT become a contract automatically; you create the contract and re-upload the award + PWS by hand** [help]. |
| **Contract** (post-award, what Rajesh showed) | One live record per award [help] | See section 2. |
| **Data Library** | Docs + People + Companies + Agencies [help] | SharePoint/Drive sync "with the access you set for each folder", auto-classified by type and **U/CUI**; classification **propagates** to anything derived from a doc. Document Health shows what is missing or stale [help/mkt]. |
| **Dash** | Chat + **Pulse** + **Agents** + M365 add-in [help] | See section 3. Their Dash screen shows a **model picker set to a Claude model** [mock], so Dash is not built on Copilot. |

### App shell (the UI to copy) [mock]

- **Left sidebar.**
  - Workspace switcher.
  - **Quick actions (Ctrl-K)**.
  - Personal items: **Pulse · Notifications · Tasks · Calendar · Lifecycle**.
  - **Modules:** Discover · Capture · Pricer · Proposal · Contract.
  - **Platform:** Dash · Data Library · Reports.
  - Settings and help at the bottom.
- **Tabs across the top of the content area**, browser-style: you can keep several records open.
- **List pages:**
  - Title, then segmented sub-views (e.g. *Contracts | Documents | Clauses*).
  - A filter bar: "All Items", "My Involvement", Date, More filters.
  - Export · Customize columns · Archive · primary "+ New".
  - Kanban columns show **count + total $** in the header.
  - Cards show classification badge, prime/sub, value, set-aside, source and due date, plus avatars and a progress bar.
- **Record page (contract):**
  - Header: title, classification chip, status chips (Prime Contract · Compliant · last updated), plus **Calendar · Share · Actions**.
  - **Left section nav** inside the record (press T to jump): Overview, Line Items, Contract Periods, Modifications, Task Areas, Past Performance Write-Up, Evidence, Related Contracts, Clauses, Deliverables, Documents, Notes, Audit Log, Tasks.
  - **Centre:** editable form cards (Award Details, Pricing chart, Period of Performance bar).
  - **Right rail:** **SharePoint Links**, Points of Contact, Notifications (Slack/Teams), Parent contract, Opportunity Tracking, Key Documents.

---

## 2. Contract module: what Rajesh was actually describing

| Rajesh said | GovDash's implementation [help] |
|---|---|
| "Within CDRLs I'd have a schedule, upload by-month submittals" | **Deliverables** have two levels. A **Requirement** has a title, CDRL #, recipient (a POC role such as the COR), default assignee and a **schedule** (Weekly/Monthly/Quarterly/Annual/Once/As required). A **Submission** is one delivery with its own due date, status and attached files. The system auto-creates the next 5 submissions, rolls forward daily, and shifts them if the period of performance moves; it never touches a started one. Status ladder: **Not started → In progress → Submitted → Under review → Accepted**, with Rejected → "Start revision" and Canceled = skipped period. A "Submission health" strip shows Due in 30d / Overdue / Pending acceptance / Rejected. The first-run button **"Find deliverables with Dash"** reads the contract docs and proposes them, and understands shorthand like `MTHLY`, `10 DARP`, `ASREQ`. |
| "Link SharePoint folder" | A **SharePoint Links** card on the record's right rail. Files attach to a submission "from contract", by upload, or from SharePoint/Drive/Data Library. |
| "Documents, technical documents" | The **Documents** tab on the record. Doc *type* drives automation: e.g. a doc typed **Modification** that has a mod number gets read automatically. |
| Mods / changes | Upload an SF30 and Dash extracts the changes to PoP, place, obligated amount, CLINs and periods. A **"Suggested contract updates are ready to review"** banner appears, and each field is shown Current vs Latest Mod with **Accept**. Nothing changes until someone approves. Accepting requires the "edit sensitive details" permission. |
| — | **Clauses**: a team clause library (FAR/DFARS/VAAR) plus per-contract due dates, assignee and status. "Extract clauses with Dash" fills them, with confirmation first. |
| — | **Points of Contact**: PM and Contract Manager (internal), CO and COR (external). People assigned get a **Contract Activity Digest** and PoP-end reminders at **120/60/30 days**. |
| — | **Evidence** (CPARS, SLA %, staffing pulled from docs, conflicts flagged) feeds the auto-generated **Past Performance Write-Up**, which the Proposal module then uses. |

## 3. Correction on permissions, plus GovDash's daily brief

**Pricing visibility (correcting what I said after the call).** GovDash shipped **Granular Access on 9 Nov 2026** [mkt blog]:

- Roles control access per module: Read/Edit/Create/Delete/Export/Manage.
- **Sharing** controls access per *item*: Viewer/Editor/Owner on one opportunity, contract or person.
- Specialised permissions include **Sensitive Details** (contract money fields) and **Gate Review Approver**.
- Each member has a **CUI clearance level**, and Dash and agents only see what the user can see.

What Rajesh saw ("everyone sees pricing") is probably his tenant on older defaults or broad roles, not a product gap. So **"we hide pricing and GovDash doesn't" is not a differentiator.** Doing it well is table stakes.

**Daily brief.** GovDash has **Dash Pulse** [help] (for reference only; the flagged-email agent Rajesh showed was his own Copilot, not a Collecct ask):

- Each morning it reads tasks, calendar, opportunities, proposals and **connected apps** (Gmail, Slack, Drive, Outlook).
- It writes 2–4 **Top to-dos** plus New updates plus a Day overview.
- **Check an item off and it won't come back.**
- The brief is editable, and a per-item "Improve future Pulses" button plus ratings retune it.

**Agents** [help]: plain-English instructions, scoped sources, and triggers:

- Triggers: schedule, a new opportunity or a stage change, a doc upload, a contract award, an **incoming Outlook email**, or a watched web page.
- Output is written back to the record. Runs needing a decision are flagged for a human. They cost **credits**.

**Microsoft 365.** Dash runs as an **add-in in Word/Excel/PowerPoint/Teams**, including GCC-High [help]. That supports building **"Collecct inside M365"** (an add-in, a Teams app or a Copilot agent). It does **not** support "Copilot as our LLM backend".

---

## 4. Where Collecct already stands

| GovDash | Collecct today |
|---|---|
| Discover + scheduled agent | Daily NAICS-filtered SAM.gov poll → Analyst batch (bid/no-bid + priority). **We already have the agent part**; we lack multi-source search (eBuy is roadmap) and "learns from rejections". |
| Capture pipeline | Pipeline list + filters, Bid sidebar, Call Plan, contacts graph, capability matrix. **No phases board, no PWin, no gate reviews.** |
| Pricer | PriceIQ, our strongest asset; the API is planned. |
| Proposal | Requirements checklist (step 2) + writers + SharePoint-only output. **No colour-team board, no page budgets.** |
| **Contract** | **Nothing.** This is the gap Rajesh pointed at. |
| Data Library | Library analysis: SharePoint/Drive → 13 categories → facts → graph, with per-person ACL. Roughly at parity, minus U/CUI. |
| Pulse | **Today** view (deadline-scheduled verbs, done/dismiss/snooze) + **Mail triage** (inbox mail tied to an active Bid, draft reply, Outlook draft). |
| Agents | 8 fixed agents, no user-defined triggers. |
| Permissions | Org roles + per-employee connections + doc ACL. **No item sharing, no field-level "sensitive" gating.** |

---

## 5. Making it *more* agentic than GovDash

GovDash is already agentic, but the pattern is always **the human starts it, Dash suggests, the human accepts**. Most of their AI sits behind buttons ("Find deliverables with Dash", "Extract clauses", "Suggest Answer", "Generate Proposal"). Collecct's edge is to **start those runs from events, chain them, and leave the human only the approvals**.

| Step | GovDash | Collecct (proposed) |
|---|---|---|
| Win → contract | **Manual**: create a contract, re-upload award + PWS [help] | Marking an opp **Won** creates the contract record, inherits Bid docs, creates the **SharePoint contract folder** (same tree as the Bid), and kicks off extraction. |
| Award docs → deliverables, clauses, CLINs | Button per tab, confirm each | One **onboarding agent** on award: deliverables + schedules, clauses, CLINs, periods, POCs. **One review screen**, accept all or per row. |
| Monthly submittal | Auto-creates *empty* submissions; human writes the report | Agent **drafts the monthly status report** 5 days before it is due from that month's SharePoint activity, mail and tasks; saves the draft to the contract's SharePoint folder; puts a Today card "Review & submit MSR for X". |
| Proof of delivery | Human sets status + attaches the file | Watch the contract SharePoint folder + Sent mail: a file sent to the COR moves the submission to **Submitted** and attaches it; an acceptance reply moves it to **Accepted**. A human confirms, but does not type. |
| Mods | Upload → suggested updates | Same, but **triggered by the mod arriving** (mail from the CO / file in the SP folder), not by upload. |
| Recompete | Radar at 16 months | Same trigger, but it opens a Bid with the **past-performance write-up already drafted** from the contract's evidence + deliverables. |
| Pricing | Pricer in-app, weak | PriceIQ via API, also **sold to GovDash** (Parth ↔ GovDash CEO). |

The design rule stays the same as ours today: **agents propose, humans approve, nothing is sent without a human** (draft-only mail, proof-gated facts).

---

## 6. Build order

The user chose **UI first, backend later** (2026-11-14).

1. **Shell + Pipeline board.** Done 2026-11-14, not yet committed.
   - Left side nav (Me / Work / Company, collapsible).
   - Pipeline List/Board toggle with drag-to-change-verdict.
2. **Record page layout.** The opportunity detail moves to left section nav + middle + right rail (SharePoint folder, contacts, dates).
3. **Contracts UI shell.** List + contract page + Deliverables tab, laid out with the same pattern (front end first, then wired to the backend).
4. **Backend:** contract records (auto-created on Won + SharePoint folder), deliverables with schedules, then the agentic layer (contract read on award, monthly-report drafts, status from sent/reply mail, mods, recompete).
5. Later: pricing/financials permission (deferred by the user 2026-11-15), clauses, PriceIQ API, Microsoft 365 / Copilot tie-in.

### Backend plan (agreed 2026-11-15)
1. Bid outcome: Submitted → Won / Lost / Cancelled on opportunities (none exists today).
2. Contracts + deliverables collections and API; frontend swaps sample data for it.
3. Marking Won auto-creates the contract + its SharePoint/Drive folder (reuse `utils/file_store.provision_bid_folders`).
4. Scheduler: nightly roll-forward of upcoming submissions, due items on Today, end-date reminders.
5. AI: read award docs → proposed deliverables; draft monthly reports; status from sent mail / replies; mods; recompete.
Open questions: who can see contracts; loading existing active contracts; Rajesh's report template.
