"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { buildBidPackage, type BidPackage, type Opportunity, type PhaseGrade } from "@/lib/data";
import { bidPackageQuery, queryKeys } from "@/lib/queries";
import { useToastStore } from "@/lib/stores/toastStore";

/**
 * How the bid's drafts rate against the solicitation's own rules and scoring, and what only the
 * company can supply. Both are for review here, where the drafts are changed: neither is ever a
 * file in the download. Every finding shows the words it rests on, which the server checked
 * against the documents.
 */
const FLAG: Record<string, string> = {
  banned_content: "Banned content",
  attested_as_fact: "Stated as fact, but only the company can attest it",
  promise_for_others: "A promise made for someone else",
  unsupported_claim: "Claim with nothing behind it",
};
const pct = (v: number | null | undefined) => (v == null ? "–" : `${v}%`);

export default function ScorecardTab({ opp }: { opp: Opportunity }) {
  const toast = useToastStore((s) => s.push);
  const qc = useQueryClient();
  const q = useQuery(bidPackageQuery(opp.id));
  const [view, setView] = useState<"score" | "input">("score");
  const build = useMutation({
    mutationFn: (fresh: boolean) => buildBidPackage(opp.id, fresh),
    onSuccess: (p) => {
      qc.setQueryData(queryKeys.bidPackage(opp.id), p);
      qc.invalidateQueries({ queryKey: queryKeys.requirements(opp.id) });
    },
    onError: (e: unknown) => {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      toast(detail ?? "Couldn't start the package — try again.");
    },
  });

  if (q.isLoading) return <p className="req-muted">Loading…</p>;
  const p = q.data;
  const building = p?.status === "building" || build.isPending;
  const grades = p?.grades ?? [];

  if (!grades.length) {
    return (
      <div className="req-empty">
        {building ? (
          <p className="req-muted">
            {p?.stage ?? "Starting"}… Writing every round takes 20 to 30 minutes. You can leave this page.
          </p>
        ) : (
          <>
            <p className="req-muted">
              {p?.status === "failed" && p.error
                ? p.error
                : "Write every round of this bid from one plan, so each document tells the same story, then score the drafts against the solicitation's own rules."}
            </p>
            <button className="mini-btn" onClick={() => build.mutate(false)}>
              {p?.status === "failed" ? "Try again" : "Build the whole package"}
            </button>
          </>
        )}
      </div>
    );
  }

  const input = p?.needs_input;
  const inputCount = (input?.decisions.length ?? 0) + (input?.company_supplies.length ?? 0);
  return (
    <div className="sc">
      <div className="req-head">
        <div className="sc-switch" role="tablist">
          <button role="tab" aria-selected={view === "score"} className={view === "score" ? "on" : ""} onClick={() => setView("score")}>
            Scorecard
          </button>
          <button role="tab" aria-selected={view === "input"} className={view === "input" ? "on" : ""} onClick={() => setView("input")}>
            Needs your input{inputCount ? ` (${inputCount})` : ""}
          </button>
        </div>
        <div className="req-head-actions">
          {building && <span className="req-muted">{p?.stage ?? "Rebuilding"}… this is the last result.</span>}
          {p?.status === "failed" && p.error && <span className="req-flag">{p.error}</span>}
          <button
            className="mini-btn"
            disabled={building}
            title="Rewrites only the documents whose plan or instructions changed, then reviews again"
            onClick={() => build.mutate(false)}
          >
            {building ? "Building…" : "Update"}
          </button>
          {!building && (
            <button
              className="mini-btn"
              title="Settles a new plan and rewrites every document. Use after the company's library changes."
              onClick={() => {
                if (window.confirm("Rewrite every document from a new plan? Edits made to the drafts will be replaced."))
                  build.mutate(true);
              }}
            >
              Rebuild everything
            </button>
          )}
        </div>
      </div>
      {view === "score" ? <Scores p={p!} grades={grades} /> : <Input p={p!} />}
    </div>
  );
}

function Scores({ p, grades }: { p: BidPackage; grades: PhaseGrade[] }) {
  const mins = p.timings_seconds?.total ? Math.round(p.timings_seconds.total / 60) : null;
  return (
    <>
      <p className="req-muted">
        An internal check against the solicitation&apos;s own rules and scoring, not a prediction of the
        government&apos;s score.{mins ? ` Built in ${mins} minutes.` : ""}
      </p>
      {grades.map((g) => (
        <Round key={g.phase} g={g} p={p} />
      ))}
      <section className="cap-area">
        <h3 className="cap-area-name">Do the documents agree with each other?</h3>
        {p.clashes == null ? (
          <p className="req-muted">This check did not run.</p>
        ) : p.clashes.length === 0 ? (
          <p className="req-muted">No contradictions between the documents, or with the plan.</p>
        ) : (
          <ul className="sc-list">
            {p.clashes.map((c, i) => (
              <li key={i}>
                <b>{c.what}</b>
                <span className="lib-fact-q">{c.first}: “{c.first_quote}”</span>
                <span className="lib-fact-q">{c.second}: “{c.second_quote}”</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}

function Round({ g, p }: { g: PhaseGrade; p: BidPackage }) {
  const [open, setOpen] = useState(false);
  const s = g.summary;
  const j = g.judgement;
  const text = new Map((p.bid?.scored_points ?? []).map((x) => [String(x.id), x.text]));
  const weak = j.points.filter((x) => x.status !== "answered");
  const confirm = j.flags.filter((f) => f.kind === "attested_as_fact" && f.in_library);
  const blockers = j.flags.filter((f) => f.kind !== "unsupported_claim" && !confirm.includes(f));
  const failed = g.documents.flatMap((d) => d.checks.filter((c) => c.ok === false).map((c) => ({ ...c, document: d.document })));
  const missing = j.elements.filter((e) => !e.present);
  return (
    <section className="cap-area sc-round">
      <h3 className="cap-area-name">
        {g.phase} <span className={`req-owner${s.readiness.startsWith("Ready") ? " ok" : ""}`}>{s.readiness}</span>
      </h3>
      <div className="sc-tiles">
        <Tile label="Compliance" value={pct(s.compliance.percent)} sub={`${s.compliance.passed} of ${s.compliance.of} rules`} bad={s.compliance.passed < s.compliance.of} />
        <Tile label="Evaluator score" value={pct(s.score.percent)} sub={`${s.score.answered} answered · ${s.score.thin} thin · ${s.score.missing} missing`} bad={(s.score.percent ?? 100) < 75} />
        <Tile label="Could disqualify" value={String(s.could_disqualify)} sub={s.could_disqualify ? "fix before it goes" : "nothing found"} bad={s.could_disqualify > 0} />
      </div>

      {j.fixes.length > 0 && (
        <>
          <div className="sec-title">What to change first</div>
          <ol className="req-factors">
            {j.fixes.map((f, i) => (
              <li key={i}>{f}</li>
            ))}
          </ol>
        </>
      )}
      {confirm.length > 0 && (
        <>
          <div className="sec-title">Confirm these are still current</div>
          <ul className="sc-list">
            {confirm.map((f, i) => (
              <li key={i}>
                <span className="req-kind">{f.document}</span>
                <span className="lib-fact-q">“{f.quote}”</span>
                <span>{f.why}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {blockers.length > 0 && (
        <>
          <div className="sec-title">Could get it rejected</div>
          <ul className="sc-list">
            {blockers.map((f, i) => (
              <li key={i}>
                <b>{FLAG[f.kind] ?? f.kind}</b> <span className="req-kind">{f.document}</span>
                <span className="lib-fact-q">“{f.quote}”</span>
                <span>{f.why}</span>
              </li>
            ))}
          </ul>
        </>
      )}

      <button className="sel-link cap-legend-toggle" onClick={() => setOpen((o) => !o)}>
        {open ? "Hide the detail" : "Show the detail"}
      </button>
      {open && (
        <>
          <div className="sec-title">Compliance</div>
          {failed.length === 0 && missing.length === 0 ? (
            <p className="req-muted">Every rule passed and every required part is present.</p>
          ) : (
            <ul className="sc-list">
              {failed.map((c, i) => (
                <li key={`c${i}`}>
                  <b>{c.check}</b> <span className="req-kind">{c.document}</span>
                  <span>{c.detail}</span>
                </li>
              ))}
              {missing.map((e, i) => (
                <li key={`m${i}`}>
                  <b>Missing part: {e.name}</b> <span className="req-kind">{e.document}</span>
                </li>
              ))}
            </ul>
          )}

          <div className="sec-title">Evaluation factors</div>
          <ul className="sc-list">
            {s.score.factors.map((f) => (
              <li key={f.name}>
                <b>{f.name}</b> <span className={`req-owner${f.rating === "weak" ? "" : " ok"}`}>{f.rating}</span>
                <span>{f.why}</span>
              </li>
            ))}
          </ul>
          <div className="sec-title">
            Lines an evaluator checks that are thin or missing ({weak.length} of {s.score.lines_checked})
          </div>
          {weak.length === 0 ? (
            <p className="req-muted">Every line is answered specifically.</p>
          ) : (
            <ul className="sc-list">
              {weak.map((x) => (
                <li key={x.id}>
                  <b>{x.id}</b> <span className="req-owner">{x.status}</span>
                  <span>{text.get(x.id) ?? ""}</span>
                  {x.note && <span className="cap-gap">{x.note}</span>}
                </li>
              ))}
            </ul>
          )}

          {j.flags.length > blockers.length && (
            <>
              <div className="sec-title">Claims with nothing behind them</div>
              <ul className="sc-list">
                {j.flags
                  .filter((f) => f.kind === "unsupported_claim")
                  .map((f, i) => (
                    <li key={i}>
                      <span className="req-kind">{f.document}</span>
                      <span className="lib-fact-q">“{f.quote}”</span>
                      <span>{f.why}</span>
                    </li>
                  ))}
              </ul>
            </>
          )}
        </>
      )}
    </section>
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
    ["Decisions and attestations", "Only the company can decide or state these. The drafts leave them as blanks.", n.decisions],
    ["Items only the company can supply", "Prices, signatures, forms and documents the company holds.", n.company_supplies],
    ["Documents the government withholds", "Restricted files that were not used. Parts that depend on them hold blanks. Do not put them into public AI tools.", n.restricted],
    ["Before you can be considered", "", [...n.eligibility, ...(n.ai_rules ? [`AI-use rule: ${n.ai_rules}`] : [])]],
    ["Left out because your files didn't prove it", "The plan wanted to use these, but the exact words weren't found in the file cited, so no document relies on them.", n.unproven_left_out],
  ];
  return (
    <>
      <p className="req-muted">
        Collecct never sets a price, signs a form, or states something only the company can attest. Blanks inside
        each draft are listed on that document in the Requirements tab.
      </p>
      {groups.map(([title, help, items]) =>
        items.length ? (
          <section key={title} className="cap-area">
            <h3 className="cap-area-name">
              {title} <span className="req-kind">{items.length}</span>
            </h3>
            {help && <p className="req-muted">{help}</p>}
            <ul className="req-gaps">
              {items.map((x, i) => (
                <li key={i}>{x}</li>
              ))}
            </ul>
          </section>
        ) : null,
      )}
    </>
  );
}
