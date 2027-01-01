"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { type BidPackage, type Opportunity, type PhaseGrade, type RequirementItem } from "@/lib/data";
import { bidPackageQuery, requirementsQuery } from "@/lib/queries";
import { useUiStore } from "@/lib/stores/uiStore";
import { linesWithoutFile } from "@/app/BidSteps";
import WriterChat, { type ChatFocus } from "@/app/WriterChat";

/**
 * Review: what a person has to look at before the bid goes out, one thing at a time.
 *
 * The page IS the list of findings, worst first. Each finding is one card: what is wrong in a
 * few plain words, the document it is in, the exact words from that document at reading size,
 * the reason, and one button that opens the document at that paragraph with the writer beside
 * it. The scores come after: they are a summary of the findings, not the thing to read.
 *
 * Every finding shows the words it rests on, which the server checked against the documents.
 * Nothing here is ever a file in the download.
 */
const FLAG: Record<string, string> = {
  banned_content: "Content the solicitation bans",
  attested_as_fact: "Stated as fact, but only your company can confirm it",
  promise_for_others: "A promise made for another company",
  unsupported_claim: "A claim with nothing behind it",
};
const pct = (v: number | null | undefined) => (v == null ? "–" : `${v}%`);
/** "Technical Quote.docx" -> "Technical Quote": people know a document by its name, not its file. */
const bare = (file: string) => file.replace(/\.(docx|pptx|xlsx|pdf)$/i, "");

type Tone = "block" | "clash" | "confirm" | "thin";
type Where = { document: string; quote: string };
type Finding = { tone: Tone; label: string; why: string; where: Where[]; ask: string };

export default function ScorecardTab({ opp }: { opp: Opportunity }) {
  const q = useQuery(bidPackageQuery(opp.id));
  const reqs = useQuery(requirementsQuery(opp.id));
  const [view, setView] = useState<"review" | "input">("review");
  const [open, setOpen] = useState<{ item: RequirementItem; focus?: ChatFocus } | null>(null);

  const p = q.data;
  const grades = useMemo(() => p?.grades ?? [], [p?.grades]);
  const items = useMemo(() => reqs.data?.items ?? [], [reqs.data?.items]);
  // A finding names its FILE ("Technical Quote.docx"); a document's title can differ from its
  // file name (a "/" in the title is not in the file name), so the file is what is matched.
  const itemFor = useMemo(() => {
    const by = new Map<string, RequirementItem>();
    for (const i of items) for (const f of i.files) if (f.generated) by.set(f.title.toLowerCase(), i);
    return (document: string) => by.get(document.toLowerCase()) ?? items.find((i) => bare(i.title).toLowerCase() === bare(document).toLowerCase());
  }, [items]);
  const findings = useMemo(() => collect(p, grades), [p, grades]);

  if (q.isLoading) return <p className="req-muted">Loading…</p>;
  const building = p?.status === "building";

  if (!grades.length) {
    return (
      <div className="req-empty">
        {building ? (
          <p className="req-muted">
            {p?.stage ?? "Starting"}… Writing every document takes 20 to 30 minutes. You can leave this page.
          </p>
        ) : (
          <p className="req-muted">
            {p?.status === "failed" && p.error
              ? p.error
              : p?.built_at
                ? "This bid asks only for forms and a price, so there is no written document to check here. What each form still needs is listed under What to submit."
              : "Nothing to review yet. Once the documents are written, they are checked here against the solicitation's own rules."}
          </p>
        )}
      </div>
    );
  }

  const input = p?.needs_input;
  const inputCount = (input?.decisions.length ?? 0) + (input?.company_supplies.length ?? 0);
  const show = (w: Where, f: Finding) => {
    const item = itemFor(w.document);
    if (item) setOpen({ item, focus: w.quote ? { quote: w.quote, ask: f.ask } : undefined });
  };
  return (
    <div className="rv">
      <div className="req-head">
        <div className="sc-switch" role="tablist">
          <button role="tab" aria-selected={view === "review"} className={view === "review" ? "on" : ""} onClick={() => setView("review")}>
            To review{findings.length ? ` (${findings.length})` : ""}
          </button>
          <button role="tab" aria-selected={view === "input"} className={view === "input" ? "on" : ""} onClick={() => setView("input")}>
            Only you can supply{inputCount ? ` (${inputCount})` : ""}
          </button>
        </div>
        <div className="req-head-actions">
          {building && <span className="req-muted">{p?.stage ?? "Rebuilding"}… this is the last result.</span>}
          {p?.status === "failed" && p.error && <span className="req-flag">{p.error}</span>}
        </div>
      </div>
      {(p?.not_written ?? []).length > 0 && (
        <p className="req-warn">
          Not written, so not checked: {(p?.not_written ?? []).join(", ")}. Write them from What to submit.
        </p>
      )}
      {view === "review" ? (
        <Review p={p!} grades={grades} findings={findings} items={items} canShow={(d) => !!itemFor(d)} onShow={show} />
      ) : (
        <Input p={p!} />
      )}
      {open && <WriterChat oppId={opp.id} item={open.item} focus={open.focus} onClose={() => setOpen(null)} />}
    </div>
  );
}

/** Every finding of every round as one list, worst first. */
function collect(p: BidPackage | undefined, grades: PhaseGrade[]): Finding[] {
  const out: Finding[] = [];
  for (const g of grades) {
    const j = g.judgement;
    for (const f of j.flags) {
      if (f.kind === "unsupported_claim") continue; // listed with the scores: not a reason for rejection
      const confirm = f.kind === "attested_as_fact" && !!f.in_library;
      out.push({
        tone: confirm ? "confirm" : "block",
        label: confirm ? "Check this is still true" : FLAG[f.kind] ?? f.kind,
        why: f.why,
        where: [{ document: f.document, quote: f.quote }],
        ask: confirm ? "" : `A reviewer flagged this paragraph: ${f.why} Rewrite it so it no longer does that.`,
      });
    }
    for (const d of g.documents)
      for (const c of d.checks)
        // ok === null is a check code could not decide (a page limit that leaves parts out of
        // the count): shown as something to confirm, never as a failed rule.
        if (c.ok === false || (c.ok === null && c.check.startsWith("Count the")))
          out.push({ tone: c.ok === null ? "confirm" : "thin", label: c.check, why: c.detail, where: [{ document: d.document, quote: "" }], ask: "" });
    for (const e of j.elements)
      if (!e.present) out.push({ tone: "thin", label: `A required part is missing: ${e.name}`, why: "", where: [{ document: e.document, quote: "" }], ask: "" });
  }
  for (const c of p?.clashes ?? [])
    out.push({
      tone: "clash",
      label: `Two documents disagree: ${c.what}`,
      why: "Both cannot be right. Decide which is correct and change the other.",
      where: [
        { document: c.first, quote: c.first_quote },
        { document: c.second, quote: c.second_quote },
      ],
      ask: `This disagrees with another document of the bid about: ${c.what}. Tell me which value is correct and I will change it here.`,
    });
  const order: Tone[] = ["block", "clash", "confirm", "thin"];
  return out.sort((a, b) => order.indexOf(a.tone) - order.indexOf(b.tone));
}

const GROUP: Record<Tone, { title: string; help: string }> = {
  block: { title: "Could get the offer rejected", help: "Fix these before it goes out." },
  clash: { title: "Documents that disagree", help: "The same fact is written two ways." },
  confirm: { title: "Check these are still true", help: "Taken from an older company file. Confirm nothing has changed." },
  thin: { title: "Rules not met or parts missing", help: "From the solicitation's own format and content rules." },
};

function Review({
  p,
  grades,
  findings,
  items,
  canShow,
  onShow,
}: {
  p: BidPackage;
  grades: PhaseGrade[];
  findings: Finding[];
  items: RequirementItem[];
  canShow: (document: string) => boolean;
  onShow: (w: Where, f: Finding) => void;
}) {
  const setTab = useUiStore((s) => s.setTab);
  const blockers = findings.filter((f) => f.tone === "block").length;
  const blanks = items.reduce((n, i) => n + (i.gaps?.length ?? 0), 0);
  const withBlanks = items.filter((i) => i.gaps?.length).length;
  const missing = linesWithoutFile(items);
  const fixes = grades.flatMap((g) => g.judgement.fixes);
  const tones = (["block", "clash", "confirm", "thin"] as Tone[]).filter((t) => findings.some((f) => f.tone === t));
  return (
    <>
      <header className="rv-lead" data-review-top>
        <h2 className={`rv-headline${blockers ? " bad" : ""}`}>
          {blockers
            ? `${blockers} ${blockers === 1 ? "thing" : "things"} could get this offer rejected`
            : missing.length
              ? `${missing.length} ${missing.length === 1 ? "part" : "parts"} of this offer ${missing.length === 1 ? "has" : "have"} no file yet`
              : findings.length
              ? "Nothing that would get it rejected. A few things to look at."
              : "Nothing found to fix"}
        </h2>
        {missing.length > 0 && (
          <p className="rv-sub">Not checked, because there is nothing to check: {missing.join(", ")}.</p>
        )}
        <p className="rv-sub">
          {findings.length
            ? "Go through them one at a time. Each opens at the exact place in its document, where you can change it. Then press Update under What to submit and the check runs again."
            : "The drafts were checked against the solicitation's own rules and against each other."}
        </p>
        {tones.length > 1 && (
          <nav className="rv-jump" aria-label="Kinds of finding">
            {tones.map((t) => (
              <a key={t} href={`#rv-${t}`} className={`rv-chip ${t}`}
                onClick={(e) => {
                  e.preventDefault();
                  document.getElementById(`rv-${t}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
                }}>
                {GROUP[t].title} <b>{findings.filter((f) => f.tone === t).length}</b>
              </a>
            ))}
          </nav>
        )}
      </header>

      {tones.map((t) => (
        <section key={t} id={`rv-${t}`} className="rv-group">
          <h3 className="rv-group-title">
            {GROUP[t].title} <span className="rv-count">{findings.filter((f) => f.tone === t).length}</span>
          </h3>
          <p className="rv-group-help">{GROUP[t].help}</p>
          <ol className="rv-list">
            {findings
              .filter((f) => f.tone === t)
              .map((f, i) => (
                <FindingCard key={`${t}${i}`} n={findings.indexOf(f) + 1} f={f} canShow={canShow} onShow={onShow} />
              ))}
          </ol>
        </section>
      ))}

      {blanks > 0 && (
        <section className="rv-note">
          <div>
            <b>{blanks} blanks for you to fill, in {withBlanks} {withBlanks === 1 ? "document" : "documents"}.</b>
            <span>
              Names, numbers and signatures only your company has. They are listed under each document, and are not
              counted in the findings above.
            </span>
          </div>
          <button className="mini-btn" onClick={() => setTab("requirements")}>Go to What to submit</button>
        </section>
      )}

      {fixes.length > 0 && (
        <section className="rv-group">
          <h3 className="rv-group-title">The reviewer&apos;s advice, in order</h3>
          <ol className="rv-advice">
            {fixes.map((f, i) => (
              <li key={i}>{f}</li>
            ))}
          </ol>
        </section>
      )}

      <section className="rv-group">
        <h3 className="rv-group-title">How it scored</h3>
        <p className="rv-group-help">
          Our own check against the solicitation&apos;s rules and scoring. It is not a prediction of the government&apos;s score.
        </p>
        {grades.map((g) => (
          <Round key={g.phase} g={g} p={p} many={grades.length > 1} />
        ))}
      </section>
    </>
  );
}

function FindingCard({ n, f, canShow, onShow }: { n: number; f: Finding; canShow: (d: string) => boolean; onShow: (w: Where, f: Finding) => void }) {
  const one = f.where.length === 1;
  return (
    <li className={`rv-card ${f.tone}`}>
      <div className="rv-card-head">
        <span className="rv-n" aria-hidden>{n}</span>
        <span className="rv-label">{f.label}</span>
      </div>
      {f.where.map((w, i) => (
        <div key={i} className="rv-where">
          <div className="rv-doc">
            <span className="rv-doc-in">In</span> {bare(w.document)}
          </div>
          {w.quote && <blockquote className="rv-quote">{w.quote}</blockquote>}
          {/* One place: the reason reads straight after the words. Two places: it follows both. */}
          {one && f.why && <p className="rv-why">{f.why}</p>}
          {canShow(w.document) && (
            <button className="mini-btn rv-open" onClick={() => onShow(w, f)}>
              {w.quote ? "Show it in the document" : "Open the document"}
            </button>
          )}
        </div>
      ))}
      {!one && f.why && <p className="rv-why">{f.why}</p>}
    </li>
  );
}

function Round({ g, p, many }: { g: PhaseGrade; p: BidPackage; many: boolean }) {
  const [open, setOpen] = useState(false);
  const s = g.summary;
  const j = g.judgement;
  const text = new Map((p.bid?.scored_points ?? []).map((x) => [String(x.id), x.text]));
  const weak = j.points.filter((x) => x.status !== "answered");
  const unsupported = j.flags.filter((f) => f.kind === "unsupported_claim");
  return (
    <div className="rv-round">
      {many && (
        <div className="rv-round-name">
          {g.phase} <span className={`req-owner${s.readiness.startsWith("Ready") ? " ok" : ""}`}>{s.readiness}</span>
        </div>
      )}
      <div className="sc-tiles">
        <Tile label="Rules followed" value={pct(s.compliance.percent)} sub={`${s.compliance.passed} of ${s.compliance.of} rules`} bad={s.compliance.passed < s.compliance.of} />
        <Tile label="What an evaluator looks for" value={pct(s.score.percent)} sub={`${s.score.answered} answered · ${s.score.thin} thin · ${s.score.missing} missing`} bad={(s.score.percent ?? 100) < 75} />
        <Tile label="Could get it rejected" value={String(s.could_disqualify)} sub={s.could_disqualify ? "listed above" : "nothing found"} bad={s.could_disqualify > 0} />
      </div>
      <button className="sel-link rv-more" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {open ? "Hide the scoring detail" : "Show the scoring detail"}
      </button>
      {open && (
        <div className="rv-detail">
          <h4>How each scoring factor came out</h4>
          <ul className="rv-rows">
            {s.score.factors.map((f) => (
              <li key={f.name}>
                <div>
                  <b>{f.name}</b> <span className={`req-owner${f.rating === "weak" ? "" : " ok"}`}>{f.rating}</span>
                </div>
                <p>{f.why}</p>
              </li>
            ))}
          </ul>
          <h4>
            Lines an evaluator checks that are thin or missing ({weak.length} of {s.score.lines_checked})
          </h4>
          {weak.length === 0 ? (
            <p className="req-muted">Every line is answered specifically.</p>
          ) : (
            <ul className="rv-rows">
              {weak.map((x) => (
                <li key={x.id}>
                  <div>
                    <b>{text.get(x.id) ?? x.id}</b> <span className="req-owner">{x.status}</span>
                  </div>
                  {x.note && <p>{x.note}</p>}
                </li>
              ))}
            </ul>
          )}
          {unsupported.length > 0 && (
            <>
              <h4>Claims with nothing behind them ({unsupported.length})</h4>
              <ul className="rv-rows">
                {unsupported.map((f, i) => (
                  <li key={i}>
                    <div>
                      <b>{bare(f.document)}</b>
                    </div>
                    <blockquote className="rv-quote">{f.quote}</blockquote>
                    <p>{f.why}</p>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function Tile({ label, value, sub, bad }: { label: string; value: string; sub: string; bad?: boolean }) {
  return (
    <div className={`sc-tile${bad ? " bad" : ""}`}>
      <span className="sc-tile-label">{label}</span>
      <span className="sc-tile-value">{value}</span>
      <span className="sc-tile-sub">{sub}</span>
    </div>
  );
}

function Input({ p }: { p: BidPackage }) {
  const n = p.needs_input;
  if (!n) return <p className="req-muted">Nothing recorded yet.</p>;
  const groups: [string, string, string[]][] = [
    ["Decisions and statements", "Only your company can decide or state these. The drafts leave them blank.", n.decisions],
    ["Things only your company holds", "Prices, signatures, forms and documents.", n.company_supplies],
    ["Documents the government withholds", "Restricted files that were not used. Parts that depend on them are blank. Do not put them into public AI tools.", n.restricted],
    ["Before you can be considered", "", [...n.eligibility, ...(n.ai_rules ? [`AI-use rule: ${n.ai_rules}`] : [])]],
    ["Left out because your files did not prove it", "The plan wanted to use these, but the exact words were not found in the file it named, so no document relies on them.", n.unproven_left_out],
  ];
  return (
    <>
      <p className="rv-sub">
        Collecct never sets a price, signs a form, or states something only your company can confirm. The blanks inside
        each draft are listed under that document in What to submit.
      </p>
      {groups.map(([title, help, list]) =>
        list.length ? (
          <section key={title} className="rv-group">
            <h3 className="rv-group-title">
              {title} <span className="rv-count">{list.length}</span>
            </h3>
            {help && <p className="rv-group-help">{help}</p>}
            <ul className="rv-supply">
              {list.map((x, i) => (
                <li key={i}>{x}</li>
              ))}
            </ul>
          </section>
        ) : null,
      )}
    </>
  );
}
